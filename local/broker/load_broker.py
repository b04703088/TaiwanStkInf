# -*- coding: utf-8 -*-
"""讀 fetch_broker.py 存下來的分點資料。回測程式可以 `from load_broker import ...`。

    agg = load_agg("2025-03-01", "2025-03-31", stock_id="3105")       # 某檔每天每分點合計
    agg = load_agg("2025-03-01", "2025-03-31", broker_id="9B18")       # 某分點每天買賣哪些股票
    det = load_detail("2025-03-04", stock_id="2330")                   # 分價明細
    net = net_table("2025-01-01", "2025-06-30", "3105", top=15)        # 日期 × 分點 買賣超（張）寬表

單位：buy / sell / net 是「股」，÷1000 為張；buy_amt / sell_amt 是元。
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


def _load(kind, start, end, stock_id, broker_id, columns=None):
    filters = []
    if stock_id is not None:
        ids = [str(x) for x in (stock_id if isinstance(stock_id, (list, tuple, set)) else [stock_id])]
        filters.append(("stock_id", "in", ids))
    if broker_id is not None:
        ids = [str(x) for x in (broker_id if isinstance(broker_id, (list, tuple, set)) else [broker_id])]
        filters.append(("broker_id", "in", ids))
    parts = []
    for d in _days(start, end):
        p = DATA / kind / f"{d:%Y%m%d}.parquet"
        if not p.exists():
            continue
        df = pd.read_parquet(p, columns=columns, filters=filters or None)
        if len(df):
            df.insert(0, "date", pd.Timestamp(d))
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True)


def load_agg(start, end=None, stock_id=None, broker_id=None, columns=None):
    """每天 × 每檔 × 每分點合計：buy, sell, net（股）, buy_amt, sell_amt（元）, buy_avg, sell_avg。"""
    return _load("agg", start, end, stock_id, broker_id, columns)


def load_detail(start, end=None, stock_id=None, broker_id=None, columns=None):
    """分價明細：price, buy, sell（股）。"""
    return _load("detail", start, end, stock_id, broker_id, columns)


def net_table(start, end, stock_id, top=20, unit=1000):
    """某檔：日期 × 分點 的買賣超寬表（預設張）。只留期間買賣量最大的 top 個分點。"""
    a = load_agg(start, end, stock_id=stock_id, columns=["stock_id", "broker_id", "broker", "buy", "sell", "net"])
    if a.empty:
        return a
    a["label"] = a["broker"] + "(" + a["broker_id"] + ")"
    keep = (a.groupby("label")[["buy", "sell"]].sum().sum(axis=1)).nlargest(top).index
    t = a[a["label"].isin(keep)].pivot_table(index="date", columns="label", values="net", aggfunc="sum").fillna(0)
    return (t / unit).round(1)


def brokers():
    """分點代號 → 名稱（從最新一天的檔案）。"""
    files = sorted((DATA / "agg").glob("*.parquet"))
    if not files:
        return {}
    df = pd.read_parquet(files[-1], columns=["broker_id", "broker"]).drop_duplicates("broker_id")
    return dict(zip(df["broker_id"], df["broker"]))
