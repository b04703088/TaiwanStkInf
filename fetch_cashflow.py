#!/usr/bin/env python3
"""00713 定審自算要的兩份 FinMind 資料（上市普通股）→ data/review713/

  ocf.csv  code, date（季底）, ocf（營業活動淨現金流量，當年度累計，元）
           FinMind TaiwanStockCashFlowsStatement；觀測站彙總表沒有現金流量表，所以用 FinMind
  div.csv  code, year（股利所屬年度，民國）, period, cash（盈餘＋法定公積配發現金，元/股）, cash_ex（除息交易日）, announce
           FinMind TaiwanStockDividend；算「近三年現金股利÷盈餘」用

token 放 repo secret FINMIND_TOKEN（Sponsor）。先試一次抓全市場（不帶 data_id），不行再逐檔抓。

用法：python fetch_cashflow.py [--since 2019-01-01] [--only ocf|div] [--codes 2330,2412] [--top 300]
排程（batch.yml 傍晚）：5/16～6/5、11/15～12/5 每天，其他時間每月 1 日，抓市值前 300 大近 5 年
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "review713"
API = "https://api.finmindtrade.com/api/v4/data"


def log(*a):
    print(*a, flush=True)


class FM:
    def __init__(self, token):
        self.h = {"Authorization": f"Bearer {token}", "User-Agent": "Mozilla/5.0"}
        self.n = 0

    def get(self, **params):
        q = urllib.parse.urlencode(params)
        for i in range(5):
            try:
                req = urllib.request.Request(f"{API}?{q}", headers=self.h)
                with urllib.request.urlopen(req, timeout=180) as r:
                    j = json.loads(r.read().decode())
                self.n += 1
                if j.get("status") not in (200, None):
                    raise RuntimeError(f"{j.get('status')} {j.get('msg')}")
                return j.get("data") or []
            except urllib.error.HTTPError as e:
                if e.code == 402:
                    log("FinMind 402（額度用完），等 5 分鐘")
                    time.sleep(300)
                    continue
                if e.code in (400, 403, 404):
                    raise
                time.sleep(5 * (i + 1))
            except Exception as e:  # noqa: BLE001
                log(f"  {params.get('dataset')} {params.get('data_id', '')} 失敗 {e!r}，重試")
                time.sleep(5 * (i + 1))
        raise RuntimeError(f"FinMind {params} 失敗")


def top_codes(codes, n):
    """市值前 n 大（股本÷10 × 最新收盤），排程只抓這些就夠（00713 採樣母體是前 250）"""
    qs = sorted((ROOT / "data" / "financials" / "quarterly").glob("*Q*.csv"))
    cap = {}
    for p in qs[-2:]:
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                try:
                    cap[r["code"]] = float(r["capital"]) * 100
                except (TypeError, ValueError):
                    pass
    days = sorted((ROOT / "data").glob("20[0-9][0-9]/[0-9]*.csv"))
    px = {}
    with days[-1].open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            try:
                px[r["code"]] = float(r["close"])
            except (TypeError, ValueError):
                pass
    return sorted(codes, key=lambda c: -cap.get(c, 0) * px.get(c, 0))[:n]


def merge(path, new_rows, key_cols, header):
    """跟舊檔合併：新抓到的 code 整批取代"""
    codes = {r[0] for r in new_rows}
    keep = []
    if path.exists():
        with path.open(encoding="utf-8") as fp:
            rd = csv.reader(fp)
            next(rd, None)
            keep = [r for r in rd if r and r[0] not in codes]
    rows = sorted(keep + new_rows, key=lambda r: tuple(r[i] for i in key_cols))
    with path.open("w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(header)
        w.writerows(rows)


def twse_codes():
    days = sorted((ROOT / "data").glob("20[0-9][0-9]/[0-9]*.csv"))
    codes = set()
    for p in days[-1:] + days[-250::50]:
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                if r["market"] == "TWSE" and re.fullmatch(r"[1-9]\d{3}", r["code"]) and not r["code"].startswith("91"):
                    codes.add(r["code"])
    return sorted(codes)


OCF_TYPES = ("CashFlowsFromUsedInOperatingActivities", "NetCashInflowFromOperatingActivities",
             "CashProvidedByOperatingActivities")


def pull(fm, dataset, codes, since, keep):
    """先試全市場一次，失敗或筆數太少就逐檔。"""
    rows = []
    try:
        rows = fm.get(dataset=dataset, start_date=since, end_date=date.today().isoformat())
        log(f"{dataset} 全市場一次抓：{len(rows)} 筆")
    except Exception as e:  # noqa: BLE001
        log(f"{dataset} 全市場一次抓不行：{e!r}，改逐檔")
    if len({r.get('stock_id') for r in rows}) < len(codes) * 0.5:
        rows = []
        for i, c in enumerate(codes):
            try:
                rows += fm.get(dataset=dataset, data_id=c, start_date=since)
            except Exception as e:  # noqa: BLE001
                log(f"  {c} 失敗 {e!r}")
            if i % 100 == 0:
                log(f"  {dataset} {i}/{len(codes)}，已 {len(rows)} 筆")
    want = set(codes)
    return [r for r in rows if r.get("stock_id") in want and keep(r)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2018-01-01")
    ap.add_argument("--only", default="")
    ap.add_argument("--codes", default="")
    ap.add_argument("--top", type=int, default=0, help="只抓市值前 N 大（排程用 300）")
    a = ap.parse_args()
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    if not token:
        sys.exit("沒有 FINMIND_TOKEN")
    fm = FM(token)
    codes = a.codes.split(",") if a.codes else twse_codes()
    if a.top:
        codes = top_codes(codes, a.top)
    log(f"上市普通股 {len(codes)} 檔")
    OUT.mkdir(parents=True, exist_ok=True)

    if a.only in ("", "ocf"):
        types = {}
        rows = pull(fm, "TaiwanStockCashFlowsStatement", codes, a.since, lambda r: True)
        for r in rows:
            types[r.get("type")] = types.get(r.get("type"), 0) + 1
        log("現金流量 type 前 40：", sorted(types.items(), key=lambda x: -x[1])[:40])
        out = {}
        for r in rows:
            if r.get("type") in OCF_TYPES:
                k = (r["stock_id"], r["date"][:10])
                # 同一季多個名稱時取第一個出現在 OCF_TYPES 前面的
                pri = OCF_TYPES.index(r["type"])
                if k not in out or pri < out[k][1]:
                    out[k] = (r.get("value"), pri)
        merge(OUT / "ocf.csv", [[c, d, v] for (c, d), (v, _) in out.items()], (0, 1), ["code", "date", "ocf"])
        log(f"ocf.csv {len(out)} 筆，{len({k[0] for k in out})} 檔")

    if a.only in ("", "div"):
        rows = pull(fm, "TaiwanStockDividend", codes, a.since, lambda r: True)
        if rows:
            log("股利欄位：", list(rows[0].keys()))
        new = []
        for r in rows:
            cash = (float(r.get("CashEarningsDistribution") or 0) + float(r.get("CashStatutorySurplus") or 0))
            new.append([r["stock_id"], r.get("year", ""), r.get("AnnouncementDate", ""), str(round(cash, 6)),
                        r.get("CashExDividendTradingDate", ""), r.get("date", "")])
        merge(OUT / "div.csv", new, (0, 5), ["code", "year", "announce", "cash", "cash_ex", "date"])
        log(f"div.csv {len(rows)} 筆")
    log(f"FinMind 呼叫 {fm.n} 次")


if __name__ == "__main__":
    main()
