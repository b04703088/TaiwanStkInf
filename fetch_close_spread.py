#!/usr/bin/env python3
"""收盤利差（尾盤利差）：每檔股票 13:25 前最後一筆成交價 vs 收盤競價成交價，以及隔天開盤怎麼收斂。

跟盤中偵測 App「尾盤利差」分頁同一個定義，但這裡是盤後用整天逐筆算，全市場都有：
  利差 ＝ 收盤競價價 ÷ 13:25 前最後一筆成交價 − 1
  收盤競價價 ＝ 13:25 之後（14:00 前）最後一筆成交；14:30 盤後定價不算。
  延緩收盤：競價成交時間晚於 13:30:30（證交所試撮偏離約 3.5% 會延到約 13:33）。

資料來源：FinMind storage_objects TaiwanStockPriceTick（整天全市場逐筆一個檔，Sponsor Pro；token 放 repo secret FINMIND_TOKEN）。
逐筆量單位是張。休市或當天檔還沒出來回 404，下次再抓。

輸出 data/closegap/<YYYY>/<YYYYMMDD>.csv，只存 |利差| ≥ 1% 的股票與 ETF（權證等 6 碼數字不存）：
  code, pre, pre_t, close, auc_t, auc_lots, day_lots, gap   當天
  n_open, n_0905, n_0930, n_hi30, n_lo30                    隔天：開盤第一筆、09:05／09:30 前最後一筆、09:30 前最高／最低
抓隔天時順便把前一個交易日檔的 n_* 欄補上。
另存 data/closegap/all/<YYYY>/<YYYYMMDD>.csv：全部上市櫃股票（4 碼）的 code, gap(%), auc_lots，
給 ETF 調整進度頁算成分股逐日累積利差（≥1% 檔沒有的小利差也要算進去）。

用法:
    python fetch_close_spread.py                      # 最近 5 個交易日沒抓過的
    python fetch_close_spread.py --since 2025-01-01   # 回補
    python fetch_close_spread.py --all-since 2025-01-01  # 只補 all/ 全市場利差檔
需要 pandas、pyarrow（讀 parquet）。
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "closegap"
URL = "https://api.finmindtrade.com/api/v4/storage_objects"
TH = 0.01
CODE = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?)$")
COLS = ["code", "pre", "pre_t", "close", "auc_t", "auc_lots", "day_lots", "gap",
        "n_open", "n_0905", "n_0930", "n_hi30", "n_lo30"]
NCOLS = COLS[8:]
T0900, T0905, T0930, T1325, T1400 = 9 * 3600, 9 * 3600 + 300, 9 * 3600 + 1800, 13 * 3600 + 1500, 14 * 3600


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def trading_days():
    fs = sorted(DATA.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda f: f.name)
    return [f.stem for f in fs if re.fullmatch(r"\d{8}", f.stem)]


def path_of(d):
    return OUT / d[:4] / f"{d}.csv"


def read(d):
    p = path_of(d)
    if not p.exists():
        return None
    with p.open(encoding="utf-8") as fp:
        return list(csv.DictReader(fp))


def path_all(d):
    return OUT / "all" / d[:4] / f"{d}.csv"


def write_all(d, rows):
    p = path_all(d)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(["code", "gap", "auc_lots"])
        w.writerows(sorted(rows))
    os.replace(tmp, p)


def write(d, rows):
    p = path_of(d)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: r["code"]))
    os.replace(tmp, p)


class NotYet(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPEN = urllib.request.build_opener(_NoRedirect)


def _get(url, hdr):
    """帶 token 打 FinMind；它會 302 轉到 S3 預簽網址，那一跳不能再帶 Authorization（S3 回 400 Only one auth mechanism）。"""
    try:
        with _OPEN.open(urllib.request.Request(url, headers=hdr), timeout=180) as r:
            return r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308) or not e.headers.get("Location"):
            raise
        loc = urllib.parse.urljoin(url, e.headers["Location"])
    with urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "Mozilla/5.0"}), timeout=600) as r:
        return r.read(), r.headers.get("Content-Type", "")


def download(d, token):
    """整天逐筆 → pandas DataFrame（sid, sec, tm, p, v）；沒有（休市／還沒出）丟 NotYet。"""
    import pandas as pd
    day = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    q = urllib.parse.urlencode({"dataset": "TaiwanStockPriceTick", "date": day})
    hdr = {"Authorization": f"Bearer {token}", "User-Agent": "Mozilla/5.0"}
    for k in range(5):
        try:
            body, ctype = _get(f"{URL}?{q}", hdr)
            if "json" in ctype:
                j = json.loads(body.decode("utf-8"))
                data = j.get("data")
                url = data.get("url") if isinstance(data, dict) else j.get("url")
                if not url:
                    raise NotYet(str(j)[:200])
                body, _ = _get(url, {"User-Agent": "Mozilla/5.0"})
            if not body:
                raise NotYet("empty")
            df = pd.read_parquet(io.BytesIO(body))
            if df.empty:
                raise NotYet("empty")
            t = df["Time"].astype(str)
            sec = t.str[0:2].astype(int) * 3600 + t.str[3:5].astype(int) * 60 + t.str[6:8].astype(int)
            return pd.DataFrame({"sid": df["stock_id"].astype(str).values, "sec": sec.values, "tm": t.str[:8].values,
                                 "p": df["deal_price"].astype(float).values, "v": df["volume"].astype("int64").values})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NotYet("404")
            if e.code in (400, 401, 403):
                msg = e.read()[:300].decode("utf-8", "replace")
                if e.code == 400 and "token" not in msg.lower():
                    raise NotYet(f"400 {msg}")
                raise
            log(d, "HTTP", e.code, "retry", k)
        except NotYet:
            raise
        except Exception as e:  # noqa: BLE001
            log(d, "retry", k, repr(e)[:200])
        time.sleep(15 * (k + 1))
    raise RuntimeError(f"{d} 下載失敗")


def fmt(v):
    return "" if v is None or v != v else ("%.4f" % v).rstrip("0").rstrip(".")


def listed(d):
    """當天上市櫃代號（每日收盤行情檔）；逐筆檔也有興櫃（盤中一直交易到 15:00、量是股），要排掉。"""
    f = DATA / d[:4] / f"{d}.csv"
    if not f.exists():
        return None
    with f.open(encoding="utf-8") as fp:
        return {r["code"] for r in csv.DictReader(fp)}


def summarize(df, codes=None):
    """當天全部代號：收盤利差欄位＋早盤欄位（給前一天的事件當 n_*）。"""
    df = df[(df.sec >= T0900) & (df.sec < T1400) & df.sid.str.match(CODE.pattern)]
    if codes:
        df = df[df.sid.isin(codes)]
    cont, auc = df[df.sec < T1325], df[df.sec >= T1325]
    g = cont.groupby("sid", sort=False)
    ga = auc.groupby("sid", sort=False)
    gd = df.groupby("sid", sort=False)
    import pandas as pd
    x = pd.DataFrame({"pre": g["p"].last(), "pre_t": g["tm"].last(), "close": ga["p"].last(), "auc_t": ga["tm"].last(),
                      "auc_lots": ga["v"].sum(), "day_lots": gd["v"].sum()})
    m = df[df.sec < T0930]
    gm = m.groupby("sid", sort=False)
    e = pd.DataFrame({"n_open": gd["p"].first(), "n_0905": df[df.sec < T0905].groupby("sid")["p"].last(),
                      "n_0930": gm["p"].last(), "n_hi30": gm["p"].max(), "n_lo30": gm["p"].min()})
    x = x.dropna(subset=["pre", "close"])
    x["gap"] = x.close / x.pre - 1
    ev = x[x.gap.abs() >= TH]
    rows = []
    for sid, r in ev.iterrows():
        rows.append({"code": sid, "pre": fmt(r.pre), "pre_t": r.pre_t, "close": fmt(r.close), "auc_t": r.auc_t,
                     "auc_lots": int(r.auc_lots), "day_lots": int(r.day_lots), "gap": "%.4f" % (r.gap * 100)})
    early = {sid: {k: fmt(v) for k, v in r.items()} for sid, r in e.iterrows()}
    allrows = [(sid, "%.2f" % (r.gap * 100), int(r.auc_lots if r.auc_lots == r.auc_lots else 0))
               for sid, r in x.iterrows() if re.fullmatch(r"\d{4}", sid)]
    return rows, early, allrows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--since", help="回補起日 YYYY-MM-DD")
    ap.add_argument("--until", help="回補迄日 YYYY-MM-DD（含）")
    ap.add_argument("--all-since", help="只補 all/ 全市場利差檔的起日 YYYY-MM-DD")
    ap.add_argument("--max-minutes", type=float, default=20)
    a = ap.parse_args()
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    if not token:
        log("沒有 FINMIND_TOKEN，跳過")
        return
    t_end = time.time() + a.max_minutes * 60
    days = trading_days()
    if a.all_since:
        s = a.all_since.replace("-", "")
        for d in [d for d in days if d >= s and not path_all(d).exists()]:
            if time.time() > t_end:
                log("時間到，剩下的下次再抓")
                break
            t0 = time.time()
            try:
                df = download(d, token)
            except NotYet as e:
                log(d, "逐筆還沒有：", e)
                continue
            rows, _, allrows = summarize(df, listed(d))
            write_all(d, allrows)
            if read(d) is None:
                write(d, rows)
            log(d, f"all {len(allrows)} 檔，{time.time() - t0:.0f} 秒")
        return
    if a.since:
        s = a.since.replace("-", "")
        idx = max(0, next((i for i, d in enumerate(days) if d >= s), len(days)) - 1)
    else:
        idx = max(0, len(days) - a.days - 1)
    todo = days[idx:]
    if a.until:
        todo = [d for d in todo if d <= a.until.replace("-", "")]
    for i, d in enumerate(todo):
        if time.time() > t_end:
            log("時間到，剩下的下次再抓")
            break
        cur = read(d)
        prev = read(todo[i - 1]) if i else None
        need_prev = bool(prev) and all(not r.get("n_open") for r in prev)
        if cur is not None and not need_prev and path_all(d).exists():
            continue
        t0 = time.time()
        try:
            df = download(d, token)
        except NotYet as e:
            log(d, "逐筆還沒有：", e)
            if i >= len(todo) - 2:
                break
            continue  # 歷史缺漏日跳過
        rows, early, allrows = summarize(df, listed(d))
        if cur is None:
            write(d, rows)
        if not path_all(d).exists():
            write_all(d, allrows)
        if need_prev:
            for r in prev:
                r.update(early.get(r["code"], {}))
            write(todo[i - 1], prev)
        log(d, f"{len(df)} 筆逐筆，|利差|≥1% {len(rows)} 檔，{time.time() - t0:.0f} 秒")


if __name__ == "__main__":
    sys.exit(main())
