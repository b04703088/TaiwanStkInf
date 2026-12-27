# -*- coding: utf-8 -*-
"""潮汐：撈台股歷史逐筆成交（tick）存成 Parquet。

三種來源（config.json 的 "source"）：
  finmind        FinMind TaiwanStockPriceTick，一次一檔一天。需 Backer / Sponsor 以上。2018-12-07 起。
  finmind_day    FinMind storage_objects 整天全市場一個檔。只有 Sponsor Pro。2018-12-07 起。
  shioaji        永豐金 Shioaji api.ticks，一次一檔一天。有永豐證券戶＋API 金鑰即可（免費）。2020-03-02 起。

存放：
  data/ticks/<YYYYMMDD>/<代號>.parquet      （finmind、shioaji）
  data/ticks_day/<YYYYMMDD>.parquet         （finmind_day，整天全市場）
  data/done.csv                             （已完成清單；沒成交的日子也記，下次直接跳過＝續傳）
                                            最近 RECENT_DAYS 天抓到 0 筆或筆數明顯偏少＝FinMind 還沒更新好，
                                            不記完成、下次再抓（不會把「還沒上架」當成「這天沒資料」永遠跳過）

用法：
  python fetch_ticks.py                     讀 config.json
  python fetch_ticks.py --stocks 2330,2317 --start 2025-01-01 --end 2025-03-31
  python fetch_ticks.py --events signals.csv --shift 1   只抓訊號股的 T+1（csv 需 stock_id,date 欄）
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
DATA = HERE / "data"
DONE = DATA / "done.csv"
FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"
FINMIND_STORAGE = "https://api.finmindtrade.com/api/v4/storage_objects"

DEFAULT_CONFIG = {
    "source": "finmind",
    "finmind_token": "",
    "finmind_per_hour": 5800,
    "shioaji_api_key": "",
    "shioaji_secret_key": "",
    "stocks": "2330,2317",
    "stocks_file": "",
    "events_file": "",
    "events_shift": 1,
    "start": "2025-01-01",
    "end": "",
}

ALL = "*ALL*"
ID_OK = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?)$")  # 普通股 4 碼、ETF 00 開頭；排除權證、ETN、債券

SOURCE_FIRST_DAY = {"finmind": "2018-12-07", "finmind_day": "2018-12-07", "shioaji": "2020-03-02"}
RECENT_DAYS = 7     # 這幾天內的日子，0 筆或筆數偏少就不算抓過，下次再抓
MIN_RATIO = 0.5     # 整天筆數 < 前後最近 10 個已完成日子的中位數 × 這個比例 → 視為還沒更新完整
RECHECK_MARK = DATA / ".recheck_empty_done"   # 舊版把「還沒上架」記成 0 筆完成；第一次跑新版時重查一次


class NotReady(Exception):
    """FinMind 這天還沒更新好（空的或只有一部分）"""


def is_recent(d):
    return (dt.date.today() - d).days <= RECENT_DAYS


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- 設定
def load_config(args):
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已建立 {CONFIG}，請填好 token／股票／日期後再執行一次。")
        if os.name == "nt":
            os.system(f'notepad "{CONFIG}"')
        sys.exit(0)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(json.loads(CONFIG.read_text(encoding="utf-8-sig")))
    for k in ("source", "stocks", "stocks_file", "events_file", "start", "end"):
        v = getattr(args, k, None)
        if v:
            cfg[k] = v
    if args.shift is not None:
        cfg["events_shift"] = args.shift
    # token 也可以用環境變數，避免寫進檔案
    cfg["finmind_token"] = os.environ.get("FINMIND_TOKEN", cfg["finmind_token"])
    cfg["shioaji_api_key"] = os.environ.get("SHIOAJI_API_KEY", cfg["shioaji_api_key"])
    cfg["shioaji_secret_key"] = os.environ.get("SHIOAJI_SECRET_KEY", cfg["shioaji_secret_key"])
    return cfg


def parse_date(s):
    s = str(s).strip().replace("/", "-")[:10]
    if len(s) == 8 and s.isdigit():
        return dt.datetime.strptime(s, "%Y%m%d").date()
    y, m, d = s.split("-")
    return dt.date(int(y), int(m), int(d))


# ---------------------------------------------------------------- 交易日
def trading_days(start, end):
    """用 FinMind 免費的 TaiwanStockTradingDate 拿交易日；失敗就用平日。"""
    import requests
    cache = DATA / "trading_days.txt"
    days = set()
    if cache.exists():
        days = {parse_date(x) for x in cache.read_text().split()}
    if not days or max(days) < min(end, dt.date.today() - dt.timedelta(days=1)):
        try:
            r = requests.get(FINMIND_URL, params={"dataset": "TaiwanStockTradingDate",
                                                  "start_date": "2018-01-01"}, timeout=30)
            got = {parse_date(x["date"]) for x in r.json().get("data", [])}
            if got:
                days = got
                DATA.mkdir(parents=True, exist_ok=True)
                cache.write_text("\n".join(sorted(d.isoformat() for d in days)))
        except Exception as e:  # noqa
            log(f"拿不到交易日清單（{e}），改用平日；假日會多打一次 API 然後記成沒資料。")
    if days:
        return sorted(d for d in days if start <= d <= end)
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


# ---------------------------------------------------------------- 工作清單
def read_stock_list(cfg):
    ids = [s.strip() for s in str(cfg.get("stocks", "")).replace("，", ",").split(",") if s.strip()]
    f = cfg.get("stocks_file")
    if f:
        p = Path(f) if Path(f).is_absolute() else HERE / f
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            line = line.split("#")[0].strip()
            if line:
                ids.append(line.split()[0].split(",")[0])
    return list(dict.fromkeys(ids))


def build_jobs(cfg):
    """回傳 [(date, stock_id)]；finmind_day 回傳 [(date, None)]。"""
    first = parse_date(SOURCE_FIRST_DAY[cfg["source"]])
    end = parse_date(cfg["end"]) if cfg.get("end") else dt.date.today()
    if dt.datetime.now().hour < 15 and end >= dt.date.today():
        end = dt.date.today() - dt.timedelta(days=1)  # 今天收盤資料還沒好

    if cfg.get("events_file"):
        p = Path(cfg["events_file"])
        p = p if p.is_absolute() else HERE / p
        rows = list(csv.DictReader(p.open(encoding="utf-8-sig")))
        if not rows:
            return []
        dates = [parse_date(r.get("date") or r.get("日期")) for r in rows]
        days = trading_days(max(first, min(dates) - dt.timedelta(days=10)), dt.date.today())
        idx = {d: i for i, d in enumerate(days)}
        shift = int(cfg.get("events_shift", 0))
        jobs = []
        for r, d in zip(rows, dates):
            sid = str(r.get("stock_id") or r.get("代號")).strip()
            # 訊號日不是交易日就往後找最近的交易日
            j = next((idx[x] for x in days if x >= d), None)
            if j is None or j + shift >= len(days) or j + shift < 0:
                continue
            t = days[j + shift]
            if first <= t <= end:
                jobs.append((t, sid))
        jobs = sorted(set(jobs))
        if cfg["source"] == "finmind_day":
            jobs = sorted({(d, None) for d, _ in jobs})
        return jobs

    start = max(first, parse_date(cfg["start"]))
    days = trading_days(start, end)
    if cfg["source"] == "finmind_day":
        return [(d, None) for d in days]
    stocks = read_stock_list(cfg)
    if any(x.upper() == "ALL" for x in stocks):
        # 全部股票：每天先問 FinMind 當天有成交的股票，新的日子先抓
        return [(d, ALL) for d in reversed(days)]
    if not stocks:
        sys.exit("沒有股票：請在 config.json 填 stocks 或 stocks_file。")
    return [(d, s) for d in days for s in stocks]


def load_done(recheck_empty=False):
    """已完成的 (source, date, stock_id)。recheck_empty：整天（ALL）記成 0 筆的不算完成，重查一次。"""
    done = set()
    if DONE.exists():
        for row in csv.reader(DONE.open(encoding="utf-8")):
            if len(row) >= 3:
                if recheck_empty and row[2] == "ALL" and len(row) >= 4 and row[3] == "0":
                    continue
                done.add((row[0], row[1], row[2]))
    return done


def day_rows(source):
    """各日子整天（ALL）的筆數，判斷某天是不是只抓到一部分用。"""
    out = {}
    if DONE.exists():
        for row in csv.reader(DONE.open(encoding="utf-8")):
            if len(row) >= 4 and row[0] == source and row[2] == "ALL" and row[3].isdigit() and int(row[3]) > 0:
                out[row[1]] = int(row[3])
    return out


def check_day(source, d, rows, ref_rows):
    """最近的日子：0 筆或筆數明顯偏少 → NotReady（不記完成）。舊日子照收（FinMind 已知缺漏）。"""
    if not is_recent(d):
        return
    if rows == 0:
        raise NotReady("0 筆")
    near = sorted((abs((parse_date(k) - d).days), n) for k, n in ref_rows.items() if k != d.isoformat())[:10]
    vals = sorted(n for _, n in near)
    ref = vals[len(vals) // 2] if vals else 0
    if ref and rows < ref * MIN_RATIO:
        raise NotReady(f"只有 {rows:,} 筆（平常約 {ref:,} 筆）")


def mark_done(source, d, sid, rows):
    new = not DONE.exists()
    with DONE.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["source", "date", "stock_id", "rows", "fetched_at"])
        w.writerow([source, d.isoformat(), sid or "ALL", rows, dt.datetime.now().isoformat(timespec="seconds")])


def out_path(d, sid):
    if sid is None:
        return DATA / "ticks_day" / f"{d:%Y%m%d}.parquet"
    return DATA / "ticks" / f"{d:%Y%m%d}" / f"{sid}.parquet"


def save(df, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


# ---------------------------------------------------------------- FinMind
class FinMind:
    def __init__(self, cfg):
        import requests
        if not cfg["finmind_token"]:
            sys.exit("請在 config.json 填 finmind_token（FinMind 會員中心 → API token）。")
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {cfg['finmind_token']}"
        self.gap = 3600.0 / max(1, float(cfg.get("finmind_per_hour", 5800)))
        self.last = 0.0

    def _wait(self):
        w = self.last + self.gap - time.time()
        if w > 0:
            time.sleep(w)
        self.last = time.time()

    def _get(self, url, params, raw=False):
        for attempt in range(8):
            self._wait()
            try:
                r = self.s.get(url, params=params, timeout=120)
            except Exception as e:  # 網路斷線
                log(f"連線錯誤 {e}，30 秒後重試")
                time.sleep(30)
                continue
            if r.status_code == 402:
                log("FinMind 回 402：這小時額度用完，等 10 分鐘再試（程式會自己續跑）")
                time.sleep(600)
                continue
            if r.status_code in (401, 403):
                sys.exit(f"FinMind 拒絕（{r.status_code}）：{r.text[:200]}\n"
                         "通常是 token 錯，或會員等級不夠（逐筆要 Backer/Sponsor；整天下載要 Sponsor Pro）。")
            if r.status_code >= 500 or r.status_code == 429:
                log(f"FinMind {r.status_code}，60 秒後重試")
                time.sleep(60)
                continue
            if raw:
                return r
            j = r.json()
            if j.get("status") not in (200, None):
                msg = str(j.get("msg", ""))
                if "level" in msg.lower() or "sponsor" in msg.lower() or "backer" in msg.lower():
                    sys.exit(f"FinMind：{msg}（會員等級不夠）")
                log(f"FinMind 回 {j.get('status')} {msg}，60 秒後重試")
                time.sleep(60)
                continue
            return j
        raise RuntimeError("重試太多次")

    def fetch(self, d, sid):
        import pandas as pd
        j = self._get(FINMIND_URL, {"dataset": "TaiwanStockPriceTick", "data_id": sid,
                                    "start_date": d.isoformat()})
        df = pd.DataFrame(j.get("data", []))
        if df.empty:
            return df
        df = df[df["date"].astype(str).str[:10] == d.isoformat()]
        return normalize_finmind(df)

    def stocks_traded(self, d):
        """當天有成交的上市櫃股票＋ETF（含之後下市的，沒有存活者偏差）。"""
        j = self._get(FINMIND_URL, {"dataset": "TaiwanStockPrice", "start_date": d.isoformat(),
                                    "end_date": d.isoformat()})
        ids = []
        for r in j.get("data", []):
            sid = str(r.get("stock_id", ""))
            if ID_OK.match(sid) and float(r.get("Trading_Volume") or 0) > 0:
                ids.append(sid)
        if not ids and is_recent(d):
            return []                                # 最近的日子查不到＝FinMind 還沒更新，不要退回清單硬抓
        if not ids:
            # 全市場單日查不到時，退回目前上市櫃清單（會漏已下市的）
            if not hasattr(self, "_info"):
                info = self._get(FINMIND_URL, {"dataset": "TaiwanStockInfo"}).get("data", [])
                self._info = sorted({str(r["stock_id"]) for r in info
                                     if r.get("type") in ("twse", "tpex") and ID_OK.match(str(r["stock_id"]))})
                log(f"改用目前上市櫃清單 {len(self._info)} 檔（已下市的不會抓到）")
            ids = self._info
        return sorted(set(ids))

    def fetch_day(self, d):
        """Sponsor Pro：整天全市場一個 parquet。"""
        import io
        import pandas as pd
        r = self._get(FINMIND_STORAGE, {"dataset": "TaiwanStockPriceTick", "date": d.isoformat()}, raw=True)
        ctype = r.headers.get("Content-Type", "")
        body = r.content
        if "json" in ctype:
            j = r.json()
            url = (j.get("data") or {}).get("url") if isinstance(j.get("data"), dict) else j.get("url")
            if not url:
                if not j.get("data"):
                    return pd.DataFrame()
                raise RuntimeError(f"storage_objects 回應看不懂：{str(j)[:300]}")
            body = self.s.get(url, timeout=600).content
        if not body:
            return pd.DataFrame()
        return normalize_finmind(pd.read_parquet(io.BytesIO(body)))


def normalize_finmind(df):
    import pandas as pd
    out = pd.DataFrame({
        "ts": pd.to_datetime(df["date"].astype(str).str[:10] + " " + df["Time"].astype(str), format="mixed"),
        "stock_id": df["stock_id"].astype(str),
        "price": pd.to_numeric(df["deal_price"], errors="coerce"),
        "volume": pd.to_numeric(df["volume"], errors="coerce"),
        "tick_type": pd.to_numeric(df.get("TickType", 0), errors="coerce").fillna(0).astype("int8"),
    })
    return out.sort_values(["stock_id", "ts"], kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------- Shioaji
class Shioaji:
    MIN_GAP = 0.25  # 官方上限：行情類 50 次 / 10 秒

    def __init__(self, cfg):
        try:
            import shioaji as sj
        except ImportError:
            sys.exit("沒裝 shioaji：請執行  pip install shioaji")
        if not cfg["shioaji_api_key"] or not cfg["shioaji_secret_key"]:
            sys.exit("請在 config.json 填 shioaji_api_key / shioaji_secret_key（永豐 API 管理頁申請）。")
        self.sj = sj
        self.api = sj.Shioaji()
        self.api.login(api_key=cfg["shioaji_api_key"], secret_key=cfg["shioaji_secret_key"],
                       fetch_contract=True, contracts_timeout=30000)
        self.last = 0.0
        self.calls = 0

    def check_quota(self):
        """每 50 次看一次剩餘流量；用完就等到隔天 08:00 重置後的收盤後。"""
        try:
            u = self.api.usage()
            remain = getattr(u, "remaining_bytes", None)
            if remain is not None and remain < 5 * 1024 * 1024:
                log(f"Shioaji 今日流量剩 {remain/1e6:.1f} MB，暫停到明天 13:45 後繼續")
                sleep_until(next_day_at(13, 45))
        except Exception:
            pass

    def contract(self, sid):
        c = self.api.Contracts.Stocks[sid]
        if c is None:
            raise KeyError(sid)
        return c

    def fetch(self, d, sid):
        import pandas as pd
        avoid_trading_hours()
        w = self.last + self.MIN_GAP - time.time()
        if w > 0:
            time.sleep(w)
        self.last = time.time()
        self.calls += 1
        if self.calls % 50 == 0:
            self.check_quota()
        try:
            c = self.contract(sid)
        except KeyError:
            log(f"{sid} 不在永豐合約清單（可能已下市），跳過")
            return pd.DataFrame()
        t = self.api.ticks(contract=c, date=d.isoformat())
        df = pd.DataFrame({**t})
        if df.empty or "ts" not in df:
            return pd.DataFrame()
        # Shioaji 的 ts 是台灣時間的 ns 數字（不是 UTC）
        out = pd.DataFrame({
            "ts": pd.to_datetime(df["ts"]),
            "stock_id": sid,
            "price": df["close"].astype(float),
            "volume": df["volume"].astype("int64"),
            "tick_type": df["tick_type"].astype("int8"),
            "bid_price": df.get("bid_price"),
            "bid_volume": df.get("bid_volume"),
            "ask_price": df.get("ask_price"),
            "ask_volume": df.get("ask_volume"),
        })
        out = out[out["ts"].dt.date == d]
        return out.reset_index(drop=True)

    def close(self):
        try:
            self.api.logout()
        except Exception:
            pass


def next_day_at(h, m):
    t = dt.datetime.now() + dt.timedelta(days=1)
    return t.replace(hour=h, minute=m, second=0, microsecond=0)


def sleep_until(t):
    while dt.datetime.now() < t:
        time.sleep(min(600, max(1, (t - dt.datetime.now()).total_seconds())))


def avoid_trading_hours():
    """永豐規定盤中大量查歷史會被停權：平日 08:30–13:45 自動暫停。"""
    now = dt.datetime.now()
    if now.weekday() < 5 and dt.time(8, 30) <= now.time() < dt.time(13, 45):
        resume = now.replace(hour=13, minute=45, second=0, microsecond=0)
        log(f"盤中不查歷史資料（永豐規定），暫停到 {resume:%H:%M}")
        sleep_until(resume)


# ---------------------------------------------------------------- 全部股票
def merge_day(d):
    """一天全部抓完後，把一檔一個檔併成 data/ticks_day/<日>.parquet，避免幾百萬個小檔。"""
    import pandas as pd
    folder = DATA / "ticks" / f"{d:%Y%m%d}"
    files = sorted(folder.glob("*.parquet")) if folder.exists() else []
    if not files:
        return
    parts = [pd.read_parquet(f) for f in files]
    target = out_path(d, None)
    if target.exists():
        old = pd.read_parquet(target)
        new_ids = {f.stem for f in files}
        parts.insert(0, old[~old["stock_id"].isin(new_ids)])
    df = pd.concat(parts, ignore_index=True).sort_values(["stock_id", "ts"], kind="stable")
    save(df, target)
    for f in files:
        f.unlink()
    try:
        folder.rmdir()
    except OSError:
        pass


def run_all_days(client, days, done):
    log(f"全部股票模式：{len(days)} 個交易日，從最新的日子往回抓；每天約 1,900～2,200 檔＋1 次清單")
    log(f"以每小時 {3600/client.gap:.0f} 次估算，一天約 {2100*client.gap/60:.0f} 分鐘，全部約 {len(days)*2100*client.gap/3600:.0f} 小時")
    t0 = time.time()
    try:
        for n, d in enumerate(days, 1):
            ids = client.stocks_traded(d)
            if not ids:
                log(f"{d} 拿不到當天股票清單（可能休市或還沒更新），跳過")
                continue
            todo = [s for s in ids if ("finmind", d.isoformat(), s) not in done]
            fail, rows, empty = 0, 0, 0
            for i, sid in enumerate(todo, 1):
                try:
                    df = client.fetch(d, sid)
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    log(f"{d} {sid} 失敗：{e}（下次重抓）")
                    fail += 1
                    time.sleep(5)
                    continue
                if df.empty and is_recent(d):
                    empty += 1                       # 當天有成交卻沒有逐筆＝還沒更新，不記完成
                    fail += 1
                    continue
                if not df.empty:
                    save(df, out_path(d, sid))
                    rows += len(df)
                mark_done("finmind", d, sid, len(df))
                done.add(("finmind", d.isoformat(), sid))
                if i % 200 == 0:
                    log(f"  {d} {i}/{len(todo)} 檔")
            if empty:
                log(f"{d} 有 {empty} 檔 FinMind 還沒有逐筆（可能還沒更新），下次再抓")
            if fail == 0:
                merge_day(d)
                mark_done("finmind", d, ALL, rows)
            el = time.time() - t0
            log(f"[第 {n}/{len(days)} 天] {d} {len(ids)} 檔（這次抓 {len(todo)}）{rows:,} 筆，失敗 {fail}｜"
                f"剩約 {el/n*(len(days)-n)/3600:.1f} 小時")
    except KeyboardInterrupt:
        log("手動中斷。已抓的都存好了，下次執行會從斷點接著抓。")
        return False
    log("完成。")
    return True


# ---------------------------------------------------------------- 主程式
def main():
    ap = argparse.ArgumentParser(description="撈台股歷史逐筆成交存 Parquet")
    ap.add_argument("--source", choices=["finmind", "finmind_day", "shioaji"])
    ap.add_argument("--stocks", help="逗號分隔，如 2330,2317")
    ap.add_argument("--stocks-file", dest="stocks_file", help="一行一檔代號的文字檔")
    ap.add_argument("--events", dest="events_file", help="訊號清單 csv（stock_id,date）")
    ap.add_argument("--shift", type=int, help="events 往後幾個交易日（1＝T+1）")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--dry-run", action="store_true", help="只算要打幾次 API，不抓")
    args = ap.parse_args()

    cfg = load_config(args)
    src = cfg["source"]
    if src not in SOURCE_FIRST_DAY:
        sys.exit(f"source 只能是 {list(SOURCE_FIRST_DAY)}")
    DATA.mkdir(parents=True, exist_ok=True)

    jobs = build_jobs(cfg)
    recheck = not RECHECK_MARK.exists() and DONE.exists()
    done = load_done(recheck_empty=recheck)
    if recheck:
        log("第一次用新版：之前記成「整天 0 筆」的日子重查一次")
    # 已經有檔案也算完成（例如換電腦複製過來）
    todo = [(d, s) for d, s in jobs
            if (src, d.isoformat(), s or "ALL") not in done
            and (s is None or ("finmind_day", d.isoformat(), "ALL") not in done)
            and (s == ALL or not out_path(d, s).exists())]
    log(f"來源 {src}：共 {len(jobs)} 筆工作，已完成 {len(jobs)-len(todo)}，這次要抓 {len(todo)}")
    if src.startswith("finmind"):
        per_h = float(cfg.get("finmind_per_hour", 5800))
        n = len(todo) * 2100 if any(x == ALL for _, x in todo) else len(todo)
        log(f"以每小時 {per_h:.0f} 次估算約 {n/per_h:.1f} 小時")
    else:
        log(f"Shioaji 每秒最多 4 次，估算至少 {len(todo)*0.25/3600:.1f} 小時（另受每日流量上限，盤中自動暫停）")
    if args.dry_run or not todo:
        if not args.dry_run and recheck:
            RECHECK_MARK.write_text("1")
        return

    client = FinMind(cfg) if src.startswith("finmind") else Shioaji(cfg)
    if any(s == ALL for _, s in todo):
        if src != "finmind":
            sys.exit("stocks = ALL 目前只支援 source = finmind（Sponsor Pro 請用 finmind_day）。")
        finished = run_all_days(client, [d for d, _ in todo], done)
        if recheck and finished:
            RECHECK_MARK.write_text("1")
        return
    ref_rows = day_rows(src)
    t0, n_rows, stopped = time.time(), 0, False
    try:
        for i, (d, sid) in enumerate(todo, 1):
            try:
                df = client.fetch_day(d) if src == "finmind_day" else client.fetch(d, sid)
            except KeyboardInterrupt:
                raise
            except Exception as e:
                log(f"{d} {sid or '全市場'} 失敗：{e}（不記完成，下次重抓）")
                time.sleep(5)
                continue
            try:
                if sid is None:
                    check_day(src, d, len(df), ref_rows)
                elif df.empty and is_recent(d):
                    raise NotReady("0 筆")
            except NotReady as e:
                log(f"{d} {sid or '全市場'} FinMind 這天還沒好（{e}），先不記完成，下次再抓")
                continue
            if sid is None and len(df):
                ref_rows[d.isoformat()] = len(df)
            if not df.empty:
                save(df, out_path(d, sid))
                n_rows += len(df)
            mark_done(src, d, sid, len(df))
            if i % 20 == 0 or i == len(todo) or src == "finmind_day":
                el = time.time() - t0
                eta = el / i * (len(todo) - i)
                log(f"[{i}/{len(todo)}] {d} {sid or '全市場'} {len(df)} 筆｜累計 {n_rows:,} 筆｜剩約 {eta/60:.0f} 分")
    except KeyboardInterrupt:
        stopped = True
        log("手動中斷。已抓的都存好了，下次執行會從斷點接著抓。")
    finally:
        if hasattr(client, "close"):
            client.close()
    if recheck and not stopped:
        RECHECK_MARK.write_text("1")
    log("完成。")


if __name__ == "__main__":
    main()
