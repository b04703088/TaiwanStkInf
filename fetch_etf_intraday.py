#!/usr/bin/env python3
"""ETF 買賣超個股的盤中時點價格（ETF買賣超頁「各時點扣大盤」欄用）。

ETF 多在盤中分批下單（TWAP，約 10:30–13:00），Leo 想看各時點到收盤，個股相對大盤的走勢。
每個交易日、每檔「當天有 ETF 持股增減（或非ETF投信買賣超）」的股票，取 10:00、10:30 … 13:00
各時點的成交價（該時點以前最後一筆），收盤價用每日行情檔。網頁再算
  (收盤 ÷ 時點價 − 1) − (加權指數收盤 ÷ 時點指數 − 1)。

資料來源
  個股  FinMind TaiwanStockPriceTick（逐筆，一次一檔一天；要 Sponsor 等級，token 放 repo secret FINMIND_TOKEN）
  指數  證交所 每 5 秒指數 https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_INDEX?date=YYYYMMDD&response=json

輸出 data/etf/intraday/<YYYYMMDD>.csv：code, close, p1000, p1030, …, p1300
  第一列 code=TAIEX 是加權指數。查不到的格子留空。已抓過的股票不重抓，之後才公布的 ETF 只補新增的股票。

用法:
    python fetch_etf_intraday.py                 # 最近 3 個交易日
    python fetch_etf_intraday.py --days 10 --max-minutes 30
"""
import argparse
import csv
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "etf" / "intraday"
sys.path.insert(0, str(ROOT / "scripts"))

TIMES = ["10:00", "10:30", "11:00", "11:30", "12:00", "12:30", "13:00"]
COLS = ["code", "close"] + ["p" + t.replace(":", "") for t in TIMES]
INDEX = "TAIEX"
FINMIND = "https://api.finmindtrade.com/api/v4/data"
IDX_URL = "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_INDEX?date={}&response=json"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def secs(t):
    """'9:05:01.123' / '09:05:01' → 秒數。"""
    h, m, s = (str(t).split(":") + ["0", "0"])[:3]
    return int(h) * 3600 + int(m) * 60 + float(s)


CUTS = [secs(t + ":00") for t in TIMES]


def at_times(points):
    """[(秒數, 價)] 依時間排好 → 各時點以前最後一筆價（含該秒）。"""
    out, i, last = [], 0, None
    for c in CUTS:
        while i < len(points) and points[i][0] <= c:
            last = points[i][1]
            i += 1
        out.append(last)
    return out


def trading_days(n):
    """每日行情檔有的最近 n 個交易日（YYYY-MM-DD）。"""
    fs = sorted(DATA.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda f: f.name)
    return [f"{f.stem[:4]}-{f.stem[4:6]}-{f.stem[6:]}" for f in fs[-n:]]


def closes(day):
    f = DATA / day[:4] / (day.replace("-", "") + ".csv")
    with f.open(encoding="utf-8") as fp:
        return {r["code"]: r["close"] for r in csv.DictReader(fp) if r.get("close")}


def wanted_codes(days):
    """{日期: {代號}}：當天 ETF 持股有增減（含非ETF投信推估）的股票，跟 ETF買賣超頁同一份計算。"""
    import etf_site
    p = etf_site.build_active(DATA, max_n=len(days) + 3, exclude=etf_site.inkind_etfs(ROOT))
    out = {d: set() for d in days}
    for r in p["rows"]:
        if r[2] in out:
            out[r[2]].add(r[3])
    return out


def read_day(day):
    f = OUT / (day.replace("-", "") + ".csv")
    if not f.exists():
        return {}
    with f.open(encoding="utf-8") as fp:
        return {r["code"]: r for r in csv.DictReader(fp)}


def write_day(day, rows):
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / (day.replace("-", "") + ".csv")
    tmp = f.with_suffix(".tmp")
    keys = sorted(rows, key=lambda c: (c != INDEX, c))
    with tmp.open("w", encoding="utf-8", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        for c in keys:
            w.writerow(rows[c])
    os.replace(tmp, f)


def fmt(v):
    return "" if v is None else ("%.2f" % v).rstrip("0").rstrip(".")


def get_json(url, headers=None, retries=4):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    for k in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 402:  # FinMind 這小時額度用完
                log("FinMind 402（額度用完），等 5 分鐘")
                time.sleep(300)
                continue
            if e.code in (400, 401, 403):
                raise
            if k == retries - 1:
                raise
        except Exception:  # noqa: BLE001
            if k == retries - 1:
                raise
        time.sleep(10 * 2 ** k)


def index_points(day):
    """證交所每 5 秒加權指數 → (各時點指數, 收盤)。"""
    j = get_json(IDX_URL.format(day.replace("-", "")))
    data = j.get("data") or []
    pts = []
    for row in data:
        try:
            pts.append((secs(row[0]), float(str(row[1]).replace(",", ""))))
        except (ValueError, IndexError):
            continue
    if not pts:
        return None, None
    pts.sort()
    return at_times(pts), pts[-1][1]


class FinMind:
    def __init__(self, token, per_hour):
        self.h = {"Authorization": f"Bearer {token}"}
        self.gap = 3600.0 / max(1, per_hour)
        self.lock = threading.Lock()
        self.next = 0.0

    def ticks(self, day, code):
        with self.lock:
            w = self.next - time.time()
            self.next = max(self.next, time.time()) + self.gap
        if w > 0:
            time.sleep(w)
        q = urllib.parse.urlencode({"dataset": "TaiwanStockPriceTick", "data_id": code, "start_date": day})
        j = get_json(f"{FINMIND}?{q}", self.h)
        if j.get("status") not in (200, None):
            raise RuntimeError(f"FinMind {j.get('status')} {j.get('msg')}")
        pts = []
        for r in j.get("data") or []:
            if str(r.get("date", ""))[:10] != day:
                continue
            try:
                pts.append((secs(r["Time"]), float(r["deal_price"])))
            except (KeyError, TypeError, ValueError):
                continue
        pts.sort(key=lambda x: x[0])
        return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=3, help="最近幾個交易日")
    ap.add_argument("--max-minutes", type=float, default=25)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    t_end = time.time() + args.max_minutes * 60
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    per_hour = float(os.environ.get("FINMIND_PER_HOUR") or 4000)
    if not token:
        log("沒有 FINMIND_TOKEN（repo secret），只抓指數，個股時點價格跳過")
    fm = FinMind(token, per_hour) if token else None

    days = trading_days(args.days)
    want = wanted_codes(days)
    for day in days:
        rows = read_day(day)
        if INDEX not in rows or not rows[INDEX].get("p1300"):
            try:
                pts, close = index_points(day)
            except Exception as e:  # noqa: BLE001
                log(f"{day} 指數抓不到：{e!r}")
                pts, close = None, None
            if pts:
                rows[INDEX] = {"code": INDEX, "close": fmt(close), **{c: fmt(v) for c, v in zip(COLS[2:], pts)}}
            time.sleep(3)
        if INDEX not in rows:
            log(f"{day} 沒有指數，先跳過")
            continue
        todo = sorted(want[day] - set(rows)) if fm else []
        log(f"{day} 股票 {len(want[day])} 檔，已有 {len(want[day] & set(rows))}，要抓 {len(todo)}")
        cl = closes(day)
        got, empty, stop = {}, [], False

        def one(code):
            if time.time() > t_end:
                return code, None
            return code, fm.ticks(day, code)

        with ThreadPoolExecutor(args.workers) as ex:
            try:
                for code, pts in ex.map(one, todo):
                    if pts is None:
                        stop = True
                        continue
                    if not pts:
                        empty.append(code)
                        continue
                    got[code] = {"code": code, "close": cl.get(code, ""), **{c: fmt(v) for c, v in zip(COLS[2:], at_times(pts))}}
            except Exception as e:  # noqa: BLE001  （400/401/403：token 錯或會員等級不夠）
                log(f"FinMind 失敗，停止：{e!r}")
                stop = True
        # 大部分都查無逐筆 → FinMind 當天資料還沒進來，空的不記，下次再抓
        if empty and len(empty) <= max(5, (len(got) + len(empty)) * 0.3):
            for code in empty:
                got[code] = {"code": code, "close": cl.get(code, "")}
        elif empty:
            log(f"{day} {len(empty)} 檔查無逐筆（FinMind 可能還沒更新），下次再抓")
        rows.update(got)
        write_day(day, rows)
        log(f"{day} 新增 {len(got)} 檔")
        if stop or time.time() > t_end:
            log("時間到或被拒，剩下的下次再抓")
            break


if __name__ == "__main__":
    main()
