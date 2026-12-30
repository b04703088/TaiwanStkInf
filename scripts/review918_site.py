"""00918（大華優利高填息30，標的指數＝臺灣指數公司 特選臺灣上市上櫃優選股利高填息30指數）定審自算＋對答案

照 Leo 的計算表邏輯，全部用潮汐自己抓的資料（Leo 的表只拿來核對算法，不當輸入）：
  時程      審核資料日＝6／12 月第 10 個交易日（2026/12：12/14）；公告約 12 月最後一個／7 月第一個交易日，
            00918 在公告前一個交易日就開始換股，約 4 天換完
  母體      上市櫃普通股、FIF ≥ 10%、發行市值（集保股數 × 收盤）前 150
            FIF＝1－(董監＋經理人＋大股東扣重疊)÷集保股數，12 月用當年 5 月內部人月報（6 月用前一年 11 月）
            （內部人月報的發行股數含特別股，金控會多算，所以分母用集保股數）
  流動性    近 12 個月（到上個月底）成交值在 150 檔裡前 20%，或「月成交量÷股數÷FIF ≥ 2.9%」（Leo 表的門檻）的月份 ≥ 8
  獲利      近四季營業利益合計 > 0（金融業沒有營業利益 → 用稅前淨利）
  股利率    近四季 EPS × 近三年（三個會計年度）平均現金股利發放率 ÷ 收盤；單年發放率 > 100% 或虧損當 0、沒有該年季報不算；
            取前 33%（無條件捨去）。季底之後才配股（> 2%）的那幾季 EPS 按配股倍數攤薄
  填息      Leo 的規則（fetch_fill918.py 抓 FinMind）：計算日前最近 15 次除息（2002 年起），觀察區間到下一次除權息前一交易日，
            含權還原收盤 ≥ 除息前收盤就算填息；有效次數 < 3 的不算
  選股      合格的依填息成功率、再依股利率排序取前 30
  權重      股利率占比＋自由流通市值排名加分（× 0.2），上限 min(5 × 自由流通市值占比, 8%)，正規化後再卡 5.5 倍

這支程式：
  write()   把每期預測、持股提前對答案、官方對答案整理給 site/review918.html
  --log     排程（平日晚上）：
            1. 持股對答案：00918 在官方公告前一個交易日就開始換股（2025/12、2026/07 都是），
               持股出現審核前沒有的股票＝新增、股數比審核前少 10% 以上（扣掉申贖的等比例變化）＝剔除中→ hold_<審核資料日>.json
            2. 官方名單（data/etf/tip/results.csv）出來 → check_<審核資料日>.json
            兩者有新結果就印出來（batch log／盤後摘要）

用法：python scripts/review918_site.py [--log]
"""
import argparse
import csv
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_site as R  # noqa: E402  交易日、價格、季報

ETF = "00918"
KEY = "高填息30"
TZ = timezone(timedelta(hours=8))
LOG = Path("data") / "review918"


def _d(s):
    return s if isinstance(s, date) else date.fromisoformat(s)


N = 30
TOP_MCAP = 150
_f = R._f


def schedule(cal, y, m):
    """m＝6 或 12 → (base, announce, eff)"""
    base = cal.month(y, m)[9]
    if m == 12:
        ann = cal.month(y, 12)[-1]
    else:
        ann = cal.month(y, 7)[0]
    return base, ann, cal.shift(ann, 1)


def review_for(cal, today):
    """公告還沒過的最近一次"""
    for y in (today.year - 1, today.year, today.year + 1):
        for m in (6, 12):
            b, a, e = schedule(cal, y, m)
            if a >= today:
                return b, a, e
    raise ValueError("no review")


def tdcc_shares(root, d):
    fs = sorted(p for p in (root / "data" / "tdcc").glob("*.csv") if p.stem <= f"{d:%Y%m%d}")
    out = {}
    if fs:
        with fs[-1].open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                v = _f(r["shares"])
                if v and R.common(r["code"]):
                    out[r["code"]] = v
    return out


def insider(root, ym):
    """內部人月報 → {code: 內部人持股數（董監＋經理人＋大股東扣重疊）}, 月"""
    files = sorted((root / "data" / "insider" / "irb110").glob("*.csv"), key=lambda p: p.stem)
    use = [p for p in files if p.stem[:6] <= ym] or files[:2]
    month = use[-1].stem[:6] if use else None
    out = {}
    for p in [q for q in files if q.stem[:6] == month]:
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                ds, mgr, mj = (_f(r[k]) or 0 for k in ("ds_held", "mgr_held", "major_held"))
                out[r["code"]] = (ds + mgr + max(0.0, mj - ds), _f(r["issued"]))
    return out, month


def fif_of(ins, sh, c):
    if c not in ins:
        return None
    held, iss = ins[c]
    den = sh.get(c) or iss
    if not den:
        return None
    return max(0.0, 1 - round(held / den * 100) / 100)


def fy_payout(root, quarters):
    """{code: {fy: 現金股利發放率}}；分母＝會計年度四季 EPS 合計（觀測站季報），分子＝FinMind 股利所屬年度現金股利合計"""
    cash = {}
    p = root / LOG / "div_fy.csv"
    if p.exists():
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                m = re.match(r"(\d{2,3})年", r["year"] or "")
                if not m:
                    continue
                fy = int(m.group(1)) + 1911
                cash[(r["code"], fy)] = cash.get((r["code"], fy), 0.0) + (_f(r["cash"]) or 0.0)
    eps = {}
    for k, q in quarters.items():
        y = int(k[:4])
        for c, r in q.items():
            v = _f(r.get("q_eps"))
            if v is not None:
                eps.setdefault((c, y), []).append(v)
    out = {}
    for (c, y), vs in eps.items():
        if len(vs) < 4:
            continue
        e = sum(vs)
        if e <= 0:  # 虧損年＝0（Leo 表的 CMoney 發放率也是 0，有算進平均）
            out.setdefault(c, {})[y] = 0.0
            continue
        pr = cash.get((c, y), 0.0) / e  # 沒配息＝0
        out.setdefault(c, {})[y] = 0.0 if pr > 1 else max(pr, 0.0)
    return out, {c for c, _ in cash}


def fill_rates(root, T, n=15):
    """Leo 的填息規則，計算日 T（不含 T 當天）→ {code: (rate, 有效次數, 填息次數, [(除息日, 填了沒, 區間最高報酬−所需, 來源)])}
    fill_events.csv 由 fetch_fill918.py 算好每次除息的第一個填息日；最近一次的區間截到 T"""
    p = root / LOG / "fill_events.csv"
    ev = {}
    if not p.exists():
        return {}
    Ts = T.isoformat()
    with p.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if r["date"] < "2002-01-01" or r["date"] >= Ts or r.get("src") == "no_px" or not r.get("win_end"):
                continue
            ev.setdefault(r["code"], []).append(r)
    out = {}
    for c, es in ev.items():
        es = sorted(es, key=lambda r: r["date"])[-n:]
        det = []
        for r in es:
            end = r["next_ex"] if r["next_ex"] and r["next_ex"] <= Ts else Ts
            ok = bool(r["fill_date"]) and r["fill_date"] < end
            gap = (_f(r.get("max_ret")) or 0) - (_f(r.get("need")) or 0)
            det.append((r["date"], ok, round(gap, 4), r.get("src")))
        k = sum(1 for x in det if x[1])
        out[c] = (k / len(det) if len(det) >= 3 else None, len(det), k, det)
    return out


def stock_ratio(r, divst):
    """除權息的配股倍數：FinMind 股利政策表的股票股利（元）÷ 10＋1"""
    s = divst.get((r["code"], r["date"]))
    return 1 + s / 10 if s else 1.0


def stock_divs(root, since):
    """配股（純除權用還原因子；除權息用 FinMind 的 1＋配股率）→ {code: [(除權日, 股數倍數)]}，只留 > 2%"""
    out = {}
    divst = {}
    p = root / LOG / "div_fy.csv"
    if p.exists():
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                st_ = _f(r["stock"])
                if st_ and r["cash_ex"]:
                    divst[(r["code"], r["cash_ex"])] = st_
    with (root / "data" / "adjust" / "events.csv").open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if r["date"] < since or r["kind"] not in ("除權", "除權息"):
                continue
            fac = _f(r["factor"])
            sf = (1 / fac if fac else 1.0) if r["kind"] == "除權" else stock_ratio(r, divst)
            if sf > 1.02:
                out.setdefault(r["code"], []).append((r["date"], sf))
    return out


Q_END = {"Q1": "-03-31", "Q2": "-06-30", "Q3": "-09-30", "Q4": "-12-31"}


def compute(root, today=None, base=None):
    root = Path(root)
    cal = R.Cal(root)
    if base:
        _, ann, eff = schedule(cal, base.year, base.month)
    else:
        base, ann, eff = review_for(cal, today or datetime.now(TZ).date())
    px_day = max(d for d in cal.days if d <= base)
    cut = date(base.year, base.month, 1) - timedelta(1)   # 上個月底
    lo12 = date(cut.year - 1, cut.month, 1) + timedelta(32)
    lo12 = date(lo12.year, lo12.month, 1)
    px = R.load_prices(root, cal, lo12, px_day)
    quarters = R.load_quarters(root)
    sh = tdcc_shares(root, px_day)
    fm = (base.year, 5) if base.month == 12 else (base.year - 1, 11)
    fo = (fm[0] - 1, 11) if fm[1] == 5 else (fm[0], 5)
    ins, ins_m = insider(root, f"{fm[0]}{fm[1]:02d}")
    ins_old, _ = insider(root, f"{fo[0]}{fo[1]:02d}")
    # 最近四季：基準日前已公布的（3/31、5/15、8/14、11/14 截止）
    avail = [k for k in sorted(quarters) if len(quarters[k]) > 1000 and
             date(int(k[:4]) + (1 if k.endswith("Q4") else 0),
                  {"Q1": 5, "Q2": 8, "Q3": 11, "Q4": 3}[k[4:]],
                  {"Q1": 15, "Q2": 14, "Q3": 14, "Q4": 31}[k[4:]]) < px_day]
    q4 = avail[-4:]
    pay, has_div = fy_payout(root, quarters)
    fy = [int(q4[-1][:4]) - 1 - i for i in range(3)][::-1] if q4[-1].endswith(("Q1", "Q2", "Q3")) else \
        [int(q4[-1][:4]) - i for i in range(3)][::-1]
    fill = fill_rates(root, base)
    sdiv = stock_divs(root, q4[0][:4] + "-01-01")
    hold_day_cur, hold = None, {}
    hs = sorted(p for p in (root / "data" / "etf" / ETF).glob("*.csv") if p.stem <= f"{px_day:%Y%m%d}")
    if hs:
        hold_day_cur = hs[-1].stem
        with hs[-1].open(encoding="utf-8") as fp:
            hold = {r["code"]: (float(r["shares"] or 0), float(r["weight"] or 0)) for r in csv.DictReader(fp)}
    months = []
    y, m = cut.year, cut.month
    for _ in range(12):
        months.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    rows = {}
    for c, p in px.items():
        rs = p["rows"]
        if not rs or rs[-1][0] != px_day or not rs[-1][1]:
            continue
        close = rs[-1][1]
        s_ = sh.get(c)
        if not s_:
            capq = quarters.get(q4[-1], {}).get(c)
            s_ = (_f(capq.get("capital")) or 0) * 100 if capq else None
        f_ = fif_of(ins, sh, c)
        if f_ is None:
            f_ = fif_of(ins_old, sh, c)
        r = {"code": c, "name": p["name"], "close": close, "shares": s_, "fif": f_,
             "mcap": close * s_ / 1e8 if s_ else None, "old": c in hold}
        r["v12"] = sum(x[2] for x in rs if x[0] <= cut)
        nm = 0
        fo_ = fif_of(ins_old, sh, c) or f_
        if s_:
            for i, (yy, mo) in enumerate(months):
                vol = sum(x[3] for x in rs if x[0].year == yy and x[0].month == mo)
                ff = (fo_ if i < 6 else f_) or f_
                if ff and vol / s_ * 100 / ff >= 2.9:  # Leo 表用 ≥ 2.9%（不是 > 3%）
                    nm += 1
        r["fif_m"] = nm
        # 近四季
        oi, eps = 0.0, 0.0
        qr = [quarters.get(k, {}).get(c) for k in q4]
        if all(qr):
            for kq, q in zip(q4, qr):
                v = _f(q.get("q_operating_income"))
                if v is None or (v == 0 and q.get("type") not in ("一般", None)):
                    v = _f(q.get("q_pretax_income")) or 0.0
                oi += v
                e = _f(q.get("q_eps")) or 0.0
                qend = kq[:4] + Q_END[kq[4:]]
                for d, sf in sdiv.get(c, []):
                    if qend < d <= px_day.isoformat():  # 季底後才配股 → 那季 EPS 按新股數攤薄
                        e /= sf
                        r["split"] = round(sf, 3)
                eps += e
            r["oi4"], r["eps4"] = oi, eps
        else:
            r["oi4"] = r["eps4"] = None
        pp = pay.get(c, {})
        r["pay"] = [pp.get(y) for y in fy]
        vals = [v for v in r["pay"] if v is not None]
        r["pay_avg"] = sum(vals) / len(vals) if vals else None
        r["no_div"] = c not in has_div
        r["dy"] = (r["eps4"] * r["pay_avg"] / close) if r["eps4"] is not None and r["pay_avg"] is not None else None
        fr = fill.get(c)
        r["fill"], r["fill_n"], r["fill_k"] = (fr[0], fr[1], fr[2]) if fr else (None, 0, 0)
        r["fill_det"] = fr[3] if fr else []
        rows[c] = r
    # 母體
    elig = {c: r for c, r in rows.items() if r["fif"] is not None and r["fif"] >= 0.1 and r["mcap"]}
    order = sorted(elig, key=lambda c: -elig[c]["mcap"])
    for i, c in enumerate(order, 1):
        rows[c]["mrank"] = i
    top = order[:TOP_MCAP]
    v12 = sorted((rows[c]["v12"] for c in top), reverse=True)
    for c in top:
        r = rows[c]
        r["rk12"] = (v12.index(r["v12"]) + 1) / len(top)
        r["liq"] = r["rk12"] <= 0.2 or r["fif_m"] >= 8
        r["prof"] = r["oi4"] is not None and r["oi4"] > 0
    univ = [c for c in top if rows[c]["liq"] and rows[c]["prof"]]
    k = int(len(univ) * 0.33)
    dyr = sorted(univ, key=lambda c: -(rows[c]["dy"] if rows[c]["dy"] is not None else -1))
    for i, c in enumerate(dyr, 1):
        rows[c]["dy_rank"] = i
        rows[c]["dy_ok"] = i <= k and rows[c]["dy"] is not None
    ok = [c for c in dyr if rows[c]["dy_ok"]]
    srt = sorted(ok, key=lambda c: (-(rows[c]["fill"] if rows[c]["fill"] is not None else -1), -rows[c]["dy"]))
    for i, c in enumerate(srt, 1):
        rows[c]["sel_rank"] = i
    sel = srt[:N]
    return {"base": base.isoformat(), "announce": ann.isoformat(), "eff": eff.isoformat(), "px_day": px_day.isoformat(),
            "cut": cut.isoformat(), "q4": q4, "fy": fy, "fif_month": ins_m, "hold_day": hold_day_cur,
            "rows": rows, "top": top, "univ": univ, "k": k, "sel": sel, "srt": srt, "hold": hold}


def weights(res):
    rows, sel, hold = res["rows"], res["sel"], res["hold"]
    D = {c: rows[c]["mcap"] * rows[c]["fif"] for c in sel}
    dy = {c: rows[c]["dy"] for c in sel}
    sdy = sum(dy.values())
    srt = sorted(sel, key=lambda c: D[c])
    F = {c: srt.index(c) + 1 for c in sel}
    avg = sum(F.values()) / len(sel)
    gp = sum(F[c] - avg for c in sel if F[c] > avg) or 1
    I = {c: max(dy[c] / sdy + (F[c] - avg) / gp * 0.2, 0) for c in sel}
    sD = sum(D.values())
    J = {c: D[c] / sD for c in sel}
    L = {c: min(min(J[c] * 5, 0.08), I[c]) for c in sel}
    sL = sum(L.values())
    W = {c: min(L[c] / sL, min(J[c] * 5.5, 0.08)) for c in sel}
    val = sum(s * rows[c]["close"] for c, (s, _) in hold.items() if c in rows)
    wsum = sum(w for c, (_, w) in hold.items() if c in rows)
    aum = val / (wsum / 100) if wsum > 50 else val
    return W, aum


def holdings(root, after=None):
    """最新一份 00918 持股（日期 > after 才回傳）：{code: (name, shares)}, 日期"""
    fs = sorted((Path(root) / "data" / "etf" / ETF).glob("*.csv"))
    if not fs:
        return {}, None
    d = datetime.strptime(fs[-1].stem, "%Y%m%d").date()
    if after and d <= after:
        return {}, None
    with fs[-1].open(encoding="utf-8") as fp:
        return {r["code"]: (r["name"], float(r["shares"] or 0)) for r in csv.DictReader(fp)}, d


def official(root, base):
    """審核資料日之後 40 天內公告的官方新增／剔除"""
    adds, dels, ann = set(), set(), None
    p = Path(root) / "data" / "etf" / "tip" / "results.csv"
    if not p.exists():
        return None
    with p.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if KEY not in r["index"] or not r["announce_date"]:
                continue
            a = _d(r["announce_date"])
            if not (base < a <= base + timedelta(days=40)):
                continue
            ann = r["announce_date"]
            (adds if r["action"] == "add" else dels if r["action"] == "del" else set()).add(r["code"])
    return (adds, dels, ann) if ann else None


def compare(pa, pd, adds, dels):
    pa, pd = set(pa), set(pd)
    return {"actual_add": sorted(adds), "actual_del": sorted(dels),
            "hit_add": sorted(pa & adds), "hit_del": sorted(pd & dels),
            "miss_add": sorted(adds - pa), "wrong_add": sorted(pa - adds),
            "miss_del": sorted(dels - pd), "wrong_del": sorted(pd - dels)}


def hold_check(before, cur):
    before = {c: float(v) for c, v in before.items()}
    new = sorted(c for c in cur if c not in before and cur[c][1] > 0)
    # 申贖會讓全部股票等比例增減 → 跟中位數比，少 10% 以上才算在賣
    rat = sorted(cur[c][1] / s for c, s in before.items() if s and c in cur)
    med = rat[len(rat) // 2] if rat else 1
    cut = sorted(c for c, s in before.items() if s and (cur.get(c, ("", 0))[1] / s) < med * 0.9)
    gone = sorted(c for c in before if c not in cur or cur[c][1] <= 0)
    return {"new": new, "selling": cut, "gone": gone, "flow": round(med - 1, 4),
            "names": {c: cur[c][0] for c in new},
            "chg": {c: round((cur.get(c, ("", 0))[1] - before.get(c, 0)) / 1000) for c in set(new) | set(cut)}}


def fmt(cs, nm):
    return "、".join(f"{c}{nm.get(c, '')}" for c in cs) or "無"


def sens(res, k):
    rows = res["rows"]
    ok = [c for c in res["univ"] if rows[c].get("dy_rank", 999) <= k and rows[c]["dy"] is not None]
    srt = sorted(ok, key=lambda c: (-(rows[c]["fill"] if rows[c]["fill"] is not None else -1), -rows[c]["dy"]))
    return srt[:N]


def make_pred(res, today, hold_seen=False):
    """定案預測 → pred_<審核資料日>.json"""
    rows, hold, sel = res["rows"], res["hold"], res["sel"]
    W, aum = weights(res)
    add = [c for c in sel if c not in hold]
    dele = [c for c in hold if c not in sel]
    sa, sd = set(add), set(dele)
    alt = {}
    for kk in range(res["k"] - 2, res["k"] + 3):
        if kk == res["k"]:
            continue
        s2 = sens(res, kk)
        alt[kk] = {"add": [c for c in s2 if c not in hold], "del": [c for c in hold if c not in s2]}
        sa &= set(alt[kk]["add"])
        sd &= set(alt[kk]["del"])
    # 倍數用的均量：審核資料日前 5 個交易日、扣當沖
    cal = R.Cal(Path(ROOT))
    days = [d for d in cal.days if d <= _d(res["px_day"])][-5:]
    vp = R.load_prices(Path(ROOT), cal, days[0], days[-1])
    dt = {}
    for d in days:
        q = Path(ROOT) / "data" / "chips" / str(d.year) / f"{d:%Y%m%d}.csv"
        if q.exists():
            with q.open(encoding="utf-8") as fp:
                for r in csv.DictReader(fp):
                    v = _f(r.get("dt_vol"))
                    if v:
                        dt[(r["code"], d)] = v
    out_rows = {}
    for c in sorted(set(sel) | set(hold)):
        r = rows.get(c, {})
        w = W.get(c, 0.0)
        cw = hold.get(c, (0, 0))[1] / 100
        if c in hold and c not in W:
            lots = -hold[c][0] / 1000
        elif r.get("close"):
            lots = aum * (w - cw) / r["close"] / 1000
        else:
            lots = None
        vols = [(x[3] - dt.get((c, x[0]), 0)) / 1000 for x in vp.get(c, {}).get("rows", [])]
        wv = sum(vols) / len(vols) if vols else None
        kind = "新增" if c in add else "剔除" if c in dele else "續留"
        out_rows[c] = {"name": r.get("name", c), "kind": kind,
                       "sure": (c in sa or c in sd) if kind != "續留" else None,
                       "dy": round(r["dy"] * 100, 2) if r.get("dy") is not None else None, "dy_rank": r.get("dy_rank"),
                       "fill": round(r["fill"], 3) if r.get("fill") is not None else None,
                       "fill_n": r.get("fill_n"), "fill_k": r.get("fill_k"), "sel_rank": r.get("sel_rank"),
                       "w": round(w * 100, 2), "w_old": round(cw * 100, 2),
                       "lots": round(lots) if lots is not None else None,
                       "x5": round(lots / wv, 1) if lots is not None and wv else None,
                       "fix": r.get("split"), "why": why_out(r, res)}
    near = [{"code": c, "name": rows[c]["name"], "dy": round(rows[c]["dy"] * 100, 2), "dy_rank": rows[c]["dy_rank"],
             "fill": round(rows[c]["fill"], 3) if rows[c]["fill"] is not None else None, "hold": c in hold}
            for c in res["univ"] if rows[c]["dy"] is not None and res["k"] - 6 < rows[c]["dy_rank"] <= res["k"] + 6]
    near.sort(key=lambda x: x["dy_rank"])
    return {"etf": ETF, "version": "self", "base": res["base"], "announce": res["announce"], "eff": res["eff"],
            "saved": today.isoformat(), "after_hold": hold_seen, "source": "潮汐自己的資料",
            "hold_day": res["hold_day"], "n_univ": len(res["univ"]), "cut": res["k"], "aum_yi": round(aum / 1e8),
            "add": add, "del": dele, "alt": alt, "near": near, "rows": out_rows,
            "before": {c: v[0] for c, v in hold.items()},
            "data": {"q4": res["q4"], "fy": res["fy"], "fif_month": res["fif_month"], "px_day": res["px_day"]}}


def why_out(r, res):
    if r.get("sel_rank") and r["sel_rank"] <= N:
        return ""
    if r.get("mrank") is None or r["mrank"] > TOP_MCAP:
        return f"市值第{r.get('mrank')}名" if r.get("mrank") else "FIF<10%或無資料"
    if not r.get("liq"):
        return "流動性"
    if not r.get("prof"):
        return "近四季營業利益≤0"
    if r.get("dy") is None:
        return "缺股利資料"
    if not r.get("dy_ok"):
        return f"股利率第{r['dy_rank']}名（門檻{res['k']}）"
    return f"選股排第{r.get('sel_rank')}名"


ROOT = Path(__file__).resolve().parent.parent


def versions(root, base):
    out = []
    for pre in ("pred", "leo"):
        p = root / LOG / f"{pre}_{base}.json"
        if p.exists():
            out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def log(root):
    root = Path(root)
    today = datetime.now(TZ).date()
    cal = R.Cal(root)
    # 0. 自算預測：審核資料日收盤後到公告前，每天重算記錄（持股已開始換股就不再覆寫）
    try:
        res = compute(root, today)
        p = root / LOG / f"pred_{res['base']}.json"
        hp = root / LOG / f"hold_{res['base']}.json"
        if res["px_day"] >= res["base"] and today < _d(res["announce"]) and not hp.exists():
            pr = make_pred(res, today)
            p.write_text(json.dumps(pr, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"00918 定審預測已記錄 {res['base']}：新增 {len(pr['add'])}、剔除 {len(pr['del'])}")
    except Exception as e:  # noqa: BLE001
        print("00918 自算失敗", repr(e))
    bases = sorted({q.stem.split("_")[-1] for q in (root / LOG).glob("*_20*.json")})
    for b in bases:
        vs = versions(root, b)
        if not vs:
            continue
        pr0 = vs[0]
        base = _d(b)
        # 1. 持股提前對答案（公告後 10 天內持續更新）
        hp = root / LOG / f"hold_{b}.json"
        old = json.loads(hp.read_text(encoding="utf-8")) if hp.exists() else None
        cur, hd = holdings(root, after=_d(old["day"]) if old else base)
        if hd and hd <= _d(pr0["announce"]) + timedelta(days=10):
            h = hold_check(pr0["before"], cur)
            if h["new"] or old:  # 有新股票進來才算開始換股
                hp.write_text(json.dumps({"day": hd.isoformat(), "checked": today.isoformat(), **h},
                                         ensure_ascii=False, indent=1), encoding="utf-8")
                for pr in vs:
                    nm = {c: v["name"] for c, v in pr["rows"].items()} | h["names"]
                    c = compare(pr["add"], pr["del"], set(h["new"]), set(h["selling"]) | set(h["gone"]))
                    tag = "Leo 表資料版" if pr.get("version") == "leo" else "自算版" + ("（事後算）" if pr.get("after_hold") else "")
                    print(f"00918 {b} {tag} 持股對答案（{hd} 持股）：新買進 {len(h['new'])} 檔，預測新增中 "
                          f"{len(c['hit_add'])}/{len(pr['add'])}（買了沒預測：{fmt(c['miss_add'], nm)}；"
                          f"預測沒買：{fmt(c['wrong_add'], nm)}）；減碼≥10% {len(h['selling'])} 檔，預測剔除中 "
                          f"{len(c['hit_del'])}/{len(pr['del'])}（減碼沒預測：{fmt(c['miss_del'], nm)}；"
                          f"預測沒動：{fmt(c['wrong_del'], nm)}）")
        # 2. 官方對答案
        ck = root / LOG / f"check_{b}.json"
        if ck.exists():
            continue
        act = official(root, base)
        if not act:
            continue
        ck.write_text(json.dumps({"checked": today.isoformat(), "announce": act[2], "actual_add": sorted(act[0]),
                                  "actual_del": sorted(act[1])}, ensure_ascii=False, indent=1), encoding="utf-8")
        for pr in vs:
            nm = {c: v["name"] for c, v in pr["rows"].items()}
            c = compare(pr["add"], pr["del"], act[0], act[1])
            tag = "Leo 表資料版" if pr.get("version") == "leo" else "自算版"
            print(f"00918 {b} {tag} 官方對答案：新增中 {len(c['hit_add'])}/{len(act[0])}（漏 {fmt(c['miss_add'], nm)}；"
                  f"多 {fmt(c['wrong_add'], nm)}）、剔除中 {len(c['hit_del'])}/{len(act[1])}（漏 {fmt(c['miss_del'], nm)}；"
                  f"多 {fmt(c['wrong_del'], nm)}）")


def build(root):
    root = Path(root)
    bases = sorted({q.stem.split("_")[-1] for q in (root / LOG).glob("*_20*.json")}, reverse=True)
    items = []
    for b in bases:
        vs = versions(root, b)
        if not vs:
            continue
        hold = root / LOG / f"hold_{b}.json"
        ck = root / LOG / f"check_{b}.json"
        H = json.loads(hold.read_text(encoding="utf-8")) if hold.exists() else None
        C = json.loads(ck.read_text(encoding="utf-8")) if ck.exists() else None
        for pr in vs:
            pr.pop("before", None)
            if H:
                pr["hold"] = {**H, "cmp": compare(pr["add"], pr["del"], set(H["new"]), set(H["selling"]) | set(H["gone"]))}
            if C:
                pr["check"] = {**C, **compare(pr["add"], pr["del"], set(C["actual_add"]), set(C["actual_del"]))}
            items.append(pr)
    return {"made": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "items": items}


def write(root, out_path):
    try:
        j = build(root)
    except Exception as e:  # noqa: BLE001  資料不齊時不要讓整個網站建置失敗
        print("review918_site:", repr(e), file=sys.stderr)
        return
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", action="store_true")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    if a.log:
        log(root)
    else:
        j = build(root)
        print(len(j["items"]), [i["base"] for i in j["items"]])


if __name__ == "__main__":
    main()
