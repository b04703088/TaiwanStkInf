#!/usr/bin/env python3
"""台股部位大小計算（美股版 position-sizer 的台股版）。

台股規則已內建：1 張 = 1000 股（可零股）、升降單位（tick）、漲跌停 ±10%、手續費 0.1425%×折扣、
證交稅（股票 0.3%、ETF 0.1%、當沖 0.15%）、融資自備 4 成、期貨每點價值（大台 200、小台 50、微台 10）。

  # 帳戶 300 萬，每筆最多虧 1%，進 2330 停損 1,380
  python tw_position_sizer.py --equity 3000000 --code 2330 --entry 1450 --stop 1380

  # 用 ATR 自動定停損（2 倍 ATR），帳戶淨值讀私人淨值檔最新一天
  python tw_position_sizer.py --from-nav --code 3017 --atr-mult 2

  # 期貨：小台，停損 300 點
  python tw_position_sizer.py --equity 3000000 --futures MTX --stop-points 300
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tw-trading-navigator" / "lib"))
import twdata  # noqa: E402

LOT = 1000
FEE = 0.001425
TAX = {"stock": 0.003, "etf": 0.001, "daytrade": 0.0015}
FUT_POINT = {"TX": 200, "MTX": 50, "TMF": 10}


def tick_size(price: float, etf: bool = False) -> float:
    if etf:
        return 0.01 if price < 50 else 0.05
    for lim, t in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1.0)):
        if price < lim:
            return t
    return 5.0


def round_tick(price: float, etf: bool = False, direction: str = "nearest") -> float:
    t = tick_size(price, etf)
    q = price / t
    q = math.floor(q + 1e-9) if direction == "down" else math.ceil(q - 1e-9) if direction == "up" else round(q)
    return round(q * t, 2)


def limit_prices(prev_close: float, etf: bool = False) -> tuple[float, float]:
    return round_tick(prev_close * 1.1, etf, "down"), round_tick(prev_close * 0.9, etf, "up")


def round_trip_cost_per_share(entry: float, exit_: float, fee_discount: float, tax_kind: str) -> float:
    return entry * FEE * fee_discount + exit_ * FEE * fee_discount + exit_ * TAX[tax_kind]


def size_stock(equity: float, entry: float, stop: float, risk_pct: float = 1.0, fee_discount: float = 1.0,
               tax_kind: str = "stock", max_pos_pct: float = 20.0, liq_yi: float | None = None,
               max_liq_pct: float = 1.0, margin: bool = False, odd_lot: bool = True) -> dict:
    if entry <= 0 or stop <= 0 or equity <= 0:
        raise ValueError("equity / entry / stop 要大於 0")
    long = stop < entry
    per_share = abs(entry - stop) + round_trip_cost_per_share(entry, stop, fee_discount, tax_kind)
    risk_budget = equity * risk_pct / 100
    by_risk = risk_budget / per_share
    caps = {"風險預算": by_risk, "單檔上限": equity * max_pos_pct / 100 / entry}
    if liq_yi:
        caps["流動性（近5日均成交值）"] = liq_yi * 1e8 * max_liq_pct / 100 / entry
    binding = min(caps, key=caps.get)
    shares = caps[binding]
    shares = int(shares) if odd_lot else int(shares // LOT) * LOT
    lots, odd = divmod(shares, LOT)
    notional = shares * entry
    cash_needed = notional * (0.4 if margin else 1.0) + entry * shares * FEE * fee_discount
    r = abs(entry - stop)
    sign = 1 if long else -1
    return {
        "direction": "做多" if long else "放空",
        "shares": shares, "lots": lots, "odd_shares": odd,
        "notional": round(notional), "cash_needed": round(cash_needed),
        "risk_ntd": round(shares * per_share), "risk_pct_actual": round(shares * per_share / equity * 100, 3),
        "position_pct": round(notional / equity * 100, 2),
        "binding_cap": binding, "caps_shares": {k: int(v) for k, v in caps.items()},
        "per_share_risk_incl_cost": round(per_share, 3),
        "targets": {f"{k}R": round_tick(entry + sign * k * r, tax_kind == "etf") for k in (1, 2, 3)},
    }


def size_futures(equity: float, contract: str, stop_points: float, risk_pct: float = 1.0,
                 margin_per_lot: float | None = None, max_margin_pct: float = 30.0) -> dict:
    pv = FUT_POINT[contract]
    per_lot = stop_points * pv
    by_risk = equity * risk_pct / 100 / per_lot
    caps = {"風險預算": by_risk}
    if margin_per_lot:
        caps["保證金占淨值上限"] = equity * max_margin_pct / 100 / margin_per_lot
    binding = min(caps, key=caps.get)
    n = int(caps[binding])
    return {"contract": contract, "point_value": pv, "lots": n, "risk_ntd": n * per_lot,
            "risk_pct_actual": round(n * per_lot / equity * 100, 3), "binding_cap": binding,
            "margin_needed": n * margin_per_lot if margin_per_lot else None}


# ---------------------------------------------------------------- 從 repo 取個股資料

def stock_snapshot(code: str, n: int = 30) -> dict | None:
    files = twdata.price_files()[-(n + 1):]
    rows = []
    for f in files:
        for r in twdata.read_csv_rows(f):
            if r["code"] == code:
                rows.append(r)
    if not rows:
        return None
    for r in rows:
        for k in ("open", "high", "low", "close", "value"):
            try:
                r[k] = float(r[k])
            except (TypeError, ValueError):
                r[k] = float("nan")
    trs = []
    for prev, cur in zip(rows, rows[1:]):
        trs.append(max(cur["high"] - cur["low"], abs(cur["high"] - prev["close"]), abs(cur["low"] - prev["close"])))
    atr = sum(trs[-14:]) / len(trs[-14:]) if trs else float("nan")
    vals = [r["value"] for r in rows[-5:] if not math.isnan(r["value"])]
    return {"code": code, "name": rows[-1]["name"], "date": rows[-1]["date"], "close": rows[-1]["close"],
            "atr14": atr, "liq5_yi": sum(vals) / 5 / 1e8 if vals else 0.0, "etf": code.startswith("00")}


def latest_nav() -> tuple[str, float] | None:
    p = twdata.private_dir() / "daily_nav_2026.csv"
    rows = twdata.read_csv_rows(p)
    if not rows:
        return None
    last = rows[-1]
    return last["日期"], float(last["合計淨值"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--equity", type=float, help="帳戶淨值（元）")
    ap.add_argument("--from-nav", action="store_true", help="淨值讀 TIDE_PRIVATE_DIR/daily_nav_2026.csv 最新一天")
    ap.add_argument("--risk-pct", type=float, default=1.0, help="每筆最多虧淨值的 %%，預設 1")
    ap.add_argument("--code")
    ap.add_argument("--entry", type=float, help="進場價，不給就用最新收盤")
    ap.add_argument("--stop", type=float, help="停損價")
    ap.add_argument("--atr-mult", type=float, help="停損 = 進場 − N×ATR14（沒給 --stop 時用）")
    ap.add_argument("--short", action="store_true", help="放空（搭配 --atr-mult）")
    ap.add_argument("--fee-discount", type=float, default=1.0, help="手續費折數，例如 0.28")
    ap.add_argument("--daytrade", action="store_true", help="當沖（證交稅 0.15%%）")
    ap.add_argument("--margin", action="store_true", help="融資（自備 4 成）")
    ap.add_argument("--board-lot", action="store_true", help="只買整張")
    ap.add_argument("--max-pos-pct", type=float, default=20.0, help="單檔最多占淨值 %%")
    ap.add_argument("--max-liq-pct", type=float, default=1.0, help="部位最多占近 5 日均成交值 %%")
    ap.add_argument("--futures", choices=sorted(FUT_POINT))
    ap.add_argument("--stop-points", type=float)
    ap.add_argument("--fut-margin", type=float, help="每口原始保證金")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    equity, src = a.equity, "輸入"
    if equity is None and a.from_nav:
        nav = latest_nav()
        if not nav:
            raise SystemExit(f"讀不到 {twdata.private_dir()}/daily_nav_2026.csv")
        src, equity = f"私人淨值檔 {nav[0]}", nav[1]
    if not equity:
        raise SystemExit("請給 --equity 或 --from-nav")

    if a.futures:
        if not a.stop_points:
            raise SystemExit("期貨要給 --stop-points")
        res = size_futures(equity, a.futures, a.stop_points, a.risk_pct, a.fut_margin)
        res["equity"], res["equity_source"] = equity, src
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        print(f"# 期貨部位 {a.futures}（每點 {res['point_value']} 元）")
        print(f"- 淨值 {equity:,.0f}（{src}），每筆風險 {a.risk_pct}% = {equity * a.risk_pct / 100:,.0f}")
        print(f"- 停損 {a.stop_points:g} 點 → 每口風險 {a.stop_points * res['point_value']:,.0f}")
        print(f"- **建議 {res['lots']} 口**，實際風險 {res['risk_ntd']:,.0f}（{res['risk_pct_actual']}%），受限於「{res['binding_cap']}」")
        if res["margin_needed"]:
            print(f"- 原始保證金 {res['margin_needed']:,.0f}")
        return

    snap = stock_snapshot(a.code) if a.code else None
    entry = a.entry or (snap["close"] if snap else None)
    if entry is None:
        raise SystemExit("請給 --entry 或 --code")
    stop = a.stop
    if stop is None and a.atr_mult and snap:
        stop = entry + a.atr_mult * snap["atr14"] * (1 if a.short else -1)
    if stop is None:
        raise SystemExit("請給 --stop 或 --atr-mult")
    etf = bool(snap and snap["etf"])
    stop = round_tick(stop, etf)
    tax_kind = "daytrade" if a.daytrade else ("etf" if etf else "stock")
    res = size_stock(equity, entry, stop, a.risk_pct, a.fee_discount, tax_kind, a.max_pos_pct,
                     snap["liq5_yi"] if snap else None, a.max_liq_pct, a.margin, not a.board_lot)
    res.update(equity=equity, equity_source=src, entry=entry, stop=stop, snapshot=snap)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    title = f"{snap['code']} {snap['name']}" if snap else (a.code or "")
    print(f"# 部位大小 {title}")
    print(f"- 淨值 {equity:,.0f}（{src}），每筆風險 {a.risk_pct}% = {equity * a.risk_pct / 100:,.0f}")
    print(f"- {res['direction']}：進場 {entry:g}，停損 {stop:g}（每股風險含成本 {res['per_share_risk_incl_cost']}）")
    if snap:
        up, dn = limit_prices(snap["close"], etf)
        print(f"- {snap['date']} 收 {snap['close']:g}，ATR14 {snap['atr14']:.2f}（停損距離 = {abs(entry - stop) / snap['atr14']:.1f} 倍 ATR），"
              f"明日漲停 {up:g} / 跌停 {dn:g}，近 5 日均成交值 {snap['liq5_yi']:.2f} 億")
        dist = abs(entry - stop)
        if dist < 0.5 * snap["atr14"]:
            print("- ⚠️ 停損距離不到 0.5 倍 ATR，日常波動就可能洗掉")
        if dist / entry > 0.10:
            print("- ⚠️ 停損距離超過 10%（一根漲跌停）：跌停鎖死時停損單出不掉，實際虧損可能更大")
        if abs(entry / snap["close"] - 1) > 0.10:
            print(f"- ⚠️ 進場價離最新收盤 {snap['close']:g} 超過 10%，確認價格有沒有打錯")
    lot_txt = f"{res['lots']} 張" + (f" + {res['odd_shares']} 股零股" if res["odd_shares"] else "")
    print(f"- **建議 {res['shares']:,} 股（{lot_txt}）**，市值 {res['notional']:,.0f}（占淨值 {res['position_pct']}%），"
          f"需要資金 {res['cash_needed']:,.0f}{'（融資自備 4 成）' if a.margin else ''}")
    print(f"- 實際風險 {res['risk_ntd']:,.0f}（{res['risk_pct_actual']}%），受限於「{res['binding_cap']}」；"
          + "、".join(f"{k} {v:,} 股" for k, v in res["caps_shares"].items()))
    print(f"- 目標價：" + "、".join(f"{k} {v:g}" for k, v in res["targets"].items()))


if __name__ == "__main__":
    main()
