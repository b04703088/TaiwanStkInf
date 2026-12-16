"""FinMind 主動式 ETF 每日持股（TaiwanStockActiveETFHolding，Sponsor 等級）— 官網抓不到時的備援。

FinMind 只有「主動式」ETF 的每日持股；被動式（0050、00878…）沒有這個資料集，被動式備援改用 MoneyDJ。
token 放 repo secret FINMIND_TOKEN（Actions 的 env）；沒有 token 時 available() 回 False，整段略過。

欄位：date（持股基準日）, stock_id（ETF）, component_stock_id, component_stock_name, asset_type,
      shares, weight（%）, market_value, currency。
海外持股的代號寫法跟本站不同（本站是 'NVDA US'），先用同一檔 ETF 前一份檔案的代號／名稱對回去，
對不到才用幣別猜交易所，避免換來源時被當成換股。
"""
import csv
import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from etf_common import AdapterError, holding, is_security

API = "https://api.finmindtrade.com/api/v4/data"
DATASET = "TaiwanStockActiveETFHolding"
CASH_WORDS = ("現金", "保證金", "應收", "應付", "期貨", "選擇權", "存款", "附買回", "Cash", "CASH")
CCY_MKT = {"USD": "US", "JPY": "JP", "KRW": "KS", "HKD": "HK", "EUR": "EU", "GBP": "LN", "TWD": "TW",
           "CNY": "CH", "AUD": "AU", "CAD": "CN", "SGD": "SP", "INR": "IN"}


def token():
    return os.environ.get("FINMIND_TOKEN", "").strip()


def available():
    return bool(token())


def _get(params, retries=3):
    url = API + "?" + urllib.parse.urlencode({"dataset": DATASET, **params})
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token()})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
            if d.get("status") not in (200, None):
                raise AdapterError(f"FinMind {d.get('status')} {d.get('msg')}")
            return d.get("data") or []
        except Exception as e:  # noqa: BLE001
            if attempt == retries - 1:
                raise AdapterError(f"FinMind {params.get('data_id', '')}: {e!r}") from e
            time.sleep(5 * (attempt + 1))


def _prev_codes(etf_dir: Path):
    """前一份持股檔：{代號第一段: 本站代號}、{名稱大寫: 本站代號}。"""
    files = sorted(etf_dir.glob("[0-9]*.csv"))
    by_sym, by_name = {}, {}
    for f in files[-3:]:
        with f.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                c = r.get("code") or ""
                if " " in c:
                    by_sym[c.split(" ")[0]] = c
                    by_name[(r.get("name") or "").upper()] = c
    return by_sym, by_name


def _code(raw, name, ccy, by_sym, by_name):
    c = re.sub(r"\s+", " ", str(raw or "")).strip().upper()
    c = re.sub(r"\.(TW|TWO)$", "", c)
    if re.match(r"^\d{4,6}[A-Z]?$", c) and (ccy or "TWD").upper() == "TWD":
        return c
    if is_security(c):  # 已經是 'NVDA US' 這種寫法
        return c
    sym = re.split(r"[ .]", c)[0]
    if sym in by_sym:
        return by_sym[sym]
    if (name or "").upper() in by_name:
        return by_name[(name or "").upper()]
    mkt = CCY_MKT.get((ccy or "").upper())
    return f"{sym} {mkt}" if sym and mkt and mkt != "TW" else c


def holdings(etf, start, end, etf_dir: Path):
    """{持股基準日 'YYYY-MM-DD': rows}（rows 與 adapter 同格式）。查不到回空 dict。"""
    data = _get({"data_id": etf, "start_date": start, "end_date": end})
    by_sym, by_name = _prev_codes(etf_dir)
    days = {}
    for r in data:
        if any(w in str(r.get("asset_type") or "") or w in str(r.get("component_stock_name") or "") for w in CASH_WORDS):
            continue
        name = r.get("component_stock_name")
        h = holding(_code(r.get("component_stock_id"), name, r.get("currency"), by_sym, by_name),
                    name, r.get("shares"), r.get("weight"))
        if is_security(h["code"]):
            days.setdefault(r["date"][:10], []).append(h)
    for rows in days.values():
        ws = [x["weight"] for x in rows if x["weight"] is not None]
        if ws and sum(ws) <= 1.5:  # 權重若是小數（0.1023）就換成百分比
            for x in rows:
                if x["weight"] is not None:
                    x["weight"] = round(x["weight"] * 100, 4)
    return days
