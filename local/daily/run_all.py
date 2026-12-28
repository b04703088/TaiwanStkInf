# -*- coding: utf-8 -*-
"""潮汐本機資料：一份設定、一次跑完全部（Windows 工作排程器每天叫一次）。

依序：
  1. 分點  broker/fetch_broker.py      （FinMind TaiwanStockTradingDailyReport）
  2. 逐筆  tick/fetch_ticks.py          （FinMind TaiwanStockPriceTick，全部股票）
  3. 回測資料 backtest/sync.py          （從潮汐 repo 同步日K、法人、借券、當沖）
  4. 比對  check_data.py                （回測資料抽 3 天跟 FinMind 對，結果在 check/）
  0. 證期局 sfb_upload.py               （CB 申報案件彙總表 → 潮汐 repo；GitHub 主機被證期局擋，最先跑、幾秒鐘）

FinMind token 只寫在這裡的 settings.json，用環境變數 FINMIND_TOKEN 傳給各工具。
每次先問 FinMind 一次判斷是不是 Sponsor Pro：
  Pro      分點、逐筆都用「整天全市場一次下載」，從 start 一路補到今天（缺的才抓）
  Sponsor  改逐檔抓，只補最近 sponsor_recent_days 天（全歷史逐檔太慢）
某一項失敗不影響下一項；紀錄在 logs/<日期>.log。
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "settings.json"
LOGS = HERE / "logs"
API = "https://api.finmindtrade.com/api/v4"

DEFAULT = {
    "finmind_token": "",
    "start": "2023-01-01",
    "tick_start": "2023-01-01",
    "sponsor_recent_days": 14,
    "jobs": {"sfb": True, "broker": True, "tick": True, "backtest_sync": True, "check": True},
    "github_token": "",
    "folders": {"broker": "", "tick": "", "backtest": ""},
}

LOGF = None


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    if LOGF:
        LOGF.write(line + "\n")
        LOGF.flush()


def load_settings():
    if not SETTINGS.exists():
        sys.exit(f"找不到 {SETTINGS}，請先執行 setup.ps1。")
    cfg = json.loads(json.dumps(DEFAULT))
    user = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    desk = HERE.parent
    for name in ("broker", "tick", "backtest"):
        cfg["folders"][name] = Path(cfg["folders"].get(name) or desk / name)
    return cfg


def recent_weekdays(n=7):
    d = dt.date.today()
    if dt.datetime.now().hour < 19:
        d -= dt.timedelta(days=1)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out


def is_pro(token):
    """試抓最近幾個平日的整天分點檔：拿到下載網址＝Pro；被拒＝Sponsor。"""
    import requests
    h = {"Authorization": f"Bearer {token}"}
    for d in recent_weekdays():
        try:
            r = requests.get(f"{API}/storage_objects", headers=h, allow_redirects=False, timeout=60,
                             params={"dataset": "TaiwanStockTradingDailyReport", "date": d.isoformat()})
        except Exception as e:  # noqa
            log(f"判斷會員等級時連線失敗：{e}")
            return None
        if r.status_code in (200, 301, 302, 303, 307, 308):
            return True
        t = r.text.lower()
        if r.status_code in (401, 403) or "level" in t or "sponsorpro" in t or "permission" in t:
            return False
        # 404 / 沒資料（休市日）→ 試前一天
    return None


def run(name, folder, args, env):
    script = folder / args[0]
    if not script.exists():
        log(f"[{name}] 找不到 {script}，跳過（重跑 setup.ps1 會補下載）")
        return False
    log(f"[{name}] 開始：{' '.join(args)}")
    t0 = time.time()
    p = subprocess.Popen([sys.executable, "-u", *args], cwd=folder, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         encoding="utf-8", errors="replace")
    for line in p.stdout:
        line = line.rstrip()
        if line:
            log(f"[{name}] {line}")
    p.wait()
    ok = p.returncode == 0
    log(f"[{name}] {'完成' if ok else f'失敗（代碼 {p.returncode}）'}，花 {(time.time()-t0)/60:.1f} 分鐘")
    return ok


def prepare_tick_config(folder):
    """fetch_ticks.py 沒有 config.json 會停下來等人填；有 events_file 會只抓訊號股。這裡幫它設好。"""
    p = folder / "config.json"
    cfg = {}
    if p.exists():
        try:
            cfg = json.loads(p.read_text(encoding="utf-8-sig"))
        except ValueError:
            cfg = {}
    if cfg.get("events_file"):
        (folder / "config.json.bak").write_text(p.read_text(encoding="utf-8-sig"), encoding="utf-8")
        log(f"[逐筆] config.json 的 events_file（{cfg['events_file']}）會讓它只抓訊號股，每日排程先清掉；原檔備份在 config.json.bak")
        cfg["events_file"] = ""
    cfg.setdefault("finmind_token", "")
    cfg.setdefault("finmind_per_hour", 5800)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def pid_alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                             text=True, errors="replace").stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def take_lock():
    """排程和「立即更新」同時按，只讓一份跑。"""
    lock = HERE / "running.lock"
    if lock.exists():
        try:
            pid = int(lock.read_text().split()[0])
        except (ValueError, IndexError):
            pid = 0
        if pid and pid != os.getpid() and pid_alive(pid):
            log(f"已經有一份在跑（PID {pid}），這次不重複跑。進度看 logs 或 看紀錄.bat。")
            return None
    lock.write_text(f"{os.getpid()} {dt.datetime.now().isoformat(timespec='seconds')}")
    return lock


def main():
    global LOGF
    LOGS.mkdir(exist_ok=True)
    LOGF = (LOGS / f"{dt.date.today():%Y%m%d}.log").open("a", encoding="utf-8")
    cfg = load_settings()
    token = os.environ.get("FINMIND_TOKEN") or cfg["finmind_token"].strip()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    jobs = cfg["jobs"]
    lock = take_lock()
    if lock is None:
        return 0
    try:
        return _main(cfg, token, env, jobs)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def _main(cfg, token, env, jobs):
    log("===== 潮汐每日資料 開始 =====")

    pro = None
    if token and (jobs.get("broker") or jobs.get("tick")):
        env["FINMIND_TOKEN"] = token
        pro = is_pro(token)
        log({True: "FinMind 會員：Sponsor Pro（整天下載，補完整歷史）",
             False: "FinMind 會員：Sponsor（逐檔抓，只補最近幾天）",
             None: "判斷不出會員等級，當成 Sponsor 處理"}[pro])
    elif jobs.get("broker") or jobs.get("tick"):
        log("settings.json 沒有 finmind_token，分點和逐筆跳過")

    recent = (dt.date.today() - dt.timedelta(days=int(cfg["sponsor_recent_days"]))).isoformat()
    result = {}
    if jobs.get("sfb", True) and (HERE / "sfb_upload.py").exists():
        result["證期局"] = run("證期局", HERE, ["sfb_upload.py"], env)
    if token and jobs.get("broker"):
        start = cfg["start"] if pro else max(cfg["start"], recent)
        result["分點"] = run("分點", cfg["folders"]["broker"],
                           ["fetch_broker.py", "--start", start, "--mode", "pro" if pro else "sponsor"], env)
    if token and jobs.get("tick"):
        folder = cfg["folders"]["tick"]
        if (folder / "fetch_ticks.py").exists():
            prepare_tick_config(folder)
        tstart = cfg.get("tick_start") or cfg["start"]
        if pro:
            args = ["fetch_ticks.py", "--source", "finmind_day", "--start", tstart]
        else:
            args = ["fetch_ticks.py", "--source", "finmind", "--stocks", "ALL", "--start", max(tstart, recent)]
        result["逐筆"] = run("逐筆", folder, args, env)
    if jobs.get("backtest_sync"):
        result["回測資料"] = run("回測資料", cfg["folders"]["backtest"], ["sync.py"], env)
    if token and jobs.get("check"):
        # 每天抽查：最新 1 天＋隨機 2 個舊日子（約 12 次 FinMind）；完整比對手動跑 check_data.py --all
        result["比對"] = run("比對", HERE, ["check_data.py", "--days", "1", "--sample", "2"], env)

    log("===== 結束：" + "、".join(f"{k}{'OK' if v else '失敗'}" for k, v in result.items()) + " =====")
    return 0 if all(result.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
