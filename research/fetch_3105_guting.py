#!/usr/bin/env python3
"""一次性研究：群益金鼎-古亭（918C）在穩懋 3105 的長期進出。
輸出 research/3105/daily_918C.csv（逐日買賣張）、monthly_top.csv（每月買超/賣超前15分點）、yearly_top.csv。"""
import csv, sys, time
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fetch_insider_broker as IB
import fetch_treasury_broker as TB

CODE, BID, BHID = "3105", "918C", "9100"
OUT = Path(__file__).resolve().parent / "3105"
OUT.mkdir(parents=True, exist_ok=True)
START, END = 2018, date(2026, 12, 2)

def wr(name, rows, cols):
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(cols); w.writerows(rows)

def ranges(step):
    out = []
    for y in range(START, END.year + 1):
        for m in range(1, 13, step):
            d1 = date(y, m, 1)
            if d1 > END: break
            m2 = m + step
            d2 = date(y + (m2 > 12), (m2 - 1) % 12 + 1, 1)
            from datetime import timedelta
            d2 = min(d2 - timedelta(days=1), END)
            out.append((d1.isoformat(), d2.isoformat()))
    return out

daily = []
for d1, d2 in ranges(3):
    try:
        got = TB.fetch_daily(CODE, BID, BHID, d1, d2)
    except Exception as e:
        print("daily fail", d1, e); got = []
    print("daily", d1, d2, len(got), flush=True)
    daily += got; time.sleep(1)
wr("daily_918C.csv", sorted(set(daily)), ["date", "buy", "sell"])

def tops(name, rs):
    rows = []
    for d1, d2 in rs:
        try:
            got = IB.fetch_range(CODE, d1, d2)
        except Exception as e:
            print("range fail", d1, e); got = []
        print(name, d1, len(got), flush=True)
        for r in got:
            rows.append([d1, d2, r.get("side"), r.get("rank"), r.get("bid"), r.get("broker"), r.get("buy"), r.get("sell"), r.get("net")])
        time.sleep(1)
    wr(name, rows, ["d1", "d2", "side", "rank", "bid", "broker", "buy", "sell", "net"])

tops("yearly_top.csv", ranges(12))
tops("monthly_top.csv", ranges(1))
