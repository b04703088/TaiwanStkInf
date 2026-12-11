#!/usr/bin/env python3
"""台股盤勢打分＋持股水位（美股版 market-breadth-analyzer + uptrend-analyzer + exposure-coach 的台股版）。

只讀潮汐 repo 的 data/：每日股價（還原）、加權指數、三大法人、融資、台指 VIX、細分族群。

  python .claude/skills/tw-market-regime/scripts/tw_regime.py               # 今天的報告（Markdown）
  python .claude/skills/tw-market-regime/scripts/tw_regime.py --days 10     # 近 10 天分數走勢
  python .claude/skills/tw-market-regime/scripts/tw_regime.py --json out.json --min-liq 0.5

分數 0–100（100 = 健康）。決策：NEW_ENTRY_ALLOWED（可新增部位）/ REDUCE_ONLY（只減不加）/ CASH_PRIORITY（現金優先）。
這是「部位方針」不是買賣訊號。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tw-trading-navigator" / "lib"))
import twdata  # noqa: E402

W_BREADTH = {"level": 25, "cross": 20, "pctile": 10, "hilo": 15, "ad": 15, "diverge": 15}
W_UPTREND = {"level": 35, "groups": 25, "momentum": 25, "pctile": 15}
W_TOTAL = {"breadth": 0.40, "uptrend": 0.35, "overlay": 0.25}


def clip(x, lo=0.0, hi=100.0):
    return float(max(lo, min(hi, x)))


def interp(x, pts):
    xs, ys = zip(*pts)
    return float(np.interp(x, xs, ys))


def pctile(series: pd.Series, value) -> float:
    s = series.dropna()
    if len(s) < 20 or value is None or math.isnan(value):
        return float("nan")
    return float((s <= value).mean() * 100)


# ---------------------------------------------------------------- 指標（每天一列）

def compute_indicators(panel: twdata.Panel, min_liq: float) -> pd.DataFrame:
    c, h, lo = panel.close, panel.high, panel.low
    liq = twdata.liq5(panel)
    live = c.notna() & (liq >= min_liq)

    ma20 = c.rolling(20, min_periods=20).mean()
    ma50 = c.rolling(50, min_periods=50).mean()
    ma200 = c.rolling(200, min_periods=200).mean()
    hi250 = h.rolling(250, min_periods=200).max()
    lo250 = lo.rolling(250, min_periods=200).min()

    base200 = live & ma200.notna()
    above200 = (c > ma200) & base200
    n200 = base200.sum(axis=1)

    up = (c > ma20) & (c > ma200) & (ma50 > ma200) & (c >= lo250 * 1.3) & (c > c.shift(20))
    up = up & base200

    nh = (h >= hi250) & base200
    nl = (lo <= lo250) & base200
    chg = c.diff()
    adv = ((chg > 0) & live).sum(axis=1)
    dec = ((chg < 0) & live).sum(axis=1)

    ind = pd.DataFrame(index=c.index)
    ind["n"] = n200
    ind["pct200"] = above200.sum(axis=1) / n200.replace(0, np.nan)
    ind["pct50"] = ((c > ma50) & live & ma50.notna()).sum(axis=1) / (live & ma50.notna()).sum(axis=1).replace(0, np.nan)
    ind["b8"] = ind["pct200"].rolling(8).mean()
    ind["b200"] = ind["pct200"].rolling(200, min_periods=120).mean()
    ind["uptrend"] = up.sum(axis=1) / n200.replace(0, np.nan)
    ind["up10"] = ind["uptrend"].rolling(10).mean()
    ind["net_hl10"] = ((nh.sum(axis=1) - nl.sum(axis=1)) / n200.replace(0, np.nan)).rolling(10).mean()
    ind["nh"] = nh.sum(axis=1)
    ind["nl"] = nl.sum(axis=1)
    ind["ad10"] = adv.rolling(10).sum() / dec.rolling(10).sum().replace(0, np.nan)

    # 細分族群上升趨勢比例（族群內不套成交值濾網，族群本身就是精選名單）
    groups = twdata.load_groups()
    gr = {}
    for g, codes in groups.items():
        cols = [x for x in codes if x in up.columns]
        if len(cols) < 2:
            continue
        valid = ma200[cols].notna() & c[cols].notna()
        gr[g] = up[cols].sum(axis=1) / valid.sum(axis=1).replace(0, np.nan)
    gdf = pd.DataFrame(gr)
    g10 = gdf.rolling(10, min_periods=5).mean()
    ind["grp_frac_up40"] = (g10 >= 0.4).sum(axis=1) / g10.notna().sum(axis=1).replace(0, np.nan)
    ind["grp_frac_rising"] = (g10.diff(5) > 0).sum(axis=1) / g10.notna().sum(axis=1).replace(0, np.nan)

    tx = twdata.taiex().reindex(c.index).ffill()
    ind["taiex"] = tx
    ind["taiex_ma200"] = twdata.taiex().rolling(200).mean().reindex(c.index).ffill()
    return ind.join(overlay_inputs(c.index)), g10


def overlay_inputs(idx) -> pd.DataFrame:
    """台股專屬：外資 5 日累計、融資餘額 20 日變化、台指 VIX。"""
    out = pd.DataFrame(index=idx)
    try:
        inst = pd.read_csv(twdata.DATA / "market" / "inst.csv", parse_dates=["date"])
        f = inst.groupby("date")[["f", "fd"]].sum().sum(axis=1)
        out["foreign5"] = f.rolling(5).sum().reindex(idx) / 1e8  # 億
    except FileNotFoundError:
        out["foreign5"] = np.nan
    try:
        mg = pd.read_csv(twdata.DATA / "margin" / "summary.csv", parse_dates=["date"])
        amt = mg.groupby("date")["fin_amount"].sum()
        out["margin_chg20"] = (amt / amt.shift(20) - 1).reindex(idx).ffill(limit=3)
    except FileNotFoundError:
        out["margin_chg20"] = np.nan
    try:
        vix = pd.read_csv(twdata.DATA / "market" / "vix.csv", parse_dates=["date"]).set_index("date")["close"]
        out["vix"] = vix.reindex(idx).ffill(limit=3)
    except FileNotFoundError:
        out["vix"] = np.nan
    return out


# ---------------------------------------------------------------- 打分

def score_row(ind: pd.DataFrame, i: int) -> dict:
    r = ind.iloc[i]
    hist = ind.iloc[: i + 1]
    comp = {}

    # --- 寬度（站上 200 日線比例）
    b8, b200 = r["b8"], r["b200"]
    if not math.isnan(b8):
        s = interp(b8, [(0.15, 5), (0.3, 25), (0.45, 50), (0.6, 72), (0.75, 90), (0.85, 100)])
        if i >= 20 and not math.isnan(hist["b200"].iloc[-21]) and not math.isnan(b200):
            s += 8 if b200 > hist["b200"].iloc[-21] else -8
        if i >= 5:
            d5 = b8 - hist["b8"].iloc[-6]
            if b8 < (b200 if not math.isnan(b200) else 1) and d5 > 0:
                s += 8  # 低檔回升
            if b8 > (b200 if not math.isnan(b200) else 0) and d5 < 0:
                s -= 8  # 高檔轉弱
        comp["level"] = clip(s)
        if not math.isnan(b200):
            gap = b8 - b200
            s = 50 + gap * 250
            if i >= 5:
                s += 10 if b8 > hist["b8"].iloc[-6] else -10
            comp["cross"] = clip(s)
        comp["pctile"] = pctile(hist["b8"], b8)
    if not math.isnan(r["net_hl10"]):
        comp["hilo"] = clip(50 + r["net_hl10"] * 600)
    if not math.isnan(r["ad10"]) and r["ad10"] > 0:
        comp["ad"] = clip(50 + 55 * math.log2(r["ad10"]))
    if i >= 20 and not math.isnan(b8):
        tx_ret = r["taiex"] / hist["taiex"].iloc[-21] - 1
        db = b8 - hist["b8"].iloc[-21]
        if tx_ret > 0.02 and db < -0.05:
            s = 15  # 指數漲、寬度掉：頂部背離
        elif tx_ret > 0 and db < 0:
            s = 40
        elif tx_ret < -0.02 and db > 0.03:
            s = 85  # 指數跌、寬度改善：底部背離
        elif tx_ret > 0 and db >= 0:
            s = 70
        else:
            s = 35
        comp["diverge"] = s
    breadth = weighted(comp, W_BREADTH)

    # --- 上升趨勢參與
    uc = {}
    if not math.isnan(r["up10"]):
        uc["level"] = interp(r["up10"], [(0.03, 5), (0.08, 20), (0.15, 40), (0.25, 60), (0.35, 80), (0.45, 95), (0.55, 100)])
        uc["pctile"] = pctile(hist["up10"], r["up10"])
        if i >= 5:
            sl = r["up10"] - hist["up10"].iloc[-6]
            uc["momentum"] = clip(50 + sl * 1200)
    if not math.isnan(r["grp_frac_up40"]):
        uc["groups"] = clip(100 * (0.6 * r["grp_frac_up40"] + 0.4 * r["grp_frac_rising"]))
    uptrend = weighted(uc, W_UPTREND)

    # --- 台股籌碼／風險疊加
    ov, notes = 55.0, []
    f5 = r.get("foreign5", np.nan)
    if not math.isnan(f5):
        if f5 <= -1500:
            ov -= 20; notes.append(f"外資 5 日賣超 {f5:,.0f} 億")
        elif f5 <= -500:
            ov -= 10; notes.append(f"外資 5 日賣超 {f5:,.0f} 億")
        elif f5 >= 500:
            ov += 10; notes.append(f"外資 5 日買超 {f5:,.0f} 億")
    m20 = r.get("margin_chg20", np.nan)
    if not math.isnan(m20) and i >= 20:
        tx20 = r["taiex"] / hist["taiex"].iloc[-21] - 1
        if m20 > 0.08 and m20 > tx20 + 0.04:
            ov -= 12; notes.append(f"融資 20 日 +{m20:.1%}，跑贏指數（散戶追價）")
        elif m20 < -0.08:
            ov += 8; notes.append(f"融資 20 日 {m20:.1%}（去槓桿後籌碼較乾淨）")
    vix = r.get("vix", np.nan)
    if not math.isnan(vix):
        if vix >= 35:
            ov -= 20; notes.append(f"台指 VIX {vix:.1f} ≥ 35")
        elif vix >= 25:
            ov -= 8; notes.append(f"台指 VIX {vix:.1f}")
        elif vix < 18:
            ov += 5
    if not math.isnan(r["taiex_ma200"]):
        if r["taiex"] < r["taiex_ma200"]:
            ov -= 10; notes.append("加權指數在 200 日線下")
    overlay = clip(ov)

    parts = {"breadth": breadth, "uptrend": uptrend, "overlay": overlay}
    total = weighted({k: v for k, v in parts.items() if v is not None}, {k: w * 100 for k, w in W_TOTAL.items()})
    ceiling = exposure_ceiling(total) if total is not None else None
    rec = recommendation(total, vix)
    if rec == "NEW_ENTRY_ALLOWED" and not math.isnan(vix) and vix >= 35:
        ceiling = min(ceiling, 60)
    return {
        "date": ind.index[i].strftime("%Y-%m-%d"),
        "composite": round(total, 1) if total is not None else None,
        "breadth": round(breadth, 1) if breadth is not None else None,
        "uptrend": round(uptrend, 1) if uptrend is not None else None,
        "overlay": round(overlay, 1),
        "ceiling": ceiling,
        "recommendation": rec,
        "breadth_components": {k: round(v, 1) for k, v in comp.items() if not math.isnan(v)},
        "uptrend_components": {k: round(v, 1) for k, v in uc.items() if not math.isnan(v)},
        "overlay_notes": notes,
    }


def weighted(comp: dict, weights: dict):
    tot = wsum = 0.0
    for k, w in weights.items():
        v = comp.get(k)
        if v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        tot += v * w
        wsum += w
    return tot / wsum if wsum else None


def exposure_ceiling(score: float) -> int:
    """沿用原版 exposure-coach 的分數→持股上限對照。"""
    if score >= 80:
        return min(100, int(90 + (score - 80)))
    if score >= 65:
        return int(70 + (score - 65) * 1.3)
    if score >= 50:
        return int(50 + (score - 50) * 1.3)
    if score >= 35:
        return int(30 + (score - 35) * 1.3)
    if score >= 20:
        return int(10 + (score - 20) * 1.3)
    return max(0, int(score / 2))


def recommendation(score, vix) -> str:
    if score is None:
        return "REDUCE_ONLY"
    if score < 30:
        return "CASH_PRIORITY"
    if score < 50:
        return "REDUCE_ONLY"
    return "NEW_ENTRY_ALLOWED"


REC_ZH = {"NEW_ENTRY_ALLOWED": "可新增部位", "REDUCE_ONLY": "只減不加", "CASH_PRIORITY": "現金優先"}


def zone(score) -> str:
    if score is None:
        return "資料不足"
    for lo, name in ((80, "強勢"), (60, "健康"), (40, "中性"), (20, "轉弱")):
        if score >= lo:
            return name
    return "危險"


# ---------------------------------------------------------------- 回測：分數區間 → 之後 20 日加權指數報酬

def backtest(ind: pd.DataFrame, scores: list[dict], horizon: int = 20) -> list[dict]:
    tx = ind["taiex"]
    fwd = (tx.shift(-horizon) / tx - 1)
    rows = []
    df = pd.DataFrame(scores).set_index("date")
    df["fwd"] = [fwd.iloc[ind.index.get_loc(pd.Timestamp(d))] for d in df.index]
    df = df.dropna(subset=["fwd", "composite"])
    for rec in ("NEW_ENTRY_ALLOWED", "REDUCE_ONLY", "CASH_PRIORITY"):
        s = df[df["recommendation"] == rec]["fwd"]
        if len(s):
            rows.append({"rec": rec, "days": int(len(s)), "avg": float(s.mean()), "win": float((s > 0).mean()),
                         "worst": float(s.min())})
    return rows


def render(latest: dict, recent: list[dict], ind_row: pd.Series, bt: list[dict], g10_last: pd.Series,
           min_liq: float, stale_days: int) -> str:
    L = []
    L.append(f"# 台股盤勢打分 {latest['date']}")
    L.append("")
    if stale_days > 3:
        L.append(f"> ⚠️ 最新股價資料距今 {stale_days} 天，可能還沒更新。")
        L.append("")
    L.append(f"**綜合分數 {latest['composite']}（{zone(latest['composite'])}）→ {REC_ZH[latest['recommendation']]}，"
             f"持股上限約 {latest['ceiling']}%**")
    L.append("")
    L.append("| 分項 | 分數 | 權重 |")
    L.append("|---|---|---|")
    L.append(f"| 市場寬度（站上 200 日線） | {latest['breadth']} | 40% |")
    L.append(f"| 上升趨勢參與 | {latest['uptrend']} | 35% |")
    L.append(f"| 台股籌碼／風險疊加 | {latest['overlay']} | 25% |")
    L.append("")
    r = ind_row
    L.append("## 關鍵數字")
    L.append(f"- 樣本：普通股、近 5 日均成交值 ≥ {min_liq:g} 億，共 {int(r['n'])} 檔")
    L.append(f"- 站上 200 日線：{r['pct200']:.1%}（8 日均 {r['b8']:.1%}，200 日均 {r['b200']:.1%}）；站上 50 日線 {r['pct50']:.1%}")
    L.append(f"- 上升趨勢比例：{r['uptrend']:.1%}（10 日均 {r['up10']:.1%}）")
    L.append(f"- 52 週新高 {int(r['nh'])} 檔 / 新低 {int(r['nl'])} 檔；10 日漲跌家數比 {r['ad10']:.2f}")
    L.append(f"- 加權指數 {r['taiex']:,.0f}（200 日線 {r['taiex_ma200']:,.0f}）")
    for n in latest["overlay_notes"]:
        L.append(f"- {n}")
    L.append("")
    L.append("## 分項細節")
    L.append("寬度：" + "、".join(f"{k} {v}" for k, v in latest["breadth_components"].items()))
    L.append("")
    L.append("上升趨勢：" + "、".join(f"{k} {v}" for k, v in latest["uptrend_components"].items()))
    L.append("")
    if len(g10_last.dropna()):
        g = g10_last.dropna().sort_values(ascending=False)
        L.append("## 細分族群上升趨勢比例（10 日均）")
        L.append("強：" + "、".join(f"{k} {v:.0%}" for k, v in g.head(6).items()))
        L.append("")
        L.append("弱：" + "、".join(f"{k} {v:.0%}" for k, v in g.tail(6).items()))
        L.append("")
    if len(recent) > 1:
        L.append("## 近期走勢")
        L.append("| 日期 | 綜合 | 寬度 | 上升趨勢 | 疊加 | 方針 | 上限 |")
        L.append("|---|---|---|---|---|---|---|")
        for s in recent:
            L.append(f"| {s['date']} | {s['composite']} | {s['breadth']} | {s['uptrend']} | {s['overlay']} | "
                     f"{REC_ZH[s['recommendation']]} | {s['ceiling']}% |")
        L.append("")
    if bt:
        L.append("## 回測：各方針之後 20 個交易日加權指數報酬")
        L.append("| 方針 | 天數 | 平均 | 上漲機率 | 最差 |")
        L.append("|---|---|---|---|---|")
        for b in bt:
            L.append(f"| {REC_ZH[b['rec']]} | {b['days']} | {b['avg']:+.2%} | {b['win']:.0%} | {b['worst']:+.2%} |")
        L.append("")
        L.append("（日期重疊、樣本不獨立；用來確認方向，不是保證。）")
    L.append("")
    L.append("> 這是部位方針，不是買賣訊號。REDUCE_ONLY / CASH_PRIORITY 時不要跑選股流程。")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="2022-01-01", help="讀取股價起日（要留 200 日以上暖身）")
    ap.add_argument("--min-liq", type=float, default=1.0, help="近 5 日均成交值門檻（億），預設 1")
    ap.add_argument("--days", type=int, default=10, help="報告列出近幾天")
    ap.add_argument("--no-backtest", action="store_true")
    ap.add_argument("--json", help="另存 JSON（給 tw-pre-trade-gate 讀）")
    args = ap.parse_args(argv)

    panel = twdata.load_panel(args.start)
    ind, g10 = compute_indicators(panel, args.min_liq)
    valid = ind.index[ind["b200"].notna()]
    if not len(valid):
        raise SystemExit("200 日暖身不足，請把 --start 往前調")
    first = ind.index.get_loc(valid[0])
    idxs = range(first, len(ind)) if not args.no_backtest else range(max(first, len(ind) - args.days), len(ind))
    scores = [score_row(ind, i) for i in idxs]
    latest = scores[-1]
    bt = [] if args.no_backtest else backtest(ind, scores)
    stale = (pd.Timestamp.now().normalize() - ind.index[-1]).days
    print(render(latest, scores[-args.days:], ind.iloc[-1], bt, g10.iloc[-1] if len(g10) else pd.Series(dtype=float),
                 args.min_liq, stale))
    if args.json:
        out = dict(latest, min_liq=args.min_liq, backtest=bt, recent=scores[-args.days:])
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
