"""台股版交易 Skill 共用資料層：只讀潮汐 repo 已經有的資料，不需任何付費 API。

  load_panel(start)      -> Panel（寬表：日期 x 代號，還原收盤/最高/最低、成交值）
  stock_universe(codes)  -> 只留普通股（4 碼、不是 00 開頭 ETF）
  liq5(panel)            -> 每天的「近 5 日均成交值（億）」寬表（Leo 規則：排名表預設 ≥1 億）
  taiex()                -> 加權指數收盤 Series
  private_dir()          -> 個人資料資料夾（淨值、交易日誌），絕不放進 public repo

個人資料路徑：環境變數 TIDE_PRIVATE_DIR，預設 /mnt/project-files/nav-private（Claude 專案共用資料夾）。
"""
from __future__ import annotations

import csv
import glob
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd


def repo_root() -> Path:
    env = os.environ.get("TIDE_REPO")
    if env:
        return Path(env)
    p = Path(__file__).resolve()
    for parent in p.parents:
        if (parent / "adjust.py").exists() and (parent / "data").is_dir():
            return parent
    return Path.cwd()


ROOT = repo_root()
DATA = ROOT / "data"
STOCK_RE = re.compile(r"^[1-9]\d{3}$")


def private_dir() -> Path:
    return Path(os.environ.get("TIDE_PRIVATE_DIR", "/mnt/project-files/nav-private"))


def journal_dir() -> Path:
    return Path(os.environ.get("TIDE_JOURNAL_DIR", "/mnt/project-files/trade-journal"))


def is_stock(code: str) -> bool:
    return bool(STOCK_RE.match(str(code)))


def price_files(start: str | None = None, end: str | None = None) -> list[Path]:
    out = []
    for f in sorted(glob.glob(str(DATA / ("[0-9]" * 4) / "*.csv"))):
        stem = Path(f).stem
        d = f"{stem[:4]}-{stem[4:6]}-{stem[6:8]}"
        if (start and d < start) or (end and d > end):
            continue
        out.append(Path(f))
    return out


@dataclass
class Panel:
    close: pd.DataFrame   # 還原收盤
    high: pd.DataFrame    # 還原最高
    low: pd.DataFrame     # 還原最低
    raw_close: pd.DataFrame
    value: pd.DataFrame   # 成交金額（元）
    names: dict

    @property
    def dates(self):
        return self.close.index


def _adj_multiplier(dates: pd.DatetimeIndex, codes) -> pd.DataFrame:
    """每個（日期, 代號）的還原倍數；沿用 adjust.py 的定義（事件日之前的價格乘 factor 連乘）。"""
    sys.path.insert(0, str(ROOT))
    import adjust  # noqa: E402

    ev = adjust.load_events()
    mult = pd.DataFrame(1.0, index=dates, columns=list(codes))
    for code in mult.columns:
        cum = adjust.cumulative(ev.get(code, []))
        if not cum:
            continue
        col = pd.Series(1.0, index=dates)
        # cum[i] = (事件日, 該事件起往後的連乘)；價格日 t 用第一個 事件日 > t 的 cum
        for d, c in reversed(cum):
            col[dates < pd.Timestamp(d)] = c
        mult[code] = col.values
    return mult


def load_panel(start: str = "2022-01-01", end: str | None = None, stocks_only: bool = True,
               adjust_prices: bool = True) -> Panel:
    frames = []
    for f in price_files(start, end):
        try:
            df = pd.read_csv(f, dtype={"code": str}, usecols=["date", "code", "name", "high", "low", "close", "value"])
        except (ValueError, pd.errors.EmptyDataError):
            continue
        if df.empty:
            continue
        frames.append(df)
    if not frames:
        raise SystemExit(f"找不到 {DATA}/<YYYY>/*.csv 股價資料（start={start}）")
    df = pd.concat(frames, ignore_index=True)
    if stocks_only:
        df = df[df["code"].map(is_stock)]
    df["date"] = pd.to_datetime(df["date"])
    for c in ("high", "low", "close", "value"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.drop_duplicates(["date", "code"], keep="last")
    names = df.drop_duplicates("code", keep="last").set_index("code")["name"].to_dict()
    close = df.pivot(index="date", columns="code", values="close").sort_index()
    high = df.pivot(index="date", columns="code", values="high").reindex_like(close)
    low = df.pivot(index="date", columns="code", values="low").reindex_like(close)
    value = df.pivot(index="date", columns="code", values="value").reindex_like(close)
    raw = close.copy()
    if adjust_prices:
        m = _adj_multiplier(close.index, close.columns)
        close, high, low = close * m, high * m, low * m
    return Panel(close=close, high=high, low=low, raw_close=raw, value=value, names=names)


def liq5(panel: Panel) -> pd.DataFrame:
    """近 5 個交易日平均成交值（億），沒成交當 0。"""
    return panel.value.fillna(0).rolling(5, min_periods=1).mean() / 1e8


def taiex() -> pd.Series:
    df = pd.read_csv(DATA / "market" / "taiex.csv", parse_dates=["date"])
    return df.set_index("date")["close"].astype(float)


def read_csv_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig") as fp:
        return list(csv.DictReader(fp))


def load_groups() -> dict[str, list[str]]:
    """細分族群（Leo 規則：族群用產業鏈/細分族群，不用官方產業分類）。來源 config/rotation_groups.csv。"""
    out = {}
    path = ROOT / "config" / "rotation_groups.csv"
    if not path.exists():
        return out
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    for r in csv.DictReader(lines):
        codes = [c for c in (r.get("codes") or "").split() if c]
        if codes:
            out[r["group"]] = codes
    return out
