# -*- coding: utf-8 -*-
"""潮汐：回補／每日更新 券商分點買賣（FinMind TaiwanStockTradingDailyReport），每天存一個 Parquet。

兩種抓法（config.json 的 "mode"）：
  auto      先用 Sponsor Pro 整天下載；會員等級不夠（降回 Sponsor）就自動改成逐檔抓。預設。
  pro       只用 Sponsor Pro 整天下載（storage_objects，一天一次就是全市場）。
  sponsor   逐檔抓（一檔一天一次，全市場一天約 2,000 次；Sponsor 6,000 次/時 → 一天約 20 分鐘）。

存放：
  data/detail/<YYYYMMDD>.parquet   分價明細：stock_id, broker_id, broker, price, buy, sell（股）
  data/agg/<YYYYMMDD>.parquet      每檔×每分點合計：buy, sell, net（股）、buy_amt, sell_amt（元）、buy_avg, sell_avg
  data/done.csv                    已完成的日子（續傳用）

用法：
  python fetch_broker.py                          讀 config.json，從 start 抓到最近一個交易日（缺的才抓）
  python fetch_broker.py --start 2021-01-01       改起始日
  python fetch_broker.py --redo 2022-04-20,2023-01-11   FinMind 修正過的日子強制重抓
  python fetch_broker.py --dry-run                只算要抓幾天
"""
import argparse
import csv
import datetime as dt
import io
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
API = "https://api.finmindtrade.com/api/v4"
DATASET = "TaiwanStockTradingDailyReport"

DEFAULT_CONFIG = {
    "finmind_token": "",
    "mode": "auto",
    "finmind_per_hour": 5800,
    "start": "2023-01-01",
    "end": "",
    "keep_detail": True,
}

# 普通股 4 碼、ETF 00 開頭（含 A/B/L/R/U 等字尾）、REIT 01xxxT；排除權證
ID_OK = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?|01\d{3}T)$")
ROW_GROUP = 20000
# FinMind 每天 18:00 更新分點
READY_HOUR = 18
READY_MIN = 30


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class NeedPro(Exception):
    """storage_objects 被拒：會員等級不是 Sponsor Pro。"""


class NoData(Exception):
    """FinMind 這天沒有檔案（還沒更新或缺資料）。"""


class Partial(Exception):
    """FinMind 這天的檔只有部分股票（例如上櫃還沒好）。"""


RECENT_DAYS = 7          # 這幾天內的日子，資料不完整就不算抓過，晚點再抓
MIN_RATIO = 0.9          # 股票數 < 前幾天中位數 × 這個比例 → 視為不完整
RETRY_ROUNDS = 4         # 最新幾天沒好時，同一次執行內再試幾輪
RETRY_WAIT = 15 * 60     # 每輪間隔（秒）


# ---------------------------------------------------------------- 設定
def load_config(args):
    if not CONFIG.exists() and os.environ.get("FINMIND_TOKEN"):
        # 由 daily/run_all.py 叫起來：token 從環境變數來，其他用預設值
        CONFIG.write_text(json.dumps({**DEFAULT_CONFIG, "finmind_token": ""}, ensure_ascii=False, indent=2), encoding="utf-8")
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已建立 {CONFIG}，請貼上 FinMind token 後存檔，再執行一次。")
        if os.name == "nt":
            os.system(f'notepad "{CONFIG}"')
        sys.exit(0)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(json.loads(CONFIG.read_text(encoding="utf-8-sig")))
    for k in ("mode", "start", "end"):
        v = getattr(args, k, None)
        if v:
            cfg[k] = v
    cfg["finmind_token"] = os.environ.get("FINMIND_TOKEN", cfg["finmind_token"]).strip()
    if not cfg["finmind_token"]:
        sys.exit("請在 config.json 填 finmind_token（FinMind 網站 → 會員中心 → API token）。")
    if cfg["mode"] not in ("auto", "pro", "sponsor"):
        sys.exit('mode 只能是 "auto"、"pro"、"sponsor"')
    return cfg


def parse_date(s):
    s = str(s).strip().replace("/", "-")[:10]
    if len(s) == 8 and s.isdigit():
        return dt.datetime.strptime(s, "%Y%m%d").date()
    y, m, d = s.split("-")
    return dt.date(int(y), int(m), int(d))


def last_ready_day():
    now = dt.datetime.now()
    if now.time() >= dt.time(READY_HOUR, READY_MIN):
        return now.date()
    return now.date() - dt.timedelta(days=1)


# ---------------------------------------------------------------- FinMind
class FinMind:
    def __init__(self, cfg):
        import requests
        self.requests = requests
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {cfg['finmind_token']}"
        self.gap = 3600.0 / max(1, float(cfg.get("finmind_per_hour", 5800)))
        self.last = 0.0
        self.calls = 0

    def _wait(self):
        w = self.last + self.gap - time.time()
        if w > 0:
            time.sleep(w)
        self.last = time.time()
        self.calls += 1

    def _quota_or_retry(self, r, attempt):
        """處理共通錯誤；回傳 True 表示要重試。"""
        if r.status_code == 402:
            log("FinMind 回 402：這小時額度用完，等 10 分鐘再試（程式會自己續跑）")
            time.sleep(600)
            return True
        if r.status_code in (429,) or r.status_code >= 500:
            w = min(300, 30 * (attempt + 1))
            log(f"FinMind {r.status_code}，{w} 秒後重試")
            time.sleep(w)
            return True
        return False

    def get_json(self, path, params):
        for attempt in range(10):
            self._wait()
            try:
                r = self.s.get(f"{API}/{path}", params=params, timeout=120)
            except self.requests.RequestException as e:
                log(f"連線錯誤 {e}，30 秒後重試")
                time.sleep(30)
                continue
            if self._quota_or_retry(r, attempt):
                continue
            if r.status_code in (401, 403):
                sys.exit(f"FinMind 拒絕（{r.status_code}）：{r.text[:200]}\n通常是 token 錯或會員等級不夠（分點要 Sponsor 以上）。")
            try:
                j = r.json()
            except ValueError:
                log(f"FinMind 回應不是 JSON（{r.status_code}）：{r.text[:120]}，60 秒後重試")
                time.sleep(60)
                continue
            if j.get("status") not in (200, None):
                msg = str(j.get("msg", ""))
                if any(k in msg.lower() for k in ("level", "sponsor", "backer", "permission")):
                    sys.exit(f"FinMind：{msg}（會員等級不夠）")
                log(f"FinMind 回 {j.get('status')} {msg}，60 秒後重試")
                time.sleep(60)
                continue
            return j
        raise RuntimeError("重試太多次")

    # ---- 交易日
    def trading_days(self, start, end):
        cache = DATA / "trading_days.txt"
        days = set()
        if cache.exists():
            days = {parse_date(x) for x in cache.read_text().split()}
        if not days or max(days) < end:
            try:
                j = self.get_json("data", {"dataset": "TaiwanStockTradingDate", "start_date": "2018-01-01"})
                got = {parse_date(x["date"]) for x in j.get("data", [])}
                if got:
                    days |= got
                    cache.write_text("\n".join(sorted(d.isoformat() for d in days)))
            except Exception as e:  # noqa
                log(f"拿不到交易日清單（{e}），改用平日；假日會記成沒資料。")
        if not days:
            days = {start + dt.timedelta(n) for n in range((end - start).days + 1)}
            days = {d for d in days if d.weekday() < 5}
        return sorted(d for d in days if start <= d <= end)

    # ---- Sponsor Pro：整天全市場
    def fetch_day_pro(self, d):
        import pandas as pd
        params = {"dataset": DATASET, "date": d.isoformat()}
        for attempt in range(10):
            self._wait()
            try:
                r = self.s.get(f"{API}/storage_objects", params=params, timeout=120, allow_redirects=False)
            except self.requests.RequestException as e:
                log(f"連線錯誤 {e}，30 秒後重試")
                time.sleep(30)
                continue
            if r.status_code == 200 and "json" not in r.headers.get("Content-Type", ""):
                body = r.content
            elif r.status_code in (301, 302, 303, 307, 308):
                body = self._download(r.headers["Location"])
                if body is None:
                    continue
            else:
                if self._quota_or_retry(r, attempt):
                    continue
                text = r.text[:300]
                low = text.lower()
                if r.status_code in (401, 403) or any(k in low for k in ("level", "sponsorpro", "sponsor pro", "permission")):
                    raise NeedPro(f"{r.status_code} {text}")
                if r.status_code in (400, 404) or "not found" in low or "no data" in low:
                    raise NoData(f"{r.status_code} {text}")
                raise RuntimeError(f"storage_objects 回 {r.status_code}：{text}")
            if not body:
                raise NoData("空檔")
            return pd.read_parquet(io.BytesIO(body))
        raise RuntimeError("重試太多次")

    def _download(self, url):
        # 簽章網址約 3 分鐘失效，不能帶 Authorization
        try:
            with self.requests.get(url, timeout=600) as r:
                if r.status_code == 200:
                    return r.content
                log(f"下載檔案回 {r.status_code}，重拿網址再試")
        except self.requests.RequestException as e:
            log(f"下載中斷 {e}，重拿網址再試")
        time.sleep(5)
        return None

    # ---- Sponsor：逐檔
    def stocks_traded(self, d):
        """當天有成交的上市櫃股票＋ETF（含之後下市的）。"""
        j = self.get_json("data", {"dataset": "TaiwanStockPrice", "start_date": d.isoformat(),
                                   "end_date": d.isoformat()})
        ids = {str(r.get("stock_id", "")) for r in j.get("data", [])
               if ID_OK.match(str(r.get("stock_id", ""))) and float(r.get("Trading_Volume") or 0) > 0}
        if not ids:
            if not hasattr(self, "_info"):
                info = self.get_json("data", {"dataset": "TaiwanStockInfo"}).get("data", [])
                self._info = {str(r["stock_id"]) for r in info
                              if r.get("type") in ("twse", "tpex") and ID_OK.match(str(r["stock_id"]))}
                log(f"全市場單日行情查不到，改用目前上市櫃清單 {len(self._info)} 檔（已下市的會漏）")
            ids = self._info
        return sorted(ids)

    def fetch_stock(self, d, sid):
        import pandas as pd
        j = self.get_json("taiwan_stock_trading_daily_report", {"data_id": sid, "date": d.isoformat()})
        return pd.DataFrame(j.get("data", []))


# ---------------------------------------------------------------- 整理與存檔
def normalize(df):
    import pandas as pd
    if df.empty:
        return pd.DataFrame(columns=["stock_id", "broker_id", "broker", "price", "buy", "sell"])
    out = pd.DataFrame({
        "stock_id": df["stock_id"].astype(str),
        "broker_id": df["securities_trader_id"].astype(str),
        "broker": df["securities_trader"].astype(str),
        "price": pd.to_numeric(df["price"], errors="coerce"),
        "buy": pd.to_numeric(df["buy"], errors="coerce").fillna(0).astype("int64"),
        "sell": pd.to_numeric(df["sell"], errors="coerce").fillna(0).astype("int64"),
    })
    out = out[(out["buy"] > 0) | (out["sell"] > 0)]
    return out.sort_values(["stock_id", "broker_id", "price"], kind="stable").reset_index(drop=True)


def aggregate(det):
    import numpy as np
    import pandas as pd
    if det.empty:
        return pd.DataFrame(columns=["stock_id", "broker_id", "broker", "buy", "sell", "net",
                                     "buy_amt", "sell_amt", "buy_avg", "sell_avg"])
    x = det.assign(buy_amt=det["price"] * det["buy"], sell_amt=det["price"] * det["sell"])
    g = x.groupby(["stock_id", "broker_id"], sort=True).agg(
        broker=("broker", "last"), buy=("buy", "sum"), sell=("sell", "sum"),
        buy_amt=("buy_amt", "sum"), sell_amt=("sell_amt", "sum")).reset_index()
    g["net"] = g["buy"] - g["sell"]
    g["buy_avg"] = (g["buy_amt"] / g["buy"].replace(0, np.nan)).round(4)
    g["sell_avg"] = (g["sell_amt"] / g["sell"].replace(0, np.nan)).round(4)
    g["buy_amt"] = g["buy_amt"].round().astype("int64")
    g["sell_amt"] = g["sell_amt"].round().astype("int64")
    return g[["stock_id", "broker_id", "broker", "buy", "sell", "net", "buy_amt", "sell_amt", "buy_avg", "sell_avg"]]


def save(df, path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp, compression="zstd",
                   row_group_size=ROW_GROUP)  # 小 row group＋依代號排序 → 查單一檔只讀一小段
    os.replace(tmp, path)


def detail_path(d):
    return DATA / "detail" / f"{d:%Y%m%d}.parquet"


def agg_path(d):
    return DATA / "agg" / f"{d:%Y%m%d}.parquet"


def load_done():
    done = {}
    if DONE.exists():
        for row in csv.DictReader(DONE.open(encoding="utf-8")):
            done[row["date"]] = row
    return done


def mark_done(d, how, det, agg):
    new = not DONE.exists()
    with DONE.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "how", "stocks", "rows", "fetched_at"])
        w.writerow([d.isoformat(), how, agg["stock_id"].nunique() if len(agg) else 0, len(det),
                    dt.datetime.now().isoformat(timespec="seconds")])


def expected_stocks(d, done):
    """前後最近 10 個已完成日子的股票數中位數。"""
    rows = [(abs((parse_date(k) - d).days), int(v.get("stocks") or 0)) for k, v in done.items()
            if k != d.isoformat() and str(v.get("stocks", "")).isdigit()]
    rows = sorted(rows)[:10]
    vals = sorted(n for _, n in rows if n > 0)
    return vals[len(vals) // 2] if vals else 0


def store_day(d, raw, how, keep_detail, done):
    det = normalize(raw)
    agg = aggregate(det)
    n, ref = (agg["stock_id"].nunique() if len(agg) else 0), expected_stocks(d, done)
    if ref and n < ref * MIN_RATIO:
        msg = f"只有 {n} 檔（平常約 {ref} 檔）"
        if (dt.date.today() - d).days <= RECENT_DAYS:
            raise Partial(msg)
        log(f"  {d} {msg}，是舊日子就先收下（FinMind 已知缺漏，可之後 --redo）")
    if keep_detail:
        save(det, detail_path(d))
    save(agg, agg_path(d))
    mark_done(d, how, det, agg)
    done[d.isoformat()] = {"date": d.isoformat(), "stocks": str(n)}
    return det, agg


# ---------------------------------------------------------------- 逐檔（Sponsor）
def fetch_day_sponsor(fm, d):
    """一檔一檔抓，暫存在 data/_partial/<日>/，抓完整天才合併（中斷可續）。"""
    import pandas as pd
    part = DATA / "_partial" / f"{d:%Y%m%d}"
    part.mkdir(parents=True, exist_ok=True)
    ids = fm.stocks_traded(d)
    have = {p.stem for p in part.glob("*.parquet")}
    todo = [s for s in ids if s not in have]
    log(f"  {d} 逐檔：{len(ids)} 檔，已有 {len(have)}，要抓 {len(todo)}（約 {len(todo)*fm.gap/60:.0f} 分鐘）")
    fail = 0
    for i, sid in enumerate(todo, 1):
        try:
            df = fm.fetch_stock(d, sid)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log(f"  {d} {sid} 失敗：{e}（下次重抓）")
            fail += 1
            continue
        save(df if not df.empty else pd.DataFrame({"stock_id": pd.Series([], dtype=str)}), part / f"{sid}.parquet")
        if i % 200 == 0:
            log(f"  {d} {i}/{len(todo)} 檔")
    if fail:
        raise RuntimeError(f"{fail} 檔失敗")
    parts = [pd.read_parquet(p) for p in sorted(part.glob("*.parquet"))]
    parts = [p for p in parts if len(p)]
    raw = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    return raw, part


def cleanup(part):
    for p in part.glob("*"):
        p.unlink()
    try:
        part.rmdir()
    except OSError:
        pass


def reindex():
    import pyarrow.parquet as pq
    files = sorted((DATA / "agg").glob("*.parquet")) + sorted((DATA / "detail").glob("*.parquet"))
    n = 0
    for i, f in enumerate(files, 1):
        meta = pq.ParquetFile(f).metadata
        if meta.num_row_groups > 1 or meta.num_rows <= ROW_GROUP:
            continue
        save(pq.read_table(f).to_pandas(), f)
        n += 1
        if i % 100 == 0:
            log(f"  {i}/{len(files)}")
    log(f"重寫 {n} 個檔")


# ---------------------------------------------------------------- 主程式
def main():
    ap = argparse.ArgumentParser(description="回補／每日更新 券商分點（FinMind）")
    ap.add_argument("--mode", choices=["auto", "pro", "sponsor"])
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--redo", help="強制重抓這些日子，逗號分隔，如 2022-04-20,2023-01-11")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reindex", action="store_true", help="把舊檔重寫成小 row group（查單檔變快），不打 API")
    args = ap.parse_args()
    if args.reindex:
        reindex()
        return
    cfg = load_config(args)
    DATA.mkdir(parents=True, exist_ok=True)

    fm = FinMind(cfg)
    start = parse_date(cfg["start"])
    end = min(parse_date(cfg["end"]), last_ready_day()) if cfg.get("end") else last_ready_day()
    days = fm.trading_days(start, end)
    done = load_done()
    redo = {parse_date(x) for x in (args.redo or "").replace("，", ",").split(",") if x.strip()}
    if redo:
        days = sorted(set(days) | redo)
    todo = [d for d in days if d in redo or (d.isoformat() not in done and not agg_path(d).exists())]
    # 新的日子先抓（每日更新先到），再往回補歷史
    todo.sort(reverse=True)
    log(f"{start}～{end} 共 {len(days)} 個交易日，已有 {len(days)-len(todo)}，這次要抓 {len(todo)} 天（模式 {cfg['mode']}）")
    if args.dry_run or not todo:
        if not todo:
            log("都是最新的。")
        return

    mode = cfg["mode"]
    keep = bool(cfg.get("keep_detail", True))
    t0, n_ok, n_fail = time.time(), 0, []
    try:
        for i, d in enumerate(todo, 1):
            how, part = mode, None
            try:
                if mode in ("auto", "pro"):
                    try:
                        raw = fm.fetch_day_pro(d)
                        how = "pro"
                    except NeedPro as e:
                        if mode == "pro":
                            sys.exit(f"Sponsor Pro 整天下載被拒：{e}\n已降回 Sponsor 的話，把 config.json 的 mode 改成 \"auto\" 或 \"sponsor\"。")
                        log(f"整天下載被拒（{str(e)[:80]}）→ 改成逐檔抓（Sponsor）")
                        mode = "sponsor"
                if mode == "sponsor":
                    raw, part = fetch_day_sponsor(fm, d)
                    how = "sponsor"
                det, agg = store_day(d, raw, how, keep, done)
                if part is not None:
                    cleanup(part)
                n_ok += 1
                el = time.time() - t0
                log(f"[{i}/{len(todo)}] {d} {agg['stock_id'].nunique() if len(agg) else 0} 檔、"
                    f"{len(det):,} 筆（{how}）｜剩約 {el/i*(len(todo)-i)/60:.0f} 分")
            except (NoData, Partial) as e:
                log(f"[{i}/{len(todo)}] {d} FinMind 這天還沒好（{str(e)[:80]}），先不記完成")
                n_fail.append(d)
            except KeyboardInterrupt:
                raise
            except Exception as e:
                log(f"[{i}/{len(todo)}] {d} 失敗：{e}（下次再試）")
                n_fail.append(d)
                time.sleep(5)
        # 最近幾天還沒好（FinMind 晚更新或只更新一半）：同一次執行內等一下再試
        for rnd in range(1, RETRY_ROUNDS + 1):
            recent = [d for d in n_fail if (dt.date.today() - d).days <= RECENT_DAYS and mode != "sponsor"]
            if not recent:
                break
            log(f"最近 {len(recent)} 天還沒好，{RETRY_WAIT//60} 分鐘後再試（第 {rnd}/{RETRY_ROUNDS} 輪）")
            time.sleep(RETRY_WAIT)
            for d in recent:
                try:
                    det, agg = store_day(d, fm.fetch_day_pro(d), "pro", keep, done)
                    n_fail.remove(d)
                    n_ok += 1
                    log(f"  {d} 補到了：{agg['stock_id'].nunique()} 檔、{len(det):,} 筆")
                except (NoData, Partial) as e:
                    log(f"  {d} 還沒好（{str(e)[:80]}）")
                except Exception as e:  # noqa
                    log(f"  {d} 失敗：{e}")
    except KeyboardInterrupt:
        log("手動中斷。已抓的都存好了，下次執行會接著抓。")
    log(f"完成 {n_ok} 天，失敗 {len(n_fail)} 天，打了 {fm.calls} 次 API。")
    if n_fail:
        log("失敗的日子：" + ", ".join(d.isoformat() for d in sorted(n_fail)[:30]) + (" …" if len(n_fail) > 30 else ""))


if __name__ == "__main__":
    main()
