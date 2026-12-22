#!/usr/bin/env python3
"""一次性研究：富邦-中壢（9636）在昇貿 3305 的逐日進出（張＋金額）。"""
import csv, sys, time
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fetch_treasury_broker as TB
C = TB.C

CODE, BID, BHID = "3305", "9636", "9600"
OUT = Path(__file__).resolve().parent / "3305"
OUT.mkdir(parents=True, exist_ok=True)
END = date(2026, 12, 22)

def fetch(d1, d2, c):
    ds = lambda d: f"{d.year}-{d.month}-{d.day}"  # noqa: E731
    raw = C.http(TB.DAILY, {"A": CODE, "BHID": BHID, "b": TB.FW.enc(BID), "C": c, "D": ds(d1), "E": ds(d2), "ver": "V3"},
                 raw=True, retries=3)
    page = raw.decode("cp950", errors="replace")
    return page, TB.parse_daily(page)

for c, name in (("1", "lots"), ("3", "amt")):
    rows = []
    d1 = date(2024, 1, 1)
    while d1 <= END:
        d2 = min(date(d1.year + (d1.month > 9), (d1.month + 2) % 12 + 1, 1) - timedelta(days=1), END)
        try:
            page, got = fetch(d1, d2, c)
            if d1 == date(2026, 10, 1):
                (OUT / f"sample_{name}.html").write_text(page, encoding="utf-8")
        except Exception as e:
            print("fail", c, d1, e); got = []
        print(c, d1, d2, len(got), flush=True)
        rows += got; d1 = d2 + timedelta(days=1); time.sleep(1)
    with open(OUT / f"daily_9636_{name}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["date", "buy", "sell"]); w.writerows(sorted(set(rows)))
