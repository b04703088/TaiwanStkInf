# -*- coding: utf-8 -*-
"""回測資料（潮汐 repo 爬的證交所／櫃買資料）跟 FinMind 逐日比對。

比對欄位（backtest/cache 的 prices.parquet、chips.parquet）：
  日K    open high low close volume value transactions   ← TaiwanStockPrice
  法人   f_net fd_net t_net d_net inst_net                ← TaiwanStockInstitutionalInvestorsBuySell
  借券   sbl_sell sbl_ret sbl_bal                         ← TaiwanDailyShortSaleBalances
  當沖   dt_vol dt_buy dt_sell                            ← TaiwanStockDayTrading
另外：分點（broker/data/agg）每檔買進合計 vs 成交股數，看分點資料有沒有缺檔。

一天打 4 次 FinMind（全市場單日）。

用法：
  python check_data.py                    最近 20 個交易日＋隨機 20 個較早的日子
  python check_data.py --days 5 --sample 0
  python check_data.py --all              全部日子（約 1,000 天 × 4 次）
  python check_data.py --start 2024-01-01 --end 2024-03-31

結果：tide/check/<時間>_summary.csv（每欄差異比例）、_diff.csv（每筆差異）、_missing.csv（一邊有一邊沒有）。
"""
import argparse
import datetime as dt
import json
import os
import random
import re
import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
API = "https://api.finmindtrade.com/api/v4/data"
OUT = HERE / "check"
ID_OK = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?)$")

PRICE = {"open": "open", "high": "max", "low": "min", "close": "close",
         "volume": "Trading_Volume", "value": "Trading_money", "transactions": "Trading_turnover"}
INST = {"f_net": ["Foreign_Investor"], "fd_net": ["Foreign_Dealer_Self"], "t_net": ["Investment_Trust"],
        "d_net": ["Dealer_self", "Dealer_Hedging"]}
SBL = {"sbl_sell": "SBLShortSalesShortSales", "sbl_ret": "SBLShortSalesReturns",
       "sbl_bal": "SBLShortSalesCurrentDayBalance"}
DT = {"dt_vol": "Volume", "dt_buy": "BuyAmount", "dt_sell": "SellAmount"}
PRICE_FIELDS = {"open", "high", "low", "close"}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def settings():
    p = HERE / "settings.json"
    s = json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}
    token = os.environ.get("FINMIND_TOKEN") or s.get("finmind_token", "")
    bt = Path((s.get("folders") or {}).get("backtest") or HERE.parent / "backtest")
    br = Path((s.get("folders") or {}).get("broker") or HERE.parent / "broker")
    if not token:
        sys.exit("沒有 FinMind token（settings.json 的 finmind_token）")
    return token, bt, br


class FM:
    def __init__(self, token):
        import requests
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"
        self.calls = 0

    def day(self, dataset, d):
        for attempt in range(6):
            try:
                r = self.s.get(API, params={"dataset": dataset, "start_date": d, "end_date": d}, timeout=120)
                self.calls += 1
                if r.status_code == 402:
                    log("額度用完，等 10 分鐘")
                    time.sleep(600)
                    continue
                j = r.json()
                if j.get("status") not in (200, None):
                    raise RuntimeError(j.get("msg"))
                df = pd.DataFrame(j.get("data", []))
                if len(df):
                    df["stock_id"] = df["stock_id"].astype(str)
                    df = df[df["stock_id"].str.match(ID_OK)]
                return df
            except Exception as e:  # noqa
                log(f"{dataset} {d} 失敗：{e}，重試")
                time.sleep(10 * (attempt + 1))
        return pd.DataFrame()


def finmind_day(fm, d):
    """整理成跟 cache 一樣的寬表：index=code，欄位同 prices/chips。"""
    out = {}
    px = fm.day("TaiwanStockPrice", d)
    if len(px):
        out["px"] = px.set_index("stock_id")[list(PRICE.values())].rename(columns={v: k for k, v in PRICE.items()})
    ii = fm.day("TaiwanStockInstitutionalInvestorsBuySell", d)
    if len(ii):
        ii["net"] = pd.to_numeric(ii["buy"]) - pd.to_numeric(ii["sell"])
        w = ii.pivot_table(index="stock_id", columns="name", values="net", aggfunc="sum").fillna(0)
        t = pd.DataFrame(index=w.index)
        for k, names in INST.items():
            t[k] = sum(w[n] for n in names if n in w.columns) if any(n in w.columns for n in names) else 0
        t["inst_net"] = t[list(INST)].sum(axis=1)
        out["inst"] = t
    sb = fm.day("TaiwanDailyShortSaleBalances", d)
    if len(sb):
        out["sbl"] = sb.set_index("stock_id")[list(SBL.values())].rename(columns={v: k for k, v in SBL.items()})
    dtr = fm.day("TaiwanStockDayTrading", d)
    if len(dtr):
        out["dt"] = dtr.set_index("stock_id")[list(DT.values())].rename(columns={v: k for k, v in DT.items()})
    return out


def load_cache(bt):
    px = pd.read_parquet(bt / "cache" / "prices.parquet")
    ch = pd.read_parquet(bt / "cache" / "chips.parquet")
    for df in (px, ch):
        df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
        df["code"] = df["code"].astype(str)
    return px, ch


def compare(d, ours, theirs, fields, diffs, stats, missing, group):
    o = ours.set_index("code")
    o = o[o.index.str.match(ID_OK)]
    common = o.index.intersection(theirs.index)
    if group == "日K" and "volume" in theirs.columns:
        traded = pd.to_numeric(theirs["volume"], errors="coerce").fillna(0) > 0
        common_px = common.intersection(theirs.index[traded])
    else:
        common_px = common
    for code in o.index.difference(theirs.index):
        missing.append((d, group, code, "只有回測資料有"))
    for code in theirs.index.difference(o.index):
        missing.append((d, group, code, "只有 FinMind 有"))
    for f in fields:
        if f not in o.columns or f not in theirs.columns:
            continue
        idx = common_px if f in PRICE_FIELDS else common
        a = pd.to_numeric(o.loc[idx, f], errors="coerce")
        b = pd.to_numeric(theirs.loc[idx, f], errors="coerce")
        tol = 0.0051 if f in PRICE_FIELDS else 0.5
        bad = ((a - b).abs() > tol) & ~(a.isna() & b.isna())
        st = stats.setdefault(f, [0, 0])
        st[0] += len(idx)
        st[1] += int(bad.sum())
        for code in bad[bad].index:
            diffs.append((d, f, code, a[code], b[code]))


def broker_check(br, d, px_fm, rows):
    p = br / "data" / "agg" / f"{d.replace('-', '')}.parquet"
    if not p.exists() or px_fm is None:
        return
    a = pd.read_parquet(p, columns=["stock_id", "buy", "sell"]).groupby("stock_id").sum()
    vol = pd.to_numeric(px_fm["volume"], errors="coerce")
    common = a.index.intersection(vol.index)
    ratio = (a.loc[common, "buy"] / vol[common]).replace([float("inf")], pd.NA).dropna()
    rows.append({"date": d, "股票數_分點": len(a), "股票數_行情": int((vol > 0).sum()),
                 "買進合計=成交股數": int((ratio.sub(1).abs() < 0.001).sum()), "比對檔數": len(ratio),
                 "買進合計/成交股數_中位數": round(float(ratio.median()), 4) if len(ratio) else None,
                 "缺分點的有量股票": int(len(vol[vol > 0].index.difference(a.index)))})


def main():
    ap = argparse.ArgumentParser(description="回測資料 vs FinMind")
    ap.add_argument("--days", type=int, default=20, help="最近幾個交易日")
    ap.add_argument("--sample", type=int, default=20, help="另外隨機抽幾個較早的日子")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--start")
    ap.add_argument("--end")
    args = ap.parse_args()

    token, bt, br = settings()
    if not (bt / "cache" / "prices.parquet").exists():
        sys.exit(f"找不到 {bt}\\cache\\prices.parquet，先跑一次回測資料同步。")
    px, ch = load_cache(bt)
    all_days = sorted(set(px["date"]))
    if args.start or args.end:
        days = [d for d in all_days if (not args.start or d >= args.start) and (not args.end or d <= args.end)]
    elif args.all:
        days = all_days
    else:
        recent = all_days[-args.days:] if args.days else []
        older = [d for d in all_days if d not in set(recent)]
        days = sorted(recent + random.sample(older, min(args.sample, len(older))))
    log(f"比對 {len(days)} 天（{days[0]}～{days[-1]}），約 {len(days)*4} 次 FinMind")

    fm = FM(token)
    diffs, stats, missing, brk = [], {}, [], []
    pxg, chg = dict(tuple(px.groupby("date"))), dict(tuple(ch.groupby("date")))
    for i, d in enumerate(days, 1):
        f = finmind_day(fm, d)
        if "px" in f and d in pxg:
            compare(d, pxg[d], f["px"], PRICE, diffs, stats, missing, "日K")
        if d in chg:
            c = chg[d]
            if "inst" in f:
                compare(d, c, f["inst"], list(INST) + ["inst_net"], diffs, stats, [], "法人")
            if "sbl" in f:
                compare(d, c, f["sbl"], SBL, diffs, stats, [], "借券")
            if "dt" in f:
                compare(d, c[c["dt_vol"].fillna(0) != 0], f["dt"], DT, diffs, stats, [], "當沖")
        broker_check(br, d, f.get("px"), brk)
        if i % 10 == 0 or i == len(days):
            log(f"  {i}/{len(days)} 天，目前差異 {len(diffs)} 筆")

    OUT.mkdir(exist_ok=True)
    tag = time.strftime("%Y%m%d_%H%M")
    dd0 = pd.DataFrame(diffs, columns=["date", "欄位", "code", "回測資料", "FinMind"])
    ratio = {}
    if len(dd0):
        r = pd.to_numeric(dd0["回測資料"], errors="coerce") / pd.to_numeric(dd0["FinMind"], errors="coerce")
        ratio = r.groupby(dd0["欄位"]).median().round(3).to_dict()
    summ = pd.DataFrame([{"欄位": k, "比對筆數": v[0], "不一致": v[1],
                          "不一致比例": f"{v[1]/v[0]:.2%}" if v[0] else "",
                          "不一致的中位倍數": ratio.get(k, "")} for k, v in stats.items()])
    summ.to_csv(OUT / f"{tag}_summary.csv", index=False, encoding="utf-8-sig")
    dd = pd.DataFrame(diffs, columns=["date", "欄位", "code", "回測資料", "FinMind"])
    if len(dd):
        dd["差"] = pd.to_numeric(dd["回測資料"], errors="coerce") - pd.to_numeric(dd["FinMind"], errors="coerce")
        dd["倍數"] = (pd.to_numeric(dd["回測資料"], errors="coerce") / pd.to_numeric(dd["FinMind"], errors="coerce")).round(4)
    dd.to_csv(OUT / f"{tag}_diff.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(missing, columns=["date", "類別", "code", "說明"]).to_csv(
        OUT / f"{tag}_missing.csv", index=False, encoding="utf-8-sig")
    if brk:
        pd.DataFrame(brk).to_csv(OUT / f"{tag}_broker.csv", index=False, encoding="utf-8-sig")

    log("===== 結果（不一致比例）=====")
    for _, r in summ.iterrows():
        extra = f"，回測÷FinMind 約 {r['不一致的中位倍數']} 倍（像單位不同）" if r["不一致的中位倍數"] not in ("", None) and r["不一致"] > 0 and r["不一致的中位倍數"] in (0.001, 1000.0) else ""
        log(f"  {r['欄位']:<13} {r['比對筆數']:>8,} 筆，不一致 {r['不一致']:>6,}（{r['不一致比例']}）{extra}")
    if len(dd):
        log("  差最多的欄位前幾筆：")
        for _, r in dd.head(8).iterrows():
            log(f"    {r['date']} {r['code']} {r['欄位']}：回測 {r['回測資料']} / FinMind {r['FinMind']}")
    mi = pd.DataFrame(missing, columns=["date", "類別", "code", "說明"])
    if len(mi):
        log(f"  日K 一邊有一邊沒有：{len(mi)} 筆（多半是權證以外的特殊代號或下市日），明細見 _missing.csv")
    if brk:
        b = pd.DataFrame(brk)
        log(f"  分點：{len(b)} 天，買進合計＝成交股數 的比例 {b['買進合計=成交股數'].sum()/max(1,b['比對檔數'].sum()):.1%}，"
            f"有量卻缺分點 平均每天 {b['缺分點的有量股票'].mean():.1f} 檔")
    log(f"檔案在 {OUT}（{tag}_*.csv），打了 {fm.calls} 次 FinMind")


if __name__ == "__main__":
    main()
