# -*- coding: utf-8 -*-
"""00919 定審換股：用逐筆 tick 看 ETF 在盤中什麼時段成交、對價格的影響。

用法（Windows，在這個資料夾）：
    python analyze.py                       # 自動找 桌面\\tick、桌面\\finmind 底下的 tick
    python analyze.py --root D:\\某處\\tick\\data

輸入：stock_days.csv（雲端用 00919 每日持股算好的：每檔每天 ETF 買賣張數 etf_k、階段 phase）
    phase: base=換股前 25~11 天（正常日）、pre=前 10 天、win=換股期間、post=換股後 5 天
輸出：out_stock_days.csv（每檔每天的時段量、收盤集合競價量、價格）、summary.txt
"""
import argparse
import glob
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
BUCKETS = [("0900", "09:00:00", "09:05:00"), ("0905-0930", "09:05:00", "09:30:00"),
           ("0930-1030", "09:30:00", "10:30:00"), ("1030-1200", "10:30:00", "12:00:00"),
           ("1200-1300", "12:00:00", "13:00:00"), ("1300-1325", "13:00:00", "13:25:00"),
           ("close", "13:25:00", "13:31:00")]


def find_roots(user_root):
    if user_root:
        return [Path(user_root)]
    home = Path(os.path.expanduser("~"))
    cands = []
    for desk in [home / "Desktop", home / "OneDrive" / "Desktop", home / "OneDrive" / "桌面", home / "桌面"]:
        for sub in ["tick", "finmind", "tick/data", "finmind/data"]:
            p = desk / sub
            if p.exists():
                cands.append(p)
    roots = []
    for c in cands:
        for name in ["ticks", "ticks_day", "TaiwanStockPriceTick"]:
            for p in c.rglob(name):
                if p.is_dir():
                    roots.append(p)
    return roots


def norm(df):
    """統一欄位：ts, price, volume, tick_type"""
    cols = {c.lower(): c for c in df.columns}
    if "ts" in df.columns:
        out = df.rename(columns={})
        out["ts"] = pd.to_datetime(out["ts"])
    else:
        d = df[cols.get("date")].astype(str)
        t = df[cols.get("time")].astype(str)
        out = pd.DataFrame({"ts": pd.to_datetime(d + " " + t)})
        out["price"] = df[cols.get("deal_price", "deal_price")].values
        out["volume"] = df[cols.get("volume")].values
        out["tick_type"] = df[cols["ticktype"]].values if "ticktype" in cols else 0
        return out
    if "price" not in out.columns and "deal_price" in out.columns:
        out["price"] = out["deal_price"]
    if "tick_type" not in out.columns:
        out["tick_type"] = out["TickType"] if "TickType" in out.columns else 0
    return out[["ts", "price", "volume", "tick_type"]]


class Loader:
    def __init__(self, roots):
        self.roots = roots
        self.cache = {}

    def load(self, code, date):
        ymd = date.replace("-", "")
        for r in self.roots:
            if r.name == "ticks":
                p = r / ymd / f"{code}.parquet"
                if p.exists():
                    return norm(pd.read_parquet(p))
            elif r.name == "ticks_day":
                p = r / f"{ymd}.parquet"
                if p.exists():
                    return norm(pd.read_parquet(p, filters=[("stock_id", "==", code)]))
            else:  # 其他格式：找檔名含日期的 parquet/csv
                hits = list(r.glob(f"**/*{ymd}*")) + list(r.glob(f"**/{date}*"))
                for p in hits:
                    try:
                        df = pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p, dtype={"stock_id": str})
                    except Exception:
                        continue
                    if "stock_id" in df.columns:
                        df = df[df["stock_id"].astype(str) == code]
                    if len(df):
                        return norm(df)
        return None


def day_stats(t):
    t = t.sort_values("ts")
    hms = t["ts"].dt.strftime("%H:%M:%S")
    vol = t["volume"].sum()
    r = {"tick_vol": vol, "n_ticks": len(t)}
    for name, a, b in BUCKETS:
        m = (hms >= a) & (hms < b)
        r[f"v_{name}"] = t.loc[m, "volume"].sum() / vol if vol else np.nan
        sell = t.loc[m & (t["tick_type"] == 2), "volume"].sum()
        buy = t.loc[m & (t["tick_type"] == 1), "volume"].sum()
        r[f"imb_{name}"] = (buy - sell) / (buy + sell) if (buy + sell) else np.nan
    cont = t[(hms > "09:00:00") & (hms < "13:25:00")]
    auc = t[hms >= "13:25:00"]
    r["open"] = t["price"].iloc[0]
    r["vwap"] = (t["price"] * t["volume"]).sum() / vol if vol else np.nan
    r["pre_close"] = cont["price"].iloc[-1] if len(cont) else np.nan
    r["close"] = auc["price"].iloc[-1] if len(auc) else t["price"].iloc[-1]
    r["close_auc_vol"] = auc["volume"].sum()
    # 13:00 之後的走勢
    after13 = t[hms >= "13:00:00"]
    r["p1300"] = after13["price"].iloc[0] if len(after13) else np.nan
    r["auc_jump"] = r["close"] / r["pre_close"] - 1 if r["pre_close"] == r["pre_close"] else np.nan
    r["close_vs_vwap"] = r["close"] / r["vwap"] - 1
    r["open_vs_vwap"] = r["open"] / r["vwap"] - 1
    r["last30_ret"] = r["close"] / r["p1300"] - 1 if r["p1300"] == r["p1300"] else np.nan
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    a = ap.parse_args()
    roots = find_roots(a.root)
    print("tick 資料夾：", [str(r) for r in roots] or "找不到，請用 --root 指定")
    if not roots:
        sys.exit(1)
    E = pd.read_csv(HERE / "stock_days.csv", dtype={"code": str})
    L = Loader(roots)
    out, miss = [], 0
    for i, r in E.iterrows():
        t = L.load(r.code, r.date)
        if t is None or t.empty:
            miss += 1
            continue
        s = day_stats(t)
        s.update(r.to_dict())
        out.append(s)
        if i % 200 == 0:
            print(f"{i}/{len(E)}", flush=True)
    O = pd.DataFrame(out)
    O.to_csv(HERE / "out_stock_days.csv", index=False, encoding="utf-8-sig")
    print(f"有 tick 的檔日 {len(O)}，缺 {miss}")
    if O.empty:
        sys.exit(1)
    O["unit_ratio"] = O["tick_vol"] / O["day_vol_k"]
    O["etf_share"] = O["etf_k"].abs() / O["day_vol_k"]
    # 收盤競價量：和自己 base 天比
    base = O[O.phase == "base"].groupby(["ev", "code"])[["v_close", "close_auc_vol", "tick_vol"]].median()
    base.columns = ["base_v_close", "base_auc", "base_vol"]
    O = O.join(base, on=["ev", "code"])
    unit = O["unit_ratio"].median()
    O["excess_auc_k"] = (O["close_auc_vol"] - O["base_auc"]) / unit
    O["excess_vol_k"] = (O["tick_vol"] - O["base_vol"]) / unit
    O.to_csv(HERE / "out_stock_days.csv", index=False, encoding="utf-8-sig")
    lines = [f"tick 量單位：tick 總量 / 日K張數 中位數 = {unit:.3f}（1≈張，1000≈股）"]
    cols = [c for c in O.columns if c.startswith("v_")] + ["auc_jump", "close_vs_vwap", "open_vs_vwap", "last30_ret"]
    imb = [c for c in O.columns if c.startswith("imb_")]
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    for side in ["add", "del"]:
        x = O[O.side == side]
        lines.append(f"\n===== {side} 各階段平均（時段量占比、價格）=====")
        lines.append(x.groupby("phase")[cols].mean().round(4).to_string())
        lines.append(f"\n----- {side} 外內盤失衡 (外-內)/(外+內) -----")
        lines.append(x.groupby("phase")[imb].mean().round(3).to_string())
        w = x[(x.phase == "win") & (x.etf_k != 0)]
        if len(w) > 5:
            # ETF 張數落在收盤競價多少：excess_auc / |etf|
            ratio = (w["excess_auc_k"] / w["etf_k"].abs()).clip(-3, 3)
            lines.append(f"換股日 收盤競價『多出來的量』÷ ETF 當天張數：中位數 {ratio.median():.2f}、平均 {ratio.mean():.2f}（1=全部在收盤競價）")
            ratio2 = (w["excess_vol_k"] / w["etf_k"].abs()).clip(-3, 5)
            lines.append(f"換股日 全天多出來的量 ÷ ETF 張數：中位數 {ratio2.median():.2f}")
            lines.append(f"換股日 ETF 占當天量 中位數 {w['etf_share'].median():.1%}")
            lines.append("各事件（換股日）：")
            lines.append(w.groupby("ev")[["v_close", "auc_jump", "close_vs_vwap", "last30_ret", "etf_share"]].mean().round(4).to_string())
    c = O[O.side == "cand"]
    if len(c):
        lines.append("\n===== 2026-12 這次提前賣的股票（最近幾天）=====")
        lines.append(c[["code", "name", "date", "phase", "etf_k", "day_vol_k", "v_close", "auc_jump", "close_vs_vwap", "last30_ret", "imb_close"]].tail(60).round(4).to_string(index=False))
    txt = "\n".join(lines)
    (HERE / "summary.txt").write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
