# -*- coding: utf-8 -*-
"""讀 fetch_ticks.py 存下來的 tick。回測程式可以 `from load_ticks import load_ticks, to_kbar`。

    df = load_ticks("2330", "2025-03-04")   # 一檔一天
    df = load_ticks("2330", "2025-03-04", "2025-03-31")
    k1 = to_kbar(df, "1min")                # 轉 1 分 K
"""
import datetime as dt
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent / "data"


def _days(start, end):
    s = pd.Timestamp(start).date()
    e = pd.Timestamp(end or start).date()
    d = s
    while d <= e:
        yield d
        d += dt.timedelta(days=1)


def load_ticks(stock_id, start, end=None):
    stock_id = str(stock_id)
    parts = []
    for d in _days(start, end):
        p = DATA / "ticks" / f"{d:%Y%m%d}" / f"{stock_id}.parquet"
        if p.exists():
            parts.append(pd.read_parquet(p))
            continue
        p = DATA / "ticks_day" / f"{d:%Y%m%d}.parquet"
        if p.exists():
            parts.append(pd.read_parquet(p, filters=[("stock_id", "==", stock_id)]))
    if not parts:
        return pd.DataFrame(columns=["ts", "stock_id", "price", "volume", "tick_type"])
    return pd.concat(parts, ignore_index=True).sort_values("ts", kind="stable").reset_index(drop=True)


def to_kbar(df, freq="1min"):
    """tick → K 棒（open/high/low/close/volume，外盤量 buy_vol、內盤量 sell_vol）。"""
    if df.empty:
        return df
    g = df.set_index("ts").groupby("stock_id")
    out = []
    for sid, x in g:
        k = x["price"].resample(freq, label="right", closed="right").ohlc()
        k["volume"] = x["volume"].resample(freq, label="right", closed="right").sum()
        k["buy_vol"] = x["volume"].where(x["tick_type"] == 1, 0).resample(freq, label="right", closed="right").sum()
        k["sell_vol"] = x["volume"].where(x["tick_type"] == 2, 0).resample(freq, label="right", closed="right").sum()
        k = k.dropna(subset=["open"])
        k["stock_id"] = sid
        out.append(k.reset_index())
    return pd.concat(out, ignore_index=True)
