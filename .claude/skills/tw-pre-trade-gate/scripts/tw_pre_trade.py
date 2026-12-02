#!/usr/bin/env python3
"""下單前檢核（美股版 pre-trade-discipline-gate 的台股版）。

  python tw_pre_trade.py --code 3017 --entry 2830 --stop 2650 --shares 1000 \
      --setup 內部人買 --thesis "董監大買＋族群轉強" [--equity 3000000]

結果：GO（可以下單）/ REVIEW_REQUIRED（有疑慮，要自己確認）/ NO_GO（不要下）。
檢查：盤勢方針、回撤斷路器、有沒有寫論點與停損、單筆風險、流動性、處置／注意股、
未來 5 個交易日的除權息／減資／法說、前一天大虧（報復性交易）、停損距離。
決定會記到 $TIDE_JOURNAL_DIR/gate_log.json，月檢討時可以對照。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve()
SK = HERE.parents[2]
sys.path.insert(0, str(SK / "tw-trading-navigator" / "lib"))
sys.path.insert(0, str(SK / "tw-position-sizer" / "scripts"))
sys.path.insert(0, str(SK / "tw-drawdown-breaker" / "scripts"))
import twdata  # noqa: E402
import tw_position_sizer as ps  # noqa: E402
import tw_drawdown as dd  # noqa: E402

ORDER = {"GO": 0, "REVIEW_REQUIRED": 1, "NO_GO": 2}


def trading_days_ahead(start: date, n: int) -> list[str]:
    hol = {r["date"] for r in twdata.read_csv_rows(twdata.DATA / "calendar" / "holidays.csv")}
    out, d = [], pd.Timestamp(start)
    while len(out) < n:
        d += pd.Timedelta(days=1)
        if d.weekday() < 5 and d.strftime("%Y-%m-%d") not in hol:
            out.append(d.strftime("%Y-%m-%d"))
    return out


def regime_status(path: str | None) -> dict | None:
    if path and Path(path).exists():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    sys.path.insert(0, str(SK / "tw-market-regime" / "scripts"))
    import tw_regime  # noqa: E402

    panel = twdata.load_panel("2022-01-01")
    ind, _ = tw_regime.compute_indicators(panel, 1.0)
    return tw_regime.score_row(ind, len(ind) - 1)


def check(a) -> dict:
    checks = []

    def add(level, item, msg):
        checks.append({"level": level, "item": item, "msg": msg})

    today = date.fromisoformat(a.date) if a.date else date.today()
    long = a.side == "long"
    snap = ps.stock_snapshot(a.code)
    if not snap:
        add("NO_GO", "代號", f"repo 裡找不到 {a.code} 的股價")
        return {"decision": "NO_GO", "checks": checks}
    entry = a.entry or snap["close"]

    # 1 書面計畫
    if not a.thesis or not a.stop:
        add("NO_GO", "計畫", "沒寫論點或沒設停損：先寫下為什麼買、錯了在哪裡出場")
    else:
        add("GO", "計畫", f"論點：{a.thesis}；停損 {a.stop:g}")

    # 2 盤勢方針
    reg = regime_status(a.regime_json)
    if reg:
        rec = reg["recommendation"]
        txt = f"盤勢 {reg['composite']} 分，{rec}，持股上限約 {reg['ceiling']}%（{reg['date']}）"
        if long and rec == "CASH_PRIORITY":
            add("NO_GO", "盤勢", txt + "：現金優先時不開新多單")
        elif long and rec == "REDUCE_ONLY":
            add("REVIEW_REQUIRED", "盤勢", txt + "：只減不加，新多單要有特別理由")
        else:
            add("GO", "盤勢", txt)

    # 3 回撤斷路器
    equity = a.equity
    try:
        nav = dd.evaluate(dd.load_nav(twdata.private_dir() / "daily_nav_2026.csv"), dd.DEFAULTS)
        last = nav.iloc[-1]
        equity = equity or float(last["nav"])
        stale = (pd.Timestamp(today) - last["date"]).days
        msg = f"{last['date']:%Y-%m-%d} 狀態 {last['status']}：{last['reason'] or '無觸發'}"
        if stale > 3:
            add("REVIEW_REQUIRED", "斷路器", msg + f"（淨值檔 {stale} 天沒更新，先整理 Email 日報表）")
        elif last["status"] == "HALTED":
            add("NO_GO", "斷路器", msg)
        elif last["status"] == "CAUTION":
            add("REVIEW_REQUIRED", "斷路器", msg + "：新倉風險減半")
        else:
            add("GO", "斷路器", msg)
        if last["ret"] <= -0.02 and stale <= 3:
            add("REVIEW_REQUIRED", "情緒", f"前一個交易日虧 {last['ret']:.1%}：確認這筆不是想凹回來")
    except SystemExit as e:
        add("REVIEW_REQUIRED", "斷路器", f"讀不到淨值檔（{e}）")

    # 4 單筆風險與流動性
    if a.stop and equity:
        shares = a.shares
        risk_ps = abs(entry - a.stop) + ps.round_trip_cost_per_share(entry, a.stop, a.fee_discount, "etf" if snap["etf"] else "stock")
        if shares:
            risk = risk_ps * shares
            pct = risk / equity * 100
            lvl = "GO" if pct <= a.risk_pct * 1.05 else ("REVIEW_REQUIRED" if pct <= a.risk_pct * 2 else "NO_GO")
            add(lvl, "風險", f"{shares:,} 股，停損虧 {risk:,.0f}（淨值 {pct:.2f}%，上限 {a.risk_pct}%）")
            pos_val = shares * entry
            if snap["liq5_yi"] and pos_val > snap["liq5_yi"] * 1e8 * 0.01:
                add("REVIEW_REQUIRED", "流動性", f"部位 {pos_val / 1e8:.2f} 億，超過近 5 日均成交值 {snap['liq5_yi']:.2f} 億的 1%，出場會有滑價")
        else:
            sz = ps.size_stock(equity, entry, a.stop, a.risk_pct, a.fee_discount, "etf" if snap["etf"] else "stock",
                               liq_yi=snap["liq5_yi"])
            add("REVIEW_REQUIRED", "風險", f"沒給股數；依 {a.risk_pct}% 風險建議 {sz['shares']:,} 股（受限於{sz['binding_cap']}）")
        if snap["atr14"] and abs(entry - a.stop) < 0.5 * snap["atr14"]:
            add("REVIEW_REQUIRED", "停損", f"停損距離 {abs(entry - a.stop):g} 不到 0.5 倍 ATR（{snap['atr14']:.1f}），容易被洗")
    if snap["liq5_yi"] < 1:
        add("REVIEW_REQUIRED", "流動性", f"近 5 日均成交值 {snap['liq5_yi']:.2f} 億 < 1 億")

    # 5 處置／注意股
    t = today.isoformat()
    for r in twdata.read_csv_rows(twdata.DATA / "alert" / "disposal.csv"):
        if r["code"] == a.code and r["start"] <= t <= r["end"]:
            add("REVIEW_REQUIRED", "處置", f"處置中 {r['start']}～{r['end']}（{r['measure']}，每 {r['interval']} 分鐘撮合）：要預收款券、流動性差")
        elif r["code"] == a.code and t < r["start"]:
            add("REVIEW_REQUIRED", "處置", f"已公告將處置 {r['start']}～{r['end']}")
    att = [r for r in twdata.read_csv_rows(twdata.DATA / "alert" / "attention.csv") if r["code"] == a.code]
    recent = [r for r in att if (today - date.fromisoformat(r["date"])).days <= 10]
    if recent:
        add("REVIEW_REQUIRED", "注意股", f"近 10 天被列注意股 {len(recent)} 次（最近 {recent[-1]['date']}），再多幾次可能進處置")
    near = [r for r in twdata.read_csv_rows(twdata.DATA / "alert" / "near.csv") if r["code"] == a.code and r["date"] >= (today - pd.Timedelta(days=3).to_pytimedelta()).isoformat()]
    if near:
        add("REVIEW_REQUIRED", "處置", f"接近處置：{near[-1]['situation']}")

    # 6 未來事件
    ahead = trading_days_ahead(today, 5)
    for r in twdata.read_csv_rows(twdata.DATA / "adjust" / "events.csv"):
        if r["code"] == a.code and t < r["date"] <= ahead[-1]:
            add("REVIEW_REQUIRED", "事件", f"{r['date']} {r['kind']}（{r['note'] or r['cash'] or ''}）：跳空、停損價要跟著調")
    for r in twdata.read_csv_rows(twdata.DATA / "conf" / "index.csv"):
        if r["code"] == a.code and t <= r["date"] <= ahead[-1]:
            add("REVIEW_REQUIRED", "事件", f"{r['date']} {r['time']} 法說會")

    decision = max((c["level"] for c in checks), key=ORDER.get, default="GO")
    return {"decision": decision, "code": a.code, "name": snap["name"], "entry": entry, "stop": a.stop,
            "shares": a.shares, "setup": a.setup, "thesis": a.thesis, "checks": checks,
            "at": datetime.now().isoformat(timespec="seconds")}


ZH = {"GO": "✅ 可以下單", "REVIEW_REQUIRED": "⚠️ 要自己確認", "NO_GO": "⛔ 不要下"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--code", required=True)
    ap.add_argument("--side", choices=["long", "short"], default="long")
    ap.add_argument("--entry", type=float)
    ap.add_argument("--stop", type=float)
    ap.add_argument("--shares", type=int)
    ap.add_argument("--setup")
    ap.add_argument("--thesis")
    ap.add_argument("--equity", type=float)
    ap.add_argument("--risk-pct", type=float, default=1.0)
    ap.add_argument("--fee-discount", type=float, default=1.0)
    ap.add_argument("--regime-json", help="tw_regime.py --json 的輸出；不給就現算（約 15 秒）")
    ap.add_argument("--date", help="假裝今天是哪天（回頭檢查用）")
    ap.add_argument("--no-log", action="store_true")
    a = ap.parse_args(argv)
    res = check(a)
    print(f"# 下單前檢核 {a.code} {res.get('name', '')}\n")
    print(f"**{ZH[res['decision']]}**（{res['decision']}）\n")
    print("| 結果 | 項目 | 說明 |")
    print("|---|---|---|")
    for c in sorted(res["checks"], key=lambda c: -ORDER[c["level"]]):
        print(f"| {c['level']} | {c['item']} | {c['msg']} |")
    if not a.no_log:
        p = twdata.journal_dir()
        p.mkdir(parents=True, exist_ok=True)
        log = p / "gate_log.json"
        rows = json.loads(log.read_text(encoding="utf-8")) if log.exists() else []
        rows.append(res)
        log.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
