#!/usr/bin/env python3
"""把潮汐 repo 的歷史資料同步到本機，整理成 Parquet。

來源（public repo，不需帳密）
  data/<YYYY>/<YYYYMMDD>.csv        日K（上市＋上櫃，2022 起）
  data/chips/<YYYY>/<YYYYMMDD>.csv  三大法人、借券、現股當沖（2023 起）
  data/adjust/events.csv            除權息／減資等還原因子

第一次會下載約 2,500 個檔（幾分鐘），之後只抓新的或有變動的（用 GitHub 檔案 sha 比對，
當沖數字 T+2 才定案，最近幾天的 chips 檔會被重抓）。

用法
  python sync.py                    # 從 GitHub 同步
  python sync.py --local ..\\..\\data  # 已經 git clone 整個 repo 的話，直接讀本機 data 資料夾（不用下載）
"""
import argparse
import json
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
RAW = CACHE / "raw"
REPO = "b04703088/TaiwanStkInf"
BRANCH = "main"
API = f"https://api.github.com/repos/{REPO}/contents/{{path}}?ref={BRANCH}"
RAWURL = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{{path}}"
UA = {"User-Agent": "tide-backtest-sync"}

PRICE_START, CHIPS_START = 2022, 2023
PRICE_COLS = ["date", "market", "code", "name", "open", "high", "low", "close",
              "change", "volume", "value", "transactions"]
CHIPS_COLS = ["date", "code", "f_net", "fd_net", "t_net", "d_net", "inst_net",
              "sbl_sell", "sbl_ret", "sbl_bal", "dt_vol", "dt_buy", "dt_sell"]


def log(msg):
    print(msg, flush=True)


def http(url, retries=4):
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == retries - 1:
                raise
            time.sleep(2 * (i + 1))


def remote_dirs():
    this = date.today().year
    out = [(f"data/{y}", RAW / "prices") for y in range(PRICE_START, this + 1)]
    out += [(f"data/chips/{y}", RAW / "chips") for y in range(CHIPS_START, this + 1)]
    return out


def sync_github(progress=log):
    manifest_p = RAW / "manifest.json"
    manifest = json.loads(manifest_p.read_text(encoding="utf-8")) if manifest_p.exists() else {}
    todo = []
    for path, dest in remote_dirs():
        try:
            items = json.loads(http(API.format(path=path)))
        except Exception as e:  # noqa: BLE001
            if "404" in str(e):
                continue
            raise
        for it in items:
            if not it["name"].endswith(".csv"):
                continue
            local = dest / it["name"]
            if manifest.get(it["path"]) != it["sha"] or not local.exists():
                todo.append((it["path"], local, it["sha"]))
    progress(f"要下載 {len(todo)} 個新檔或有變動的檔")

    done = [0]

    def get(job):
        path, local, sha = job
        local.parent.mkdir(parents=True, exist_ok=True)
        data = http(RAWURL.format(path=path))
        tmp = local.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(local)
        done[0] += 1
        if done[0] % 100 == 0:
            progress(f"  已下載 {done[0]}/{len(todo)}")
        return path, sha

    with ThreadPoolExecutor(12) as ex:
        for path, sha in ex.map(get, todo):
            manifest[path] = sha
    manifest_p.write_text(json.dumps(manifest), encoding="utf-8")
    ev_new = http(RAWURL.format(path="data/adjust/events.csv"))
    ev_p = RAW / "events.csv"
    changed = len(todo)
    if not ev_p.exists() or ev_p.read_bytes() != ev_new:
        ev_p.write_bytes(ev_new)
        changed += 1
    return changed


def sync_local(src, progress=log):
    src = Path(src).resolve()
    n = 0
    pairs = [(src / str(y), RAW / "prices") for y in range(PRICE_START, date.today().year + 1)]
    pairs += [(src / "chips" / str(y), RAW / "chips") for y in range(CHIPS_START, date.today().year + 1)]
    for d, dest in pairs:
        if not d.exists():
            continue
        dest.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*.csv"):
            t = dest / f.name
            if not t.exists() or t.stat().st_mtime < f.stat().st_mtime or t.stat().st_size != f.stat().st_size:
                shutil.copy2(f, t)
                n += 1
    ev = src / "adjust" / "events.csv"
    if not (RAW / "events.csv").exists() or (RAW / "events.csv").read_bytes() != ev.read_bytes():
        shutil.copy2(ev, RAW / "events.csv")
        n += 1
    progress(f"從 {src} 複製 {n} 個檔")
    return n


def _read_all(folder, cols, dtype):
    files = sorted(folder.glob("*.csv"))
    frames = []
    for f in files:
        try:
            df = pd.read_csv(f, dtype=dtype, usecols=lambda c: c in cols)
        except Exception as e:  # noqa: BLE001
            log(f"  略過 {f.name}: {e}")
            continue
        frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)


def build(progress=log):
    """raw CSV → cache/prices.parquet、cache/chips.parquet、cache/events.parquet（長表）。"""
    t0 = time.time()
    px = _read_all(RAW / "prices", PRICE_COLS, {"code": str, "market": str, "name": str, "date": str})
    for c in ["open", "high", "low", "close", "change", "volume", "value", "transactions"]:
        px[c] = pd.to_numeric(px[c], errors="coerce")
    px["date"] = pd.to_datetime(px["date"])
    px = px.drop_duplicates(["date", "code"], keep="last")
    px.to_parquet(CACHE / "prices.parquet", index=False)
    progress(f"日K {len(px):,} 列，{px['date'].min():%Y-%m-%d} ～ {px['date'].max():%Y-%m-%d}")

    ch = _read_all(RAW / "chips", CHIPS_COLS, {"code": str, "date": str})
    for c in CHIPS_COLS[2:]:
        ch[c] = pd.to_numeric(ch[c], errors="coerce")
    ch["date"] = pd.to_datetime(ch["date"])
    ch = ch.drop_duplicates(["date", "code"], keep="last")
    ch.to_parquet(CACHE / "chips.parquet", index=False)
    progress(f"籌碼 {len(ch):,} 列，{ch['date'].min():%Y-%m-%d} ～ {ch['date'].max():%Y-%m-%d}")

    ev = pd.read_csv(RAW / "events.csv", dtype={"code": str})
    ev["factor"] = pd.to_numeric(ev["factor"], errors="coerce")
    ev = ev[ev["factor"] > 0][["date", "code", "kind", "factor"]]
    ev["date"] = pd.to_datetime(ev["date"])
    ev.to_parquet(CACHE / "events.parquet", index=False)
    progress(f"還原事件 {len(ev):,} 筆；整理花 {time.time() - t0:.0f} 秒")


def run(local=None, progress=log):
    CACHE.mkdir(exist_ok=True)
    RAW.mkdir(exist_ok=True)
    n = sync_local(local, progress) if local else sync_github(progress)
    if n or not (CACHE / "prices.parquet").exists():
        build(progress)
    else:
        progress("資料已是最新")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", help="本機 repo 的 data 資料夾路徑（不下載）")
    a = ap.parse_args()
    try:
        run(a.local)
    except Exception as e:  # noqa: BLE001
        print(f"同步失敗：{e}", file=sys.stderr)
        sys.exit(1)
