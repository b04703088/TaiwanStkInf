# -*- coding: utf-8 -*-
"""潮汐 repo 爬蟲資料 vs FinMind：全部資料源檢核名單。

每個資料源抽一樣的日子（預設最近 5 個交易日＋2024 起隨機 10 天），
潮汐這邊直接從 GitHub（public repo）讀原始 CSV，FinMind 打 API；分點另外跟本機 broker/data 比。
輸出：tide/check/<時間>_檢核名單.html（一頁看完）＋ _檢核名單.csv ＋ _差異明細.csv

用法：
  python check_all.py                      預設抽樣
  python check_all.py --days 20 --sample 40
  python check_all.py --only margin,txo    只跑某幾項
"""
import argparse
import datetime as dt
import html
import io
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / "check"
RAW = OUT / "raw"
REPO_RAW = "https://raw.githubusercontent.com/b04703088/TaiwanStkInf/main/"
API = "https://api.finmindtrade.com/api/v4/data"
ID_OK = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?)$")


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- 讀兩邊
def settings():
    p = HERE / "settings.json"
    s = json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}
    token = os.environ.get("FINMIND_TOKEN") or s.get("finmind_token", "")
    br = Path((s.get("folders") or {}).get("broker") or HERE.parent / "broker")
    if not token:
        sys.exit("沒有 FinMind token")
    return token, br


def repo_csv(path, ttl_days=0):
    """讀 repo 檔（快取在 check/raw）。沒有檔回 None。"""
    cp = RAW / path
    if cp.exists() and (ttl_days == 0 or time.time() - cp.stat().st_mtime < ttl_days * 86400):
        if cp.stat().st_size == 0:
            return None
        return pd.read_csv(cp, dtype=str)
    cp.parent.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(REPO_RAW + urllib.request.quote(path),
                                                               headers={"User-Agent": "tide-check"}), timeout=60) as r:
                body = r.read()
            cp.write_bytes(body)
            return pd.read_csv(io.BytesIO(body), dtype=str)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                cp.write_bytes(b"")
                return None
            time.sleep(3)
        except Exception:  # noqa
            time.sleep(3)
    return None


class FM:
    def __init__(self, token):
        import requests
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"
        self.calls = 0
        self.cache = {}

    def get(self, dataset, **params):
        key = (dataset, tuple(sorted(params.items())))
        if key in self.cache:
            return self.cache[key]
        for attempt in range(5):
            try:
                r = self.s.get(API, params={"dataset": dataset, **params}, timeout=180)
                self.calls += 1
                if r.status_code == 402:
                    log("FinMind 額度用完，等 10 分鐘")
                    time.sleep(600)
                    continue
                j = r.json()
                if j.get("status") not in (200, None):
                    raise RuntimeError(j.get("msg"))
                df = pd.DataFrame(j.get("data", []))
                self.cache[key] = df
                return df
            except Exception as e:  # noqa
                log(f"  FinMind {dataset} {params} 失敗：{e}")
                time.sleep(5 * (attempt + 1))
        self.cache[key] = pd.DataFrame()
        return self.cache[key]

    def day(self, dataset, d, **kw):
        return self.get(dataset, start_date=d, end_date=d, **kw)


# ---------------------------------------------------------------- 比對工具
class Result:
    def __init__(self, key, label, repo_path, fm_dataset, note=""):
        self.key, self.label, self.repo_path, self.fm_dataset, self.note = key, label, repo_path, fm_dataset, note
        self.days = 0
        self.no_repo = 0
        self.no_fm = 0
        self.n = 0
        self.bad = 0
        self.only_repo = 0
        self.only_fm = 0
        self.fields = {}
        self.diffs = []
        self.unmapped = False

    def compare(self, d, ours, theirs, fields, tol=None, scale=None):
        """ours/theirs: 同樣 index（鍵）的 DataFrame；fields: {我們欄位: FinMind 欄位}。"""
        tol, scale = tol or {}, scale or {}
        ours = ours[~ours.index.duplicated()]
        theirs = theirs[~theirs.index.duplicated()]
        common = ours.index.intersection(theirs.index)
        self.only_repo += len(ours.index.difference(theirs.index))
        self.only_fm += len(theirs.index.difference(ours.index))
        self.days += 1
        for fo, ft in fields.items():
            if fo not in ours.columns or ft not in theirs.columns:
                continue
            a = pd.to_numeric(ours.loc[common, fo].astype(str).str.replace(",", ""), errors="coerce")
            b = pd.to_numeric(theirs.loc[common, ft].astype(str).str.replace(",", ""), errors="coerce") * scale.get(fo, 1)
            t = tol.get(fo, 0.5)
            bad = ((a - b).abs() > t) & ~(a.isna() & b.isna()) & ~((a.fillna(0) == 0) & b.isna())
            st = self.fields.setdefault(fo, [0, 0])
            st[0] += len(common)
            st[1] += int(bad.sum())
            self.n += len(common)
            self.bad += int(bad.sum())
            for k in bad[bad].index[:200]:
                self.diffs.append((self.label, d, str(k), fo, a[k], b[k]))

    def status(self):
        if self.unmapped:
            return "無法比對"
        if self.days == 0:
            return "沒比到"
        rate = self.bad / self.n if self.n else 0
        miss = (self.only_repo + self.only_fm) / max(1, self.n / max(1, len(self.fields)) + self.only_repo + self.only_fm)
        if rate < 0.001 and miss < 0.02:
            return "✓ 一致"
        if rate < 0.02 and miss < 0.1:
            return "⚠ 少量差異"
        return "✗ 差異多"


def num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")


def ymd(d):
    return d.replace("-", "")


# ---------------------------------------------------------------- 各資料源
def chk_price(fm, days, R, ctx):
    for d in days:
        o = repo_csv(f"data/{d[:4]}/{ymd(d)}.csv")
        if o is None:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanStockPrice", d)
        if t.empty:
            R.no_fm += 1
            continue
        o = o[o["code"].str.match(ID_OK)].set_index("code")
        t = t[t["stock_id"].astype(str).str.match(ID_OK)].set_index("stock_id")
        traded = t.index[num(t["Trading_Volume"]) > 0]
        R.compare(d, o.loc[o.index.intersection(traded)], t.loc[traded],
                  {"open": "open", "high": "max", "low": "min", "close": "close"}, tol={k: 0.0051 for k in "open high low close".split()})
        R.compare(d, o, t, {"volume": "Trading_Volume", "value": "Trading_money", "transactions": "Trading_turnover"})
        R.days -= 1


def chk_chips(fm, days, R, ctx):
    names = {"f_net": ["Foreign_Investor"], "fd_net": ["Foreign_Dealer_Self"], "t_net": ["Investment_Trust"],
             "d_net": ["Dealer_self", "Dealer_Hedging"]}
    for d in days:
        o = repo_csv(f"data/chips/{d[:4]}/{ymd(d)}.csv")
        if o is None:
            R.no_repo += 1
            continue
        o = o[o["code"].str.match(ID_OK)].set_index("code")
        ii = fm.day("TaiwanStockInstitutionalInvestorsBuySell", d)
        if ii.empty:
            R.no_fm += 1
            continue
        ii["net"] = num(ii["buy"]) - num(ii["sell"])
        w = ii.pivot_table(index="stock_id", columns="name", values="net", aggfunc="sum").fillna(0)
        t = pd.DataFrame(index=w.index.astype(str))
        for k, ns in names.items():
            t[k] = sum((w[n] for n in ns if n in w.columns), pd.Series(0, index=w.index)).values
        oo = o[o[list(names)].apply(lambda c: num(c).fillna(0)).abs().sum(axis=1) > 0]
        R.compare(d, oo, t, {k: k for k in names})
        sb = fm.day("TaiwanDailyShortSaleBalances", d)
        if len(sb):
            sb = sb.set_index(sb["stock_id"].astype(str))
            R.compare(d, o, sb, {"sbl_sell": "SBLShortSalesShortSales", "sbl_ret": "SBLShortSalesReturns",
                                 "sbl_bal": "SBLShortSalesCurrentDayBalance"})
            R.days -= 1
        dtr = fm.day("TaiwanStockDayTrading", d)
        if len(dtr):
            dtr = dtr.set_index(dtr["stock_id"].astype(str))
            R.compare(d, o[num(o["dt_vol"]).fillna(0) > 0], dtr,
                      {"dt_vol": "Volume", "dt_buy": "BuyAmount", "dt_sell": "SellAmount"})
            R.days -= 1


def chk_margin(fm, days, R, ctx):
    m = {"fin_buy": "MarginPurchaseBuy", "fin_sell": "MarginPurchaseSell", "fin_cash": "MarginPurchaseCashRepayment",
         "fin_prev": "MarginPurchaseYesterdayBalance", "fin_bal": "MarginPurchaseTodayBalance",
         "fin_limit": "MarginPurchaseLimit", "sht_buy": "ShortSaleBuy", "sht_sell": "ShortSaleSell",
         "sht_cash": "ShortSaleCashRepayment", "sht_prev": "ShortSaleYesterdayBalance",
         "sht_bal": "ShortSaleTodayBalance", "sht_limit": "ShortSaleLimit", "offset": "OffsetLoanAndShort"}
    for d in days:
        o = repo_csv(f"data/margin/{d[:4]}/{ymd(d)}.csv")
        if o is None:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanStockMarginPurchaseShortSale", d)
        if t.empty:
            R.no_fm += 1
            continue
        R.compare(d, o[o["code"].str.match(ID_OK)].set_index("code"),
                  t[t["stock_id"].astype(str).str.match(ID_OK)].set_index("stock_id"), m)


def chk_broker(fm, days, R, ctx):
    """repo 分點前 15（富邦）vs 本機 FinMind 分點（broker/data/agg）。"""
    agg_dir = ctx["broker"] / "data" / "agg"
    if not agg_dir.exists():
        R.note += "（本機沒有 broker/data/agg）"
        return
    for d in days:
        o = repo_csv(f"data/broker/{d[:4]}/{ymd(d)}.csv")
        p = agg_dir / f"{ymd(d)}.parquet"
        if o is None:
            R.no_repo += 1
            continue
        if not p.exists():
            R.no_fm += 1
            continue
        a = pd.read_parquet(p, columns=["stock_id", "broker_id", "buy", "sell"])
        a["net"] = (a["buy"] - a["sell"]) / 1000
        a["buy"] /= 1000
        a["sell"] /= 1000
        codes = set(o["code"])
        a = a[a["stock_id"].isin(codes)]
        o["side"] = o["side"].str.upper()
        ob = o.assign(k=o["code"] + "|" + o["side"] + "|" + o["bid"].str.upper()).set_index("k")
        tops = []
        for sid, g in a.groupby("stock_id"):
            b = g.nlargest(15, "net")
            b = b[b["net"] > 0].assign(side="B")
            s = g.nsmallest(15, "net")
            s = s[s["net"] < 0].assign(side="S")
            tops.append(pd.concat([b, s]))
        t = pd.concat(tops) if tops else pd.DataFrame(columns=["stock_id", "side", "broker_id", "buy", "sell", "net"])
        t = t.assign(k=t["stock_id"] + "|" + t["side"] + "|" + t["broker_id"].str.upper()).set_index("k")
        R.compare(d, ob, t, {"buy": "buy", "sell": "sell", "net": "net"}, tol={"buy": 1, "sell": 1, "net": 1})


def chk_tdcc(fm, days, R, ctx):
    # 集保每週五，取 repo 有的檔
    files = ctx.get("tdcc_dates") or []
    for d in files:
        o = repo_csv(f"data/tdcc/{ymd(d)}.csv")
        if o is None:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanStockHoldingSharesPer", d)
        if t.empty:
            R.no_fm += 1
            continue
        t["stock_id"] = t["stock_id"].astype(str)
        lvl = t["HoldingSharesLevel"].astype(str)
        big = t[lvl.str.contains("1,000,001") | lvl.str.contains("more than", case=False)]
        tot = t[lvl.str.contains("total", case=False) | lvl.str.contains("合計")]
        tt = pd.DataFrame(index=t["stock_id"].unique())
        tt["p1000"] = big.groupby("stock_id")["percent"].apply(lambda x: pd.to_numeric(x).sum())
        if len(tot):
            tt["holders"] = tot.groupby("stock_id")["people"].apply(lambda x: pd.to_numeric(x).sum())
        o = o[o["code"].str.match(ID_OK)].set_index("code")
        R.compare(d, o, tt, {"p1000": "p1000", "holders": "holders"}, tol={"p1000": 0.011, "holders": 0.5})


def chk_fut_inst(fm, days, R, ctx):
    o_all = repo_csv("data/futures/inst.csv", ttl_days=1)
    if o_all is None:
        R.no_repo += 1
        return
    who = {"自營商": "dealer", "投信": "trust", "外資": "foreign", "外資及陸資": "foreign"}
    for d in days:
        o = o_all[o_all["date"] == d]
        if o.empty:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanFuturesInstitutionalInvestors", d)
        if t.empty:
            R.no_fm += 1
            continue
        t["who"] = t["institutional_investors"].map(lambda x: next((v for k, v in who.items() if k in str(x)), x))
        t["net_vol"] = num(t["long_deal_volume"]) - num(t["short_deal_volume"])
        t["oi_long"] = num(t["long_open_interest_balance_volume"])
        t["oi_short"] = num(t["short_open_interest_balance_volume"])
        t["oi_net"] = t["oi_long"] - t["oi_short"]
        t = t.set_index(t["name"].astype(str) + "|" + t["who"])
        oo = o.set_index(o["product"] + "|" + o["who"])
        oo = oo[oo.index.str.split("|").str[0].isin({"TX", "MTX", "TMF"})]
        t = t[t.index.str.split("|").str[0].isin({"TX", "MTX", "TMF"})]
        R.compare(d, oo, t, {"net_vol": "net_vol", "oi_long": "oi_long", "oi_short": "oi_short", "oi_net": "oi_net"})


def chk_tx(fm, days, R, ctx):
    o_all = repo_csv("data/futures/tx.csv", ttl_days=1)
    if o_all is None:
        R.no_repo += 1
        return
    for d in days:
        o = o_all[o_all["date"] == d]
        if o.empty:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanFuturesDaily", d, data_id="TX")
        if t.empty:
            R.no_fm += 1
            continue
        t = t[t["trading_session"].astype(str).str.contains("position")]
        t = t.set_index(t["contract_date"].astype(str).str.strip())
        R.compare(d, o.set_index("contract"), t,
                  {"close": "close", "volume": "volume", "settle": "settlement_price", "oi": "open_interest"},
                  tol={"close": 0.01, "settle": 0.01})


def chk_txo(fm, days, R, ctx):
    for d in days:
        o = repo_csv(f"data/futures/txo/{d[:4]}/{ymd(d)}.csv")
        if o is None:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanOptionDaily", d, data_id="TXO")
        if t.empty:
            R.no_fm += 1
            continue
        t = t[t["trading_session"].astype(str).str.contains("position")]
        cp = t["call_put"].astype(str).str.lower().map(lambda x: "C" if x.startswith(("c", "買")) else "P")
        t = t.set_index(t["contract_date"].astype(str).str.strip() + "|" +
                        pd.to_numeric(t["strike_price"]).map(lambda x: f"{x:g}") + "|" + cp)
        o = o.set_index(o["exp"].str.strip() + "|" + pd.to_numeric(o["strike"]).map(lambda x: f"{x:g}") + "|" + o["cp"])
        R.compare(d, o, t, {"settle": "settlement_price", "volume": "volume", "oi": "open_interest"},
                  tol={"settle": 0.01})


def chk_mkt_inst(fm, days, R, ctx):
    o_all = repo_csv("data/market/inst.csv", ttl_days=1)
    if o_all is None:
        R.no_repo += 1
        return
    m = {"f": "Foreign_Investor", "fd": "Foreign_Dealer_Self", "t": "Investment_Trust",
         "d_self": "Dealer_self", "d_hedge": "Dealer_Hedging"}
    for d in days:
        o = o_all[(o_all["date"] == d) & (o_all["market"] == "TWSE")]
        if o.empty:
            R.no_repo += 1
            continue
        t = fm.day("TaiwanStockTotalInstitutionalInvestors", d)
        if t.empty:
            R.no_fm += 1
            continue
        t["net"] = num(t["buy"]) - num(t["sell"])
        w = t.set_index("name")["net"]
        tt = pd.DataFrame({k: [w.get(v)] for k, v in m.items()}, index=["TWSE"])
        R.compare(d, o.set_index("market"), tt, {k: k for k in m}, tol={k: 1000 for k in m})


def chk_index(fm, days, R, ctx):
    for path, sid in (("data/market/taiex.csv", "TAIEX"), ("data/market/tpex.csv", "TPEx")):
        o_all = repo_csv(path, ttl_days=1)
        if o_all is None:
            R.no_repo += 1
            continue
        t = fm.get("TaiwanStockPrice", data_id=sid, start_date=min(days), end_date=max(days))
        if t.empty:
            R.no_fm += 1
            continue
        t = t.set_index(sid + "|" + t["date"].astype(str))
        o = o_all[o_all["date"].isin(days)]
        o = o.set_index(sid + "|" + o["date"])
        R.compare(f"{min(days)}~{max(days)}", o, t, {"open": "open", "high": "max", "low": "min", "close": "close"},
                  tol={k: 0.011 for k in ("open", "high", "low", "close")})


def chk_disposal(fm, days, R, ctx):
    o = repo_csv("data/alert/disposal.csv", ttl_days=1)
    if o is None:
        R.no_repo += 1
        return
    start = (dt.date.today() - dt.timedelta(days=120)).isoformat()
    t = fm.get("TaiwanStockDispositionSecuritiesPeriod", start_date=start, end_date=dt.date.today().isoformat())
    if t.empty:
        R.no_fm += 1
        return
    o = o[(o["ann_date"] >= start) & o["code"].str.match(ID_OK)]
    o = o.set_index(o["code"] + "|" + o["start"])
    t = t.assign(start=t["period_start"].astype(str).str[:10], end=t["period_end"].astype(str).str[:10])
    t = t[t["stock_id"].astype(str).str.match(ID_OK)]
    t = t.set_index(t["stock_id"].astype(str) + "|" + t["start"])
    o["end_n"] = pd.to_datetime(o["end"]).map(lambda x: x.toordinal())
    t["end_n"] = pd.to_datetime(t["end"]).map(lambda x: x.toordinal())
    R.compare(f"近120天", o, t, {"end_n": "end_n"})


def chk_revenue(fm, days, R, ctx):
    today = dt.date.today()
    for back in (1, 2, 6, 12):
        y, m = today.year, today.month - back
        while m <= 0:
            y, m = y - 1, m + 12
        ym = f"{y}{m:02d}"
        o = repo_csv(f"data/financials/revenue/{ym}.csv")
        if o is None:
            R.no_repo += 1
            continue
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        t = fm.get("TaiwanStockMonthRevenue", start_date=f"{ny}-{nm:02d}-01",
                   end_date=(dt.date(ny + (nm == 12), nm % 12 + 1, 1) - dt.timedelta(days=1)).isoformat())
        if t.empty:
            R.no_fm += 1
            continue
        t = t[(pd.to_numeric(t["revenue_year"]) == y) & (pd.to_numeric(t["revenue_month"]) == m)]
        t = t.set_index(t["stock_id"].astype(str))
        o = o[o["code"].str.match(ID_OK)].set_index("code")
        # repo 營收單位是千元，FinMind 是元
        R.compare(ym, o, t, {"revenue": "revenue"}, tol={"revenue": 1.0}, scale={"revenue": 0.001})


def chk_eps(fm, days, R, ctx):
    today = dt.date.today()
    q = (today.month - 1) // 3  # 上一季
    y = today.year if q else today.year - 1
    q = q or 4
    for back in range(2):
        yy, qq = y, q - back
        if qq <= 0:
            yy, qq = yy - 1, qq + 4
        o = repo_csv(f"data/financials/quarterly/{yy}Q{qq}.csv")
        if o is None:
            R.no_repo += 1
            continue
        end = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[qq]
        t = fm.day("TaiwanStockFinancialStatements", f"{yy}-{end}")
        if t.empty:
            R.no_fm += 1
            continue
        t = t[t["type"] == "EPS"].set_index(t["stock_id"].astype(str))
        o = o[o["code"].str.match(ID_OK)].set_index("code")
        R.compare(f"{yy}Q{qq}", o, t.rename(columns={"value": "eps"}), {"q_eps": "eps"}, tol={"q_eps": 0.011})


def chk_active_etf(fm, days, R, ctx):
    for d in days[-3:]:
        t = fm.day("TaiwanStockActiveETFHolding", d)
        if t.empty:
            R.no_fm += 1
            continue
        for etf, g in t.groupby(t["stock_id"].astype(str)):
            o = repo_csv(f"data/etf/{etf}/{ymd(d)}.csv")
            if o is None:
                R.no_repo += 1
                continue
            g = g.set_index(etf + "|" + g["component_stock_id"].astype(str))
            o = o.set_index(etf + "|" + o["code"].astype(str))
            R.compare(d, o, g, {"shares": "shares", "weight": "weight"}, tol={"shares": 0.5, "weight": 0.011})
            R.days -= 1
        R.days += 1


CHECKS = [
    ("price", "日K 收盤行情", "data/<年>/<日>.csv", "TaiwanStockPrice", chk_price),
    ("chips", "三大法人／借券／當沖", "data/chips/<年>/<日>.csv",
     "InstitutionalInvestorsBuySell＋DailyShortSaleBalances＋DayTrading", chk_chips),
    ("margin", "融資融券", "data/margin/<年>/<日>.csv", "TaiwanStockMarginPurchaseShortSale", chk_margin),
    ("broker", "分點前15大（富邦）", "data/broker/<年>/<日>.csv", "TaiwanStockTradingDailyReport（本機 broker/data）", chk_broker),
    ("tdcc", "集保股權分散", "data/tdcc/<日>.csv", "TaiwanStockHoldingSharesPer", chk_tdcc),
    ("fut_inst", "期貨三大法人", "data/futures/inst.csv", "TaiwanFuturesInstitutionalInvestors", chk_fut_inst),
    ("tx", "台指期行情", "data/futures/tx.csv", "TaiwanFuturesDaily (TX)", chk_tx),
    ("txo", "台指選擇權各履約價", "data/futures/txo/<年>/<日>.csv", "TaiwanOptionDaily (TXO)", chk_txo),
    ("mkt_inst", "大盤三大法人金額（上市）", "data/market/inst.csv", "TaiwanStockTotalInstitutionalInvestors", chk_mkt_inst),
    ("index", "加權／櫃買指數", "data/market/taiex.csv, tpex.csv", "TaiwanStockPrice (TAIEX/TPEx)", chk_index),
    ("disposal", "處置股", "data/alert/disposal.csv", "TaiwanStockDispositionSecuritiesPeriod", chk_disposal),
    ("revenue", "月營收", "data/financials/revenue/<年月>.csv", "TaiwanStockMonthRevenue", chk_revenue),
    ("eps", "季報 EPS", "data/financials/quarterly/<年季>.csv", "TaiwanStockFinancialStatements", chk_eps),
    ("active_etf", "主動式 ETF 持股", "data/etf/<代號>/<日>.csv", "TaiwanStockActiveETFHolding", chk_active_etf),
]

NO_MATCH = [
    ("不限用途借款／借券餘額", "data/pledge/", "FinMind 沒有不限用途借款"),
    ("被動 ETF 持股、TIP/MSCI", "data/etf/（被動）", "FinMind 只有主動式 ETF 持股"),
    ("注意股", "data/alert/attention.csv", "FinMind 沒有注意股公告"),
    ("內部人申報／月報", "data/insider/", "FinMind 沒有（觀測站）"),
    ("庫藏股", "data/treasury/", "FinMind 沒有庫藏股決議／執行"),
    ("CB 詢圈／發行", "data/cb/", "FinMind 沒有"),
    ("重訊／法說／除權息公告", "data/mops/, data/conf/", "FinMind 沒有原文公告"),
    ("股利分派（董事會決議）", "data/dividend/declared.csv", "FinMind TaiwanStockDividend 欄位結構不同，先不比"),
    ("期貨大額交易人", "data/futures/large.csv", "欄位對應待確認，先不比"),
    ("個股期貨大額、價格", "data/futures/stk*", "先不比"),
    ("台指 VIX、估值、原物料、總經、美股", "data/market/vix*, val.csv, commod, macro, us", "非 FinMind 範圍"),
    ("分析師報告、產業、供應鏈", "data/analyst, data/industry", "非 FinMind 範圍"),
]


# ---------------------------------------------------------------- 主程式
def trading_days(fm):
    t = fm.get("TaiwanStockTradingDate", start_date="2023-01-01")
    days = sorted(t["date"].astype(str)) if len(t) else []
    lim = (dt.date.today() - dt.timedelta(days=0 if dt.datetime.now().hour >= 22 else 1)).isoformat()
    return [d for d in days if d <= lim]


def tdcc_dates(n):
    """repo 集保檔的日期（用 GitHub API 列檔）。"""
    try:
        with urllib.request.urlopen(urllib.request.Request(
                "https://api.github.com/repos/b04703088/TaiwanStkInf/contents/data/tdcc",
                headers={"User-Agent": "tide-check"}), timeout=60) as r:
            items = json.loads(r.read())
        ds = sorted(f"{x['name'][:4]}-{x['name'][4:6]}-{x['name'][6:8]}" for x in items if x["name"].endswith(".csv"))
        return ds[-n:]
    except Exception:  # noqa
        return []


def write_html(rows, path, meta):
    cls = {"✓": "ok", "⚠": "warn", "✗": "bad"}
    trs = []
    for r in rows:
        c = cls.get(str(r["狀態"])[:1], "na")
        trs.append("<tr class='%s'>%s</tr>" % (c, "".join(f"<td>{html.escape(str(v))}</td>" for v in r.values())))
    head = "".join(f"<th>{html.escape(k)}</th>" for k in rows[0].keys())
    path.write_text(f"""<!doctype html><meta charset="utf-8"><title>潮汐資料檢核名單</title>
<style>body{{font-family:"Microsoft JhengHei",sans-serif;margin:20px}}table{{border-collapse:collapse;font-size:14px}}
td,th{{border:1px solid #ccc;padding:4px 8px}}th{{background:#e8eef7}}tr.ok td:nth-child(1){{background:#dff3e4}}
tr.warn td:nth-child(1){{background:#fff4cc}}tr.bad td:nth-child(1){{background:#fde2e2}}tr.na{{color:#888}}</style>
<h2>潮汐爬蟲資料 vs FinMind 檢核名單</h2><p>{html.escape(meta)}</p><table><tr>{head}</tr>{''.join(trs)}</table>
<p>狀態：✓ 不一致 &lt; 0.1% 且缺漏 &lt; 2%；⚠ &lt; 2%；✗ 以上。差異明細見同名 _差異明細.csv。</p>""", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--sample", type=int, default=10)
    ap.add_argument("--since", default="2024-01-01")
    ap.add_argument("--only")
    args = ap.parse_args()
    token, br = settings()
    fm = FM(token)
    all_days = trading_days(fm)
    if not all_days:
        sys.exit("拿不到交易日")
    recent = all_days[-args.days:]
    older = [d for d in all_days if d >= args.since and d not in recent]
    days = sorted(recent + random.sample(older, min(args.sample, len(older))))
    ctx = {"broker": br, "tdcc_dates": tdcc_dates(4)}
    only = set((args.only or "").split(",")) - {""}
    log(f"抽 {len(days)} 天：{', '.join(days)}")

    results, diffs = [], []
    for key, label, path, ds, fn in CHECKS:
        if only and key not in only:
            continue
        R = Result(key, label, path, ds)
        log(f"[{label}] 比對中…")
        try:
            fn(fm, days, R, ctx)
        except Exception as e:  # noqa
            R.note += f"（程式錯誤：{e}）"
            log(f"[{label}] 錯誤：{e}")
        results.append(R)
        diffs += R.diffs
        log(f"[{label}] {R.status()}｜比 {R.days} 天 {R.n:,} 筆，不一致 {R.bad:,}，只有潮汐 {R.only_repo:,}／只有 FinMind {R.only_fm:,}")

    rows = []
    for R in results:
        worst = sorted(R.fields.items(), key=lambda kv: -kv[1][1] / max(1, kv[1][0]))[:3]
        rows.append({"狀態": R.status(), "資料源": R.label, "潮汐檔案": R.repo_path, "FinMind": R.fm_dataset,
                     "比對天數": R.days, "比對筆數": R.n, "不一致": R.bad,
                     "不一致比例": f"{R.bad / R.n:.2%}" if R.n else "",
                     "只有潮汐有": R.only_repo, "只有FinMind有": R.only_fm,
                     "潮汐缺檔天數": R.no_repo, "FinMind缺天數": R.no_fm,
                     "差最多的欄位": "、".join(f"{k} {v[1]}/{v[0]}" for k, v in worst if v[1]), "備註": R.note})
    for label, path, why in NO_MATCH:
        rows.append({"狀態": "無法比對", "資料源": label, "潮汐檔案": path, "FinMind": "—", "比對天數": "", "比對筆數": "",
                     "不一致": "", "不一致比例": "", "只有潮汐有": "", "只有FinMind有": "", "潮汐缺檔天數": "",
                     "FinMind缺天數": "", "差最多的欄位": "", "備註": why})
    OUT.mkdir(exist_ok=True)
    tag = time.strftime("%Y%m%d_%H%M")
    pd.DataFrame(rows).to_csv(OUT / f"{tag}_檢核名單.csv", index=False, encoding="utf-8-sig")
    dd = pd.DataFrame(diffs, columns=["資料源", "日期", "鍵", "欄位", "潮汐", "FinMind"])
    if len(dd):
        dd["倍數"] = (pd.to_numeric(dd["潮汐"], errors="coerce") / pd.to_numeric(dd["FinMind"], errors="coerce")).round(4)
    dd.to_csv(OUT / f"{tag}_差異明細.csv", index=False, encoding="utf-8-sig")
    write_html(rows, OUT / f"{tag}_檢核名單.html",
               f"抽樣 {len(days)} 天（{days[0]}～{days[-1]}），FinMind 打了 {fm.calls} 次，{dt.datetime.now():%Y-%m-%d %H:%M}")
    log(f"完成：{OUT / (tag + '_檢核名單.html')}")


if __name__ == "__main__":
    main()
