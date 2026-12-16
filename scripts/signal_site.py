"""策略名單頁（signal.html）用的 JSON：Leo 的「弱勢股異常上漲」每天收盤後的放空候選。

公式（Leo 2026-12-09，與 local/backtest/strategies/弱勢股異常上漲.txt 相同）
  流動池[T]   = 成交金額[T] > 5,000 萬
  日報酬[T]   = 還原收盤價[T] / 還原收盤價[T-1] − 1   （＝漲跌 ÷ 平盤價，除權息日用參考價）
  alpha[T]    = 日報酬[T-20..T-1] 平均 − 流動池同一值的平均
  z[T]        = (日報酬[T] − 流動池平均) ÷ 流動池標準差
  T 日成立    = 流動池 & alpha < 0 & z > 1 & 日報酬 > 0
  T+1 開盤確認 = 可現股當沖 & −3% < 開盤位階 < +7%   （開盤位階＝開盤價 ÷ 平盤價 − 1）
  做法        = T+1 開盤空、T+1 收盤回補（回測扣來回成本 0.3%）

  data/signal.json
    date    最新一天 YYYYMMDD
    days    [YYYYMMDD...]（最近 DAYS 個交易日）
    cols    rows 的欄位
    rows    {YYYYMMDD: [[...], ...]}：
              close chg value alpha z   T 日收盤、漲跌幅 %、成交值（億）、alpha（%）、z
              lu      T 日收漲停 1／0
              dt      T 日在當沖標的名單（明天大多也可以）1／0
              lo hi   明天開盤要落在這個價格區間（平盤價以 T 日收盤估；明天除權息會不準）
              open lvl ok ret  T+1 開盤價、開盤位階 %、三個開盤條件是否都成立、開盤空收盤補報酬 %（未扣成本）；最新一天是 null
    summary {YYYYMMDD: [候選數, 開盤成立數, 成立的平均報酬 %（扣 0.3%）]}
    tags    {code: [產業鏈...]}
"""
import csv
import json
import re
import statistics
from decimal import Decimal
from pathlib import Path

import industry_site
from limitup_site import limit, tick

DAYS = 20
WIN = 20
STOCK = re.compile(r"^[1-9]\d{3}$")
POOL = 5e7
COST = 0.3
COLS = ["code", "name", "market", "close", "chg", "value", "alpha", "z", "lu", "dt", "lo", "hi",
        "open", "lvl", "ok", "ret"]


def _f(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def read_day(path):
    out = {}
    with Path(path).open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            code = r["code"].strip()
            if not STOCK.match(code):
                continue
            c, ch, o, h = _f(r["close"]), _f(r["change"]), _f(r["open"]), _f(r["high"])
            if c is None or c <= 0:
                continue
            ref = c - ch if ch is not None else None  # 櫃買除權息當天漲跌欄是空的
            out[code] = {"name": r["name"].strip(), "market": "上市" if r["market"] == "TWSE" else "上櫃",
                         "close": c, "ref": ref, "open": o, "high": h, "value": _f(r["value"]) or 0.0}
    return out


def read_factors(data_dir, since):
    """{(YYYYMMDD, code): 當天事件因子連乘}：事件日前一天的價格 × 因子 ＝ 還原價（data/adjust/events.csv）。"""
    out = {}
    p = Path(data_dir) / "adjust" / "events.csv"
    if not p.exists():
        return out
    with p.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            d = int(r["date"].replace("-", ""))
            f = _f(r.get("factor"))
            if d >= since and f and f > 0:
                k = (d, r["code"].strip())
                out[k] = out.get(k, 1.0) * f
    return out


def read_dt(data_dir, d):
    p = Path(data_dir) / "chips" / str(d)[:4] / f"{d}.csv"
    if not p.exists():
        return None
    with p.open(encoding="utf-8") as fp:
        return {r["code"].strip() for r in csv.DictReader(fp) if (r.get("dt_vol") or "").strip()}


def _price_band(ref):
    """明天開盤要在 (ref×0.97, ref×1.07) 之間：回傳可成交的最低、最高檔位價。"""
    r = Decimal(str(ref))
    lo_raw, hi_raw = r * Decimal("0.97"), r * Decimal("1.07")
    t = tick(lo_raw)
    lo = (lo_raw / t).to_integral_value() * t
    if lo <= lo_raw:
        lo += t
    t = tick(hi_raw)
    hi = (hi_raw / t).to_integral_value() * t
    if hi >= hi_raw:
        hi -= t
    return float(lo), float(hi)


def build(data_dir):
    data_dir = Path(data_dir)
    files = sorted(data_dir.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)
    files = files[-(DAYS + WIN + 2):]
    if len(files) < WIN + 2:
        return None
    seq = [(int(p.stem), read_day(p)) for p in files]

    # 每檔的日報酬序列：還原收盤價相除（前一天沒成交 → 沒有報酬），跟回測引擎一樣
    fac = read_factors(data_dir, seq[0][0])
    rets = []
    for i, (d, day) in enumerate(seq):
        prev = seq[i - 1][1] if i else {}
        rets.append({c: (s["close"] / (prev[c]["close"] * fac.get((d, c), 1.0)) - 1 if c in prev else None)
                     for c, s in day.items()})

    days, rows, summary, seen = [], {}, {}, set()
    for i in range(len(seq) - DAYS, len(seq)):
        d, day = seq[i]
        pool = [c for c, s in day.items() if s["value"] > POOL]
        a20 = {}
        for c in pool:
            xs = [rets[j].get(c) for j in range(i - WIN, i)]
            if all(x is not None for x in xs):
                a20[c] = sum(xs) / WIN
        if not a20:
            continue
        mkt = sum(a20.values()) / len(a20)
        today = [rets[i][c] for c in pool if rets[i].get(c) is not None]
        if len(today) < 3:
            continue
        mu, sd = statistics.fmean(today), statistics.stdev(today)
        dt_today = read_dt(data_dir, d) or set()
        nxt = seq[i + 1] if i + 1 < len(seq) else None
        dt_next = read_dt(data_dir, nxt[0]) if nxt else None
        out = []
        for c in pool:
            r = rets[i].get(c)
            if r is None or c not in a20 or sd <= 0:
                continue
            alpha, z = a20[c] - mkt, (r - mu) / sd
            if not (alpha < 0 and z > 1 and r > 0):
                continue
            s = day[c]
            lu = int(s["high"] is not None and s["ref"] is not None and abs(s["close"] - float(limit(Decimal(str(s["ref"]))))) < 1e-6
                     and abs(s["high"] - s["close"]) < 1e-6)
            lo, hi = _price_band(s["close"])
            o = lvl = ok = ret = None
            if nxt is not None:
                n = nxt[1].get(c)
                if n and n["open"] and n["ref"] and n["ref"] > 0:
                    o = n["open"]
                    lvl = round((o / n["ref"] - 1) * 100, 2)
                    ok = int(bool(dt_next and c in dt_next) and -3 < lvl < 7)
                    ret = round((o - n["close"]) / o * 100, 2)
                else:
                    ok = 0
            out.append([c, s["name"], s["market"], s["close"], round(r * 100, 2), round(s["value"] / 1e8, 2),
                        round(alpha * 100, 3), round(z, 2), lu, int(c in dt_today), lo, hi, o, lvl, ok, ret])
            seen.add(c)
        out.sort(key=lambda x: -x[5])
        days.append(d)
        rows[str(d)] = out
        done = [x for x in out if x[14] == 1 and x[15] is not None]
        summary[str(d)] = [len(out), len(done) if nxt else None,
                           round(statistics.fmean(x[15] for x in done) - COST, 2) if done else None]

    ind = industry_site.build(data_dir)
    tags = {}
    if ind:
        for code in seen:
            s = ind["stocks"].get(code)
            if s and s[2]:
                inds = []
                for k in s[2]:
                    name = ind["nodes"][k][0]
                    if name not in inds:
                        inds.append(name)
                tags[code] = sorted(inds, key=lambda x: x.startswith("其他"))
    return {"date": days[-1], "days": days, "cols": COLS, "rows": rows, "summary": summary,
            "cost": COST, "tags": tags}


def write_signal(data_dir, out_path):
    payload = build(data_dir)
    if payload is None:
        return None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


if __name__ == "__main__":
    import sys
    root = Path(__file__).resolve().parent.parent
    p = write_signal(root / "data", sys.argv[1] if len(sys.argv) > 1 else root / "_site" / "data" / "signal.json")
    for d in p["days"][-5:]:
        print(d, p["summary"][str(d)])
