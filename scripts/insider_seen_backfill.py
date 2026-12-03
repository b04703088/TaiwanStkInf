#!/usr/bin/env python3
"""一次性：用 git 歷史回推內部人資料每筆「第一次抓到」的日期 → data/insider/seen/{transfer,monthly}.csv。

每個 commit（由舊到新）讀當時的 transfer／trades／irb130 檔，key 第一次出現的那個 commit 日期（台北）就是抓到日期。
2026-09 以前的月報、質權彙總表是 2026-10 一次回補進來的，沒有真正的抓到日期 → seen 留空。
之後每天由 fetch_insider.update_seen 接著記。

用法（在 repo 根目錄，需要完整 git 歷史）：
  python scripts/insider_seen_backfill.py [--rev origin/main]
"""
import argparse
import csv
import io
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import fetch_insider as F  # noqa: E402

BLANK_BEFORE = "2026-10"   # 這個月以前的月報／彙總表：回補資料，不記抓到日期
TZ = ZoneInfo("Asia/Taipei")


def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def keys_of(path, text):
    rows = list(csv.DictReader(io.StringIO(text)))
    name = Path(path).name
    if "/transfer/" in path and name[:1].isdigit():
        return "transfer", {F.transfer_key(r) for r in rows if r.get("date") and r.get("code")}
    if "/trades/" in path and name[:1].isdigit():
        return "monthly", {f"m|{r['month']}|{r['code']}" for r in rows if r.get("month") and r.get("code")}
    if "/irb130/" in path and name[:1].isdigit():
        ym, mkt = Path(path).stem.split("_")
        return "monthly", {f"p|{ym[:4]}-{ym[4:]}|{mkt}"} if rows else set()
    return None, set()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", default="HEAD")
    a = ap.parse_args(argv)
    log = git("log", "--reverse", "--format=@%H %cI", "--name-only", a.rev, "--",
              "data/insider/transfer", "data/insider/trades", "data/insider/irb130")
    seen = {"transfer": {}, "monthly": {}}
    sha = day = None
    for line in log.splitlines():
        if line.startswith("@"):
            sha, ts = line[1:].split()
            day = datetime.fromisoformat(ts).astimezone(TZ).date().isoformat()
            continue
        if not line.strip() or not line.endswith(".csv"):
            continue
        try:
            text = git("show", f"{sha}:{line}")
        except subprocess.CalledProcessError:
            continue   # 這個 commit 刪掉的檔
        kind, ks = keys_of(line, text)
        if kind:
            for k in ks:
                seen[kind].setdefault(k, day)
    for kind, d in seen.items():
        if kind == "monthly":
            d = {k: ("" if k.split("|")[1] < BLANK_BEFORE else v) for k, v in d.items()}
        # 現在資料裡有、歷史裡沒找到的（沒 commit 過的本機新資料）→ 留空
        for k in F.seen_keys(kind):
            d.setdefault(k, "")
        F._write(F.OUT / "seen" / f"{kind}.csv", F.SEEN_COLS, [{"key": k, "seen": v} for k, v in sorted(d.items())])
        n = sum(1 for v in d.values() if v)
        print(f"{kind}: {len(d)} 筆，有抓到日期 {n} 筆")


if __name__ == "__main__":
    main()
