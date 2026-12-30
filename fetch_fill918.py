#!/usr/bin/env python3
"""00918 定審自算要的 FinMind 資料（上市櫃普通股、市值前 N 大）→ data/review918/

  fill_events.csv  每次除權息：code, date, kind（息/權/權息）, before（除權息前收盤）, after（參考價）, cash, stock,
                   next_ex（下一次除權息日）, fill_close（之後第一個收盤 ≥ before 的日期）, fill_high（盤中最高 ≥ before）,
                   last_close（最新收盤）, last_day
                   FinMind TaiwanStockDividendResult＋TaiwanStockPrice；只存算好的日期，不存原始股價
  div_fy.csv       code, year（股利所屬期間原文）, cash, stock, cash_ex, announce
                   FinMind TaiwanStockDividend；算近三年現金股利發放率用（觀測站季報 EPS 當分母）

填息成功率要近 15 次配息（年配股要追十幾年），網站自己的日 K 只到 2022，所以用 FinMind。
token：repo secret FINMIND_TOKEN。

用法：python fetch_fill918.py [--top 260] [--since 2005-01-01] [--codes 2330,2412]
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
OUT = ROOT / "data" / "review918"
API = "https://api.finmindtrade.com/api/v4/data"
sys.path.insert(0, str(ROOT / "scripts"))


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


def top_codes(n):
    """上市櫃普通股，市值（股本÷10 × 最新收盤）前 n 大"""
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
            if re.fullmatch(r"[1-9]\d{3}", r["code"]) and not r["code"].startswith("91"):
                try:
                    px[r["code"]] = float(r["close"])
                except (TypeError, ValueError):
                    pass
    return sorted(px, key=lambda c: -cap.get(c, 0) * px[c])[:n]


def f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def events_for(fm, c, since):
    ev = fm.get(dataset="TaiwanStockDividendResult", data_id=c, start_date=since)
    if not ev:
        return []
    px = fm.get(dataset="TaiwanStockPrice", data_id=c, start_date=min(e["date"] for e in ev))
    px = sorted((p["date"], f(p["close"]), f(p["max"])) for p in px if f(p["close"]) > 0)
    ev = sorted(ev, key=lambda e: e["date"])
    out = []
    for i, e in enumerate(ev):
        d = e["date"]
        before = f(e.get("before_price"))
        nxt = ev[i + 1]["date"] if i + 1 < len(ev) else ""
        fc = fh = ""
        for pd, cl, hi in px:
            if pd < d:
                continue
            if not fh and hi >= before > 0:
                fh = pd
            if cl >= before > 0:
                fc = pd
                break
        kind = e.get("stock_or_cache_dividend") or ""
        out.append([c, d, kind, before, f(e.get("after_price")), f(e.get("stock_and_cache_dividend")), "",
                    nxt, fc, fh, px[-1][1] if px else "", px[-1][0] if px else ""])
    return out


def div_for(fm, c, since):
    rows = fm.get(dataset="TaiwanStockDividend", data_id=c, start_date=since)
    out = []
    for r in rows:
        cash = f(r.get("CashEarningsDistribution")) + f(r.get("CashStatutorySurplus"))
        stock = f(r.get("StockEarningsDistribution")) + f(r.get("StockStatutorySurplus"))
        out.append([c, r.get("year", ""), round(cash, 6), round(stock, 6), r.get("CashExDividendTradingDate") or "",
                    r.get("AnnouncementDate") or r.get("date") or ""])
    return out


def write(path, header, rows, codes):
    keep = []
    if path.exists():
        with path.open(encoding="utf-8") as fp:
            rd = csv.reader(fp)
            next(rd, None)
            keep = [r for r in rd if r and r[0] not in codes]
    rows = sorted(keep + [[str(x) for x in r] for r in rows], key=lambda r: (r[0], r[1]))
    with path.open("w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(header)
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=260)
    ap.add_argument("--since", default="2005-01-01")
    ap.add_argument("--codes")
    a = ap.parse_args()
    tok = os.environ.get("FINMIND_TOKEN")
    if not tok:
        log("沒有 FINMIND_TOKEN，略過")
        return
    fm = FM(tok)
    codes = a.codes.split(",") if a.codes else top_codes(a.top)
    log(f"00918 填息／股利：{len(codes)} 檔，{a.since} 起")
    OUT.mkdir(parents=True, exist_ok=True)
    ev, dv, ok = [], [], set()
    for i, c in enumerate(codes):
        try:
            ev += events_for(fm, c, a.since)
            dv += div_for(fm, c, "2018-01-01")
            ok.add(c)
        except Exception as e:  # noqa: BLE001
            log(f"  {c} 失敗 {e!r}")
        if i % 25 == 0:
            log(f"  {i}/{len(codes)}，除權息 {len(ev)} 筆、股利 {len(dv)} 筆、呼叫 {fm.n} 次")
    write(OUT / "fill_events.csv", ["code", "date", "kind", "before", "after", "div", "stock", "next_ex",
                                    "fill_close", "fill_high", "last_close", "last_day"], ev, ok)
    write(OUT / "div_fy.csv", ["code", "year", "cash", "stock", "cash_ex", "announce"], dv, ok)
    log(f"完成：{len(ok)} 檔，FinMind 呼叫 {fm.n} 次")


if __name__ == "__main__":
    main()
