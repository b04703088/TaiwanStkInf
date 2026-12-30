r"""潮汐盤中行情偵測（在自己電腦上跑）

資料來源（config.json 的 source）：
  finmind（預設）  FinMind 即時快照 taiwan_stock_tick_snapshot。Sponsor Pro 每秒更新、Sponsor 每 10 秒。
                   token 放 config.json 的 finmind_token，或環境變數 FINMIND_TOKEN，
                   或桌面\tide\settings.json（每日資料總控那份）。
  mis              證交所 MIS（約 5 秒一筆快照，不用 token）。FinMind 連不上時會自動改用 MIS。
ETF 預估淨值 FinMind 沒有，照舊問證交所 MIS（30 秒一次）。
只用 Python 內建套件，不用 pip install。

偵測：
  急拉／急殺   N 分鐘內從低點漲（或從高點跌）超過 X%
  爆量         N 分鐘成交量 >= 平常同樣分鐘數的 k 倍；或今日累積量剛超過近5日均量 x 倍
  漲停         鎖住、打開、再鎖回（附委買張數）
  跌停打開
  族群同步     同一產業鏈族群 10 分鐘內有 3 檔以上急拉（或急殺）
  自選股       watchlist.txt 裡的股票不套成交值濾網、門檻打折
  投信 TWAP    twap_list.txt 裡的股票（例如 00919 納入／剔除）：
               同步大單  同一秒前後好幾檔一起出大單
               TWAP 規律單  同一個張數、約固定秒數（例如每 30 秒）重複成交
               投信開始 TWAP  好幾檔在 10 分鐘內都出現規律單
               （要 Sponsor Pro 每秒快照才抓得準；Sponsor 10 秒一次會漏）

輸出：桌面 App 視窗（ui.html，http://127.0.0.1:8520）、logs/YYYYMMDD.csv、Telegram（選用）。
      twap_list 的股票每秒報價另存 logs/tape_YYYYMMDD.csv，之後可拿來回測。

用法：python monitor.py            （盤中一直跑，收盤自動結束）
      python monitor.py --test     （不管時間，跑兩輪就結束，測試連線用；--rounds=N 改輪數）
      python monitor.py --source=mis   （這次改用 MIS）
      python monitor.py --no-window    （不自動開視窗，自己開 http://127.0.0.1:8520）
      python monitor.py --check        （只檢查 FinMind token、方案、即時快照，印出 2330 原始欄位）
"""
import concurrent.futures
import csv
import datetime as dt
import glob
import io
import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict, deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import twap  # noqa: E402
import ui  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
LOGS = os.path.join(HERE, "logs")
RAW = "https://raw.githubusercontent.com/b04703088/TaiwanStkInf/main/"
MIS = "https://mis.twse.com.tw/stock/"
TZ = dt.timezone(dt.timedelta(hours=8))

DEFAULT_CONFIG = {
    "source": "finmind",        # finmind 或 mis
    "finmind_token": "",        # 空白就用環境變數 FINMIND_TOKEN 或 桌面\\tide\\settings.json
    "fm_fast_sec": 1,           # 自選＋twap_list（最多 50 檔）多久問一次（Pro 每秒更新；Sponsor 會自動改 10）
    "fm_full_sec": 5,           # 近5日均成交值 >= liq_min_yi 的股票多久掃一輪
    "scan_all": True,           # 其餘全市場（上市櫃普通股）也掃，速度依每小時上限自動調慢
    "fm_slow_sec": 30,          # 全市場那層幾秒一輪（不夠用會自動放慢，慢過 2 分鐘就先不掃）
    "fm_parallel": 4,           # 同時送幾個請求（一輪掃得快、各檔時間比較一致）
    "fm_batch": 50,             # 每次請求幾檔（FinMind 2027-02-01 起上限 50）
    "fm_max_per_hour": 23000,   # 每小時請求上限保護（開程式會用 FinMind 回報的實際上限 ×0.9 再壓一次；Sponsor 會自動改 5,500）
    "twap_scan_n": 250,         # 每秒掃、做 TWAP 偵測的股票數：twap_list＋自選，不夠用成交值最大的補滿（50 的倍數，每 50 檔每小時 3,600 次）
    "merge_main_tier": True,    # True：每秒層以外的股票（含 >=1 億）併成一層、用剩下額度輪流掃（約 35 秒）；False：>=1 億另外每 5 秒
    "twap_push_unlisted": False,  # 名單外股票的 TWAP 規律單要不要推手機（畫面照常顯示）
    "liq_min_yi": 1,            # 近5日均成交值門檻（億）：以上每 5 秒掃；以下的歸「全市場」慢掃（scan_all 關掉就不掃）
    "telegram_min_yi": 0.5,     # 近5日均成交值低於幾億的股票不推 Telegram（自選、投信類照推）
    "batch_size": 80,           # 每次向 MIS 問幾檔
    "request_gap_sec": 2.0,     # 兩次請求間隔（太快會被 MIS 暫時封鎖）
    "surge_minutes": 5,         # 急拉急殺看幾分鐘
    "surge_pct": 2.5,           # 急拉急殺門檻 %
    "vol_minutes": 5,           # 爆量看幾分鐘
    "vol_mult": 4,              # N 分鐘量 >= 平常的幾倍
    "vol_min_lots": 0,          # N 分鐘量至少幾張（0＝不限，千元股量少也要能報）
    "vol_min_wan": 1000,        # N 分鐘成交金額至少幾萬元（用金額不用張數：千元股 10 張就到，冷門股 1 張不會報）
    "vol_skip_open_min": 5,     # 開盤前幾分鐘量本來就大，不報 N 分鐘爆量
    "day_vol_mult": 1.5,        # 今日累積量 >= 近5日均量幾倍（觸發一次）
    "group_alerts": False,      # 族群同步急拉／急殺警示（先關掉，看「族群漲跌」分頁）
    "group_window_min": 10,     # 族群同步：幾分鐘內
    "group_min_count": 3,       # 族群同步：幾檔以上
    "watch_factor": 0.6,        # 自選股門檻打幾折
    "cooldown_min": 15,         # 同一檔同一種警示多久內不重複
    "etf_premium_pct": 1.0,     # ETF 折溢價 |%| 超過多少就警示
    "etf_liq_min_yi": 0.1,      # ETF 警示只看近5日均成交值 >= 幾億（畫面的 ETF 表另外可切換）
    "etf_every_sec": 15,        # ETF 預估淨值多久問一次
    "auction_pct": 1.5,         # 尾盤利差：試撮價對 13:25 前最後成交價 |%| 超過多少列進名單（畫面可改）
    "auction_mis_min_yi": 0.3,  # 收盤競價期間另外向證交所 MIS 問試撮價的股票：近5日均成交值 >= 幾億
    "auction_delay_pct": 3.5,   # 試撮偏離 13:25 前成交 ≥ 幾 % 標「可能延緩收盤」（證交所延緩收盤約 3.5%，延到約 13:33）
    "etf_create_bp": 40,        # 估申購：溢價 >= 幾 bp 時的成交量算「可能申購」
    "etf_redeem_bp": 60,        # 估贖回：折價 >= 幾 bp 時的成交量算「可能贖回」
    "etf_unit_size": 500000,    # 一組幾個受益權單位（股）
    "twap_min_lots": 1,         # TWAP 規律單：每筆至少幾張（Leo 2026-12-14：1 張以上的定時單都算）
    "twap_window_min": 10,      # 看最近幾分鐘
    "twap_min_hits": 6,         # 同一組至少連續幾筆（中間可漏 1 筆）
    "twap_gap_range": [10, 90], # 間隔秒數範圍
    "twap_tol_sec": 1.5,          # 每筆時間誤差容許幾秒
    "twap_max_chance": 1e-6,    # 偶然湊成規律的機率上限（同張數散單越多越嚴）
    "twap_end": "13:25",        # 推估全天張數：做到幾點（13:25 起是收盤競價）
    "twap_basket_min": 3,       # 幾檔出現規律單就報「投信開始 TWAP」
    "big_min_lots": 100,        # 同步大單：一秒內至少幾張（還要是 ETF 方向：納入外盤、剔除內盤）
    "big_pct_avg_vol": 0.5,     # 而且 >= 近5日均量的幾 %
    "sync_sec": 1,              # 前後幾秒內算同步
    "sync_min": 3,              # 幾檔以上同步才報
    "beep": True,               # 畫面沒開時用電腦嗶聲（畫面開著由畫面自己出聲）
    "ui_port": 8520,            # 本機畫面 http://127.0.0.1:8520
    "open_window": True,        # 開程式自動開畫面（Edge／Chrome App 視窗）
    "twap_discount": False,     # TWAP 估全天剩餘張數要不要用過去實現率打折（Leo 12/17：預設完全不停、不打折）
    "fut_every_sec": 20,        # 個股期價差：幾秒向期交所 MIS 問一次（太頻繁會被擋）
    "fut_alert_pct": 2.0,       # 近月期現價差 ±幾 % 發警示（0＝不發）
    "fut_alert_min_vol": 100,   # 期貨今天至少成交幾口才發警示
    "fut_fresh_sec": 60,        # 期貨最後成交超過幾秒算「舊價」：改用買賣中價、不算盤中極值、不發警示
    "ntfy_topic": "",           # 選用：手機 ntfy App 訂閱的頻道名（ntfy.bat 會產生）
    "ntfy_server": "https://ntfy.sh",
    "ntfy_every_sec": 120,      # 手機推播最快幾秒一則（期間的警示合併成一則；ntfy.sh 免費每天約 250 則，太密會被 429 擋）
    "telegram_token": "",       # 選用：Telegram bot token
    "telegram_chat_id": "",     # 選用：你的 chat id
    "telegram_types": ["急拉", "急殺", "漲停打開", "鎖漲停", "再鎖回", "跌停打開", "族群急拉", "族群急殺", "ETF溢價", "ETF折價",
                       "同步大單", "TWAP規律單", "投信開始TWAP", "期現價差"],
}


def now():
    return dt.datetime.now(TZ)


def say(msg):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("utf-8", "replace").decode("ascii", "replace"), flush=True)
    try:                                        # 桌面捷徑用 pythonw 跑沒有黑視窗，訊息留在 logs/run_日期.log
        os.makedirs(LOGS, exist_ok=True)
        with open(os.path.join(LOGS, f"run_{now():%Y%m%d}.log"), "a", encoding="utf-8") as f:
            f.write(f"{now():%H:%M:%S} {msg}\n")
    except OSError:
        pass


# 舊版的預設值：使用者 config.json 裡還是這個值就換成新預設（2026-12-14 TWAP 改 1 張以上、間隔 10～90 秒）
OLD_DEFAULTS = {"fm_max_per_hour": 18000, "twap_scan_n": 150,
                "telegram_types": ["急拉", "急殺", "爆量", "漲停打開", "鎖漲停", "再鎖回", "跌停打開", "族群急拉", "族群急殺",
                                   "ETF溢價", "ETF折價", "同步大單", "TWAP規律單", "投信開始TWAP", "期現價差"],
                "twap_min_lots": 5, "twap_gap_range": [15, 65], "vol_min_lots": 300, "ntfy_every_sec": 60}
OBSOLETE = ("twap_regular_ratio",)


def load_config():
    path = os.path.join(HERE, "config.json")
    cfg = dict(DEFAULT_CONFIG)
    mine = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            mine = json.load(f)
    changed = False
    for k, old in OLD_DEFAULTS.items():         # 舊版預設值（使用者沒改過）換成新版預設
        if mine.get(k) == old:
            mine[k] = DEFAULT_CONFIG[k]
            changed = True
    for k in OBSOLETE:
        changed |= mine.pop(k, None) is not None
    cfg.update(mine)
    for k in OBSOLETE:
        cfg.pop(k, None)
    if changed or set(DEFAULT_CONFIG) - set(mine):   # 新版多的設定補進檔案，舊的值不動
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        say(f"設定檔 {path} 已補上新設定，要改門檻、FinMind token 或 Telegram 就改這個檔。")
    return cfg


def _ssl_ctx():
    """Python 3.13 起預設 VERIFY_X509_STRICT，證交所 MIS 憑證缺 Subject Key Identifier 會被擋
    （CERTIFICATE_VERIFY_FAILED: Missing Subject Key Identifier）。關掉嚴格模式，憑證鏈照樣驗證。"""
    ctx = ssl.create_default_context()
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


SSL_CTX = _ssl_ctx()


def fetch(url, opener=None, timeout=15, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    with (opener or urllib.request.build_opener(urllib.request.HTTPSHandler(context=SSL_CTX))).open(req, timeout=timeout) as r:
        return r.read()


def cached(name, url, max_age_h=12):
    """從潮汐 repo 下載參考資料，存到 cache/，半天內不重抓。"""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age_h * 3600:
        with open(path, "rb") as f:
            return f.read()
    try:
        data = fetch(url)
    except Exception as e:
        if os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        raise RuntimeError(f"下載失敗 {url}: {e}")
    with open(path, "wb") as f:
        f.write(data)
    return data


# ---------- 參考資料：股票清單、近5日均量、族群 ----------

def load_universe(cfg):
    days, d = [], now().date()
    for _ in range(20):
        d -= dt.timedelta(days=1)
        if d.weekday() >= 5:
            continue
        name = d.strftime("%Y%m%d") + ".csv"
        try:
            raw = cached("daily_" + name, f"{RAW}data/{d.year}/{name}", max_age_h=24 * 30)
        except RuntimeError:
            continue
        days.append(list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))))
        if len(days) == 5:
            break
    if not days:
        raise RuntimeError("抓不到近5日收盤資料")
    info = {}
    for rows in days:
        for r in rows:
            c = r["code"]
            x = info.setdefault(c, {"name": r["name"], "mkt": "tse" if r["market"] == "TWSE" else "otc", "vol": [], "val": []})
            try:
                x["vol"].append(float(r["volume"]) / 1000)
                x["val"].append(float(r["value"]))
            except ValueError:
                pass
    for x in info.values():
        n = max(len(x["vol"]), 1)                         # 新上市、停牌：用有交易的天數平均
        x["avg_vol"] = sum(x["vol"]) / n                  # 張
        x["avg_val"] = sum(x["val"]) / n / 1e8            # 億
    return info


def load_groups():
    """族群：潮汐的 AI 供應鏈族群（rotation_groups）＋產業價值鏈節點（chain.csv）。不用官方產業分類。
    回傳 {族群名: {"codes": set, "src": 來源, "stage": 上中下游}}，只留 3 檔以上的。"""
    groups = {}
    raw = cached("rotation_groups.csv", RAW + "config/rotation_groups.csv").decode("utf-8-sig")
    for r in csv.DictReader(line for line in io.StringIO(raw) if not line.startswith("#")):
        g = groups.setdefault(r["group"], {"codes": set(), "src": "AI供應鏈", "stage": r.get("stage") or ""})
        g["codes"].update((r.get("codes") or "").split())
    raw = cached("chain.csv", RAW + "data/industry/chain.csv").decode("utf-8-sig")
    for r in csv.DictReader(io.StringIO(raw)):
        if r.get("node"):
            g = groups.setdefault(f"{r['industry']}／{r['node']}", {"codes": set(), "src": "產業鏈", "stage": r.get("stream") or ""})
            g["codes"].add(r["code"])
    return {k: v for k, v in groups.items() if len(v["codes"]) >= 3}


def group_moves(groups, info, quotes, min_yi=0):
    """每個族群的漲跌幅：簡單平均、依近5日均成交值加權；min_yi 以下的成分股不算"""
    out = []
    for g, v in groups.items():
        mem = []
        for c in v["codes"]:
            q, x = quotes.get(c), info.get(c)
            if not q or not x or x["avg_val"] < min_yi:
                continue
            px, ref = q
            if px and ref:
                mem.append((c, x["name"], (px / ref - 1) * 100, x["avg_val"]))
        if not mem:
            continue
        w = sum(m[3] for m in mem)
        mem.sort(key=lambda m: -m[2])
        out.append({"group": g, "src": v["src"], "stage": v["stage"], "n": len(mem), "total": len(v["codes"]),
                    "avg": sum(m[2] for m in mem) / len(mem),
                    "wavg": sum(m[2] * m[3] for m in mem) / w if w else None,
                    "up": sum(1 for m in mem if m[2] > 0), "down": sum(1 for m in mem if m[2] < 0),
                    "liq": w, "members": [[c, n, round(ch, 2), round(lv, 2)] for c, n, ch, lv in mem]})
    return out


TWAP_DEFAULT = """# 投信 TWAP／同步大單偵測名單：一行「代號 add(00919 在買) 或 del(在賣)」，不寫方向＝方向未定；# 後面是註解
# 00919 2026/12 定審 官方 8 進 8 出（12/16 起換股）＋既有股大幅調整（方向依 00919 12/15→12/21 實際持股變化）
3036 add  # 文曄
2376 add  # 技嘉
3702 add  # 大聯大
2451 add  # 創見
3260 add  # 威剛
2548 add  # 華固
2851 add  # 中再保
8926 add  # 台汽電
2211 del  # 長榮鋼
2379 del  # 瑞昱
2618 del  # 長榮航
2891 del  # 中信金
3293 del  # 鈊象
4763 del  # 材料-KY
4915 del  # 致伸
6890 del  # 來億-KY
2882 add  # 國泰金（既有加碼）
2887 add  # 台新新光金（既有加碼）
2883 add  # 凱基金（既有加碼）
2382 add  # 廣達（既有加碼）
2105 add  # 正新（既有加碼）
1402 add  # 遠東新（既有加碼）
2881 del  # 富邦金（既有減碼）
4938      # 和碩（方向未定）
2855      # 統一證（方向未定）
2542      # 興富發（方向未定）
"""


def ensure_file(name, default):
    path = os.path.join(HERE, name)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(default)
    return path


def load_watch():
    path = ensure_file("watchlist.txt", "# 自選股：一行一檔代號，# 開頭是註解\n2330\n")
    with open(path, encoding="utf-8") as f:
        return {ln.split()[0] for ln in f if ln.strip() and not ln.startswith("#")}


# ---------- 即時報價來源（統一成同一種格式） ----------
# 每筆報價 dict：code name ts(成交時間 epoch 秒) price cumvol(張) last_vol(最後一筆張數)
#               tick_type(1外盤 2內盤 0不明) bid1 ask1 bidq askq up down ref

def num(s):
    try:
        v = float(str(s).replace(",", ""))
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def snum(s):
    """有正負號的數字（num 只收正數）"""
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def first(s):
    return num((s or "").split("_")[0])


def tick_size(p):
    return 0.01 if p < 10 else 0.05 if p < 50 else 0.1 if p < 100 else 0.5 if p < 500 else 1 if p < 1000 else 5


def limit_prices(ref):
    """Sponsor 沒有漲跌停欄位時自己算（±10%，依檔位取整）"""
    if not ref:
        return None, None
    up, dn = ref * 1.1, ref * 0.9
    tu, td = tick_size(up), tick_size(dn)
    up = int(up / tu + 1e-9) * tu
    dn = -int(-dn / td + 1e-9) * td
    return round(up, 2), round(dn, 2)


class Mis:
    name = "MIS"

    def __init__(self, info):
        self.info = info

    @staticmethod
    def keys(codes, info):
        out = []
        for c in codes:
            if c in info:
                out.append(f"{info[c]['mkt']}_{c}.tw")
            else:
                out += [f"tse_{c}.tw", f"otc_{c}.tw"]
        return out

    def quotes(self, codes):
        keys = self.keys(codes, self.info)
        url = (MIS + "api/getStockInfo.jsp?json=1&delay=0&_=%d&ex_ch=" % (time.time() * 1000)
               + urllib.parse.quote("|".join(keys), safe="|_."))
        data = json.loads(fetch(url, headers={"Referer": MIS + "index"}))
        return [self.norm(q) for q in data.get("msgArray", [])]

    @staticmethod
    def norm(q):
        return {"code": q.get("c"), "name": q.get("n", ""),
                "ts": int(q.get("tlong", time.time() * 1000)) / 1000,
                "price": num(q.get("z")), "cumvol": num(q.get("v")), "last_vol": num(q.get("tv")),
                "tick_type": 0, "bid1": first(q.get("b")), "ask1": first(q.get("a")),
                "bidq": num((q.get("g") or "").split("_")[0]), "askq": num((q.get("f") or "").split("_")[0]),
                "up": num(q.get("u")), "down": num(q.get("w")), "ref": num(q.get("y"))}


def finmind_token(cfg):
    tok = (cfg.get("finmind_token") or os.environ.get("FINMIND_TOKEN") or "").strip()
    if tok:
        return tok
    home = os.path.expanduser("~")
    for desk in ("Desktop", "桌面", os.path.join("OneDrive", "Desktop"), os.path.join("OneDrive", "桌面")):
        p = os.path.join(home, desk, "tide", "settings.json")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    tok = (json.load(f).get("finmind_token") or "").strip()
                if tok:
                    return tok
            except Exception:
                pass
    return ""


class FinMind:
    """FinMind taiwan_stock_tick_snapshot（Sponsor 每 10 秒、Sponsor Pro 每秒更新）"""
    name = "FinMind"
    URL = "https://api.finmindtrade.com/api/v4/taiwan_stock_tick_snapshot"

    def __init__(self, token, cfg):
        self.token, self.cfg = token, cfg
        self.calls = deque()                    # 最近一小時的請求時間
        self.lock = threading.Lock()
        self.pro = None                         # 第一次回應後判斷（有 limit_up 欄位＝Pro）

    def throttle(self):
        with self.lock:
            self._throttle()

    def _throttle(self):
        t = time.time()
        while self.calls and t - self.calls[0] > 3600:
            self.calls.popleft()
        if len(self.calls) >= self.cfg["fm_max_per_hour"]:
            wait = 3600 - (t - self.calls[0]) + 1
            say(f"{now():%H:%M:%S} FinMind 這小時已問 {len(self.calls)} 次，等 {wait:.0f} 秒")
            time.sleep(wait)
        self.calls.append(time.time())

    def get(self, url):
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.token,
                                                   "User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read()[:300].decode("utf-8", "replace")
            raise RuntimeError(f"FinMind HTTP {e.code}：{body}")

    def check(self, verbose=False):
        """開盤前檢查 token：用量／上限、方案（Pro 有漲跌停欄位）、即時快照能不能拿到。失敗回傳原因字串。"""
        try:
            u = self.get("https://api.web.finmindtrade.com/v2/user_info")
        except Exception as e:
            return f"token 檢查失敗：{e}"
        used, lim = u.get("user_count"), u.get("api_request_limit")
        if isinstance(lim, (int, float)) and lim > 0:
            self.cfg["fm_max_per_hour"] = min(self.cfg["fm_max_per_hour"], int(lim * 0.9))
        say(f"FinMind token OK：目前用量 {used} 次，上限 {lim} 次／小時（程式最多用 {self.cfg['fm_max_per_hour']} 次）")
        try:
            rows = self.quotes(["2330"])
        except Exception as e:
            return f"即時快照拿不到（方案可能不是 Sponsor 以上）：{e}"
        if not rows:
            return "即時快照回傳空的（方案可能不是 Sponsor 以上）"
        say(f"即時快照 OK：{'Sponsor Pro（每秒）' if self.pro else 'Sponsor（每 10 秒）'}")
        if verbose:
            r = self.raw(["2330"])[0]
            say("2330 原始欄位：" + json.dumps(r, ensure_ascii=False)[:1500])
        return None

    def raw(self, codes):
        self.throttle()
        data = self.get(self.URL + "?" + urllib.parse.urlencode({"data_id": list(codes)}, doseq=True))
        if data.get("status") not in (None, 200):
            raise RuntimeError(f"FinMind 回應 {data.get('status')}：{data.get('msg')}")
        if data.get("profile_notice") and not getattr(self, "_noticed", False):
            self._noticed = True
            say(f"FinMind 提醒：{data['profile_notice']}")
        return data.get("data") or []

    def quotes(self, codes):
        rows = self.raw(codes)
        if self.pro is None and rows:
            self.pro = "limit_up" in rows[0]
        return [self.norm(r) for r in rows]

    @staticmethod
    def norm(r):
        try:
            ts = dt.datetime.strptime(str(r.get("date"))[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp()
            ts += float("0." + str(r.get("date")).split(".")[1]) if "." in str(r.get("date")) else 0
        except (ValueError, IndexError):
            ts = time.time()
        price = num(r.get("close"))
        ref = num(r.get("yesterday_close"))
        if ref is None and price is not None:
            try:
                ref = price - float(r.get("change_price") or 0) or None
            except (TypeError, ValueError):
                ref = None
        up, down = num(r.get("limit_up")), num(r.get("limit_down"))
        if up is None:
            up, down = limit_prices(ref)
        try:
            tt = int(r.get("TickType") or 0)
        except (TypeError, ValueError):
            tt = 0
        return {"code": str(r.get("stock_id")), "name": "", "ts": ts, "price": price,
                "cumvol": num(r.get("total_volume")), "last_vol": num(r.get("volume")), "tick_type": tt,
                "cumval": num(r.get("total_amount")),
                "bid1": num(r.get("buy_price")), "ask1": num(r.get("sell_price")),
                "bidq": num(r.get("buy_volume")), "askq": num(r.get("sell_volume")),
                "up": up, "down": down, "ref": ref}


# ---------- 偵測 ----------

class Detector:
    def __init__(self, cfg, info, groups, watch):
        self.cfg, self.info, self.watch = cfg, info, watch
        self.hist = defaultdict(deque)          # code -> deque[(ts, price, cumvol)]
        self.last_alert = {}                    # (code, type) -> ts
        self.limit_state = {}                   # code -> "up"/"down"/None
        self.was_locked = set()
        self.init_locked = []
        self.day_vol_done = set()
        self.recent = defaultdict(deque)        # "急拉"/"急殺" -> deque[(ts, code)]
        self.code_groups = defaultdict(list)
        for g, s in groups.items():
            for c in s:
                self.code_groups[c].append(g)
        self.groups = groups

    @staticmethod
    def open_ts(ts):
        d = dt.datetime.fromtimestamp(ts, TZ)
        return d.replace(hour=9, minute=0, second=0, microsecond=0).timestamp()

    def th(self, code, v):
        return v * self.cfg["watch_factor"] if code in self.watch else v

    def cool(self, code, typ, ts):
        k = (code, typ)
        if ts - self.last_alert.get(k, 0) < self.cfg["cooldown_min"] * 60:
            return False
        self.last_alert[k] = ts
        return True

    def update(self, q):
        out = []
        code = q["code"]
        price, cumvol = q["price"], q["cumvol"]
        bid1, ask1 = q["bid1"], q["ask1"]
        up, down = q["up"], q["down"]
        if price is None:                       # 這筆快照沒成交：用委買/委賣判斷是否鎖停
            if up and bid1 == up and not ask1:
                price = up
            elif down and ask1 == down and not bid1:
                price = down
            elif self.hist[code]:               # 沿用上一筆成交價（量照樣更新）
                price = self.hist[code][-1][1]
        if price is None or cumvol is None:
            return out
        ts = q["ts"]
        h = self.hist[code]
        if h and (ts < h[-1][0] or (ts == h[-1][0] and cumvol == h[-1][2])):
            return out
        h.append((ts, price, cumvol))
        keep = max(self.cfg["surge_minutes"], self.cfg["vol_minutes"]) * 60 + 30
        while h and ts - h[0][0] > keep:
            h.popleft()
        name = q.get("name") or self.info.get(code, {}).get("name", "")
        ref = q["ref"]
        chg = (price / ref - 1) * 100 if ref else 0
        base = {"code": code, "name": name, "price": price, "chg": chg, "ts": ts}

        # 急拉／急殺
        win = [p for t, p, _ in h if ts - t <= self.cfg["surge_minutes"] * 60]
        pct = self.th(code, self.cfg["surge_pct"])
        if len(win) >= 2:
            lo, hi = min(win), max(win)
            if price >= lo * (1 + pct / 100) and self.cool(code, "急拉", ts):
                out.append({**base, "type": "急拉", "detail": f"{self.cfg['surge_minutes']}分鐘 {lo:g}→{price:g}（+{(price/lo-1)*100:.1f}%）"})
                self.recent["急拉"].append((ts, code))
            if price <= hi * (1 - pct / 100) and self.cool(code, "急殺", ts):
                out.append({**base, "type": "急殺", "detail": f"{self.cfg['surge_minutes']}分鐘 {hi:g}→{price:g}（{(price/hi-1)*100:.1f}%）"})
                self.recent["急殺"].append((ts, code))

        # 爆量
        x = self.info.get(code)
        if x and x["avg_vol"] > 0:
            vw = [(t, v) for t, _, v in h if ts - t <= self.cfg["vol_minutes"] * 60]
            if len(vw) >= 2 and vw[0][0] >= self.open_ts(ts) + self.cfg["vol_skip_open_min"] * 60:
                span = max(vw[-1][0] - vw[0][0], 60)
                dv = vw[-1][1] - vw[0][1]
                normal = x["avg_vol"] / 270 * span / 60
                mult = self.th(code, self.cfg["vol_mult"])
                amt = dv * 1000 * (price or 0) / 1e4          # 萬元
                if (dv >= max(normal * mult, self.cfg["vol_min_lots"]) and amt >= self.cfg["vol_min_wan"]
                        and self.cool(code, "爆量", ts)):
                    out.append({**base, "type": "爆量", "detail": f"{span/60:.0f}分鐘 {dv:,.0f} 張（約 {amt/1e4:,.2f} 億），平常約 {normal:,.0f} 張（{dv/normal:.1f} 倍）"})
            if code not in self.day_vol_done and cumvol >= x["avg_vol"] * self.cfg["day_vol_mult"]:
                self.day_vol_done.add(code)
                if len(h) > 1:                  # 程式開起來時早就超過的不報
                    out.append({**base, "type": "爆量", "detail": f"今日已 {cumvol:,.0f} 張，超過近5日均量 {x['avg_vol']:,.0f} 張的 {self.cfg['day_vol_mult']} 倍"})

        # 漲跌停
        state = "up" if up and price >= up else "down" if down and price <= down else None
        prev = self.limit_state.get(code, "init")
        if state != prev:
            bidq = f"{q['bidq']:,.0f}" if q["bidq"] else "-"
            askq = f"{q['askq']:,.0f}" if q["askq"] else "-"
            if state == "up":
                typ = "再鎖回" if code in self.was_locked else "鎖漲停"
                self.was_locked.add(code)
                if prev == "init":                # 程式剛開就已鎖住：不逐檔警示，開場摘要會列
                    self.init_locked.append(f"{code}{name}")
                elif self.cool(code, typ, ts):
                    out.append({**base, "type": typ, "detail": f"委買 {bidq} 張" if bid1 == up else ""})
            elif prev == "up" and self.cool(code, "漲停打開", ts):     # 在漲跌停價上下跳動時不要每幾秒報一次
                out.append({**base, "type": "漲停打開", "detail": f"委買 {bid1 or '-'}（{bidq} 張）"})
            elif prev == "down" and self.cool(code, "跌停打開", ts):
                out.append({**base, "type": "跌停打開", "detail": f"委賣 {ask1 or '-'}（{askq} 張）"})
            self.limit_state[code] = state
        return out

    def group_check(self, ts):
        out = []
        if not self.cfg["group_alerts"]:
            return out
        win = self.cfg["group_window_min"] * 60
        for typ in ("急拉", "急殺"):
            dq = self.recent[typ]
            while dq and ts - dq[0][0] > win:
                dq.popleft()
            hits = {c for _, c in dq}
            cnt = defaultdict(set)
            for c in hits:
                for g in self.code_groups.get(c, []):
                    cnt[g].add(c)
            for g, cs in cnt.items():
                if len(cs) >= self.cfg["group_min_count"] and self.cool("G:" + g, typ, ts):
                    names = "、".join(f"{c}{self.info.get(c, {}).get('name', '')}" for c in sorted(cs))
                    out.append({"code": "", "name": g, "price": "", "chg": 0, "ts": ts, "type": "族群" + typ,
                                "detail": f"{len(cs)}/{len(self.groups[g])} 檔：{names}"})
        return out


# ---------- 尾盤利差（2026-12-14 Leo：13:24–13:25 最後成交價 vs 收盤競價試撮價，>+1.5% 或 <−1.5% 列名單） ----------
# 13:25 前最後一筆成交價記成 pre；13:25–13:30 收盤集合競價期間的試撮價：
#   FinMind 快照在競價期間若價格變了、累積量沒變，就是試撮價（來源標 FM）；
#   同時另開一條線向證交所 MIS 問 pz（試撮價）／ps（試撮量），成交值夠的股票才問（來源標 MIS，兩個都有用 MIS）。
# 13:30 後第一筆量有增加的價格＝收盤價，當場對答案；每分鐘存 logs/auction_日期.csv，晚上再用潮汐收盤檔對一次。

class AuctionSpread:
    def __init__(self, cfg, info):
        self.cfg, self.info = cfg, info
        self.pre, self.cum0 = {}, {}             # code -> (13:25 前最後成交價, ts)、13:25 時累積量
        self.fm, self.mis, self.close, self.delay = {}, {}, {}, {}
        self.mis_thread = None
        self.mis_err = ""
        self.logged_keys = False
        self.logged = set()
        self.wlock = threading.Lock()
        self.day = now().date()

    @staticmethod
    def hm(ts):
        d = dt.datetime.fromtimestamp(ts, TZ)
        return d.hour * 3600 + d.minute * 60 + d.second

    def on_quote(self, q):
        c, px, cum = q["code"], q.get("price"), q.get("cumvol")
        if not px:
            return
        ts = time.time()                         # 收到的時間（競價期間快照的時間可能還停在最後一筆成交）
        sec = self.hm(ts)
        qts = q.get("ts") or ts                  # 成交時間：13:24:59 那筆可能 13:25 後才收到，要用成交時間判斷
        qsec = self.hm(qts)
        if 13 * 3600 <= qsec < 13 * 3600 + 25 * 60 and sec < 13 * 3600 + 31 * 60:
            old = self.pre.get(c)
            if not old or qts >= old[1]:
                self.pre[c] = (px, qts)
                self.cum0[c] = cum
        elif 13 * 3600 + 25 * 60 <= sec < 13 * 3600 + 30 * 60:
            if c in self.pre and (cum is None or cum == self.cum0.get(c)):
                self.fm[c] = (px, ts)
        # 收盤價只用 MIS（ts=0 且成交時間 ≥13:30）；FinMind 快照收盤前後會拿到 13:25 前的舊成交（12/16 8299 記成 1500）

    def start_mis(self):
        """13:25 起開一條線問 MIS：13:30 前拿試撮價；13:30 後追收盤價，延緩收盤（約 13:33）也追到，最晚 13:40。
        跑完再寫一次「最終」列：12/23 MIS 一直 timeout，收盤價 13:36:03 才追齊 675 檔，但主迴圈 13:36 就停、
        csv 最後一列只有 102 檔有收盤價 → 晚上檢核 409 檔「沒記到收盤」"""
        if self.mis_thread or not self.pre:
            return
        codes = sorted((c for c in self.pre if self.info.get(c, {}).get("avg_val", 0) >= self.cfg["auction_mis_min_yi"]),
                       key=lambda c: -self.info[c]["avg_val"])
        end = 13 * 3600 + 40 * 60
        def run():
            # MIS 試撮：13:25 後約 1 分鐘才有。ts="1" 表示試撮中，pz＝試撮價、ps＝試撮量（張），z 會變 "-"。
            # 收盤後 ts="0"、z＝收盤價、t＝收盤成交時間。13:30 後還是 ts="1" 的＝延緩收盤（試撮偏離大，延到約 13:33）。
            # 每批 80 檔、間隔 request_gap_sec（太快會被 MIS 擋），一輪約 15 秒。
            fails, rounds = 0, 0
            while self.hm(time.time()) < end:
                rounds += 1
                after = self.hm(time.time()) >= 13 * 3600 + 30 * 60
                todo = [c for c in codes if c not in self.close] if after else codes
                if after and not todo:
                    break
                for i in range(0, len(todo), 80):
                    keys = Mis.keys(todo[i:i + 80], self.info)
                    url = (MIS + "api/getStockInfo.jsp?json=1&delay=0&_=%d&ex_ch=" % (time.time() * 1000)
                           + urllib.parse.quote("|".join(keys), safe="|_."))
                    try:
                        data = json.loads(fetch(url, headers={"Referer": MIS + "index"}))
                    except Exception as e:
                        fails += 1
                        self.mis_err = f"{now():%H:%M:%S} MIS 試撮價失敗 {fails} 次（{e}）"
                        if fails in (1, 5, 20):
                            say(self.mis_err)
                        time.sleep(min(3 * fails, 10))
                        continue
                    nsec = self.hm(time.time())
                    for m in data.get("msgArray", []):
                        c, st = m.get("c"), str(m.get("ts"))
                        pz = num(m.get("pz"))
                        if st == "1" and pz:
                            if not self.logged_keys:           # 第一次拿到試撮價：記下欄位，之後對照用
                                self.logged_keys = True
                                say("收盤競價 MIS 試撮欄位：" + json.dumps({k: m.get(k) for k in ("c", "t", "z", "pz", "ps", "ts", "trade") if k in m}, ensure_ascii=False))
                            if nsec < 13 * 3600 + 30 * 60:
                                self.mis[c] = (pz, time.time(), num(m.get("ps")))
                            else:
                                self.delay[c] = (pz, time.time())   # 延緩收盤中的試撮
                        elif st == "0" and nsec >= 13 * 3600 + 30 * 60 and str(m.get("t") or "") >= "13:30:00" and num(m.get("z")):
                            self.close[c] = num(m.get("z"))
                            if str(m.get("t")) >= "13:30:30":
                                self.delay.setdefault(c, (None, time.time()))
                    time.sleep(self.cfg["request_gap_sec"])
                    if self.hm(time.time()) >= end:
                        break
                if after:
                    time.sleep(3)
            say(f"收盤競價：MIS 問了 {rounds} 輪，試撮價 {len(self.mis)} 檔、收盤價 {len(self.close)} 檔、延緩收盤 {len(self.delay)} 檔"
                + (f"，失敗 {fails} 次" if fails else ""))
            self.write("最終")
        self.mis_thread = threading.Thread(target=run, daemon=True)
        self.mis_thread.start()
        say(f"收盤競價：另外向 MIS 問 {len(codes)} 檔試撮價")

    def rows(self):
        out = []
        for c, (pre, _) in self.pre.items():
            m = self.mis.get(c)
            # FinMind 快照在競價期間只有最後成交價、不是試撮價，所以只用 MIS
            trial, src, tts, tvol = (m[0], "MIS", m[1], m[2]) if m else (None, "", None, None)
            cl = self.close.get(c)
            if trial is None and cl is None:
                continue
            x = self.info.get(c, {})
            spread = (trial / pre - 1) * 100 if trial else None
            d = self.delay.get(c)
            out.append({"code": c, "name": x.get("name", ""), "pre": pre, "trial": trial, "src": src, "ts": tts, "tvol": tvol,
                        "spread": spread, "close": cl, "actual": (cl / pre - 1) * 100 if cl else None, "liq": x.get("avg_val", 0),
                        "delay": bool(d), "dtrial": d[0] if d else None,
                        # 試撮偏離 13:25 前成交 ≥3.5% 很可能觸發延緩收盤（延到約 13:33，最後常被打回來）
                        "maybe_delay": spread is not None and abs(spread) >= self.cfg["auction_delay_pct"]})
        return out

    def tick(self):
        """主迴圈每輪呼叫：13:25 開 MIS 線、13:26～13:36 每分鐘存一次"""
        t = now()
        sec = t.hour * 3600 + t.minute * 60 + t.second
        if 13 * 3600 + 25 * 60 <= sec < 13 * 3600 + 30 * 60:
            self.start_mis()
        key = t.strftime("%H:%M")
        if "13:26" <= key <= "13:36":
            self.write(key)

    def write(self, key):
        with self.wlock:
            if key in self.logged:
                return
            self.logged.add(key)
            rows = [r for r in self.rows() if r["trial"]]
            if not rows:
                return
            path = os.path.join(LOGS, "auction_" + self.day.strftime("%Y%m%d") + ".csv")
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["時間", "代號", "名稱", "13:25前最後價", "試撮價", "來源", "利差%", "收盤價", "延緩收盤", "延緩試撮價"])
                for r in rows:
                    w.writerow([key, r["code"], r["name"], r["pre"], r["trial"], r["src"], round(r["spread"], 2), r["close"] or "",
                                "Y" if r["delay"] else ("可能" if r["maybe_delay"] else ""), r["dtrial"] or ""])


def tick_last(ds, codes):
    """逐筆資料庫（桌面\\tick，每晚 19:00 下載）：每檔 13:25 前最後一筆成交價、最後一筆成交時間（看有沒有延緩收盤）"""
    try:
        import build_profile
        import pandas as pd
        src = build_profile.tick_dir()
        fp = src and os.path.join(src, ds + ".parquet")
        if not fp or not os.path.exists(fp):
            return None
        df = pd.read_parquet(fp)
        df = df[df["stock_id"].astype(str).isin(codes)]
        px = "price" if "price" in df.columns else "deal_price"
        if "ts" in df.columns:
            t = pd.to_datetime(df["ts"])
            if t.dt.tz is not None:
                t = t.dt.tz_convert("Asia/Taipei")
            elif len(t) and t.dt.hour.min() < 5:
                t = t + pd.Timedelta(hours=8)
            df = df.assign(hms=t.dt.strftime("%H:%M:%S"))
        else:
            df = df.assign(hms=df["Time"].astype(str).str[:8])
        out = {}
        for c, g in df.sort_values("hms").groupby(df["stock_id"].astype(str)):
            before = g[g["hms"] < "13:25:00"]
            day = g[g["hms"] < "14:00:00"]          # 14:30 盤後定價交易不算（12/16 誤把 412 檔當延緩）
            out[c] = (float(before[px].iloc[-1]) if len(before) else None, day["hms"].iloc[-1] if len(day) else "")
        return out
    except Exception as e:
        say(f"尾盤利差檢核：讀逐筆失敗（{e}）")
        return None


def check_auction(days, cfg):
    """尾盤利差對答案＋資料檢核（2026-12-16 Leo：8299 收盤記錯、2301 延緩收盤沒追到 →「要怎麼避免再次發生」）
    每檔一天的最後一列：
      - 收盤價：程式記的 vs 潮汐收盤檔（官方）→ 收盤記錯／沒記到
      - 13:25 前最後價：程式記的 vs 逐筆資料庫 13:25 前最後一筆 → 最後價錯（實際利差改用逐筆的算）
      - 延緩收盤：逐筆最後一筆 ≥13:30:30 ＝延緩；程式沒標 → 延緩沒標"""
    out = []
    for ds in days:
        path = os.path.join(LOGS, f"auction_{ds}.csv")
        try:
            raw = cached("daily_" + ds + ".csv", f"{RAW}data/{ds[:4]}/{ds}.csv", max_age_h=1)
        except RuntimeError:
            continue
        close = {}
        for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
            try:
                close[r["code"]] = float(r["close"])
            except ValueError:
                pass
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            rows = [r for r in csv.DictReader(f) if r.get("代號") in close]
        lastrow = {}
        for r in rows:
            lastrow[r["代號"]] = r
        ticks = tick_last(ds, set(lastrow)) or {}
        for r in rows:
            c = r["代號"]
            pre, trial = float(r["13:25前最後價"]), float(r["試撮價"])
            tk = ticks.get(c)
            tpre = tk[0] if tk and tk[0] else None
            truepre = tpre or pre
            act = (close[c] / truepre - 1) * 100
            prob = []
            final = lastrow[c] is r
            mine_close = num(r.get("收盤價"))
            delay_mine = (r.get("延緩收盤") or "") == "Y"
            delay_tick = bool(tk and "13:30:00" < tk[1] < "14:00:00")     # 正常 13:30:00 整點收盤；延緩約 13:33
            if final:
                if not mine_close:
                    prob.append("沒記到收盤")
                elif abs(mine_close - close[c]) > 1e-6:
                    prob.append("收盤記錯")
                if tpre and abs(tpre - pre) > 1e-6:
                    prob.append("最後價錯")
                if delay_tick and not delay_mine:
                    prob.append("延緩沒標")
            out.append([ds, r["時間"], c, r["名稱"], pre, trial, r["來源"], float(r["利差%"]), close[c], round(act, 2),
                        round((close[c] / trial - 1) * 100, 2), mine_close or "", tpre or "",
                        round((trial / truepre - 1) * 100, 2), "Y" if delay_tick else ("" if tk else "?"), "、".join(prob)])
    return out


# ---------- 大盤當日預估量（2026-12-14 Leo：「自動幫我估大盤當日預估量」） ----------
# 盤中把掃到的上市櫃股票＋ETF 累積成交值加總，除以「這個時間點通常已成交全天的幾成」。
# 比例來自 volume_profile.csv（build_profile.py 用逐筆資料庫近 20 天算），沒有就用內建的大概值。
# 昨天、近5日平均用潮汐每日收盤檔同一批股票加總，口徑一致。

DEFAULT_PROFILE = [("09:00", 0.0), ("09:01", 0.045), ("09:05", 0.10), ("09:10", 0.14), ("09:15", 0.17), ("09:30", 0.25),
                   ("10:00", 0.36), ("10:30", 0.44), ("11:00", 0.51), ("11:30", 0.57), ("12:00", 0.63), ("12:30", 0.70),
                   ("13:00", 0.78), ("13:24", 0.86), ("13:25", 0.87), ("13:30", 1.0)]


def load_profile():
    path = os.path.join(HERE, "volume_profile.csv")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                rows = [(r["time"], float(r["frac"])) for r in csv.DictReader(f)]
            if len(rows) > 10:
                return rows, "逐筆近 20 日"
        except (OSError, ValueError, KeyError):
            pass
    return DEFAULT_PROFILE, "內建比例"


def profile_frac(profile, t):
    """t（台北時間 datetime）時通常已成交全天的幾成，線性內插"""
    m = t.hour * 60 + t.minute + t.second / 60
    pts = [(int(a[:2]) * 60 + int(a[3:5]), f) for a, f in profile]
    if m <= pts[0][0]:
        return None
    for (m0, f0), (m1, f1) in zip(pts, pts[1:]):
        if m <= m1:
            return f0 + (f1 - f0) * (m - m0) / max(m1 - m0, 1e-9)
    return 1.0


def day_totals(scanned):
    """近 5 個交易日上市、上櫃（scanned 那批代號）的成交值（億），新到舊"""
    out, d = [], now().date()
    for _ in range(20):
        d -= dt.timedelta(days=1)
        if d.weekday() >= 5:
            continue
        name = d.strftime("%Y%m%d") + ".csv"
        try:
            raw = cached("daily_" + name, f"{RAW}data/{d.year}/{name}", max_age_h=24 * 30)
        except RuntimeError:
            continue
        tot = {"tse": 0.0, "otc": 0.0}
        for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
            if r["code"] in scanned:
                try:
                    tot["tse" if r["market"] == "TWSE" else "otc"] += float(r["value"]) / 1e8
                except ValueError:
                    pass
        out.append((d.isoformat(), tot))
        if len(out) == 5:
            break
    return out


class MarketVol:
    def __init__(self, info, scanned):
        self.info = info
        self.val = {}                               # code -> 累積成交值（元）
        self.seen = set()                           # 這次開程式後拿到過報價的股票
        self.profile, self.psrc = load_profile()
        self.hist = day_totals(scanned)
        self.n_scan = len(scanned)
        self.logged = 0
        self.bias = load_json(os.path.join(LOGS, "mkt_bias.json"))   # 晚上對答案算的：各時點 實際÷原始預估

    def update(self, q):
        v = q.get("cumval")
        if v is None and q.get("cumvol") is not None and q.get("price"):
            v = q["cumvol"] * 1000 * q["price"]     # MIS 沒有成交金額：用量×最新價概算
        if v is not None:
            self.val[q["code"]] = v
        self.seen.add(q["code"])                    # 還沒成交（num() 把 0 當 None）也算掃過

    def state(self):
        t = now()
        cur = {"tse": 0.0, "otc": 0.0}
        for c, v in self.val.items():
            cur["tse" if self.info.get(c, {}).get("mkt") == "tse" else "otc"] += v / 1e8
        f = profile_frac(self.profile, t)
        # 重開後全市場還沒掃完一輪：加總偏低，先不估也不記。用「掃過」算，不是「有成交」
        # （12/17 08:40 開程式，冷門股沒成交不進 val，到 09:31 還不到 90%，一直沒估）
        ready = len(self.seen) >= 0.9 * self.n_scan and t.hour * 60 + t.minute >= 9 * 60 + 1
        raw = {k: (v / f if ready and f and f > 0.02 else None) for k, v in cur.items()}
        key = t.strftime("%H:%M")
        def fac(k):                                   # 用「已過的最近一個時點」的係數；還沒到有係數的時點不校正
            b = self.bias.get("上市" if k == "tse" else "上櫃", {})   # （12/17 早上套 11:00 的 ×1.15 估太多）
            past = [ct for ct in sorted(b) if ct <= key]
            return b[past[-1]] if past else 1.0
        est = {k: (v * fac(k) if v else None) for k, v in raw.items()}
        y = self.hist[0][1] if self.hist else None
        avg = ({k: sum(h[1][k] for h in self.hist) / len(self.hist) for k in ("tse", "otc")} if self.hist else None)
        out = {"cur": cur, "est": est, "raw": raw, "frac": f, "src": self.psrc + ("＋對答案校正" if self.bias else ""), "y": y, "avg5": avg,
               "y_date": self.hist[0][0] if self.hist else ""}
        if ready and time.time() - self.logged >= 60 and any(cur.values()):
            self.logged = time.time()
            path = os.path.join(LOGS, "mkt_" + t.strftime("%Y%m%d") + ".csv")
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8-sig", newline="") as fp:
                w = csv.writer(fp)
                if new:
                    w.writerow(["時間", "上市累積億", "上櫃累積億", "上市預估億", "上櫃預估億", "上市原始預估億", "上櫃原始預估億"])
                r1 = lambda v: round(v, 1) if v else ""
                w.writerow([t.strftime("%H:%M:%S"), round(cur["tse"], 1), round(cur["otc"], 1),
                            r1(est["tse"]), r1(est["otc"]), r1(raw["tse"]), r1(raw["otc"])])
        return out


# ---------- ETF 折溢價（證交所 ETF 即時預估淨值） ----------

# ---------- ETF 估申贖組數（2026-12-14 Leo：溢價 >= 40bp 的量算申購、折價 >= 60bp 算贖回，一組 50 萬單位） ----------
# 盤中累計的量存 logs/etf_flow_YYYYMMDD.csv；實際值用證交所 all_etf.txt 的已發行單位數：
# 盤中記一次（= 前一晚的數字）存 logs/etf_units.csv，當天實際申贖 = 隔天盤中單位數（沒有就用當晚 --calibrate 抓的）− 當天盤中單位數。
# 比對結果 logs/etf_flow_check.csv。

UNITS_LOG = os.path.join(LOGS, "etf_units.csv")
_units_seen = {}


def _load_units():
    out = {}
    if os.path.exists(UNITS_LOG):
        with open(UNITS_LOG, encoding="utf-8-sig", errors="replace") as f:
            for r in csv.reader(f):
                if len(r) == 4 and r[0] != "日期":
                    try:
                        out[(r[0], r[1], r[2])] = float(r[3])
                    except ValueError:
                        pass
    return out


def record_units(code, units, t=None):
    """記已發行單位數：14:00 前算「盤中」（每天只記第一次），之後算「盤後」（有變才記）"""
    t = t or now()
    if not _units_seen:
        _units_seen.update(_load_units() or {("", "", ""): 0})
    key = (t.strftime("%Y-%m-%d"), "盤中" if t.hour < 14 else "盤後", code)
    old = _units_seen.get(key)
    if old is not None and (key[1] == "盤中" or old == units):
        return
    _units_seen[key] = units
    os.makedirs(LOGS, exist_ok=True)
    new = not os.path.exists(UNITS_LOG)
    with open(UNITS_LOG, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["日期", "時段", "代號", "已發行單位數"])
        w.writerow([*key, f"{units:.0f}"])


def load_flow(day):
    path = os.path.join(LOGS, "etf_flow_" + day.strftime("%Y%m%d") + ".csv")
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for r in list(csv.reader(f))[1:]:
                try:
                    out[r[0]] = {"tot": float(r[2]), "sub": float(r[3]), "red": float(r[4]), "name": r[1]}
                except (IndexError, ValueError):
                    pass
    return out


def calibrate(cfg):
    """每個有估計的交易日：估淨組數 vs 實際單位數變動。回傳最近一天的摘要給畫面。"""
    unit = cfg["etf_unit_size"]
    units = {}
    for (d, ph, c), u in _load_units().items():
        units.setdefault((d, ph), {})[c] = u
    sess = sorted(d for d, ph in units if ph == "盤中")
    rows, latest = [], None
    for path in sorted(glob.glob(os.path.join(LOGS, "etf_flow_[0-9]*.csv"))):
        ds = os.path.basename(path)[9:17]
        day = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
        before = units.get((day, "盤中"))
        nxt = next((d for d in sess if d > day), None)
        after = units.get((nxt, "盤中")) if nxt else units.get((day, "盤後"))
        if not before or not after:
            continue
        flow = load_flow(dt.date(int(ds[:4]), int(ds[4:6]), int(ds[6:])))
        for c in sorted(set(flow) | {c for c in before if c in after and after[c] != before[c]}):
            if c not in before or c not in after:
                continue
            f = flow.get(c, {})
            est_sub, est_red = f.get("sub", 0) * 1000 / unit, f.get("red", 0) * 1000 / unit
            act = (after[c] - before[c]) / unit
            if not f and not act:
                continue
            if not nxt and not act:
                continue        # 當晚單位數沒變：有些 ETF（如 00919、00406A）隔天早上才更新，明晚用隔天盤中再對
            rows.append([day, c, f.get("name", ""), round(est_sub, 1), round(est_red, 1),
                         round(est_sub - est_red, 1), round(act, 1), "隔天盤中" if nxt else "當晚"])
        latest = day
    full = []                                   # 盤中各時點「估全天」vs 實際
    for path in sorted(glob.glob(os.path.join(LOGS, "etf_full_[0-9]*.csv"))):
        ds = os.path.basename(path)[9:17]
        day = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
        act = {r[1]: r[6] for r in rows if r[0] == day}
        if not act:
            continue
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for r in csv.DictReader(f):
                if r["代號"] not in act:        # 還沒有實際值（00919、00406A 隔天早上才更新）：先不對，不要當成實際 0
                    continue
                a = act[r["代號"]]
                e = snum(r["估全天淨組"]) or 0.0
                full.append([day, r["時點"], r["代號"], r["名稱"], e, a, round(e - a, 1)])
    if full:
        with open(os.path.join(LOGS, "etf_full_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "估的時點", "代號", "名稱", "估全天淨組", "實際組", "誤差組"])
            w.writerows(full)
    if not rows:
        return {}
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "etf_flow_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日期", "代號", "名稱", "估申購組", "估贖回組", "估淨組", "實際組", "實際來源"])
        w.writerows(rows)
    last = [r for r in rows if r[0] == latest]
    sig = [r for r in last if abs(r[6]) >= 1 or abs(r[5]) >= 1]
    hit = [r for r in sig if (r[5] > 0) == (r[6] > 0) and abs(r[5]) >= 0.5]
    est_t, act_t = sum(r[5] for r in sig), sum(r[6] for r in sig)
    return {"date": latest, "n": len(sig), "hit": len(hit), "est": round(est_t, 1), "act": round(act_t, 1),
            "src": last[0][7] if last else "", "rows": {r[1]: [r[5], r[6]] for r in last}}


class EtfNav:
    URL = MIS + "data/all_etf.txt"

    def __init__(self, cfg, info):
        self.cfg, self.info = cfg, info
        self.last = 0
        self.side = {}                          # code -> "溢價"/"折價"/None
        self.rows = []
        self.hist = defaultdict(list)           # code -> [(ts, 折溢價%)]，畫面畫今天的走勢
        self.day = now().date()
        self.expo = self.load_exposure()
        self.navs = {}                          # code -> 最新預估淨值
        self.flow = load_flow(self.day)         # code -> {"tot","sub","red"}（張），今天累計，重開程式接著算
        self.cum = {}                           # code -> 上一筆累計量
        self.flow_saved = time.time()
        self.check = calibrate(cfg)             # 前一交易日估計 vs 實際
        self.profile = load_profile()[0]        # 推全天：目前累計 ÷ 這時間通常已成交的比例（大盤成交值分布）
        self.full_logged = set()
        self.checked = False                    # 今天盤中單位數記下後再比一次（才有昨天的實際值）

    # 曝險：純台股／含海外個股／債券商品。潮汐每天用持股算好 data/etf/exposure.csv（build_etf_exposure.py），
    # 名單外的新 ETF 用名稱判斷。
    FOREIGN_WORDS = ("美", "日本", "日經", "東證", "中國", "滬深", "上証", "上證", "深証", "恒生", "香港", "標普", "S&P",
                     "納斯達克", "NASDAQ", "費城", "全球", "國際", "亞洲", "亞太", "印度", "越南", "韓", "歐", "德國", "英國",
                     "新興", "MAG7", "FANG", "ARK", "中概", "陸股", "A股", "道瓊")
    NON_STOCK_WORDS = ("債", "原油", "黃金", "白銀", "黃豆", "商品", "VIX", "美元", "日圓", "非投", "投等", "入息", "布蘭特")

    @staticmethod
    def load_exposure():
        try:
            raw = cached("etf_exposure.csv", RAW + "data/etf/exposure.csv").decode("utf-8-sig")
        except RuntimeError as e:
            say(f"ETF 曝險分類下載失敗，改用名稱判斷：{e}")
            return {}
        out = {}
        for r in csv.DictReader(io.StringIO(raw)):
            out[r["etf"]] = (r["region"], num(r.get("foreign_pct")))
        return out

    def region(self, code, name):
        """回傳 (曝險, 海外權重%或None)"""
        if code in self.expo:
            return self.expo[code]
        if code[-1:] in ("B", "D", "U") or any(w in name for w in self.NON_STOCK_WORDS):
            return "債券商品", None
        if any(w in name for w in self.FOREIGN_WORDS):
            return "含海外", None
        return "台股", None

    @staticmethod
    def kind(code, name):
        """ETF 分類：主動／債券／槓反／被動（代號尾碼＋名稱）"""
        if code.endswith("A"):
            return "主動"
        if code.endswith("B") or "債" in name:
            return "債券"
        if code[-1:] in ("L", "R") or any(k in name for k in ("正2", "反1", "正向", "反向", "2倍", "槓桿")):
            return "槓反"
        if any(k in name for k in ("期", "黃金", "原油", "白銀", "商品", "美元", "日圓", "VIX")):
            return "期貨商品"
        return "股票"

    def on_quote(self, q):
        """ETF 每筆快照：這段新增的成交量，依當下市價對預估淨值的折溢價歸到「可能申購／贖回」"""
        c, cum, px = q["code"], q.get("cumvol"), q.get("price")
        if cum is None:
            return
        last = self.cum.get(c)
        self.cum[c] = cum
        if last is None or cum <= last:                # 第一筆當基準（重開程式時不把之前的量算進來）
            return
        dv, nav = cum - last, self.navs.get(c)
        f = self.flow.setdefault(c, {"tot": 0, "sub": 0, "red": 0})
        f["tot"] += dv
        if not nav or not px:
            return
        bp = (px / nav - 1) * 1e4
        if bp >= self.cfg["etf_create_bp"]:
            f["sub"] += dv
        elif bp <= -self.cfg["etf_redeem_bp"]:
            f["red"] += dv

    def save_flow(self):
        self.flow_saved = time.time()
        unit = self.cfg["etf_unit_size"] / 1000
        path = os.path.join(LOGS, "etf_flow_" + self.day.strftime("%Y%m%d") + ".csv")
        names = {r["code"]: r["name"] for r in self.rows}
        try:
            with open(path + ".tmp", "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["代號", "名稱", "總量張", "溢價量張", "折價量張", "估申購組", "估贖回組", "估淨組"])
                for c, x in sorted(self.flow.items()):
                    w.writerow([c, names.get(c, ""), round(x["tot"]), round(x["sub"]), round(x["red"]),
                                round(x["sub"] / unit, 1), round(x["red"] / unit, 1), round((x["sub"] - x["red"]) / unit, 1)])
            os.replace(path + ".tmp", path)
        except OSError as e:
            say(f"ETF 申贖估計存檔失敗：{e}")

    def log_full(self, rows, frac):
        """估全天申贖組數在各檢查時點存下來（logs/etf_full_日期.csv），晚上 --calibrate 對實際單位數變動"""
        key = now().strftime("%H:%M")
        due = [ct for ct in CHECK_TIMES if ct <= key < ct[:3] + f"{int(ct[3:]) + 10:02d}" and ct not in self.full_logged]
        if not due or not frac:
            return
        self.full_logged.add(due[0])
        path = os.path.join(LOGS, "etf_full_" + self.day.strftime("%Y%m%d") + ".csv")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["時點", "代號", "名稱", "已成交比例", "目前淨組", "估全天申購組", "估全天贖回組", "估全天淨組", "估全天淨金額億"])
            for c, r in sorted(rows.items()):
                if r["sub"] or r["red"]:
                    w.writerow([due[0], c, r["name"], round(frac, 3), round(r["net"], 2), round(r["sub_f"], 1), round(r["red_f"], 1),
                                round(r["net_f"], 1), round(r["net_amt"], 2)])

    def history(self, codes=None, points=120):
        """今天的折溢價走勢，每檔最多 points 點（太多就抽樣）"""
        out = {}
        for c, h in self.hist.items():
            if codes and c not in codes:
                continue
            step = max(1, len(h) // points)
            pts = h[::step]
            if pts and pts[-1] is not h[-1]:
                pts.append(h[-1])
            out[c] = [[round(t), p] for t, p in pts]
        return out

    def poll(self):
        out = []
        if time.time() - self.last < self.cfg["etf_every_sec"]:
            return None
        self.last = time.time()
        data = json.loads(fetch(self.URL + "?_=%d" % (time.time() * 1000),
                                headers={"Referer": MIS + "etf_nav.jsp?ex=tse"}))
        rows, ts = {}, time.time()
        for blk in data.get("a1") or []:
            for m in blk.get("msgArray") or []:
                code = str(m.get("a") or "").strip()
                px, nav = num(m.get("e")), num(m.get("f"))
                prem = None
                try:
                    prem = float(str(m.get("g")).replace(",", ""))
                except (TypeError, ValueError):
                    pass
                if not code or px is None or nav is None or prem is None:
                    continue
                x = self.info.get(code, {})
                name = x.get("name") or str(m.get("b") or "").strip()
                self.navs[code] = nav
                units = num(m.get("c"))
                if units:
                    record_units(code, units)
                reg, fpct = self.region(code, name)
                rows[code] = {"code": code, "name": name, "kind": self.kind(code, name), "reg": reg, "fpct": fpct,
                              "px": px, "nav": nav, "prem": prem, "liq": x.get("avg_val", 0)}
        if not self.checked and rows:
            self.checked = True
            self.check = calibrate(self.cfg)
        if now().date() != self.day:
            self.hist.clear()
            self.day = now().date()
            self.flow, self.cum = {}, {}
        unit = self.cfg["etf_unit_size"] / 1000          # 一組幾張
        t = now()
        frac = 1.0 if t.hour * 100 + t.minute >= 1330 else profile_frac(self.profile, t)
        frac = frac if frac and frac >= 0.05 else None
        for c, r in rows.items():
            f = self.flow.get(c) or {}
            r["sub"] = f.get("sub", 0) / unit
            r["red"] = f.get("red", 0) / unit
            r["net"] = r["sub"] - r["red"]
            r["tot"] = f.get("tot", 0) / unit
            # 估全天（組）＝目前累計 ÷ 已成交比例；金額＝組數 × 每組單位數 × 預估淨值
            yi = self.cfg["etf_unit_size"] * r["nav"] / 1e8
            for k in ("sub", "red", "net"):
                r[k + "_f"] = r[k] / frac if frac else None
                r[k + "_amt"] = r[k + "_f"] * yi if frac else None
            ck = self.check.get("rows", {}).get(c)
            r["chk"] = ck                                  # 前一交易日 [估淨組數, 實際組數]
        for c, r in rows.items():
            h = self.hist[c]
            if not h or h[-1][1] != r["prem"] or ts - h[-1][0] >= 60:
                h.append((ts, r["prem"]))
            ago = [p for t, p in h if ts - t >= 300]          # 5 分鐘前
            r["d5"] = r["prem"] - ago[-1] if ago else None
            r["hi"] = max(p for _, p in h)
            r["lo"] = min(p for _, p in h)
        self.rows = sorted(rows.values(), key=lambda r: -abs(r["prem"]))
        if time.time() - self.flow_saved >= 60:
            self.save_flow()
        self.log_full(rows, frac)
        th = self.cfg["etf_premium_pct"]
        for r in self.rows:
            side = "溢價" if r["prem"] >= th else "折價" if r["prem"] <= -th else None
            prev = self.side.get(r["code"], "init")
            self.side[r["code"]] = side
            if side and side != prev and prev != "init" and r["liq"] >= self.cfg["etf_liq_min_yi"]:
                out.append({"code": r["code"], "name": r["name"], "price": r["px"], "chg": None, "ts": ts,
                            "type": "ETF" + side, "detail": f"市價 {r['px']:g}／預估淨值 {r['nav']:g}，{side} {r['prem']:+.2f}%"})
        return out


# ---------- 輸出 ----------

# ---------- 個股期價差（2026-12-15 Leo：「盤中監控 增加個股期價差」） ----------
# 期交所 MIS getQuoteList：KindID=4 股票期貨、5 ETF 期貨，一次拿全部；每個商品有現貨（-S）和各月份（-F）。
# SymbolID＝3 碼商品＋月份字母（A＝1 月…L＝12 月）＋年尾碼＋-F，例如 CDFL6-F＝台積電 2026/12。
# 商品代碼對股票代號用潮汐 data/futures/stk_list.csv。現貨價優先用盤中偵測自己的即時報價，沒有才用 MIS 的 -S。

TAIFEX_MIS = "https://mis.taifex.com.tw/futures/api/getQuoteList"


def third_wed(y, m):
    d = dt.date(y, m, 15)
    return d + dt.timedelta(days=(2 - d.weekday()) % 7)


class StockFut:
    KINDS = ("4", "5")

    def __init__(self, cfg, info):
        self.cfg, self.info = cfg, info
        self.map = self.load_map()               # 商品根碼（CD）-> (股票代號, 名稱, 每口股數)
        self.rows, self.spot_live = [], {}
        self.err, self.backoff, self.last_ok = "", 0, 0
        self.fired = {}
        self.logged = set()
        self.day = now().strftime("%Y%m%d")
        self.ext = self.load_ext()               # 契約 -> 今日價差最低/最高（只算新鮮成交價），重開接續
        self.ext_saved = 0
        self.thread = None
        self.pending = []                        # 背景抓到的新警示，主迴圈 drain() 拿去發

    def start(self):
        """背景線：盤中每 fut_every_sec 秒抓一次（期交所慢或斷線不卡住每秒報價）"""
        if self.thread:
            return
        def run():
            while True:
                t = now()
                hm = t.hour * 100 + t.minute
                if in_session(t) or (t.weekday() < 5 and 1335 < hm <= 1346):   # 股期 13:45 才收盤
                    try:
                        self.pending += self.poll()
                    except Exception as e:
                        self.err = f"{t:%H:%M:%S} 個股期價差處理失敗（{e}）"
                        say(self.err)
                elif hm > 1346:
                    return
                time.sleep(1)
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def drain(self):
        out, self.pending = self.pending, []
        return out

    def ext_path(self):
        return os.path.join(LOGS, f"fut_ext_{self.day}.json")

    def load_ext(self):
        try:
            with open(self.ext_path(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_ext(self):
        if time.time() - self.ext_saved < 60:
            return
        self.ext_saved = time.time()
        try:
            os.makedirs(LOGS, exist_ok=True)
            with open(self.ext_path(), "w", encoding="utf-8") as f:
                json.dump(self.ext, f, ensure_ascii=False)
        except OSError:
            pass

    @staticmethod
    def age_sec(ctime, t):
        """期交所 CTime（HHMMSS 或 HH:MM:SS）距現在幾秒；看不懂回 None"""
        d = str(ctime or "").replace(":", "").strip()[:6]
        if len(d) != 6 or not d.isdigit():
            return None
        sec = int(d[:2]) * 3600 + int(d[2:4]) * 60 + int(d[4:])
        return t.hour * 3600 + t.minute * 60 + t.second - sec

    def track(self, r):
        """價差盤中最低/最高：期貨成交 ≤ fut_fresh_sec 秒內＋現貨即時價才算（舊成交價對新現貨會造成假價差）"""
        if not r["fresh"] or r["basis"] is None:
            return
        e = self.ext.setdefault(r["sym"], {})
        hm = now().strftime("%H:%M:%S")
        for k, better in (("lo", lambda a, b: a < b), ("hi", lambda a, b: a > b)):
            if k not in e or better(r["basis"], e[k][0]):
                e[k] = [round(r["basis"], 3), hm, r["fut"], r["spot"]]
        r["lo"], r["lo_t"], r["hi"], r["hi_t"] = e["lo"][0], e["lo"][1], e["hi"][0], e["hi"][1]

    @staticmethod
    def load_map():
        try:
            raw = cached("stk_list.csv", RAW + "data/futures/stk_list.csv", max_age_h=24).decode("utf-8-sig")
        except RuntimeError as e:
            say(f"股期清單下載失敗：{e}")
            return {}
        return {r["product"]: (r["code"], r["name"], num(r["size"]) or 2000) for r in csv.DictReader(io.StringIO(raw))}

    def on_quote(self, q):
        if q.get("price"):
            self.spot_live[q["code"]] = (q["price"], q["ts"])

    @staticmethod
    def quote_list(data):
        """回應格式不寫死：找出含 SymbolID 的那串"""
        if isinstance(data, list):
            if data and isinstance(data[0], dict) and "SymbolID" in data[0]:
                return data
            for v in data:
                r = StockFut.quote_list(v)
                if r:
                    return r
        elif isinstance(data, dict):
            for v in data.values():
                r = StockFut.quote_list(v)
                if r:
                    return r
        return []

    def fetch(self, kind):
        body = json.dumps({"MarketType": "0", "SymbolType": "F", "KindID": kind, "CID": "", "ExpireMonth": "",
                           "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"}).encode()
        req = urllib.request.Request(TAIFEX_MIS, body, headers={
            "Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
            "Referer": "https://mis.taifex.com.tw/futures/RegularSession/EquityIndices/FuturesDomestic/"})
        with urllib.request.urlopen(req, timeout=15, context=SSL_CTX) as r:
            return self.quote_list(json.loads(r.read()))

    def build(self, quotes):
        spot, futs = {}, defaultdict(list)
        for x in quotes:
            sid = str(x.get("SymbolID") or "")
            root, tail = sid[:3], sid[3:]
            if not root.endswith("F"):
                continue
            if tail == "-S":
                spot[root] = num(x.get("CLastPrice")) or num(x.get("CRefPrice"))
            elif tail.endswith("-F") and len(tail) == 4 and tail[0].isalpha() and tail[1].isdigit():
                futs[root].append((tail[:2], x))
        t = now()
        today = t.date()
        rows = []
        for root, lst in futs.items():
            m = self.map.get(root[:2])
            if not m:
                continue
            code, name, size = m
            lst.sort(key=lambda t: (int(t[0][1]), t[0][0]))      # 年尾碼、月份字母
            for rank, (ym, x) in enumerate(lst[:2]):
                y = today.year - today.year % 10 + int(ym[1])
                if y < today.year - 1:
                    y += 10
                mon = ord(ym[0]) - 64
                settle = third_wed(y, mon)
                last, vol = num(x.get("CLastPrice")), num(x.get("CTotalVolume")) or 0
                bid, ask = num(x.get("CBidPrice1")), num(x.get("CAskPrice1"))
                ref = num(x.get("CRefPrice"))
                age = self.age_sec(x.get("CTime"), t)
                stale = last and vol and age is not None and age > self.cfg["fut_fresh_sec"]
                if last and vol and not (stale and bid and ask):
                    px, kind = last, "成交"
                elif bid and ask:              # 最後成交太舊：用買賣中價比較接近現在
                    px, kind = (bid + ask) / 2, "買賣中價"
                else:
                    px, kind = None, ""
                live = self.spot_live.get(code)
                spot_fresh = bool(live and time.time() - live[1] < 120)
                sp = live[0] if spot_fresh else spot.get(root)
                days = (settle - today).days
                basis = (px / sp - 1) * 100 if px and sp else None
                fresh = kind == "成交" and not stale and spot_fresh
                rows.append({"code": code, "name": name, "sym": root + ym, "month": f"{y % 100:02d}/{mon:02d}", "near": rank == 0,
                             "fut": px, "kind": kind, "bid": bid, "ask": ask, "vol": vol, "ref": ref,
                             "fchg": (px / ref - 1) * 100 if px and ref else None,
                             "spot": sp, "basis": basis, "pts": px - sp if px and sp else None, "days": days,
                             "ann": basis * 365 / days if basis is not None and days >= 7 else None,   # 快結算時年化沒意義
                             "time": x.get("CTime") or "", "size": size, "etf": code.startswith("00"),
                             "liq": self.info.get(code, {}).get("avg_val", 0), "fresh": fresh, "age": age,
                             "lo": None, "lo_t": "", "hi": None, "hi_t": ""})
                e = self.ext.get(rows[-1]["sym"])
                if e:
                    rows[-1].update(lo=e["lo"][0], lo_t=e["lo"][1], hi=e["hi"][0], hi_t=e["hi"][1])
                self.track(rows[-1])
        self.save_ext()
        return rows

    def alerts(self, rows):
        th, out = self.cfg["fut_alert_pct"], []
        if not th:
            return out
        for r in rows:
            if not r["near"] or r["basis"] is None or not r["fresh"] or r["vol"] < self.cfg["fut_alert_min_vol"]:
                continue
            side = "正價差" if r["basis"] >= th else "逆價差" if r["basis"] <= -th else None
            if not side or self.fired.get(r["code"]) == side:
                continue
            self.fired[r["code"]] = side
            out.append({"code": r["code"], "name": r["name"], "price": r["spot"], "chg": None, "ts": time.time(), "type": "期現價差",
                        "detail": f"{r['month']} 期貨 {r['fut']:g} vs 現貨 {r['spot']:g}，{side} {r['basis']:+.2f}%"
                                  f"（{r['pts']:+g}，距結算 {r['days']} 天，期貨量 {r['vol']:,.0f} 口）"})
        return out

    def poll(self):
        """主迴圈每輪呼叫；回傳新警示"""
        if time.time() - self.last_ok < self.cfg["fut_every_sec"] + self.backoff:
            return []
        self.last_ok = time.time()
        try:
            quotes = []
            for k in self.KINDS:
                quotes += self.fetch(k)
                time.sleep(0.3)
            self.backoff, self.err = 0, ""
        except Exception as e:
            self.backoff = min(max(self.backoff * 2, 30), 300)
            self.err = f"{now():%H:%M:%S} 期交所報價失敗（{e}），{self.cfg['fut_every_sec'] + self.backoff:.0f} 秒後再試"
            say(self.err)
            return []
        rows = self.build(quotes)
        if rows:
            self.rows = rows
        self.log()
        return self.alerts(rows)

    def log(self):
        """每 5 分鐘、13:30 後一次存近月價差，晚上跟期交所收盤對"""
        t = now()
        key = t.strftime("%H:%M")
        slot = f"{t.hour:02d}:{t.minute // 5 * 5:02d}"
        if key >= "13:45":                       # 股期收盤 13:45（現貨 13:30 收盤，用期交所現貨價）
            slot = "收盤"
        if slot in self.logged or not self.rows:
            return
        self.logged.add(slot)
        path = os.path.join(LOGS, f"fut_{self.day}.csv")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["時點", "代號", "名稱", "契約", "月份", "期貨價", "價格來源", "期貨量", "現貨價", "價差%", "距結算天",
                            "即時", "今日最低%", "最低時間", "今日最高%", "最高時間"])
            for r in self.rows:
                if r["near"] and r["fut"]:
                    w.writerow([slot, r["code"], r["name"], r["sym"], r["month"], r["fut"], r["kind"], r["vol"], r["spot"] or "",
                                round(r["basis"], 3) if r["basis"] is not None else "", r["days"], "Y" if r["fresh"] else "",
                                "" if r["lo"] is None else r["lo"], r["lo_t"], "" if r["hi"] is None else r["hi"], r["hi_t"]])


def check_fut(days):
    """個股期價差對答案：收盤後記下的近月期貨價、價差 vs 期交所官方收盤（潮汐 data/futures/stk_px）＋證交所收盤"""
    out = []
    for ds in days:
        path = os.path.join(LOGS, f"fut_{ds}.csv")
        try:
            px = cached(f"stk_px_{ds[:4]}.csv", f"{RAW}data/futures/stk_px/{ds[:4]}.csv", max_age_h=1).decode("utf-8-sig")
            daily = cached("daily_" + ds + ".csv", f"{RAW}data/{ds[:4]}/{ds}.csv", max_age_h=1).decode("utf-8-sig")
        except RuntimeError:
            continue
        d = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
        fclose = {r["contract"][:3]: num(r["close"]) for r in csv.DictReader(io.StringIO(px)) if r["date"] == d}
        sclose = {r["code"]: num(r["close"]) for r in csv.DictReader(io.StringIO(daily))}
        if not fclose:
            continue
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            rows = [r for r in csv.DictReader(f) if r["時點"] == "收盤"]
        for r in rows:
            root, c = r["契約"][:3], r["代號"]
            fo, so = fclose.get(root), sclose.get(c)
            if not fo or not so:
                continue
            mine = snum(r["價差%"])
            off = (fo / so - 1) * 100
            out.append([ds, c, r["名稱"], r["月份"], num(r["期貨價"]), fo, num(r["現貨價"]) or "", so,
                        mine if mine is not None else "", round(off, 3), round(mine - off, 3) if mine is not None else ""])
    return out



class Output:
    def __init__(self, cfg, watch):
        self.cfg, self.watch = cfg, watch
        os.makedirs(LOGS, exist_ok=True)
        self.day = now().strftime("%Y%m%d")
        self.csv = os.path.join(LOGS, self.day + ".csv")
        self.ui = None                          # 畫面開著就由畫面嗶聲
        self.sides = {}                         # twap_list 名單（推播用）
        self.nq, self.nlock, self.nthread = [], threading.Lock(), None   # ntfy 排隊
        self.info = {}
        self.rows = []
        if os.path.exists(self.csv):            # 壞掉的字元／半行不讓程式開不起來
            with open(self.csv, encoding="utf-8-sig", errors="replace") as f:
                self.rows = [r for r in list(csv.reader(f))[1:] if len(r) >= 7]
        else:
            with open(self.csv, "w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerow(["時間", "類型", "代號", "名稱", "價格", "漲跌%", "說明", "自選"])

    def emit(self, alerts):
        if not alerts:
            return
        for a in alerts:
            t = dt.datetime.fromtimestamp(a["ts"], TZ).strftime("%H:%M:%S")
            star = "★" if a["code"] in self.watch else ""
            chg = f"{a['chg']:+.2f}" if a["code"] and a["chg"] is not None else ""
            px = f"{a['price']:g}" if isinstance(a["price"], (int, float)) else ""
            row = [t, a["type"], a["code"], a["name"], a["price"], chg, a["detail"], star]
            self.rows.append([str(v) for v in row])
            with open(self.csv, "a", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerow(row)
            head = f"{star}【{a['type']}】{a['code']} {a['name']}" + (f" {px}" if px else "") + (f" ({chg}%)" if chg else "")
            say(f"{t} {head} {a['detail']}")
            liq = self.info.get(a["code"], {}).get("avg_val") if a["code"] else None
            thin = liq is not None and liq < self.cfg["telegram_min_yi"]
            listed = a["code"] == "" or a["code"] in self.sides
            if a["type"] == "TWAP規律單" and not listed and not star and not self.cfg["twap_push_unlisted"]:
                pass                                    # 名單外的規律單只顯示、不推手機
            elif (a["type"] in self.cfg["telegram_types"] and not thin) or (star and a["type"] != "爆量") or a["type"] in twap.TYPES:
                self.telegram(f"{head}\n{a['detail']}")
                self.ntfy(head, a["detail"], high=bool(star) or a["type"] in twap.TYPES)
        if self.cfg["beep"] and sys.platform == "win32" and not (self.ui and self.ui.watching()):
            try:
                import winsound
                winsound.MessageBeep()
            except Exception:
                pass

    def tape(self, rows):
        """twap_list 股票的逐秒成交（累積量有變才記），之後可拿來回測"""
        if not rows:
            return
        path = os.path.join(LOGS, f"tape_{self.day}.csv")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "code", "price", "cum_vol", "dv", "last_vol", "tick_type", "bid1", "ask1"])
            w.writerows(rows)

    def ntfy(self, title, text, high=False):
        """ntfy.sh 會限流（今天一則一則送被 429 擋掉幾百次）→ 排隊，每 ntfy_every_sec 秒合併成一則送；被擋就拉長間隔、不丟訊息"""
        if not self.cfg.get("ntfy_topic"):
            return
        with self.nlock:
            self.nq.append((title, text, high))
            if self.nthread:
                return
            self.nthread = threading.Thread(target=self.ntfy_loop, daemon=True)
            self.nthread.start()

    def ntfy_loop(self):
        gap, last = self.cfg["ntfy_every_sec"], 0
        while True:
            time.sleep(1)
            if not self.nq or time.time() - last < gap:
                continue
            with self.nlock:
                batch, self.nq = self.nq, []
            last = time.time()
            high = any(h for _, _, h in batch)
            if len(batch) == 1:
                title, text = batch[0][0], batch[0][1]
            else:
                title = f"盤中偵測 {len(batch)} 則：" + "、".join(dict.fromkeys(t.split("】")[0].lstrip("★【") for t, _, _ in batch))
                lines, size = [], 0
                for i, (t, d, _) in enumerate(sorted(batch, key=lambda b: not b[2])):     # 自選／TWAP 排前面
                    ln = f"{t}\n  {d}" if d else t
                    if size + len(ln.encode()) > 3500:
                        lines.append(f"…還有 {len(batch) - i} 則，看電腦畫面")
                        break
                    lines.append(ln)
                    size += len(ln.encode()) + 1
                text = "\n".join(lines)
            try:
                ntfy_send(self.cfg, self.cfg["ntfy_topic"], title, text, high)
                gap = self.cfg["ntfy_every_sec"]
            except Exception as e:
                if "429" in str(e):
                    gap = min(gap * 2, 600)
                say(f"ntfy 送出失敗：{e}（{len(batch)} 則留著，{gap:.0f} 秒後再送）")
                with self.nlock:
                    self.nq = batch + self.nq

    def telegram(self, text):
        tok, chat = self.cfg.get("telegram_token"), self.cfg.get("telegram_chat_id")
        if not (tok and chat):
            return
        def send():                             # 背景送，不卡住每秒的報價
            try:
                body = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
                tg_call(tok, "sendMessage", body)
            except Exception as e:
                say(f"Telegram 送出失敗：{e}")
        threading.Thread(target=send, daemon=True).start()


def ntfy_send(cfg, topic, title, text, high=False):
    """ntfy 用 JSON 發佈（標題放 header 會遇到中文編碼問題）"""
    body = json.dumps({"topic": topic, "title": title, "message": text or title, "priority": 4 if high else 3},
                      ensure_ascii=False).encode()
    req = urllib.request.Request(cfg.get("ntfy_server") or "https://ntfy.sh", body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as r:
        return r.status


def ntfy_setup():
    """手機推播（ntfy）設定：產生難猜的頻道名、寫進 config.json、送測試訊息。ntfy.bat"""
    import secrets
    cfg = load_config()
    path = os.path.join(HERE, "config.json")
    topic = (cfg.get("ntfy_topic") or "").strip()
    if not topic:
        topic = "leodesk-" + secrets.token_hex(8)
        with open(path, encoding="utf-8") as f:
            mine = json.load(f)
        mine["ntfy_topic"] = topic
        with open(path, "w", encoding="utf-8") as f:
            json.dump(mine, f, ensure_ascii=False, indent=2)
    tty = sys.stdin is not None and sys.stdin.isatty()
    print("\n1. 手機到 App Store／Google Play 裝「ntfy」。")
    print("2. 打開 ntfy → 右下「+」訂閱頻道（Subscribe to topic）→ 頻道名稱輸入：\n")
    print(f"      {topic}\n")
    print("   伺服器用預設的 ntfy.sh 就好，按 Subscribe。")
    print("   （頻道名稱等於密碼，知道的人就能看到你的通知，不要給別人。）")
    ask = lambda p: input(p) if tty else ""
    try:
        ask("\n3. 訂閱好之後按 Enter，送一則測試通知…")
    except EOFError:
        tty, ask = False, (lambda p: "")
    while True:
        try:
            ntfy_send(cfg, topic, "盤中偵測", "✅ 推播設定完成，之後盤中警示會推到這裡。", high=True)
            print("已送出。手機有收到就完成了；盤中偵測正在跑的話要重開才會開始推。")
        except Exception as e:
            print(f"送出失敗：{e}")
        try:
            again = ask("沒收到想再送一次就輸入 y，否則直接按 Enter 結束：").strip().lower() == "y"
        except EOFError:
            again = False
        if not again:
            break


def tg_call(tok, method, body=None):
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/{method}", body)
    with urllib.request.urlopen(req, timeout=40, context=SSL_CTX) as r:
        return json.loads(r.read())


def telegram_setup():
    """手機推播設定精靈（telegram.bat）：貼 token → 對 bot 傳一句話 → 自動抓 chat id、寫進 config.json、送測試訊息"""
    cfg = load_config()
    path = os.path.join(HERE, "config.json")
    tok = (cfg.get("telegram_token") or "").strip()
    while True:
        if not tok:
            tok = input("請貼上 BotFather 給你的 token（像 123456789:AAH...），按 Enter：").strip()
        try:
            me = tg_call(tok, "getMe")["result"]
            break
        except Exception as e:
            print(f"這個 token 不能用（{e}），請再貼一次。")
            tok = ""
    name = me.get("username", "")
    print(f"\nbot：@{name}")
    print(f"請在手機 Telegram 打開 https://t.me/{name} ，按「開始」(Start) 或傳任何一句話給它。等候中（最多 5 分鐘）…")
    chat, off, end = None, None, time.time() + 300
    while time.time() < end and not chat:
        try:
            q = urllib.parse.urlencode({"timeout": 25, **({"offset": off} if off else {})})
            for u in tg_call(tok, "getUpdates?" + q).get("result", []):
                off = u["update_id"] + 1
                m = u.get("message") or u.get("edited_message") or {}
                if m.get("chat", {}).get("id"):
                    chat = m["chat"]["id"]
        except Exception as e:
            print(f"查詢失敗（{e}），重試…")
            time.sleep(3)
    if not chat:
        print("5 分鐘內沒收到訊息，請重新執行 telegram.bat。")
        return
    with open(path, encoding="utf-8") as f:
        mine = json.load(f)
    mine.update(telegram_token=tok, telegram_chat_id=str(chat))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(mine, f, ensure_ascii=False, indent=2)
    tg_call(tok, "sendMessage", urllib.parse.urlencode(
        {"chat_id": chat, "text": "✅ 盤中偵測推播設定完成。之後盤中警示會推到這裡。"}).encode())
    print(f"完成：chat id {chat} 已寫進 config.json，手機應該收到一則測試訊息。盤中偵測正在跑的話要重開才會開始推。")


# ---------- 主程式 ----------

def in_session(t):
    hm = t.hour * 100 + t.minute
    return t.weekday() < 5 and 900 <= hm <= 1335


def src_is_fm(cfg):
    return cfg["source"] == "finmind"


def plan_tiers(cfg, fast, full, slow, old=None):
    """分三層掃：名單每秒、主要（>= liq_min_yi 億）每 5 秒、全市場用剩下的額度（守在每小時上限內）"""
    bsz = cfg["fm_batch"]
    mk = lambda name, codes, sec: {"name": name, "codes": codes, "sec": sec, "i": 0, "next": 0.0, "start": 0.0,
                                   "round_sec": 0.0, "batches": [codes[i:i + bsz] for i in range(0, len(codes), bsz)]}
    budget = cfg["fm_max_per_hour"] * 0.95
    # 額度不夠時先縮每秒層（從成交值最小的補位股砍），讓其餘全市場至少 60 秒掃一輪
    rest_batches = -(-(len(full) + len(slow)) // bsz)
    while len(fast) > bsz:
        need = -(-len(fast) // bsz) * 3600 / cfg["fm_fast_sec"] + rest_batches * 3600 / 60
        if need <= budget:
            break
        keep = fast[:-bsz] if len(fast) % bsz == 0 else fast[:len(fast) // bsz * bsz]
        slow = fast[len(keep):] + list(slow)          # 砍下來的改去慢掃
        fast = keep
    tiers = []
    if fast:
        tiers.append(mk("名單", fast, cfg["fm_fast_sec"]))
    main_ = mk("主要", full, cfg["fm_full_sec"])
    used = sum(len(t["batches"]) * 3600 / t["sec"] for t in tiers)
    if main_["batches"] and len(main_["batches"]) * 3600 / main_["sec"] > budget - used:   # 主要層也超過：放慢
        main_["sec"] = len(main_["batches"]) * 3600 / max(budget - used, 1)
    if main_["batches"]:
        tiers.append(main_)
    used = sum(len(t["batches"]) * 3600 / t["sec"] for t in tiers)
    if slow:
        left = budget - used
        sec = max(cfg["fm_slow_sec"], len(slow) / bsz * 3600 / left) if left > 0 else 1e9
        if sec <= 120:
            tiers.append(mk("全市場", slow, sec))
        else:
            say(f"每小時額度不夠掃全市場（要 {sec:.0f} 秒一輪），這次先不掃其餘 {len(slow)} 檔")
    return tiers


def linger(server):
    """收盤後畫面保留：視窗關掉（1 分鐘沒來問）或按結束就真的結束"""
    if not server:
        return
    while not server.quit.is_set():
        if not server.watching(60):
            return
        server.quit.wait(5)


def ui_state(ctx, status, since):
    """給畫面的資料：狀態、新警示（從第 since 筆起）、TWAP 名單、ETF 折溢價"""
    st = dict(status, now=time.time())
    if not ctx:
        return {"status": st, "alerts": [], "n": 0, "twap": [], "etf": []}
    out, info, tw, cfg = ctx["out"], ctx["info"], ctx["tw"], ctx["cfg"]
    rows = out.rows
    since = since if 0 <= since <= len(rows) else 0
    alerts = [dict(zip(("t", "type", "code", "name", "price", "chg", "detail", "star"), r)) for r in rows[since:]]
    for a in alerts:
        a["liq"] = info.get(a["code"], {}).get("avg_val") if a["code"] else None
    tws = []
    states = tw.state
    extra = {c: "" for c, ps in tw.pats.items() if ps and c not in ctx["sides"]}   # 名單外、出現規律單的
    for code, side in {**ctx["sides"], **extra}.items():
        q = ctx["last_q"].get(code) or {}
        x = info.get(code, {})
        px, ref = q.get("price"), q.get("ref")
        state = states.get(code)
        pats = tw.summary(code, time.time())
        big = tw.last_big.get(code)
        ve = tw.vol_est(code, time.time())
        tws.append({"code": code, "name": x.get("name", ""), "side": side, "listed": code in ctx["sides"], "price": px,
                    "vol_est": {"done": ve[0], "est": ve[1], "sizes": ve[2]} if ve else None,
                    "liq": x.get("avg_val", 0),
                    "chg": (px / ref - 1) * 100 if px and ref else None,
                    "vol": q.get("cumvol"), "avg_vol": x.get("avg_vol"),
                    "twap": {"size": state[0], "gap": state[1], "start": state[2]} if state else None,
                    "pats": pats,
                    "big": {"ts": big[0], "dv": big[1], "tt": big[2]} if big else None})
    return {"status": st, "alerts": alerts, "n": len(rows), "twap": tws, "etf": ctx["etf"].rows,
            "watch": sorted(ctx["watch"]), "th": {"etf": cfg["etf_premium_pct"]},
            "etf_check": {k: v for k, v in ctx["etf"].check.items() if k != "rows"},
            "mkt": ctx["mkt"].state() if ctx.get("mkt") else None,
            "auction": ctx["auc"].rows() if ctx.get("auc") else [],
            "auction_pct": cfg["auction_pct"],
            "fut": ctx["fut"].rows if ctx.get("fut") else [], "fut_err": ctx["fut"].err if ctx.get("fut") else "",
            "fut_pct": cfg["fut_alert_pct"],
            "etf_bp": [cfg["etf_create_bp"], cfg["etf_redeem_bp"], cfg["etf_unit_size"]]}


def seed_detector(det, path, cfg):
    """盤中重開：用逐秒紀錄最近幾分鐘的價量補回急拉／爆量要用的視窗（只有 TWAP 名單的股票有紀錄），不發警示"""
    base = now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    since = time.time() - max(cfg["surge_minutes"], cfg["vol_minutes"]) * 60 - 30
    with open(path, encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            try:
                hh, mm, ss = r["time"].split(":")
                ts = base + int(hh) * 3600 + int(mm) * 60 + float(ss)
                if ts < since:
                    continue
                q = {"code": r["code"], "ts": ts, "price": num(r["price"]), "cumvol": num(r["cum_vol"]),
                     "bid1": num(r["bid1"]), "ask1": num(r["ask1"]), "bidq": None, "askq": None,
                     "up": None, "down": None, "ref": None}
            except (KeyError, ValueError):
                continue
            det.update(q)
    det.last_alert.clear()                     # 回放不算冷卻；漲跌停狀態等真報價再判斷
    det.limit_state.clear()
    det.recent.clear()


def log_twap_est(tw, t):
    """TWAP 每組此刻的估全天張數存 logs/twap_est_日期.csv（每 30 分鐘＋13:24）"""
    rows = [[t.strftime("%H:%M:%S"), c, f"{p['size']:g}", round(p["gap"], 1), twap.hms(p["start"]), p["n"],
             round(p["done"]), round(p["est"]), round(p["left"]), "做" if p["active"] else "停", round(p["left_raw"])]
            for c in sorted(tw.pats) for p in tw.summary(c, t.timestamp())]
    if not rows:
        return
    path = os.path.join(LOGS, "twap_est_" + t.strftime("%Y%m%d") + ".csv")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["時間", "代號", "每筆張數", "間隔秒", "開始", "筆數", "已成交", "估全天", "剩", "狀態", "剩原始"])
        w.writerows(rows)


CHECK_TIMES = ("09:05", "09:30", "10:00", "11:00", "12:00", "13:00", "13:20")


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def mkt_bias(rows):
    """大盤預估量校正係數：最近幾天各時點 實際÷原始預估 的平均，{市場: {時點: 係數}}"""
    by = defaultdict(list)
    for r in rows:
        raw = r[6] if len(r) > 6 and r[6] else r[3]
        if raw:
            by[(r[2], r[1])].append(r[4] / raw)
    out = defaultdict(dict)
    for (m, ct), v in by.items():
        if len(v) >= 2:
            out[m][ct] = round(sum(v[-5:]) / len(v[-5:]), 4)
    return dict(out)


def check_mkt(days):
    """大盤預估量對答案：答案＝潮汐收盤檔同一批（上市櫃普通股＋ETF）加總"""
    out = []
    for ds in days:
        path = os.path.join(LOGS, f"mkt_{ds}.csv")
        try:
            raw = cached("daily_" + ds + ".csv", f"{RAW}data/{ds[:4]}/{ds}.csv", max_age_h=1)
        except RuntimeError:
            continue
        act = {"tse": 0.0, "otc": 0.0}
        for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
            c = r["code"]
            if (len(c) == 4 and c.isdigit()) or c.startswith("00"):
                try:
                    act["tse" if r["market"] == "TWSE" else "otc"] += float(r["value"]) / 1e8
                except ValueError:
                    pass
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            rows = list(csv.reader(f))[1:]
        for ct in CHECK_TIMES:
            mins = lambda x: int(x[:2]) * 60 + int(x[3:5])
            got = [r for r in rows if 0 <= mins(ct) - mins(r[0]) <= 10]   # 該時點前 10 分鐘內的最後一筆
            if not got:
                continue
            r = got[-1]
            for k, i, j in (("tse", 3, 5), ("otc", 4, 6)):
                try:
                    est = float(r[i])
                except (IndexError, ValueError):
                    continue
                try:
                    raw_est = float(r[j])
                except (IndexError, ValueError):
                    raw_est = est                     # 舊紀錄沒有校正，預估＝原始
                if act[k]:
                    out.append([ds, ct, "上市" if k == "tse" else "上櫃", round(est), round(act[k]), round((est / act[k] - 1) * 100, 1),
                                round(raw_est), round((raw_est / act[k] - 1) * 100, 1)])
    return out


def log_twap_vol(tw, t):
    """同張數同方向累積（vol_est）此刻的已做／估全天存 logs/twap_vol_日期.csv，晚上對 00919 實際持股變化"""
    rows = []
    for c in sorted(tw.pats):
        ve = tw.vol_est(c, t.timestamp())
        if ve:
            rows.append([t.strftime("%H:%M:%S"), c, tw.sides.get(c, ""), "/".join(f"{x:g}" for x in ve[2]),
                         round(ve[0]), "" if ve[1] is None else round(ve[1]), tw.etf.get(c, "00919")])
    if not rows:
        return
    path = os.path.join(LOGS, "twap_vol_" + t.strftime("%Y%m%d") + ".csv")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["時間", "代號", "名單方向", "張數", "已做", "估全天", "對答案ETF"])
        w.writerows(rows)


def check_twap_vol(days):
    """同張數同方向累積的估全天 vs 名單指定 ETF（預設 00919）當天實際持股變化（張）；ETF 持股檔還沒出來的跳過"""
    out = []
    for ds in days:
        path = os.path.join(LOGS, f"twap_vol_{ds}.csv")
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            rows = list(csv.DictReader(f))
        codes = {r["代號"] for r in rows}
        etf = etf_changes(ds, codes)
        have = {n.split()[0] if n.split() else n for v in etf.values() for n, _ in v}
        for r in rows:
            e = r.get("對答案ETF") or "00919"
            es = [x for x in e.split("+") if x]
            if not all(any(h.startswith(x) for h in have) for x in es):
                continue                                 # 多檔 ETF 合計：每檔持股都出來才對
            truth = sum(v for n, v in etf.get(r["代號"], []) for x in es if n.startswith(x))
            est = float(r["估全天"]) if r["估全天"] else None
            out.append([ds, r["時間"][:5], r["代號"], r["名單方向"], r["張數"], round(float(r["已做"])),
                        "" if est is None else round(est), round(truth), e,
                        round(est / truth * 100) if est is not None and truth else ""])
    return out


def check_twap(days, cfg):
    """TWAP 估全天對答案：答案＝晚上用逐秒紀錄重算，這組當天真的做到收盤的張數"""
    out = []
    for ds in days:
        est_path, tape = os.path.join(LOGS, f"twap_est_{ds}.csv"), os.path.join(LOGS, f"tape_{ds}.csv")
        if not os.path.exists(tape):
            continue
        with open(est_path, encoding="utf-8-sig", errors="replace") as f:
            ests = list(csv.DictReader(f))
        codes = {r["代號"] for r in ests}
        det = twap.TwapDetector(cfg, {}, {c: "" for c in codes})
        twap.replay_into(det, tape, codes)
        for r in ests:
            size, gap = float(r["每筆張數"]), float(r["間隔秒"])
            hh, mm, ss = r["開始"].split(":")
            day = dt.datetime(int(ds[:4]), int(ds[4:6]), int(ds[6:]), tzinfo=TZ).timestamp()
            start = day + int(hh) * 3600 + int(mm) * 60 + int(ss)
            fin = [p for p in det.pats.get(r["代號"], []) if p["size"] == size and abs(p["gap"] - gap) <= 3
                   and abs(p["start"] - start) <= 3 * gap]
            if not fin:
                continue
            act = fin[0]["n"] * size
            est = float(r["估全天"])
            done = float(r.get("已成交") or 0)
            left_raw = float(r.get("剩原始") or r.get("剩") or 0)
            real_left = max(0.0, act - done)
            out.append([ds, r["時間"][:5], r["代號"], f"{size:g}", gap, round(est), round(act),
                        round((est / act - 1) * 100, 1) if act else "", round(done), round(left_raw), round(real_left),
                        round(min(real_left / left_raw, 1.5), 3) if left_raw else ""])
    return out


def twap_left_factor(rows):
    """check_twap 的結果：估的當下「照節奏還剩幾張」實際做到幾成（依估的小時），給盤中估全天打折；樣本 < 10 筆的小時不打折"""
    by = defaultdict(list)
    for r in rows:
        if len(r) > 11 and r[11] != "" and r[9] > 0:
            by[int(r[1][:2])].append(r[11])
    return {h: round(sum(v) / len(v), 3) for h, v in by.items() if len(v) >= 10}


FOREIGN_BROKER = ("摩根", "高盛", "美林", "瑞銀", "花旗", "匯豐", "野村", "麥格理", "巴黎", "大和", "德意志", "瑞士", "巴克萊",
                  "星展", "新加坡", "興業", "港商", "美商", "里昂", "法銀", "渣打", "UBS")


def desk_dir(*parts):
    home = os.path.expanduser("~")
    for desk in ("Desktop", "桌面", os.path.join("OneDrive", "Desktop"), os.path.join("OneDrive", "桌面")):
        p = os.path.join(home, desk, *parts)
        if os.path.isdir(p):
            return p
    return None


def twap_final(ds, cfg, codes=None):
    """晚上用逐秒紀錄重算：每檔當天 TWAP 各組做到收盤的張數，回傳 {code: {"buy","sell","groups"}}"""
    tape = os.path.join(LOGS, f"tape_{ds}.csv")
    if not os.path.exists(tape):
        return {}
    det = twap.TwapDetector(cfg, {}, defaultdict(str))
    det.sides = _AllSides()
    twap.replay_into(det, tape, codes)
    out = {}
    for c, ps in det.pats.items():
        b = sum(p["n"] * p["size"] for p in ps if p["ext"] > p["ins"])
        s_ = sum(p["n"] * p["size"] for p in ps if p["ins"] > p["ext"])
        out[c] = {"buy": b, "sell": s_, "groups": len(ps)}
    return out


class _AllSides(dict):
    """回放時名單外的代號也算（當天名單可能跟現在不同）"""
    def __contains__(self, k):
        return True

    def __getitem__(self, k):
        return self.get(k, "")


def etf_changes(ds, codes):
    """潮汐 ETF 每日持股：ds 那天比前一個有檔的交易日，各 ETF 對 codes 的持股增減（張）"""
    try:
        lst = cached("etf_list.csv", RAW + "data/etf/etf_list.csv", max_age_h=24).decode("utf-8-sig")
    except RuntimeError:
        return {}
    etfs = [r["etf"] for r in csv.DictReader(io.StringIO(lst))]
    d = dt.date(int(ds[:4]), int(ds[4:6]), int(ds[6:]))
    prevs = []
    x = d
    while len(prevs) < 4:
        x -= dt.timedelta(days=1)
        if x.weekday() < 5:
            prevs.append(x.strftime("%Y%m%d"))

    def hold(etf, day):
        try:
            raw = cached(f"etf_{etf}_{day}.csv", f"{RAW}data/etf/{etf}/{day}.csv", max_age_h=24 * 30).decode("utf-8-sig")
        except RuntimeError:
            return None
        return {r["code"]: float(r.get("shares") or 0) for r in csv.DictReader(io.StringIO(raw))}
    out = defaultdict(list)
    for etf in etfs:
        now_h = hold(etf, ds)
        if now_h is None or not any(c in now_h for c in codes):
            continue
        old = next((h for h in (hold(etf, p) for p in prevs) if h is not None), None)
        if old is None:
            continue
        for c in codes:
            diff = (now_h.get(c, 0) - old.get(c, 0)) / 1000
            if abs(diff) >= 1:
                out[c].append((etf, round(diff)))
    return out


def broker_hq(ds, codes):
    """分點資料（桌面\\broker\\data\\agg\\日期.parquet，股）：各檔內資總公司（代號前 3 碼＋0、非外資）的淨買賣（張）"""
    base = desk_dir("broker", "data", "agg")
    path = os.path.join(base, f"{ds}.parquet") if base else None
    if not path or not os.path.exists(path):
        return None
    import pandas as pd
    df = pd.read_parquet(path, columns=["stock_id", "broker_id", "broker", "net"])
    df = df[df["stock_id"].astype(str).isin(codes)]
    bid = df["broker_id"].astype(str)
    hq = (bid.str[3] == "0") | df["broker"].astype(str).str.contains("總公司")
    foreign = df["broker"].astype(str).str.contains("|".join(FOREIGN_BROKER))
    self_dealer = df["broker"].astype(str).str.contains("自營")
    df = df[hq & ~foreign & ~self_dealer]
    out = {}
    for c, g in df.groupby("stock_id"):
        g = g.groupby("broker_id").agg(net=("net", "sum"), broker=("broker", "first")).sort_values("net")
        g["net"] = g["net"] / 1000
        out[str(c)] = {"sum": round(g["net"].sum()), "buy": [(r.broker.replace("-", ""), round(r.net)) for r in g[::-1].itertuples() if r.net > 0][:3],
                       "sell": [(r.broker.replace("-", ""), round(r.net)) for r in g.itertuples() if r.net < 0][:3]}
    return out


def check_twap_answers(days, cfg):
    """TWAP 實際做的張數 vs 內資總公司分點淨買賣、ETF 持股變化（Leo 2026-12-14：兩個都對）"""
    rows = []
    for ds in days:
        fin = {c: v for c, v in twap_final(ds, cfg).items() if v["buy"] or v["sell"]}
        if not fin:
            continue
        codes = set(fin)
        try:
            hq = broker_hq(ds, codes)
        except Exception as e:
            say(f"分點資料讀取失敗（{ds}）：{e}")
            hq = None
        etf = etf_changes(ds, codes)
        for c in sorted(codes):
            f = fin[c]
            h = (hq or {}).get(c)
            e = etf.get(c, [])
            fmt = lambda lst: "、".join(f"{n} {v:+,}" for n, v in lst)
            rows.append([ds, c, round(f["buy"]), round(f["sell"]), round(f["buy"] - f["sell"]), f["groups"],
                         "" if h is None else h["sum"], "" if h is None else fmt(h["buy"]), "" if h is None else fmt(h["sell"]),
                         sum(v for _, v in e) if e else "", fmt(e)])
    return rows


def calibrate_now(cfg):
    """晚上跑：抓證交所最新已發行單位數，比對今天（和之前）的估申贖組數。python monitor.py --calibrate"""
    data = json.loads(fetch(EtfNav.URL + "?_=%d" % (time.time() * 1000), headers={"Referer": MIS + "etf_nav.jsp?ex=tse"}))
    n = 0
    for blk in data.get("a1") or []:
        for m in blk.get("msgArray") or []:
            code, units = str(m.get("a") or "").strip(), num(m.get("c"))
            if code and units:
                record_units(code, units)
                n += 1
    try:                                        # 順便用逐筆資料重算大盤盤中成交值分布（沒有逐筆就跳過）
        import build_profile
        say(build_profile.build(quiet=True))
    except Exception as e:
        say(f"大盤成交值分布沒有重算：{e}")
    days = sorted({os.path.basename(p)[4:12] for p in glob.glob(os.path.join(LOGS, "mkt_[0-9]*.csv"))})[-10:]
    rows = check_mkt(days)
    if rows:
        with open(os.path.join(LOGS, "mkt_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "時點", "市場", "預估億", "實際億", "誤差%", "原始預估億", "原始誤差%"])
            w.writerows(rows)
        bias = mkt_bias(rows)
        if bias:
            save_json(os.path.join(LOGS, "mkt_bias.json"), bias)
            say("大盤預估量校正係數（明天起用，實際÷原始預估）：" + "；".join(
                f"{m} " + "、".join(f"{ct} {v:.3f}" for ct, v in sorted(d.items())) for m, d in bias.items()))
        last = [r for r in rows if r[0] == rows[-1][0]]
        say(f"大盤預估量對答案（{last[0][0]}）：" + "、".join(f"{r[1]}{r[2]} {r[5]:+g}%" for r in last if r[2] == "上市")
            + "。明細 logs/mkt_check.csv")
    tdays = sorted({os.path.basename(p)[9:17] for p in glob.glob(os.path.join(LOGS, "twap_est_[0-9]*.csv"))})[-10:]
    trows = check_twap(tdays, cfg)
    if trows:
        with open(os.path.join(LOGS, "twap_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "估的時點", "代號", "每筆張數", "間隔秒", "估全天", "實際做到收盤", "誤差%", "當時已成交", "當時照節奏剩", "實際剩", "剩實現率"])
            w.writerows(trows)
        last = [r for r in trows if r[0] == trows[-1][0] and r[7] != ""]
        by = defaultdict(list)
        for r in last:
            by[r[1][:2]].append(abs(r[7]))
        fac = twap_left_factor(trows)
        if fac:
            save_json(os.path.join(LOGS, "twap_factor.json"), fac)
            say("TWAP 剩餘張數實現率（明天起估全天打折）：" + "、".join(f"{h} 點 {v:.0%}" for h, v in sorted(fac.items())))
        say(f"TWAP 估全天對答案（{trows[-1][0]}，{len(last)} 筆）：" + "、".join(
            f"{h} 點估的平均誤差 {sum(v)/len(v):.0f}%" for h, v in sorted(by.items())) + "。明細 logs/twap_check.csv")
    vdays = sorted({os.path.basename(p)[9:17] for p in glob.glob(os.path.join(LOGS, "twap_vol_[0-9]*.csv"))})[-10:]
    vrows = check_twap_vol(vdays)
    if vrows:
        with open(os.path.join(LOGS, "twap_vol_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "估的時點", "代號", "名單方向", "張數", "當時已做", "估全天", "ETF實際", "對答案ETF", "估÷實際%"])
            w.writerows(vrows)
        last = [r for r in vrows if r[0] == vrows[-1][0] and r[1] == max(x[1] for x in vrows if x[0] == vrows[-1][0])
                and r[9] != ""]
        if last:
            same = sum(1 for r in last if r[9] > 0)
            say(f"TWAP 同張數累積估全天對 ETF 實際（{last[0][0]} {last[0][1]}，{len(last)} 檔）：方向對 {same} 檔，"
                f"估÷實際中位數 {sorted(min(r[9], 200) for r in last)[len(last) // 2]}%。明細 logs/twap_vol_check.csv")
    adays = sorted({os.path.basename(p)[8:16] for p in glob.glob(os.path.join(LOGS, "auction_[0-9]*.csv"))})[-10:]
    crows = check_auction(adays, cfg)
    if crows:
        with open(os.path.join(LOGS, "auction_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "時點", "代號", "名稱", "13:25前最後價", "試撮價", "來源", "試撮利差%", "收盤價", "實際利差%", "收盤對試撮%",
                        "程式收盤價", "逐筆13:25前最後價", "正確試撮利差%", "延緩收盤(逐筆)", "資料問題"])
            w.writerows(crows)
        th = cfg["auction_pct"]
        last = [r for r in crows if r[0] == crows[-1][0] and r[1] == "13:29"]
        hit = [r for r in last if abs(r[7]) >= th]
        ok = [r for r in hit if abs(r[9]) >= th and (r[9] > 0) == (r[7] > 0)]
        same = [r for r in last if abs(r[10]) < 0.01]
        say(f"尾盤利差對答案（{crows[-1][0]}，13:29 試撮）：{len(last)} 檔有試撮價，收盤＝試撮價 {len(same)} 檔；"
            f"利差超過 ±{th}% 的 {len(hit)} 檔，收盤後還在 ±{th}% 外 {len(ok)} 檔。明細 logs/auction_check.csv")
        day = [r for r in crows if r[0] == crows[-1][0]]
        bad = [r for r in day if r[15]]
        cnt = Counter(p for r in bad for p in r[15].split("、"))
        has_tick = any(r[14] != "?" for r in day)
        delayed = sorted({r[2] for r in day if r[14] == "Y"})
        say(f"尾盤利差資料檢核（{crows[-1][0]}）：" + ("全部正確" if not bad else "、".join(f"{k} {v} 檔" for k, v in cnt.most_common())
            + "，例如 " + "、".join(f"{r[2]} {r[3]}（{r[15]}）" for r in bad[:5]))
            + ("" if has_tick else "；逐筆資料還沒下載，最後價／延緩收盤沒檢查")
            + (f"；延緩收盤 {len(delayed)} 檔" if delayed else "") + "。問題列看 logs/auction_check.csv 的「資料問題」欄")
    fdays = sorted({os.path.basename(p)[4:12] for p in glob.glob(os.path.join(LOGS, "fut_[0-9]*.csv"))})[-10:]
    frows = check_fut(fdays)
    if frows:
        with open(os.path.join(LOGS, "fut_check.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "代號", "名稱", "月份", "程式期貨價", "官方期貨收盤", "程式現貨價", "官方現貨收盤", "程式價差%", "官方價差%", "差距%"])
            w.writerows(frows)
        last = [r for r in frows if r[0] == frows[-1][0] and r[10] != ""]
        bad = [r for r in last if abs(r[10]) >= 0.3]
        say(f"個股期價差對答案（{frows[-1][0]}）：{len(last)} 檔，收盤價差跟官方差距平均 {sum(abs(r[10]) for r in last) / max(len(last), 1):.2f}%，"
            f"差 ≥0.3% 的 {len(bad)} 檔" + ("（" + "、".join(f"{r[1]}{r[2]} {r[10]:+.2f}" for r in bad[:8]) + "）" if bad else "")
            + "。明細 logs/fut_check.csv")
    arows = check_twap_answers(tdays[-5:], cfg)
    if arows:
        with open(os.path.join(LOGS, "twap_answer.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["日期", "代號", "TWAP買張", "TWAP賣張", "TWAP淨張", "組數", "內資總公司淨張合計",
                        "內資總公司買超前3", "內資總公司賣超前3", "ETF持股變化合計張", "ETF明細"])
            w.writerows(arows)
        say(f"TWAP 對分點／ETF 持股（{arows[-1][0]}）：")
        for r in [r for r in arows if r[0] == arows[-1][0]]:
            say(f"  {r[1]} TWAP 淨 {r[4]:+,} 張（{r[5]} 組）｜內資總公司 {r[6] if r[6] != '' else '沒有分點資料'}"
                + (f"（買 {r[7]}；賣 {r[8]}）" if r[6] != "" else "") + f"｜ETF {r[9] if r[9] != '' else '無變化'} {r[10]}")
        say("明細 logs/twap_answer.csv")
    ck = calibrate(cfg)
    if not ck:
        say(f"記下 {n} 檔已發行單位數；還沒有可以比對的日子（要先有一天盤中估計＋當晚或隔天的單位數）。")
        return
    say(f"{ck['date']} 估申贖 vs 實際（{ck['src']}）：{ck['n']} 檔有申贖，方向對 {ck['hit']} 檔；"
        f"合計估淨 {ck['est']:+g} 組、實際 {ck['act']:+g} 組。明細 logs/etf_flow_check.csv")
    for c, (e, a) in sorted(ck["rows"].items(), key=lambda x: -abs(x[1][1]))[:15]:
        say(f"  {c}  估 {e:+.1f}  實際 {a:+.1f}")
    fp = os.path.join(LOGS, "etf_full_check.csv")
    if os.path.exists(fp):
        with open(fp, encoding="utf-8-sig") as f:
            fr = [r for r in csv.DictReader(f) if r["日期"] == ck["date"]]
        by = defaultdict(list)
        for r in fr:
            by[r["估的時點"]].append(r)
        if by:
            say(f"{ck['date']} 盤中估全天淨組數 vs 實際：" + "、".join(
                f"{t} 估合計 {sum(float(r['估全天淨組']) for r in v):+.0f} 組（方向對 "
                f"{sum(1 for r in v if float(r['實際組']) and (float(r['估全天淨組']) > 0) == (float(r['實際組']) > 0))}/"
                f"{sum(1 for r in v if float(r['實際組']))} 檔）" for t, v in sorted(by.items()))
                + f"，實際合計 {ck['act']:+g} 組。明細 logs/etf_full_check.csv")


def open_source(cfg, info):
    if cfg["source"] == "finmind":
        tok = finmind_token(cfg)
        if tok:
            fm = FinMind(tok, cfg)
            err = fm.check("--check" in sys.argv)
            if not err:
                return fm
            say(err + "，這次改用 MIS。")
            return Mis(info)
        say("找不到 FinMind token（config.json 的 finmind_token、環境變數 FINMIND_TOKEN、桌面\\tide\\settings.json 都沒有），改用 MIS。")
    return Mis(info)


def main():
    test = "--test" in sys.argv
    max_rounds = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--rounds=")), 2)
    cfg = load_config()
    for a in sys.argv:
        if a.startswith("--source="):
            cfg["source"] = a.split("=", 1)[1]
    if "--ntfy" in sys.argv:
        ntfy_setup()
        return
    if "--telegram" in sys.argv:
        telegram_setup()
        return
    if "--calibrate" in sys.argv:
        calibrate_now(cfg)
        return
    status = {"phase": "載入中", "source": "", "plan": "", "last_quote": 0, "calls_hr": 0, "scan": 0,
              "round_sec": 0, "error": "", "day": now().strftime("%Y-%m-%d"), "started": time.time()}
    ctx = {}                                    # 載入完才有的東西，畫面先顯示「載入中」
    server = None
    if not test and "--check" not in sys.argv:
        server = ui.UiServer(cfg["ui_port"], lambda since: ui_state(ctx, status, since),
                             lambda: ctx["etf"].history() if ctx else {},
                             lambda min_yi: group_moves(ctx["groups"], ctx["info"], ctx["all_q"](), min_yi) if ctx else [])
        if not server.start():
            say(f"程式已經在跑了，直接打開畫面 http://127.0.0.1:{cfg['ui_port']}/")
            ui.open_window(f"http://127.0.0.1:{cfg['ui_port']}/")
            return
        if cfg["open_window"] and "--no-window" not in sys.argv:
            ui.open_window(server.url)
        say(f"畫面：{server.url}（關掉視窗程式照跑，到收盤自動結束；畫面右上可以結束程式）")
    say("載入股票清單、近5日均量、族群…")
    info = load_universe(cfg)
    groups = load_groups()
    watch = load_watch()
    sides = twap.load_list(ensure_file("twap_list.txt", TWAP_DEFAULT))
    list_etf = twap.load_list_etf(ensure_file("twap_list.txt", TWAP_DEFAULT))
    stock = lambda c: len(c) == 4 and c.isdigit()
    is_etf = lambda c: c.startswith("00")               # ETF 也要報價：估申贖組數用成交量
    etfs = {c for c in info if is_etf(c)}
    scanned = lambda c: stock(c) or is_etf(c)
    liquid = {c for c, x in info.items() if scanned(c) and x["avg_val"] >= cfg["liq_min_yi"]}
    rest = {c for c in info if scanned(c)} - liquid if cfg["scan_all"] else set()
    cap = max(cfg["fm_batch"], cfg["twap_scan_n"] // cfg["fm_batch"] * cfg["fm_batch"]) if src_is_fm(cfg) else cfg["fm_batch"]
    fast = sorted(set(sides) | watch)[:cap]
    # 每次請求最多 50 檔、算一次：名單不滿 50 檔就用成交值最大的股票補滿，一樣每秒更新、不多花次數
    top = sorted({c for c in liquid if stock(c)} - set(fast), key=lambda c: -info[c]["avg_val"])
    fast_named = len(fast)
    fast = fast + top[:max(0, cap - len(fast))] if src_is_fm(cfg) else fast
    # TWAP 偵測：每秒掃的股票全部都看（名單外的標「其他」，不算投信一籃子、不報同步大單）
    tw_sides = {**{c: "" for c in fast if stock(c)}, **sides}
    full = sorted(liquid - set(fast))
    slow = sorted(rest - set(fast))
    if cfg["merge_main_tier"] and src_is_fm(cfg) and len(fast) > cfg["fm_batch"]:
        slow, full = sorted(set(full) | set(slow), key=lambda c: -info[c]["avg_val"]), []   # 每秒層已含成交值前幾百大
    scan = set(fast) | set(full) | set(slow)
    say(f"監控 {len(scan)} 檔：自選＋TWAP 名單 {fast_named} 檔（補成交值前 {len(fast) - fast_named} 大到 {len(fast)} 檔每秒）、近5日均成交值 >= {cfg['liq_min_yi']} 億 {len(full)} 檔"
        + (f"、其餘全市場 {len(slow)} 檔" if slow else "") + f"，族群 {len(groups)} 個。")

    det = Detector(cfg, info, {g: v["codes"] for g, v in groups.items()}, watch)
    tw = twap.TwapDetector(cfg, info, tw_sides)
    tw.etf = list_etf
    tw.label = twap.load_list_label(ensure_file("twap_list.txt", TWAP_DEFAULT))
    # 2026-12-17 Leo：估全天「直接全部都預設完全不停」→ 預設不打折（twap_discount=false）；晚上照樣算實現率、記在 twap_factor.json 供參考
    tw.left_factor = ({int(k): v for k, v in load_json(os.path.join(LOGS, "twap_factor.json")).items()}
                      if cfg["twap_discount"] else {})
    if tw.left_factor:
        say("TWAP 估全天剩餘張數打折（過去實際做到的比例）：" + "、".join(f"{h} 點 {f:.0%}" for h, f in sorted(tw.left_factor.items())))
    tape = os.path.join(LOGS, f"tape_{now():%Y%m%d}.csv")
    if os.path.exists(tape):                    # 盤中重開：先回放今天的逐秒紀錄，TWAP 各組和已成交張數接著算
        try:
            n = twap.replay_into(tw, tape)
            say(f"已回放今天的逐秒紀錄 {n:,} 筆，TWAP 目前 {sum(len(v) for v in tw.pats.values())} 組。")
            seed_detector(det, tape, cfg)
        except Exception as e:
            say(f"回放今天的逐秒紀錄失敗（{e}），TWAP 從現在開始算。")
    etf = EtfNav(cfg, info)
    mkt = MarketVol(info, scan)
    auc = AuctionSpread(cfg, info)
    fut = StockFut(cfg, info)
    out = Output(cfg, watch)
    out.ui, out.info, out.sides = server, info, sides
    src = open_source(cfg, info)
    say(f"資料來源：{src.name}")
    last_q = {}
    ctx.update(info=info, sides=sides, tw_sides=tw_sides, watch=watch, out=out, etf=etf, tw=tw, last_q=last_q, cfg=cfg, mkt=mkt, auc=auc, fut=fut,
               groups=groups, all_q=lambda: all_q)
    status.update(source=src.name, scan=len(scan), phase="等待開盤")
    if "--check" in sys.argv:
        say("檢查完成。")
        return

    last_cum = {}
    all_q = {}
    fast_set = set(fast)

    def handle(qs):
        alerts, tape = [], []
        for q in qs:
            if not q.get("code"):
                continue
            mkt.update(q)
            fut.on_quote(q)
            if q["code"] in etfs:
                etf.on_quote(q)
                continue
            auc.on_quote(q)
            alerts += det.update(q)
            if q["price"] and q["ref"]:
                all_q[q["code"]] = (q["price"], q["ref"])
            if q["code"] in fast_set:
                last_q[q["code"]] = q
            if q["code"] in tw_sides:
                alerts += tw.update(q)
                c0 = last_cum.get(q["code"])
                if q["cumvol"] is not None and q["cumvol"] != c0:
                    last_cum[q["code"]] = q["cumvol"]
                    t = dt.datetime.fromtimestamp(q["ts"], TZ).strftime("%H:%M:%S.%f")[:12]
                    g = lambda v: f"{v:g}" if v is not None else ""
                    tape.append([t, q["code"], g(q["price"]), g(q["cumvol"]),
                                 g(q["cumvol"] - c0) if c0 is not None else "", g(q["last_vol"]),
                                 q["tick_type"], g(q["bid1"]), g(q["ask1"])])
        out.emit(alerts)
        out.tape(tape)
        if qs:
            status["last_quote"] = max(q["ts"] for q in qs)
        return len(qs)

    twap_logged = [0.0]
    last_beat = [0.0]

    def etf_poll():
        try:
            alerts = etf.poll()
            if alerts is not None:
                out.emit(alerts)
        except Exception as e:
            say(f"{now():%H:%M:%S} ETF 預估淨值抓取失敗（{e}）")
        fut.start()
        out.emit(fut.drain())
        try:                                    # 預估數字都存下來，晚上 --calibrate 對答案
            auc.tick()
            mkt.state()
            t = now()
            if time.time() - twap_logged[0] >= 1800 or (t.hour == 13 and t.minute >= 24 and twap_logged[0] < time.time() - 120):
                twap_logged[0] = time.time()
                log_twap_est(tw, t)
                log_twap_vol(tw, t)
        except Exception as e:
            say(f"{now():%H:%M:%S} 預估紀錄失敗（{e}）")

    def summary():
        if det.init_locked:
            say(f"開場時已鎖漲停 {len(det.init_locked)} 檔：" + "、".join(det.init_locked))
        n = sum(1 for r in etf.rows if abs(r["prem"]) >= cfg["etf_premium_pct"] and r["liq"] >= cfg["etf_liq_min_yi"])
        if n:
            say(f"目前折溢價超過 ±{cfg['etf_premium_pct']}% 的 ETF {n} 檔（見畫面 ETF 折溢價），之後新跨過門檻的才會警示")

    rounds, fails, got, round_start = 0, 0, 0, time.time()
    tiers, tiers_pro = None, "unset"
    fm_backup, fm_retry = None, 0.0
    pool = concurrent.futures.ThreadPoolExecutor(max(1, cfg["fm_parallel"]))
    waited = 0
    while True:
        t = now()
        if server and server.quit.is_set():
            say("從畫面結束程式。")
            return
        if not test and not in_session(t):
            if t.hour * 100 + t.minute > 1335 or t.weekday() >= 5:
                status["phase"] = "已收盤" if t.weekday() < 5 else "休市"
                etf.save_flow()
                if auc.mis_thread and auc.mis_thread.is_alive():
                    auc.mis_thread.join(timeout=300)     # 收盤價還在追（最晚 13:40），追完會寫「最終」列
                say("已收盤，停止抓報價。" + ("畫面保留到你關掉視窗。" if server else ""))
                linger(server)
                return
            status["phase"] = "等待開盤"
            if waited % 60 == 0:
                say(f"{t:%H:%M} 尚未開盤，等候中…")
            waited += 1
            if server:
                server.quit.wait(1)
            else:
                time.sleep(1)
            continue
        status["phase"] = "盤中"
        try:
            if isinstance(src, FinMind):
                if tiers is None or src.pro != tiers_pro:
                    tiers_pro = src.pro
                    if src.pro is False and cfg["fm_fast_sec"] < 10:
                        cfg.update(fm_fast_sec=10, fm_full_sec=10, fm_max_per_hour=min(cfg["fm_max_per_hour"], 5500))
                        say("FinMind 是 Sponsor（每 10 秒更新），改成 10 秒問一次；TWAP 規律單需要 Sponsor Pro 才抓得準。")
                    tiers = plan_tiers(cfg, fast, full, slow, tiers)
                    status["tiers"] = [[t["name"], len(t["codes"]), t["sec"], 0] for t in tiers]
                    say("FinMind" + (" Sponsor Pro" if src.pro else " Sponsor" if src.pro is False else "") + "："
                        + "、".join(f"{t['name']} {len(t['codes'])} 檔每 {t['sec']:.0f} 秒" for t in tiers)
                        + f"（每小時約 {sum(len(t['batches']) * 3600 / t['sec'] for t in tiers):,.0f} 次，上限 {cfg['fm_max_per_hour']:,}）")
                tnow = time.time()
                # 一次只問一批：優先問到期的高頻層；正在掃一半的層接著掃
                t = next((t for t in tiers if t["i"] > 0 or tnow >= t["next"]), None)
                if t:
                    if t["i"] == 0:
                        t["start"] = tnow
                    chunk = t["batches"][t["i"]:t["i"] + max(1, cfg["fm_parallel"])]
                    if len(chunk) == 1:
                        handle(src.quotes(chunk[0]))
                    else:                       # 幾批同時送，回來再依序處理
                        for qs in pool.map(src.quotes, chunk):
                            handle(qs)
                    t["i"] += len(chunk)
                    if t["i"] >= len(t["batches"]):
                        t["i"], t["next"] = 0, t["start"] + t["sec"]
                        t["round_sec"] = time.time() - t["start"]
                        status["tiers"] = [[x["name"], len(x["codes"]), x["sec"], x["round_sec"]] for x in tiers]
                    has_main = any(x["name"] == "主要" for x in tiers)
                    beat = t["name"] == "主要" if has_main else (t is tiers[0] and time.time() - last_beat[0] >= 4.5)
                    if beat and t["i"] == 0:   # 主要層掃完一輪（沒有主要層時：每秒層約每 5 秒算一輪）
                        last_beat[0] = time.time()
                        rounds += 1
                        etf_poll()
                        out.emit(det.group_check(time.time()))
                        if rounds == 1:
                            summary()
                        status["round_sec"] = t["round_sec"]
                        if rounds == 1 or rounds % 200 == 0:
                            say(f"{now():%H:%M:%S} 第 {rounds} 輪，耗時 {t['round_sec']:.1f} 秒，這小時已問 FinMind {len(src.calls)} 次")
                        if test and rounds >= max_rounds:
                            say("測試完成。")
                            return
                out.emit(tw.cross_check(time.time()))
                busy = any(t["i"] > 0 for t in tiers)
                wait = 0 if busy else min(t["next"] for t in tiers) - time.time()
                time.sleep(max(wait, 0.02))
            elif fm_backup and time.time() >= fm_retry:   # 從 FinMind 退到 MIS 的：定時試回去
                fm_retry = time.time() + 120
                try:
                    fm_backup.quotes(fast[:1] or ["2330"])
                    say("FinMind 恢復了，換回 FinMind。")
                    src, fm_backup, tiers = fm_backup, None, None
                    fails = 0
                    continue
                except Exception as e2:
                    say(f"FinMind 還是失敗（{e2}），繼續用 MIS")
            if isinstance(src, Mis):            # MIS：照舊一批一批輪流問
                bsz = cfg["batch_size"]
                codes = sorted(fast) + full     # MIS 不掃全市場（會被封鎖）
                batches = [codes[i:i + bsz] for i in range(0, len(codes), bsz)]
                for b in batches:
                    got += handle(src.quotes(b))
                    time.sleep(cfg["request_gap_sec"])
                    etf_poll()
                    out.emit(tw.cross_check(time.time()))
                out.emit(det.group_check(time.time()))
                rounds += 1
                if rounds == 1:
                    summary()
                if rounds == 1 or rounds % 20 == 0:
                    say(f"{now():%H:%M:%S} 第 {rounds} 輪，收到 {got} 檔報價，耗時 {time.time() - round_start:.0f} 秒")
                got, round_start = 0, time.time()
                if test and rounds >= max_rounds:
                    say("測試完成。")
                    return
            fails = 0
            status["error"] = ""
            if isinstance(src, FinMind):
                status.update(plan="Sponsor Pro" if src.pro else "Sponsor" if src.pro is False else "",
                              source="FinMind")
            else:
                status.update(plan="", source="MIS")
            if isinstance(src, FinMind):
                status["calls_hr"] = len(src.calls)
        except Exception as e:
            fails += 1
            status["error"] = f"{now():%H:%M:%S} {src.name} 請求失敗：{e}"
            wait = min(10 * fails, 120) if isinstance(src, FinMind) else min(60 * fails, 300)
            say(f"{now():%H:%M:%S} {src.name} 請求失敗（{e}），{wait} 秒後重試")
            msg = str(e)
            if isinstance(src, FinMind) and ("HTTP 402" in msg or "HTTP 429" in msg or "upper limit" in msg):
                wait = 60                       # 次數用完：等一下再試，不換 MIS（MIS 掃不了全市場）
                say("FinMind 回報請求次數到上限，60 秒後再試；若一直這樣請調低 fm_max_per_hour 或拉長 fm_slow_sec")
            elif isinstance(src, FinMind) and fails >= 3:
                say(f"FinMind 連續失敗 {fails} 次，先改用 MIS，之後每 2 分鐘試一次 FinMind，好了就換回來。")
                fm_backup, fm_retry = src, time.time() + 120
                src, tiers = Mis(info), None
            time.sleep(wait)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
