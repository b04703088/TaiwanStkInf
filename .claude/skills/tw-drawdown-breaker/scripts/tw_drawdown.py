#!/usr/bin/env python3
"""帳戶回撤斷路器（美股版 drawdown-circuit-breaker 的台股版）。

讀 Leo 的每日淨值檔（三個帳戶加總，Email 日報表整理出來的；個人資料，不在 repo 內）：
  $TIDE_PRIVATE_DIR/daily_nav_2026.csv   欄位：日期, 合計淨值, 當日外部資金進出(...), 當日損益, ...

  python tw_drawdown.py                    # 今天能不能開新倉
  python tw_drawdown.py --history          # 今年每次觸發後，隔天起的損益（斷路器有沒有幫你省錢）
  python tw_drawdown.py --daily 2 --weekly 5 --monthly 8 --peak 15

狀態：NORMAL（正常）/ CAUTION（新倉風險減半）/ HALTED（暫停新倉，到解除日）。
出入金不算損益：用「當日損益 ÷ 前一日淨值」串成績效指數再算回撤。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tw-trading-navigator" / "lib"))
import twdata  # noqa: E402

DEFAULTS = {"daily": 2.0, "weekly": 5.0, "monthly": 8.0, "peak_caution": 10.0, "peak": 15.0,
            "streak_caution": 3, "streak_halt": 5}


def load_nav(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise SystemExit(f"找不到淨值檔 {path}（設定 TIDE_PRIVATE_DIR 或 --nav）")
    df = pd.read_csv(path, encoding="utf-8-sig")
    flow_col = next((c for c in df.columns if c.startswith("當日外部資金進出")), None)
    df = df.rename(columns={"日期": "date", "合計淨值": "nav", "當日損益": "pnl"})
    df["flow"] = df[flow_col] if flow_col else 0.0
    df["date"] = pd.to_datetime(df["date"])
    df = df[["date", "nav", "pnl", "flow"]].astype({"nav": float, "pnl": float, "flow": float})
    return df.sort_values("date").reset_index(drop=True)


def evaluate(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    d = df.copy()
    prev = d["nav"].shift(1)
    base = (prev + d["flow"].clip(lower=0)).fillna(d["nav"] - d["pnl"])  # 入金當天算進分母
    d["ret"] = d["pnl"] / base.where(base > 0)
    d["perf"] = (1 + d["ret"].fillna(0)).cumprod()
    d["dd_peak"] = d["perf"] / d["perf"].cummax() - 1
    wk = d["date"].dt.to_period("W-SUN")
    mo = d["date"].dt.to_period("M")
    d["wtd"] = d.groupby(wk)["ret"].transform(lambda s: (1 + s.fillna(0)).cumprod() - 1)
    d["mtd"] = d.groupby(mo)["ret"].transform(lambda s: (1 + s.fillna(0)).cumprod() - 1)
    streak, out = 0, []
    for r in d["ret"]:
        streak = streak + 1 if r is not None and r < 0 else 0
        out.append(streak)
    d["streak"] = out

    status, reason, until = [], [], []
    for i, r in d.iterrows():
        st, why, till = "NORMAL", [], None
        nxt_day = r["date"] + pd.offsets.BDay(1)
        if r["ret"] <= -cfg["daily"] / 100:
            st, till = "HALTED", nxt_day
            why.append(f"單日 {r['ret']:.1%} ≤ −{cfg['daily']}%")
        if r["wtd"] <= -cfg["weekly"] / 100:
            st, till = "HALTED", max(till or nxt_day, r["date"] + pd.offsets.Week(weekday=0))
            why.append(f"本週 {r['wtd']:.1%} ≤ −{cfg['weekly']}%")
        if r["mtd"] <= -cfg["monthly"] / 100:
            st, till = "HALTED", max(till or nxt_day, r["date"] + pd.offsets.MonthBegin(1))
            why.append(f"本月 {r['mtd']:.1%} ≤ −{cfg['monthly']}%")
        if r["dd_peak"] <= -cfg["peak"] / 100:
            st = "HALTED"
            why.append(f"距高點回撤 {r['dd_peak']:.1%} ≤ −{cfg['peak']}%（回到 −{cfg['peak_caution']}% 內才解除）")
        elif r["dd_peak"] <= -cfg["peak_caution"] / 100 and st == "NORMAL":
            st = "CAUTION"
            why.append(f"距高點回撤 {r['dd_peak']:.1%}")
        if r["streak"] >= cfg["streak_halt"]:
            st, till = "HALTED", till or nxt_day
            why.append(f"連虧 {r['streak']} 天")
        elif r["streak"] >= cfg["streak_caution"] and st == "NORMAL":
            st = "CAUTION"
            why.append(f"連虧 {r['streak']} 天")
        status.append(st)
        reason.append("；".join(why))
        until.append(till.strftime("%Y-%m-%d") if till is not None else "")
    d["status"], d["reason"], d["until"] = status, reason, until
    return d


def history_table(d: pd.DataFrame) -> list[dict]:
    """每次觸發 HALTED／CAUTION 後，隔 1 天、5 天的實際損益（看斷路器有沒有用）。"""
    rows = []
    for i in range(len(d) - 1):
        r = d.iloc[i]
        if r["status"] == "NORMAL" or not any(k in r["reason"] for k in ("單日", "本週", "本月", "連虧")):
            continue  # 只列新觸發；距高點回撤的長期暫停另外統計
        nx1 = d["pnl"].iloc[i + 1]
        nx5 = d["pnl"].iloc[i + 1:i + 6].sum()
        rows.append({"date": r["date"].strftime("%Y-%m-%d"), "status": r["status"], "reason": r["reason"],
                     "next1": nx1, "next5": nx5})
    return rows


ZH = {"NORMAL": "正常", "CAUTION": "警戒：新倉風險減半", "HALTED": "暫停新倉"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nav", help="淨值 CSV 路徑（預設 $TIDE_PRIVATE_DIR/daily_nav_2026.csv）")
    ap.add_argument("--daily", type=float, default=DEFAULTS["daily"])
    ap.add_argument("--weekly", type=float, default=DEFAULTS["weekly"])
    ap.add_argument("--monthly", type=float, default=DEFAULTS["monthly"])
    ap.add_argument("--peak", type=float, default=DEFAULTS["peak"])
    ap.add_argument("--peak-caution", type=float, default=DEFAULTS["peak_caution"])
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--json", help="另存 JSON（給 tw-pre-trade-gate 讀）")
    a = ap.parse_args(argv)
    cfg = dict(DEFAULTS, daily=a.daily, weekly=a.weekly, monthly=a.monthly, peak=a.peak, peak_caution=a.peak_caution)
    path = Path(a.nav) if a.nav else twdata.private_dir() / "daily_nav_2026.csv"
    d = evaluate(load_nav(path), cfg)
    last = d.iloc[-1]
    stale = (pd.Timestamp.now().normalize() - last["date"]).days

    print(f"# 回撤斷路器 {last['date']:%Y-%m-%d}")
    if stale > 3:
        print(f"\n> ⚠️ 淨值檔最新一天是 {last['date']:%Y-%m-%d}（{stale} 天前），要先更新 Email 日報表整理才準。")
    print(f"\n**狀態：{ZH[last['status']]}**" + (f"（解除日 {last['until']}）" if last["until"] else ""))
    if last["reason"]:
        print(f"\n觸發原因：{last['reason']}")
    print("\n| 項目 | 數值 | 門檻 |")
    print("|---|---|---|")
    print(f"| 合計淨值 | {last['nav']:,.0f} | |")
    print(f"| 當日 | {last['ret']:+.2%}（{last['pnl']:+,.0f}） | −{cfg['daily']}% |")
    print(f"| 本週 | {last['wtd']:+.2%} | −{cfg['weekly']}% |")
    print(f"| 本月 | {last['mtd']:+.2%} | −{cfg['monthly']}% |")
    print(f"| 距高點回撤（扣出入金） | {last['dd_peak']:+.2%} | 警戒 −{cfg['peak_caution']}% / 暫停 −{cfg['peak']}% |")
    print(f"| 連續虧損天數 | {int(last['streak'])} | 警戒 {cfg['streak_caution']} / 暫停 {cfg['streak_halt']} |")
    print(f"| 今年累計損益 | {d['pnl'].sum():+,.0f} | |")

    hist = history_table(d)
    if a.history:
        print("\n## 今年觸發紀錄：觸發後隔天、隔 5 天的實際損益")
        print("| 日期 | 狀態 | 原因 | 隔天 | 之後 5 天 |")
        print("|---|---|---|---|---|")
        for h in hist:
            print(f"| {h['date']} | {ZH[h['status']]} | {h['reason']} | {h['next1']:+,.0f} | {h['next5']:+,.0f} |")
        halted = [h for h in hist if h["status"] == "HALTED"]
        if halted:
            tot = sum(h["next1"] for h in halted)
            print(f"\n共 {len(halted)} 天觸發暫停；這些天的隔天損益合計 {tot:+,.0f}"
                  f"（負數＝如果停手可以少虧；但部位停手不等於損益歸零，只是參考）。")
        peak_days = d[d["dd_peak"] <= -cfg["peak"] / 100]
        if len(peak_days):
            print(f"\n距高點回撤超過 {cfg['peak']}% 的天數：{len(peak_days)} 天（{peak_days['date'].iloc[0]:%Y-%m-%d} 起），"
                  f"績效指數高點在 {d.loc[d['perf'].idxmax(), 'date']:%Y-%m-%d}。")
        print(f"\n參考：今年日報酬標準差 {d['ret'].std():.1%}。門檻要跟自己的波動相配，太緊會天天觸發，可用 --daily 等參數調。")
    if a.json:
        out = {"date": f"{last['date']:%Y-%m-%d}", "status": last["status"], "until": last["until"],
               "reason": last["reason"], "nav": last["nav"], "dd_peak": last["dd_peak"], "stale_days": stale}
        Path(a.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
