#!/usr/bin/env python3
"""00918 定審自算要的 FinMind 資料（上市櫃普通股、市值前 N 大）→ data/review918/

  fill_events.csv  每次除息：code, date, kind, p0（除息前收盤）, cash, need（填息所需漲幅）, next_ex（下一次除息日）,
                   fill_date（第一個填息日，見 events_for）, max_ret（區間最高累積報酬）, win_end（區間最後一天）,
                   src（除息日來源：both／div 股利政策表／result 除權息結果表；no_px＝沒股價）
                   FinMind TaiwanStockDividendResult＋TaiwanStockPrice＋TaiwanStockDividend；只存算好的結果，不存原始股價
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


def bulk(fm, dataset, since):
    """全市場一次抓（Sponsor 可以不帶 data_id），按年份切段；失敗回 None"""
    out = []
    try:
        for y in range(int(since[:4]), date.today().year + 1):
            rows = fm.get(dataset=dataset, start_date=f"{y}-01-01", end_date=f"{y}-12-31")
            out += rows
        log(f"{dataset} 全市場：{len(out)} 筆")
        return out if len(out) > 5000 else None  # 不帶 data_id 回空的 → 逐檔
    except Exception as e:  # noqa: BLE001
        log(f"{dataset} 全市場抓不行 {e!r}，改逐檔")
        return None


def events_for(fm, c, since, divs, ev=None):
    """Leo 的填息規則（每次「除息」＝有現金股利的除息／除權息）：
      觀察區間＝除息日～下一次除息前一交易日（中間的配股、減資用還原股價處理，像 TEJ 含息報酬率）
      需要漲幅 need＝1/(1−D/P0)−1；除息日 cum＝((1+r0)×P0−D)/(P0−D)，之後 × (1+r)，r＝還原收盤日報酬
      cum−1−need > −0.0001 就算填息（收盤）
    除息日與現金股利：FinMind 股利政策表（CashExDividendTradingDate）＋除權息結果表，兩邊聯集；
    P0＝除權息結果表的除權息前收盤，沒有就用前一交易日收盤"""
    if ev is None:
        ev = fm.get(dataset="TaiwanStockDividendResult", data_id=c, start_date=since)
    res = {e["date"]: e for e in ev if e["date"] >= since}
    cash = {}
    for r in divs:
        if r[4] and r[4] >= since and r[2] > 0:
            cash[r[4]] = cash.get(r[4], 0.0) + r[2]
    for d, e in res.items():
        if e.get("stock_or_cache_dividend") == "息" and d not in cash:
            dd = f(e.get("before_price")) - f(e.get("after_price"))
            if dd > 0:
                cash[d] = dd
    if not cash:
        return []
    lo = min(cash)
    raw = {p["date"]: f(p["close"]) for p in fm.get(dataset="TaiwanStockPrice", data_id=c, start_date=lo[:4] + "-01-01")}
    adj = sorted((p["date"], f(p["close"])) for p in fm.get(dataset="TaiwanStockPriceAdj", data_id=c,
                                                             start_date=lo[:4] + "-01-01") if f(p["close"]) > 0)
    days = [d for d, _ in adj]
    out = []
    dates = sorted(cash)
    for i, d in enumerate(dates):
        nxt = dates[i + 1] if i + 1 < len(dates) else ""
        D = cash[d]
        e = res.get(d)
        p0 = f(e.get("before_price")) if e else 0.0
        if p0 <= 0:
            prev = [x for x in days if x < d]
            p0 = raw.get(prev[-1], 0.0) if prev else 0.0
        if p0 <= D or D <= 0:
            continue
        need = 1 / (1 - D / p0) - 1
        k = next((j for j, x in enumerate(days) if x >= d), None)
        if k is None or k == 0:
            out.append([c, d, (e or {}).get("stock_or_cache_dividend", ""), p0, round(D, 6), round(need, 6), nxt,
                        "", "", "", "no_px"])
            continue
        cum, mx, fd, last = None, None, "", ""
        for j in range(k, len(adj)):
            dj, aj = adj[j]
            if nxt and dj >= nxt:
                break
            r = aj / adj[j - 1][1]
            cum = ((r * p0 - D) / (p0 - D)) if j == k else cum * r
            mx = cum if mx is None else max(mx, cum)
            if not fd and cum - 1 - need > -0.0001:
                fd = dj
            last = dj
        src = "both" if e and d in cash else "div" if not e else "result"
        out.append([c, d, (e or {}).get("stock_or_cache_dividend", "息"), p0, round(D, 6), round(need, 6), nxt, fd,
                    round(mx - 1, 6) if mx is not None else "", last, src])
    return out


def div_for(fm, c, since, rows=None):
    if rows is None:
        rows = fm.get(dataset="TaiwanStockDividend", data_id=c, start_date=since)
    out = []
    for r in rows:
        cash = f(r.get("CashEarningsDistribution")) + f(r.get("CashStatutorySurplus"))
        stock = f(r.get("StockEarningsDistribution")) + f(r.get("StockStatutorySurplus"))
        out.append([c, r.get("year", ""), round(cash, 6), round(stock, 6), r.get("CashExDividendTradingDate") or "",
                    r.get("AnnouncementDate") or r.get("date") or ""])
    return out


HDR_EV = ["code", "date", "kind", "p0", "cash", "need", "next_ex", "fill_date", "max_ret", "win_end", "src"]
HDR_DV = ["code", "year", "cash", "stock", "cash_ex", "announce"]


def write(path, header, rows, codes):
    keep = []
    if path.exists():
        with path.open(encoding="utf-8") as fp:
            rd = csv.reader(fp)
            if next(rd, None) == header:  # 欄位改過的舊檔整個丟掉
                keep = [r for r in rd if r and r[0] not in codes]
    rows = sorted(keep + [[str(x) for x in r] for r in rows], key=lambda r: (r[0], r[1]))
    with path.open("w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(header)
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=3000)
    ap.add_argument("--since", default="2002-01-01")
    ap.add_argument("--codes")
    ap.add_argument("--skip", type=int, default=0, help="略過市值前幾大（分批抓）")
    a = ap.parse_args()
    tok = os.environ.get("FINMIND_TOKEN")
    if not tok:
        log("沒有 FINMIND_TOKEN，略過")
        return
    fm = FM(tok)
    codes = a.codes.split(",") if a.codes else top_codes(a.top)
    if a.skip:
        codes = codes[a.skip:]
    log(f"00918 填息／股利：{len(codes)} 檔，{a.since} 起")
    OUT.mkdir(parents=True, exist_ok=True)
    ev, dv, ok = [], [], set()
    bev = bdv = None  # 不帶 data_id 會回空，只能逐檔
    g_ev, g_dv = {}, {}
    for r in bev or []:
        g_ev.setdefault(r["stock_id"], []).append(r)
    for r in bdv or []:
        g_dv.setdefault(r["stock_id"], []).append(r)
    for i, c in enumerate(codes):
        try:
            dvc = div_for(fm, c, "2000-01-01", g_dv.get(c, []) if bdv is not None else None)
            ev += events_for(fm, c, a.since, dvc, g_ev.get(c, []) if bev is not None else None)
            dv += [r for r in dvc if (r[5] or "") >= "2018"]
            if (i + 1) % 300 == 0:  # 分段存，跑太久被砍也不會全丟
                write(OUT / "fill_events.csv", HDR_EV, ev, ok)
                write(OUT / "div_fy.csv", HDR_DV, dv, ok)
            ok.add(c)
        except Exception as e:  # noqa: BLE001
            log(f"  {c} 失敗 {e!r}")
        if i % 25 == 0:
            log(f"  {i}/{len(codes)}，除權息 {len(ev)} 筆、股利 {len(dv)} 筆、呼叫 {fm.n} 次")
    write(OUT / "fill_events.csv", ["code", "date", "kind", "p0", "cash", "need", "next_ex", "fill_date",
                                    "max_ret", "win_end", "src"], ev, ok)
    write(OUT / "div_fy.csv", ["code", "year", "cash", "stock", "cash_ex", "announce"], dv, ok)
    log(f"完成：{len(ok)} 檔，FinMind 呼叫 {fm.n} 次")


if __name__ == "__main__":
    main()
