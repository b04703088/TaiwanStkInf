"""00713（元大台灣高股息低波動，標的指數＝臺灣指數公司特選高股息低波動指數）定期審核自算 → data/review713.json

規則依元大 00713 公開說明書（115/10/28 刊印）的指數編製規則節錄：
  採樣母體  上市普通股（排除第一上市 KY、創新板），發行市值前 250 大
  流動性    近 6 個月日成交金額中位數 > 2,000 萬，或在母體排前 25%
  篩選（依序，每步在前一步剩下的股票裡排）
    股利率      近一年現金股利 ÷ 截止日收盤，遞減取前 60%，且 < 30%
    營運穩定度  近 8 季稅後純益標準差 ÷ 最近一季權益，遞增取前 80%
    ROE         最近一季稅後純益 ÷ 權益，遞減取前 80%
    價格動能    近一年股價變動，遞減取前 90%，或報酬 > −30%
    股利品質    近三年（現金股利 ÷ 盈餘）平均介於 0～120%
  評分      獲利能力（最近一季 EPS ÷ 股價）、ROE、股利率、營運現金流量（最近一季 ÷ 市值）、波動度（近 252 日
            日報酬年化標準差，越低越好）五項排名分數的算術平均，取前 50 檔
  審核      6／12 月第 7 個營業日審核，資料截止 5／11 月最後營業日；審核後隔 5 個營業日生效，之後 8 個營業日過渡
  說明書沒寫、靠回測反推的：分數怎麼換算、既有成分股有沒有緩衝、每次換檔上限（2024/6 起每次剛好 15 進 15 出）

用法：python scripts/review713_site.py [--cutoff 2025-11-28] [--check]
"""
import argparse
import csv
import json
import math
import os
import re
import statistics as st
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_site as R  # noqa: E402  共用交易日、價格、季報、股本

ETF = "00713"
N = 50
TZ = timezone(timedelta(hours=8))
_f = R._f
_d = R._d

# 回測用的開關（預設值＝回測最準的組合）
NI = os.environ.get("R713_NI", "q_net_income")


# ---------- 資料 ----------
def load_ocf(root):
    """{code: {季底 date: 當年度累計營業現金流量}}"""
    p = root / "data" / "review713" / "ocf.csv"
    out = {}
    if p.exists():
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                v = _f(r["ocf"])
                if v is not None:
                    out.setdefault(r["code"], {})[_d(r["date"])] = v
    return out


def load_fm_div(root):
    """FinMind 股利：{code: [(年度 int 民國, 期別, 現金, 除息日 or None, 公告日)]}"""
    p = root / "data" / "review713" / "div.csv"
    out = {}
    if p.exists():
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                cash = _f(r["cash"]) or 0
                m = re.match(r"(\d+)", r["year"] or "")
                if not m:
                    continue
                ex = r["cash_ex"][:10] if r["cash_ex"] and r["cash_ex"][:2] == "20" else None
                ann = r["announce"][:10] if r["announce"] and r["announce"][:2] == "20" else r["date"][:10]
                out.setdefault(r["code"], []).append((int(m.group(1)), r["year"], cash,
                                                      _d(ex) if ex else None, _d(ann) if ann else None))
    return out


def load_adj(root):
    """還原因子：{code: {date: factor}}"""
    out = {}
    with (root / "data" / "adjust" / "events.csv").open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            f = _f(r["factor"])
            if f and f > 0:
                d = _d(r["date"])
                out.setdefault(r["code"], {})[d] = out.get(r["code"], {}).get(d, 1.0) * f
    return out


REV2024 = date(2024, 11, 1)  # 2024/11 改版：排除第一上市（KY）、市值前 100 大至少 N 檔、流動性門檻 2,000 萬


def load_shares(root, cutoff, quarters, last_q):
    """發行股數：季報股本÷10（往前找 4 季，銀行有時缺季）→ 截止日前的內部人月報 issued。
    不用截止日之後的資料（回測時減資、增資會失真，例如 2607 榮運）"""
    sh = {}
    for k in range(4, -1, -1):
        for c, r in quarters.get(R.qkey(*R.prev_q(*last_q, k)), {}).items():
            cap = _f(r.get("capital"))
            if cap:
                sh[c] = (cap * 100, "股本÷10")
    ym = f"{cutoff:%Y%m}"
    for p in sorted((root / "data" / "insider" / "irb110").glob("*.csv"), key=lambda p: p.stem):
        if p.stem[:6] <= ym:
            with p.open(encoding="utf-8") as fp:
                for r in csv.DictReader(fp):
                    v = _f(r["issued"])
                    if v:
                        sh[r["code"]] = (v, "內部人月報")
    return R.strip_preferred(root, sh, cutoff)  # issued 含特別股，扣掉（2026-12-30）


def ann_vol(rows, adj, n=252):
    """近 n 日還原日報酬年化樣本標準差；資料 < 126 筆回 None"""
    rs = [(d, c) for d, c, *_ in rows if c]
    rets = []
    for (d0, c0), (d1, c1) in zip(rs, rs[1:]):
        f = adj.get(d1, 1.0)
        rets.append(c1 / (c0 * f) - 1)
    rets = rets[-n:]
    if len(rets) < 126:
        return None
    return st.stdev(rets) * math.sqrt(252)


def ret_1y(rows, adj, cutoff):
    rs = [(d, c) for d, c, *_ in rows if c and d > cutoff - timedelta(366)]
    if len(rs) < 2:
        return None
    g = 1.0
    for (d0, c0), (d1, c1) in zip(rs, rs[1:]):
        g *= c1 / (c0 * adj.get(d1, 1.0))
    return g - 1


def holdings(root, d):
    fs = sorted(p for p in (root / "data" / "etf" / ETF).glob("*.csv") if p.stem <= f"{d:%Y%m%d}")
    if not fs:
        return {}, None
    with fs[-1].open(encoding="utf-8") as fp:
        return ({r["code"]: (_f(r["shares"]) or 0, _f(r["weight"]) or 0) for r in csv.DictReader(fp)
                 if R.common(r["code"])}, _d(fs[-1].stem))


def review_for(cal, today):
    """還沒生效的最近一次：(kind, cutoff, base, eff)"""
    out = []
    for y in (today.year - 1, today.year, today.year + 1):
        out.append(("6月", cal.month(y, 5)[-1], cal.month(y, 6)[6]))
        out.append(("12月", cal.month(y, 11)[-1], cal.month(y, 12)[6]))
    for kind, cut, base in sorted(out, key=lambda r: r[1]):
        eff = cal.shift(base, 6)
        if eff >= today:
            return kind, cut, base, eff
    raise ValueError("no review")


# ---------- 計算 ----------
def qend(y, q):
    return date(y, q * 3, 30 if q in (2, 3) else 31)


def compute(root, today=None, cutoff=None):
    root = Path(root)
    cal = R.Cal(root)
    today = today or datetime.now(TZ).date()
    if cutoff:
        kind = "12月" if cutoff.month in (11, 12) else "6月"
        base = cal.month(cutoff.year, 12 if kind == "12月" else 6)[6]
        eff = cal.shift(base, 6)
    else:
        kind, cutoff, base, eff = review_for(cal, today)
    data_day = min(cutoff, cal.last)
    px = R.load_prices(root, cal, cutoff - timedelta(400), data_day)
    quarters = R.load_quarters(root)
    last_q = (cutoff.year, 3) if kind == "12月" else (cutoff.year, 1)
    while R.qkey(*last_q) not in quarters or len(quarters[R.qkey(*last_q)]) < 500:  # 還沒公布完就用前一季（暫算）
        last_q = R.prev_q(*last_q)
    shares = load_shares(root, cutoff, quarters, last_q)
    adj = load_adj(root)
    ocf = load_ocf(root)
    fdiv = load_fm_div(root)
    hold, hold_day = holdings(root, cutoff)
    if len(hold) > N:  # 上一次換股還在做（持股 > 50 檔）：用上一次的預測名單當成分股
        for p in sorted((root / LOG).glob("pred_*.json"), reverse=True):
            pr = json.loads(p.read_text(encoding="utf-8"))
            if pr["cutoff"] < cutoff.isoformat():
                hold = {c: v for c, v in hold.items() if c not in set(pr["del"])}
                break
    fy = cutoff.year - 1  # 股利率用最近一個完整年度（Leo 表：12 月審核用前一年 Q1～Q4 股利）
    if data_day < date(cutoff.year, 4, 1):  # 6 月審核提早暫算：去年度股利大多還沒決議，先用前一年度
        fy -= 1

    rows = []
    for c, p in px.items():
        if p["mkt"] != "TWSE" or ("KY" in p["name"] and cutoff >= REV2024):
            continue
        rs = [r for r in p["rows"] if r[1]]
        if not rs or rs[-1][0] < data_day - timedelta(20):
            continue
        close = rs[-1][1]
        sh = shares.get(c)
        if not sh:
            continue
        v6 = sorted(r[2] for r in p["rows"] if r[0] > cutoff - timedelta(183))
        med6 = (v6[len(v6) // 2] + v6[(len(v6) - 1) // 2]) / 2 if v6 else 0
        rows.append({"code": c, "name": p["name"], "close": close, "shares": sh[0], "mcap": sh[0] * close,
                     "med6": med6, "old": c in hold, "_rows": p["rows"]})
    rows.sort(key=lambda r: -r["mcap"])
    for i, r in enumerate(rows, 1):
        r["mrank"] = i
    meds = sorted((r["med6"] for r in rows), reverse=True)
    for r in rows:
        r["liq_pct"] = (meds.index(r["med6"]) + 1) / len(meds)
    # 採樣：市值前 250 且流動性（成交值中位數 > 2,000 萬或前 25%；既有成分股不看流動性）
    uni = [r for r in rows[:250] if r["med6"] > 2e7 or r["liq_pct"] <= 0.25 or r["old"]]
    for r in rows[:250]:
        if r not in uni:
            r["fail"] = "流動性"

    for r in uni:
        c = r["code"]
        lq = last_q
        if c not in quarters.get(R.qkey(*lq), {}) and c in quarters.get(R.qkey(*R.prev_q(*lq)), {}):
            lq = R.prev_q(*lq)
        r["fin_q"] = R.qkey(*lq)
        cq = quarters.get(R.qkey(*lq), {}).get(c, {})
        q8 = [_f(quarters.get(R.qkey(*R.prev_q(*lq, k)), {}).get(c, {}).get(NI)) for k in range(8)]
        eq = _f(cq.get("equity"))
        r["roe"] = q8[0] / eq * 100 if q8[0] is not None and eq and eq > 0 else None
        r["stab"] = st.stdev(q8) / eq if all(x is not None for x in q8) and eq and eq > 0 else None
        qeps = _f(cq.get("q_eps"))
        r["ep"] = qeps / r["close"] * 100 if qeps is not None else None
        o = ocf.get(c, {})
        cum = o.get(qend(*lq))
        if cum is not None and lq[1] > 1:
            prev = o.get(qend(*R.prev_q(*lq)))
            cum = cum - prev if prev is not None else None
        r["ocf"] = cum / r["mcap"] * 100 if cum is not None else None
        # FinMind 的 AnnouncementDate 是股東會／除息公告日，不是董事會決議日（年配息常在 6 月才出現），
        # 所以不用公告日過濾：只取「所屬年度 ≤ 前一年」，那些在截止日前都已由董事會決議
        ds = fdiv.get(c, [])
        r["div"] = sum(x[2] for x in ds if x[0] == fy - 1911)
        r["y"] = r["div"] / r["close"] * 100
        pays = []
        for y in range(fy - 2, fy + 1):
            e = _f(quarters.get(R.qkey(y, 4), {}).get(c, {}).get("eps"))
            dv = sum(x[2] for x in ds if x[0] == y - 1911)
            pays.append(dv / e if e else None)
        r["pay"] = st.mean(pays) * 100 if all(p is not None for p in pays) else None
        r["vol"] = ann_vol(r["_rows"], adj.get(c, {}))
        r["ret"] = ret_1y(r["_rows"], adj.get(c, {}), cutoff)

    # 五項篩選：各自在採樣母體裡排名（Leo 表的做法，不是依序）
    n = len(uni)
    lim = lambda f: math.ceil(f * n) - 1  # noqa: E731

    def rk(key, desc=True):
        v = sorted((r[key] for r in uni if r.get(key) is not None), reverse=desc)
        for r in uni:
            r["rk_" + key] = (v.index(r[key]) + 1) if r.get(key) is not None else None
    for k, d in (("y", True), ("stab", False), ("roe", True), ("ret", True)):
        rk(k, d)
    for r in uni:
        why = []
        if not (r["y"] and r["y"] < 30 and r["rk_y"] <= lim(0.6)):
            why.append("股利率")
        if r["rk_stab"] is None or r["rk_stab"] > lim(0.8):
            why.append("營運穩定度")
        if r["rk_roe"] is None or r["rk_roe"] > lim(0.8):
            why.append("ROE")
        if r["ret"] is None or not (r["ret"] > -0.3 or r["rk_ret"] <= lim(0.9)):
            why.append("股價動能")
        if r["pay"] is None or not (0 < r["pay"] < 120):
            why.append("發放率")
        r["fail"] = "、".join(why)
    s = [r for r in uni if not r["fail"]]

    # 綜合分數：五項在通過者裡的名次平均（越小越好）
    for k, d in (("ep", True), ("roe", True), ("y", True), ("ocf", True), ("vol", False)):
        v = sorted((r[k] for r in s if r.get(k) is not None), reverse=d)
        for r in s:
            r["sr_" + k] = (v.index(r[k]) + 1) if r.get(k) is not None else len(s)
    for r in s:
        r["score"] = st.mean(r["sr_" + k] for k in ("ep", "roe", "y", "ocf", "vol"))
    s.sort(key=lambda r: (r["score"], r["mrank"]))
    for i, r in enumerate(s, 1):
        r["rank"] = i
    sel, swaps = select(s, cutoff)
    for r in rows:
        r["sel"] = r["code"] in sel
    names = {r["code"]: r["name"] for r in rows}
    return {"kind": kind, "cutoff": cutoff.isoformat(), "base": base.isoformat(), "eff": eff.isoformat(),
            "price_day": data_day.isoformat(), "hold_day": hold_day.isoformat() if hold_day else None,
            "fin_q": R.qkey(*last_q), "fy": fy, "universe": uni, "pass": s, "sel": sel, "swaps": swaps,
            "hold": hold, "out": [c for c in hold if c not in sel], "names": names,
            "by": {r["code"]: r for r in rows}}


KEEP = int(os.environ.get("R713_KEEP", "35"))      # 既有成分股留幾檔（Leo 表：35；新增 15）
TOP100 = int(os.environ.get("R713_TOP100", "25"))  # 市值前 100 大至少幾檔（Leo 2026-12-20 確認 25）


def select(s, cutoff):
    """Leo 表：既有成分股依分數取前 35、非既有取前 15；市值前 100 大不足 TOP100 檔時，
    比較「既有側」與「新增側」換一檔的分數差，換差距小的那邊，一次換一檔"""
    if os.environ.get("R713_PURE") or cutoff < date(2023, 9, 1):  # 2023/6 審核還是單純取前 50
        sel = s[:N]
    else:
        old = [r for r in s if r["old"]][:KEEP]
        new = [r for r in s if not r["old"]][:N - len(old)]
        sel = old + new
    swaps = []
    while cutoff >= REV2024 and sum(1 for r in sel if r["mrank"] <= 100) < TOP100:
        X = [r for r in sel if r["mrank"] > 100 and r["old"]]
        Y = [r for r in s if r not in sel and r["mrank"] <= 100 and r["old"]]
        Z = [r for r in sel if r["mrank"] > 100 and not r["old"]]
        A = [r for r in s if r not in sel and r["mrank"] <= 100 and not r["old"]]
        ge = abs(min(r["score"] for r in Y) - max(r["score"] for r in X)) if X and Y else 1e9
        gn = abs(min(r["score"] for r in A) - max(r["score"] for r in Z)) if Z and A else 1e9
        if ge == gn == 1e9:
            break
        if ge > gn:
            o, i = max(Z, key=lambda r: r["score"]), min(A, key=lambda r: r["score"])
        else:
            o, i = max(X, key=lambda r: r["score"]), min(Y, key=lambda r: r["score"])
        sel.remove(o)
        sel.append(i)
        swaps.append((o["code"], i["code"]))
    return [r["code"] for r in sel], swaps


def actual_change(root, cutoff, eff):
    """實際換股：生效日前一天 vs 生效後約 3 個月（ETF 有時拖很久才賣完），同期又被加回的不算"""
    files = sorted((root / "data" / "etf" / ETF).glob("*.csv"))
    def at(d):
        fs = [p for p in files if p.stem <= f"{d:%Y%m%d}"]
        with fs[-1].open(encoding="utf-8") as fp:
            return {r["code"] for r in csv.DictReader(fp) if R.common(r["code"])}
    pre = at(eff - timedelta(10))
    later = [p for p in files if f"{eff - timedelta(10):%Y%m%d}" < p.stem <= f"{eff + timedelta(100):%Y%m%d}"]
    if not later:
        return None
    seen = set(pre)
    adds = set()
    for p in later:
        with p.open(encoding="utf-8") as fp:
            cur = {r["code"] for r in csv.DictReader(fp) if R.common(r["code"])}
        adds |= cur - pre
    post = at(eff + timedelta(100))
    dels = pre - post
    # 剛加進來又在後面刪掉的（例如 2023/12 的 2886）不算
    adds = {c for c in adds if c in post}
    del seen
    return adds, dels


def check(res, root):
    eff = _d(res["eff"])
    act = actual_change(Path(root), _d(res["cutoff"]), eff)
    if not act:
        print("還沒有實際換股資料")
        return None
    adds, dels = act
    sel = set(res["sel"])
    hold = set(res["hold"])
    p_add = sel - hold
    p_del = hold - sel
    by = res["by"]
    nm = res["names"]
    hit_a, hit_d = p_add & adds, p_del & dels
    print(f"{res['cutoff']}  實際 +{len(adds)} -{len(dels)}  預測 +{len(p_add)} -{len(p_del)}  "
          f"新增中 {len(hit_a)}/{len(adds)}  剔除中 {len(hit_d)}/{len(dels)}")
    def info(c):
        r = by.get(c, {})
        return (f"{c}{nm.get(c, '')}(市值{r.get('mrank', '-')} 名次{r.get('rank', '-')} "
                f"擋{r.get('fail', '-')})")
    print("  漏新增：", ", ".join(info(c) for c in sorted(adds - p_add)))
    print("  誤新增：", ", ".join(info(c) for c in sorted(p_add - adds)))
    print("  漏剔除：", ", ".join(info(c) for c in sorted(dels - p_del)))
    print("  誤剔除：", ", ".join(info(c) for c in sorted(p_del - dels)))
    return len(hit_a), len(adds), len(hit_d), len(dels)


# ---------- 網站 JSON、預測紀錄、對答案 ----------
LOG = Path("data") / "review713"


def rnd(v, d=2):
    return None if v is None else round(v, d)


def to_json(res, root):
    by, hold = res["by"], res["hold"]
    sel = set(res["sel"])
    gr = {}
    for grp in (True, False):
        for i, r in enumerate([r for r in res["pass"] if r["old"] == grp], 1):
            gr[r["code"]] = i
    swin = {i for _, i in res["swaps"]}
    swout = {o for o, _ in res["swaps"]}
    cols = ["code", "name", "status", "old", "rank", "grank", "score", "mrank", "mcap", "close", "y", "rk_y", "stab", "rk_stab",
            "roe", "rk_roe", "ret", "pay", "ep", "ocf", "vol", "fail", "hold_w", "lots", "amt", "x5", "note", "fin_q"]
    rows = []
    codes = [r["code"] for r in res["universe"]] + [c for c in hold if c not in {r["code"] for r in res["universe"]}]
    for c in codes:
        r = by.get(c, {"code": c, "name": res["names"].get(c, c)})
        old = c in hold
        status = "新增" if c in sel and not old else "剔除" if old and c not in sel else "續留" if old else ""
        note = ""
        if c in swin:
            note = "市值前 100 大替換進來"
        elif c in swout:
            note = "被市值前 100 大替換掉"
        elif status == "剔除" and r.get("fail"):
            note = "沒通過：" + r["fail"]
        elif status == "剔除" and "mrank" in r and r not in res["universe"]:
            note = "不在市值前 250 或流動性不足"
        elif status == "剔除":
            note = f"既有第 {gr.get(c)} 名（留前 {KEEP}）"
        elif status == "新增":
            note = f"非既有第 {gr.get(c)} 名（取前 {N - KEEP}）"
        sh, w = hold.get(c, (0, None))
        lots = amt = x5 = None
        if status == "剔除" and sh:
            lots = -round(sh / 1000)
            if r.get("close"):
                amt = rnd(-sh * r["close"] / 1e8)
            vols = [x[3] for x in r.get("_rows", [])[-5:]]
            if vols and sum(vols):
                x5 = rnd(sh / (sum(vols) / len(vols)), 1)
        rows.append([c, r.get("name"), status, old, r.get("rank"), gr.get(c), rnd(r.get("score"), 1), r.get("mrank"),
                     rnd(r["mcap"] / 1e8, 0) if r.get("mcap") else None, r.get("close"), rnd(r.get("y")), r.get("rk_y"),
                     rnd(r.get("stab"), 4), r.get("rk_stab"), rnd(r.get("roe")), r.get("rk_roe"),
                     rnd(r["ret"] * 100, 1) if r.get("ret") is not None else None, rnd(r.get("pay"), 0),
                     rnd(r.get("ep")), rnd(r.get("ocf")), rnd(r["vol"] * 100, 1) if r.get("vol") else None,
                     r.get("fail") or "", w if old else None, lots, amt, x5, note, r.get("fin_q")])
    rows.sort(key=lambda x: (x[4] is None, x[4] or 0, x[7] or 9999))
    return {"etf": ETF, "kind": res["kind"], "cutoff": res["cutoff"], "base": res["base"], "eff": res["eff"],
            "price_day": res["price_day"], "hold_day": res["hold_day"], "fin_q": res["fin_q"], "fy": res["fy"],
            "final": res["price_day"] >= res["cutoff"], "n_univ": len(res["universe"]), "n_pass": len(res["pass"]),
            "n_add": sum(1 for x in rows if x[2] == "新增"), "n_del": sum(1 for x in rows if x[2] == "剔除"),
            "keep": KEEP, "top100": TOP100, "swaps": res["swaps"],
            "updated": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "cols": cols, "rows": rows,
            "log": read_log(root)}


def read_log(root):
    """歷次預測與對答案：data/review713/pred_<截止日>.json、check_<截止日>.json"""
    out = []
    for p in sorted((Path(root) / LOG).glob("pred_*.json")):
        pr = json.loads(p.read_text(encoding="utf-8"))
        ck = Path(root) / LOG / p.name.replace("pred_", "check_")
        item = {"cutoff": pr["cutoff"], "eff": pr["eff"], "saved": pr["saved"], "add": pr["add"], "del": pr["del"]}
        if ck.exists():
            item["check"] = json.loads(ck.read_text(encoding="utf-8"))
        out.append(item)
    bt = Path(root) / LOG / "backtest.json"
    return {"items": out, "backtest": json.loads(bt.read_text(encoding="utf-8")) if bt.exists() else None}


def log(root):
    """排程（平日晚上）：截止日收盤後到審核基準日前，每天把定案預測寫進 pred_<截止日>.json；
    生效後 12 個交易日（換股做完）跟 00713 實際持股比，寫 check_<截止日>.json。印出結果給排程看"""
    root = Path(root)
    cal = R.Cal(root)
    today = datetime.now(TZ).date()
    (root / LOG).mkdir(parents=True, exist_ok=True)
    res = compute(root, today)
    cut, base = _d(res["cutoff"]), _d(res["base"])
    if res["price_day"] >= res["cutoff"] and today <= base:
        hold = set(res["hold"])
        sel = set(res["sel"])
        pr = {"cutoff": res["cutoff"], "base": res["base"], "eff": res["eff"], "saved": today.isoformat(),
              "add": sorted(sel - hold), "del": sorted(hold - sel), "names": {c: res["names"].get(c, c) for c in sel | hold},
              "keep": KEEP, "top100": TOP100}
        (root / LOG / f"pred_{cut.isoformat()}.json").write_text(json.dumps(pr, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"00713 定審預測已記錄 {cut}：新增 {len(pr['add'])}、剔除 {len(pr['del'])}")
    for p in sorted((root / LOG).glob("pred_*.json")):
        ck = root / LOG / p.name.replace("pred_", "check_")
        if ck.exists():
            continue
        pr = json.loads(p.read_text(encoding="utf-8"))
        eff = _d(pr["eff"])
        if cal.last < cal.shift(eff, 12):
            continue
        act = actual_change(root, _d(pr["cutoff"]), eff)
        if not act:
            continue
        adds, dels = act
        out = {"checked": today.isoformat(), "actual_add": sorted(adds), "actual_del": sorted(dels),
               "hit_add": sorted(set(pr["add"]) & adds), "hit_del": sorted(set(pr["del"]) & dels),
               "miss_add": sorted(adds - set(pr["add"])), "wrong_add": sorted(set(pr["add"]) - adds),
               "miss_del": sorted(dels - set(pr["del"])), "wrong_del": sorted(set(pr["del"]) - dels)}
        ck.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"00713 {pr['cutoff']} 對答案：新增中 {len(out['hit_add'])}/{len(adds)}、剔除中 {len(out['hit_del'])}/{len(dels)}")


def backtest(root):
    """歷次回測 → data/review713/backtest.json（規則改了才需要重跑）"""
    root = Path(root)
    cal = R.Cal(root)
    out = []
    for y in range(2023, datetime.now(TZ).year + 1):
        for m in (5, 11):
            ds = cal.month(y, m)
            if not ds or ds[-1] > cal.last:
                continue
            res = compute(root, cutoff=ds[-1])
            act = actual_change(root, ds[-1], _d(res["eff"]))
            if not act or cal.last < cal.shift(_d(res["eff"]), 12):
                continue
            adds, dels = act
            sel, hold = set(res["sel"]), set(res["hold"])
            nm = res["names"]
            f = lambda s: [[c, nm.get(c, c)] for c in sorted(s)]  # noqa: E731
            out.append({"cutoff": ds[-1].isoformat(), "n_add": len(adds), "n_del": len(dels),
                        "hit_add": len((sel - hold) & adds), "hit_del": len((hold - sel) & dels),
                        "miss_add": f(adds - (sel - hold)), "wrong_add": f((sel - hold) - adds),
                        "miss_del": f(dels - (hold - sel)), "wrong_del": f((hold - sel) - dels)})
            print(out[-1]["cutoff"], out[-1]["hit_add"], out[-1]["n_add"], out[-1]["hit_del"], out[-1]["n_del"])
    (root / LOG).mkdir(parents=True, exist_ok=True)
    (root / LOG / "backtest.json").write_text(json.dumps({"made": datetime.now(TZ).strftime("%Y-%m-%d"), "items": out},
                                                         ensure_ascii=False, indent=1), encoding="utf-8")


def write(root, out_path, today=None):
    try:
        j = to_json(compute(root, today), root)
    except Exception as e:  # noqa: BLE001  資料不齊時不要讓整個網站建置失敗
        print("review713_site:", repr(e), file=sys.stderr)
        return
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cutoff")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--log", action="store_true", help="排程：記錄定案預測、換股做完後對答案")
    ap.add_argument("--backtest", action="store_true", help="重跑歷次回測 → data/review713/backtest.json")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    if a.log:
        log(root)
        return
    if a.backtest:
        backtest(root)
        return
    res = compute(root, cutoff=_d(a.cutoff) if a.cutoff else None)
    if a.check:
        check(res, root)
        return
    j = to_json(res, root)
    print(json.dumps({k: j[k] for k in ("kind", "cutoff", "base", "eff", "price_day", "n_pass", "n_add", "n_del")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
