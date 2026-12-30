"""00918（大華優利高填息30，標的指數＝臺灣指數公司 特選臺灣上市上櫃優選股利高填息30指數）定審預測：吃 Leo 的計算表

Leo 的表（例：00918調整_202612_1214.xlsx，TEJ 資料）已經算好每檔的近四季 EPS、近三年發放率、股價、填息成功率，
這支程式照表的邏輯重排一次，並修正表裡已知的錯，輸出 data/review918/pred_<審核資料日>.json（只存名單、權重、張數，不存 TEJ 原始資料）。

表的邏輯
  母體      上市櫃普通股、FIF ≥ 10%、發行市值前 150
  流動性    近 12 個月成交值前 20% 或 FIF 週轉率 > 3% 的月份 ≥ 8
  獲利      近四季營業利益 > 0
  股利率    近四季 EPS × 近三年平均現金股利發放率（單年 > 100% 當 0）÷ 股價，取前 33%（無條件捨去）
  選股      合格的依「填息成功率（近 15 次）」再依股利率由高到低，取前 30（不留既有成分股）
  權重      股利率占比＋自由流通市值排名加分（× 0.2），上限 min(5 × 自由流通市值占比, 8%)，正規化後再卡 5.5 倍

修正
  配股：表的近四季 EPS 沒有依審核前的配股攤薄（2026/12：6669 緯穎 9/2 配股、EPS 168 → 約 56）。
        用 data/adjust/events.csv 的「除權」事件（還原因子 < 0.9）把 EPS 乘上因子。

用法：python scripts/review918_xlsx.py 00918調整_202612_1214.xlsx [--cut 47]
"""
import argparse
import csv
import json
from datetime import date
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "data" / "review918"
N = 30


def ymd(v):
    s = str(int(v))
    return f"{s[:4]}-{s[4:6]}-{s[6:]}"


def code_of(s):
    return str(s).split(" ")[0]


def splits(since):
    """since 之後的大額配股（純除權、因子 < 0.9）→ {code: factor}"""
    out = {}
    p = ROOT / "data" / "adjust" / "events.csv"
    for r in csv.DictReader(open(p, encoding="utf-8")):
        if r["kind"] == "除權" and r["date"] >= since and float(r["factor"] or 1) < 0.9:
            out[r["code"]] = out.get(r["code"], 1.0) * float(r["factor"])
    return out


def load(path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    meta = {r[0]: r[1] for r in wb["202512"].iter_rows(max_row=5, values_only=True) if r and r[0]}
    base = [r for r in wb["二-3_排序方式"].iter_rows(min_row=3, max_row=400, values_only=True) if r[0]]
    hold = {}
    hold_day = None
    for r in wb["近一期成分股_TIP"].iter_rows(min_row=8, max_row=60, values_only=True):
        if r[5]:
            hold[code_of(r[5])] = {"name": str(r[5]).split(" ", 1)[1], "shares": r[6], "w": r[9]}
            hold_day = r[3].date().isoformat() if hasattr(r[3], "date") else hold_day
    ff = {code_of(r[0]): (r[2], r[3]) for r in wb["一-2_採樣母體"].iter_rows(min_row=3, max_row=3000, values_only=True)
          if r[0] and isinstance(r[3], (int, float)) and isinstance(r[2], (int, float))}
    tv = {}
    for r in wb["換手量"].iter_rows(min_row=7, values_only=True):
        if r[3] and isinstance(r[19], (int, float)):
            tv[code_of(r[3])] = r[19]
    aum = None
    for r in wb["AUM"].iter_rows(min_row=1, max_row=30, values_only=True):
        v = [x for x in r if x is not None]
        if aum is None and len(v) >= 2 and hasattr(v[0], "year") and isinstance(v[1], (int, float)):
            aum = v[1] * 1000  # 最新一日的前一交易日淨資產（千元）
    return meta, base, hold, hold_day, ff, tv, aum


def rank(base, fix, cut=None):
    rows = []
    for r in base:
        c = code_of(r[0])
        eps = r[3] * fix.get(c, 1.0)
        rows.append({"code": c, "name": str(r[0]).split(" ", 1)[1], "px": r[2], "eps": eps, "eps_tej": r[3],
                     "pay": r[7], "dy": r[7] * eps / r[2], "fill": r[11] or 0})
    k = cut or int(len(rows) * 0.33)
    rows.sort(key=lambda x: -x["dy"])
    for i, x in enumerate(rows, 1):
        x["dy_rank"] = i
        x["elig"] = i <= k
    sel = sorted([x for x in rows if x["elig"]], key=lambda x: (-x["fill"], -x["dy"]))
    for i, x in enumerate(sel, 1):
        x["sel_rank"] = i
    return rows, sel[:N], k


def weights(sel, ff):
    n = [x["code"] for x in sel]
    dy = {x["code"]: x["dy"] for x in sel}
    D = {c: ff[c][0] * ff[c][1] for c in n}
    sdy = sum(dy.values())
    srt = sorted(n, key=lambda c: D[c])
    F = {c: srt.index(c) + 1 for c in n}
    avg = sum(F.values()) / len(n)
    gp = sum(F[c] - avg for c in n if F[c] > avg)
    I = {c: max(dy[c] / sdy + (F[c] - avg) / gp * 0.2, 0) for c in n}
    sD = sum(D.values())
    J = {c: D[c] / sD for c in n}
    L = {c: min(min(J[c] * 5, 0.08), I[c]) for c in n}
    sL = sum(L.values())
    return {c: min(L[c] / sL, min(J[c] * 5.5, 0.08)) for c in n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xlsx")
    ap.add_argument("--cut", type=int, help="股利率合格名額（預設母體×33% 無條件捨去）")
    a = ap.parse_args()
    meta, base, hold, hold_day, ff, tv, aum = load(a.xlsx)
    bday = ymd(meta["審核資料日"])
    fix = splits(f"{int(bday[:4]) - 1}-10-01")
    rows, sel, k = rank(base, fix, a.cut)
    by = {x["code"]: x for x in rows}
    W = weights(sel, ff)
    selc = [x["code"] for x in sel]
    add = [c for c in selc if c not in hold]
    dele = [c for c in hold if c not in selc]
    # 敏感度：合格名額 ±2
    alt = {}
    for kk in range(k - 2, k + 3):
        if kk == k:
            continue
        _, s2, _ = rank(base, fix, kk)
        s2 = [x["code"] for x in s2]
        alt[kk] = {"add": [c for c in s2 if c not in hold], "del": [c for c in hold if c not in s2]}
    stable_add = set(add)
    stable_del = set(dele)
    for v in alt.values():
        stable_add &= set(v["add"])
        stable_del &= set(v["del"])
    rows_out = {}
    for c in sorted(set(selc) | set(hold)):
        x = by.get(c, {})
        w = W.get(c, 0.0)
        cw = (hold.get(c, {}).get("w") or 0) / 100
        px = x.get("px")
        if c in hold and c not in W:
            lots = -hold[c]["shares"] / 1000
        elif px:
            lots = aum * (w - cw) / px / 1000
        else:
            lots = None
        kind = "新增" if c in add else "剔除" if c in dele else "續留"
        rows_out[c] = {"name": x.get("name") or hold.get(c, {}).get("name"), "kind": kind,
                       "sure": (c in stable_add or c in stable_del) if kind != "續留" else None,
                       "dy": round(x["dy"] * 100, 2) if x else None, "dy_rank": x.get("dy_rank"),
                       "fill": round(x["fill"], 3) if x else None, "sel_rank": x.get("sel_rank"),
                       "w": round(w * 100, 2), "w_old": round(cw * 100, 2),
                       "lots": round(lots) if lots is not None else None,
                       "x5": round(lots / tv[c], 1) if lots is not None and tv.get(c) else None,
                       "fix": round(fix[c], 4) if c in fix else None}
    # 名額外但貼近門檻的（給頁面看）
    near = [{"code": x["code"], "name": x["name"], "dy": round(x["dy"] * 100, 2), "dy_rank": x["dy_rank"],
             "fill": round(x["fill"], 3), "hold": x["code"] in hold}
            for x in rows if k - 6 < x["dy_rank"] <= k + 6]
    out = {"etf": "00918", "base": bday, "announce": ymd(meta["定審公告日"]), "eff": ymd(meta["定審生效日"]),
           "saved": date.today().isoformat(), "source": Path(a.xlsx).name, "hold_day": hold_day,
           "n_univ": len(rows), "cut": k, "aum_yi": round(aum / 1e8), "add": add, "del": dele,
           "fixes": [{"code": c, "name": by.get(c, {}).get("name", c), "factor": round(f, 4),
                      "note": "配股攤薄近四季 EPS"} for c, f in fix.items() if c in by],
           "alt": alt, "near": near, "rows": rows_out,
           "before": {c: v["shares"] for c, v in hold.items()}}
    LOG.mkdir(parents=True, exist_ok=True)
    p = LOG / f"pred_{bday}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    nm = lambda cs: " ".join(f"{c}{rows_out[c]['name']}{'' if rows_out[c]['sure'] else '(邊緣)'}" for c in cs)  # noqa: E731
    print(f"{p.name}：母體 {len(rows)}、股利率合格 {k}")
    print("新增", len(add), nm(add))
    print("剔除", len(dele), nm(dele))


if __name__ == "__main__":
    main()
