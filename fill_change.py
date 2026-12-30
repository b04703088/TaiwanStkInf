"""補上每日股價檔（data/YYYY/YYYYMMDD.csv）在除權息、減資等事件日空白的「漲跌」。

櫃買中心在除權息日的漲跌欄是「除息」「除權」等文字，fetch_daily 解析成空白；
網站各頁都用 change 算單日漲跌（或退回用前一天收盤算，會把配息算成下跌），
所以在源頭補：change = 收盤 − 參考價（data/adjust/events.csv 的 ref_price），
與證交所的漲跌定義一致（以參考價為準）。查無事件的空白維持空白，不用前一天收盤硬算。

呼叫時機：fetch_daily 寫完一天之後、fetch_adjust 更新事件之後（事件晚到時回頭補）、build_site 建站前。
手動回補全部：python fill_change.py --all
"""
import argparse
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def _num(s):
    try:
        return float(s) if s not in (None, "") else None
    except ValueError:
        return None


def load_refs(data_dir=DATA):
    """{日期: {代號: 參考價}}"""
    refs = {}
    path = Path(data_dir) / "adjust" / "events.csv"
    if path.exists():
        with path.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                ref = _num(r.get("ref_price"))
                if ref and ref > 0:
                    refs.setdefault(r["date"], {})[r["code"]] = ref
    return refs


def fill_file(path, refs_of_day):
    """補一個股價檔；回傳補了幾筆。"""
    path = Path(path)
    if not refs_of_day or not path.exists():
        return 0
    with path.open(encoding="utf-8", newline="") as fp:
        rd = csv.DictReader(fp)
        cols, rows = rd.fieldnames, list(rd)
    n = 0
    for r in rows:
        if r.get("change") not in (None, ""):
            continue
        close, ref = _num(r.get("close")), refs_of_day.get(r["code"])
        if close is None or ref is None:
            continue
        d = round(close - ref, 4)
        r["change"] = f"{d:+.2f}" if abs(d * 100 - round(d * 100)) < 1e-6 else f"{d:+.4f}".rstrip("0")
        n += 1
    if n:
        with path.open("w", encoding="utf-8", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
    return n


def fill(data_dir=DATA, dates=None, since=None):
    """補指定日期（'YYYY-MM-DD'）或 since 之後所有事件日的股價檔；回傳補了幾筆。"""
    refs = load_refs(data_dir)
    days = dates if dates is not None else [d for d in refs if since is None or d >= since]
    total = 0
    for d in sorted(set(days)):
        if d in refs:
            total += fill_file(Path(data_dir) / d[:4] / (d.replace("-", "") + ".csv"), refs[d])
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="所有事件日")
    ap.add_argument("--since", help="只補這天以後（YYYY-MM-DD，預設 60 天內）")
    a = ap.parse_args()
    from datetime import date, timedelta
    since = None if a.all else (a.since or (date.today() - timedelta(days=60)).isoformat())
    print(f"補漲跌：{fill(since=since)} 筆")
