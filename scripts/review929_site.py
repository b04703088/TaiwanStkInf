"""00929（復華台灣科技優息，標的指數＝臺灣指數公司 特選臺灣上市上櫃科技優息指數）定期審核自算 → data/review929.json

照 Leo 的計算表（00929_202612_1209.xlsx，TEJ 資料）邏輯，改用潮汐自己的資料：
  時程      資料截止 5／11 月最後交易日；審核基準日＝6／12 月第 7 個交易日（股價、近 20 日成交值用這天）；
            基準日後第 13 個交易日生效（2026/12：12/9 → 12/29），前一天公告；生效起 8 個交易日換完
  母體      上市櫃普通股、代號 4 碼，產業＝半導體、電腦及週邊設備、光電、通信網路、電子零組件、電子通路、資訊服務、
            其他電子、生技醫療、數位雲端、綠能環保
  流動性    FIF（1－董監＋經理人＋大股東持股，四捨五入到 1%）≥ 10%；市值母體前 200 且 > 50 億；
            近 12 個月成交值排名前 20% 或「月週轉率÷FIF > 3%」的月份 ≥ 8 個；近 20 日成交值排名前 80%
  四項指標  各在過流動性名單裡排名，前 90% 才算過：
            指數平滑波動度（還原日報酬平方，λ＝0.94，越低越好）、近三年平均股利率（越高越好）、
            近五年現金股利變異係數（越低越好，至少 3 年資料）、本益比差值（五年平均－近三個月平均，越大越好）
            ＋近三年 ROE 都 > 0
  選股（50 檔，依最近一年股利率排序）
    A  既有成分股中一年配息超過一次的，全部保留
    B  其他既有成分股，依股利率補到既有共 34 檔
    C  非既有、一年配息超過一次的，依股利率補
    D  剩下的依股利率補滿 50 檔
  權重      股利率加權，上限＝min(10%, (自由流通市值占比＋近 3 個月成交值占比)/2×5, 6%×市值÷預擬規模,
            15%×自由流通市值÷預擬規模)，超過的部分按比例分給沒卡上限的，重複 12 輪；預擬規模＝規模×1.2 進位到 250 億

跟 Leo 表的差別（2026/12 對答案後改的）：
  股利率的現金股利遇到之後配股要除以配股倍數（Leo 表 6669 緯穎 9 月配股 1.98 股，股利率被算成 9.7%，實際約 3.3%）

用法：python scripts/review929_site.py [--base 2026-12-09] [--check] [--log] [--backtest]
"""
import argparse
import csv
import json
import math
import re
import statistics as st
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_site as R  # noqa: E402  共用交易日、價格、季報、股本、股利事件

ETF = "00929"
INDEX = "特選臺灣上市上櫃科技優息指數"
N = 50
KEEP = 34          # B：既有成分股最多補到幾檔
TOP_MCAP = 200
MIN_MCAP = 50e8
LAM = 0.94
TZ = timezone(timedelta(hours=8))
INDUSTRIES = {"半導體", "電腦及週邊設備", "光電", "通信網路", "電子零組件", "電子通路", "資訊服務", "其他電子",
              "生技醫療", "數位雲端", "綠能環保"}
_f = R._f
_d = R._d
LOG = Path("data") / "review929"


# ---------- 時程 ----------
def schedule(cal, y, m):
    """m＝5 或 11：回傳 (cutoff, base, eff, announce)"""
    cut = cal.month(y, m)[-1]
    base = cal.month(y, m + 1)[6]
    eff = cal.shift(base, 13)
    ann = base
    while cal.shift(ann, 1) < eff:
        ann = cal.shift(ann, 1)
    return cut, base, eff, ann


def review_for(cal, today):
    """生效日還沒過的最近一次"""
    for y in (today.year - 1, today.year, today.year + 1):
        for m in (5, 11):
            s = schedule(cal, y, m)
            if s[2] >= today:
                return s
    raise ValueError("no review")


def last_quarter(base):
    """基準日時最近一季已公布的季報（6 月審核用 Q1、12 月用 Q3）"""
    y = base.year
    return (y, 1) if base.month <= 8 else (y, 3)


def q_avail(y, s):
    """季報最晚公布日"""
    return {1: date(y, 5, 15), 2: date(y, 8, 14), 3: date(y, 11, 14), 4: date(y + 1, 3, 31)}[s]


def qidx(y, s):
    return y * 4 + s - 1


# ---------- 資料 ----------
def holdings(root, d):
    """00929 在 d（含）以前最近一天的持股：{code: (股數, 權重%)}"""
    fs = sorted(p for p in (root / "data" / "etf" / ETF).glob("*.csv") if p.stem <= f"{d:%Y%m%d}")
    if not fs:
        return {}, None
    with fs[-1].open(encoding="utf-8") as fp:
        out = {r["code"]: (_f(r["shares"]) or 0, _f(r["weight"]) or 0) for r in csv.DictReader(fp)}
    return {c: v for c, v in out.items() if R.common(c)}, _d(fs[-1].stem)


def load_industry(root):
    out = {}
    with (root / "data" / "industry" / "official.csv").open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            out[r["code"]] = r["industry"]
    return out


def load_fif(root, ym):
    """內部人月報 → {code: FIF}；董監＋經理人＋大股東（大股東扣掉跟董監重疊的部分），四捨五入到 1%"""
    files = sorted((root / "data" / "insider" / "irb110").glob("*.csv"), key=lambda p: p.stem)
    use = [p for p in files if p.stem[:6] <= ym]
    if not use:
        use = files[:2]
    month = use[-1].stem[:6] if use else None
    out = {}
    for p in [q for q in files if q.stem[:6] == month]:
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                iss = _f(r["issued"])
                if not iss:
                    continue
                ds, mgr, mj = (_f(r[k]) or 0 for k in ("ds_held", "mgr_held", "major_held"))
                pct = (ds + mgr + max(0.0, mj - ds)) / iss * 100
                out[r["code"]] = max(0.0, 1 - round(pct) / 100)
    return out, month


def load_dt(root, days):
    """當沖量：{(code, date): dt_vol}"""
    out = {}
    for d in days:
        p = root / "data" / "chips" / str(d.year) / f"{d:%Y%m%d}.csv"
        if not p.exists():
            continue
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                v = _f(r.get("dt_vol"))
                if v:
                    out[(r["code"], d)] = v
    return out


PER_RE = re.compile(r"(\d{2,4})年?\s*(第[1-4一二三四]季|[上前]半年|[下後]半年|年度)?")
CN = {"一": 1, "二": 2, "三": 3, "四": 4}


def period_of_text(t, year=None):
    """'115年第3季'、'114年後半年度'、'115上半年' → (2026, 3)；半年／年度 → 季別 2／4。year＝另外給的西元年"""
    t = (t or "").strip()
    if year:
        y = year
        p = t
    else:
        m = PER_RE.match(t)
        if not m:
            return None
        y = int(m.group(1))
        y = y + 1911 if y < 1000 else y
        p = m.group(2) or "年度"
    if "季" in p:
        s = p[p.index("季") - 1]
        return y, int(CN.get(s, s))
    if p[:1] in "上前":
        return y, 2
    if p[:1] in "下後年" or p == "":
        return y, 4
    return None


def period_of_ex(ex, f):
    """沒有期別資料時，用除息日推股利所屬季（f＝一年配幾次）"""
    y, m = ex.year, ex.month
    if f == 1:
        return y - 1, 4
    if f == 2:
        return (y - 1, 2) if m <= 2 else (y - 1, 4) if m <= 8 else (y, 2)
    if m == 12:
        return y, 3
    if m == 1:
        return y - 1, 3
    if m <= 6:
        return y - 1, 4
    if m <= 8:
        return y, 1
    return y, 2


def load_div_sources(root, asof):
    """股利紀錄 {code: [{per, cash, ex, known}]}：FinMind（期別＋除息日）、證交所股利分派情形、重訊決議、除權息事件合併"""
    recs = {}

    def add(code, per, cash, ex, known, src):
        lst = recs.setdefault(code, [])
        for r in lst:
            if r["per"] == per and abs(r["cash"] - cash) <= max(0.011, cash * 0.25):
                if ex and not r["ex"]:
                    r["ex"] = ex
                if known and (not r["known"] or known < r["known"]):
                    r["known"] = known
                return
        lst.append({"per": per, "cash": cash, "ex": ex, "known": known, "src": src})

    p = root / "data" / "review713" / "div.csv"
    if p.exists():
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                cash = _f(r["cash"]) or 0
                per = period_of_text(r["year"])
                if cash <= 0 or not per:
                    continue
                ex = _d(r["cash_ex"]) if r["cash_ex"][:2] == "20" else None
                ann = _d(r["announce"]) if r["announce"][:2] == "20" else None
                add(r["code"], per, cash, ex, ann or ex, "FinMind")
    p = root / "data" / "dividend" / "declared.csv"
    if p.exists():
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                cash = sum(_f(r[k]) or 0 for k in ("cash_earn", "cash_legal", "cash_capres"))
                per = period_of_text(r["period"], int(r["year"])) if r["year"].isdigit() else None
                if cash <= 0 or not per or not r["board"]:
                    continue
                add(r["code"], per, cash, None, _d(r["board"]), "證交所")
    for code, lst in R.load_declarations(root, asof).items():
        for d, per, cash in lst:
            pp = period_of_text(per)
            if pp and cash > 0:
                add(code, pp, cash, None, d, "重訊")
    return recs


def attach_events(recs, events, fq):
    """除息事件（有現金）配到股利紀錄；配不到的用除息日推期別"""
    for code, evs in events.items():
        lst = recs.setdefault(code, [])
        f = fq.get(code) or 1
        for d, cash in sorted(evs):
            hit = [r for r in lst if r["ex"] == d]
            for tol in (0.01, 0.1, 0.25):  # 除息時每股金額會因股數變動跟決議時不同
                hit = hit or sorted([r for r in lst if not r["ex"] and abs(r["cash"] - cash) <= max(0.011, cash * tol)
                                     and (not r["known"] or r["known"] <= d) and (d - (r["known"] or d)).days < 300],
                                    key=lambda r: abs(r["cash"] - cash))
            if hit:
                hit[0]["ex"] = d
                continue
            # 除權息預告：除息前一個多月就公告了
            lst.append({"per": period_of_ex(d, f), "cash": cash, "ex": d, "known": d - timedelta(45), "src": "除息"})
        # 推出來的期別跟別筆撞在同一期：較早除息的那筆往前推半年
        for _ in range(3):
            moved = False
            for r in lst:
                if r["src"] != "除息":
                    continue
                same = [x for x in lst if x is not r and x["per"] == r["per"]]
                if same and all((x["ex"] or x["known"] or date.max) > r["ex"] for x in same):
                    y, q = r["per"]
                    r["per"] = (y, q - 2) if q > 2 else (y - 1, q + 2)
                    moved = True
            if not moved:
                break
    return recs


def load_stock_splits(root, recs):
    """配股（除權）：{code: [(date, 1+配股率)]}，用參考價反推（除權息但沒有現金欄的，現金從股利紀錄找同一天除息）"""
    out = {}
    with (root / "data" / "adjust" / "events.csv").open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if r["kind"] not in ("除權", "除權息"):
                continue
            prev, ref = _f(r["prev_close"]), _f(r["ref_price"])
            if not prev or not ref:
                continue
            d = _d(r["date"])
            cash = _f(r["cash"])
            if cash is None:
                cash = sum(x["cash"] for x in recs.get(r["code"], []) if x["ex"] == d)
            ratio = (prev - cash) / ref
            if 1.005 < ratio < 20:
                out.setdefault(r["code"], []).append((d, ratio))
    return out


def split_after(splits, code, d0, d1):
    """d0 之後到 d1（含）的配股倍數"""
    m = 1.0
    for d, ratio in splits.get(code, []):
        if d0 < d <= d1:
            m *= ratio
    return m


def div_items(code, asof, recs):
    """asof 當天看得到的現金股利：[(所屬季, 現金, 日期, 說明)]（已決議或已除息）"""
    out = []
    for r in recs.get(code, []):
        when = min(x for x in (r["known"], r["ex"]) if x) if (r["known"] or r["ex"]) else None
        if when and when <= asof:
            out.append((r["per"], r["cash"], r["ex"] or r["known"], "除息" if r["ex"] and r["ex"] <= asof else "已決議"))
    return out


def window_sum(items, last_q, k, base_px_day, code, splits):
    """近 4 季（往回 k 年）現金股利合計，配股要攤薄到股價那天的股數"""
    hi = qidx(*last_q) - 4 * k
    lo = hi - 3
    tot, n = 0.0, 0
    for per, cash, d, _ in items:
        if lo <= qidx(*per) <= hi:
            tot += cash / split_after(splits, code, d, base_px_day)
            n += 1
    return tot, n


# ---------- 計算 ----------
def ewma_vol(rets):
    n = len(rets)
    if n < 60:
        return None
    return sum((1 - LAM) * LAM ** (n - 1 - i) * r * r for i, r in enumerate(rets)) * n / 252


def pct_rank(vals, desc):
    """{code: 排名÷個數}（Excel RANK，同值同名次）"""
    xs = sorted(vals.values(), reverse=desc)
    n = len(xs)
    pos = {}
    for i, x in enumerate(xs):
        pos.setdefault(x, i + 1)
    return {c: pos[v] / n for c, v in vals.items()}


def compute(root, today=None, base=None):
    root = Path(root)
    cal = R.Cal(root)
    if base:
        y, mm = base.year, base.month - 1
        cut, base, eff, ann = schedule(cal, y, mm)
    else:
        cut, base, eff, ann = review_for(cal, today or datetime.now(TZ).date())
    px_day = max(d for d in cal.days if d <= base)
    ind = load_industry(root)
    hold, hold_day = holdings(root, px_day)
    univ = {c for c, i in ind.items() if i in INDUSTRIES and R.common(c)} | set(hold)

    start = date(base.year - 5, base.month, base.day) - timedelta(5)
    px = {}
    for d in cal.days:
        if not (start <= d <= px_day):
            continue
        with (root / "data" / str(d.year) / f"{d:%Y%m%d}.csv").open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                c = r["code"]
                if c not in univ:
                    continue
                p = px.setdefault(c, {"name": r["name"], "mkt": r["market"], "rows": []})
                p["name"], p["mkt"] = r["name"], r["market"]
                p["rows"].append((d, _f(r["close"]), _f(r["value"]) or 0.0, _f(r["volume"]) or 0.0))
    names = {c: p["name"] for c, p in px.items()}
    quarters = R.load_quarters(root)
    lq = last_quarter(base)
    while len(quarters.get(f"{lq[0]}Q{lq[1]}", {})) < 1000 or q_avail(*lq) > px_day + timedelta(5):
        lq = (lq[0], lq[1] - 1) if lq[1] > 1 else (lq[0] - 1, 4)  # 基準日前還沒公布 → 用最近一季暫算
    shares = R.load_shares(root, cut, quarters, lq)
    # FIF：12 月審核用當年 5 月、6 月審核用前一年 11 月的內部人持股；週轉率前 6 個月用再前一期
    fm = (base.year, 5) if base.month == 12 else (base.year - 1, 11)
    fo = (fm[0] - 1, 11) if fm[1] == 5 else (fm[0], 5)
    fif, fif_m = load_fif(root, f"{fm[0]}{fm[1]:02d}")
    fif_old, _ = load_fif(root, f"{fo[0]}{fo[1]:02d}")
    events, _par = R.load_div_events(root)
    fq = R.load_freq(root)
    recs = attach_events(load_div_sources(root, px_day), events, fq)
    splits = load_stock_splits(root, recs)
    adj = {}
    with (root / "data" / "adjust" / "events.csv").open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            fac = _f(r["factor"])
            if fac and r["code"] in univ:
                adj[(r["code"], _d(r["date"]))] = fac

    # 月份：資料截止月往回 12 個月
    months = []
    y, m = cut.year, cut.month
    for _ in range(12):
        months.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    m12_lo = date(*months[0], 1)
    m3_lo = date(*months[-3], 1)
    days20 = [d for d in cal.days if d <= px_day][-20:]
    june = base.month == 6

    rows = {}
    for c in univ:
        p = px.get(c)
        if not p or not p["rows"] or p["rows"][-1][0] != px_day:
            continue
        rs = p["rows"]
        close = rs[-1][1]
        sh = shares.get(c, (None,))[0]
        r = {"code": c, "name": p["name"], "mkt": p["mkt"], "ind": ind.get(c, ""), "close": close, "old": c in hold}
        r["fif"] = fif.get(c, fif_old.get(c))
        r["mcap"] = close * sh if close and sh else None
        r["v12"] = sum(x[2] for x in rs if m12_lo <= x[0] <= cut)
        r["v3"] = sum(x[2] for x in rs if m3_lo <= x[0] <= cut)
        if june:  # 6 月版：資料截止那個月（5 月）的成交值
            r["v20"] = sum(x[2] for x in rs if x[0].year == cut.year and x[0].month == cut.month)
        else:
            r["v20"] = sum(x[2] for x in rs if x[0] >= days20[0])
        nm = 0
        if sh:
            for i, (yy, mo) in enumerate(months):
                vol = sum(x[3] for x in rs if x[0].year == yy and x[0].month == mo)
                ff = (fif_old.get(c) if i < 6 else fif.get(c)) or r["fif"]
                if ff and vol / sh * 100 / ff > 3:
                    nm += 1
        r["fif_m"] = nm
        r["_rows"] = rs
        rows[c] = r

    # 流動性
    base_set = {c: r for c, r in rows.items() if r["fif"] is not None and r["fif"] >= 0.1}
    mc = {c: r["mcap"] for c, r in base_set.items() if r["mcap"]}
    mrank = {c: i + 1 for i, c in enumerate(sorted(mc, key=lambda c: -mc[c]))}
    rk12 = pct_rank({c: r["v12"] for c, r in base_set.items()}, True)
    rk20 = pct_rank({c: r["v20"] for c, r in base_set.items()}, True)
    mc200 = sorted(mc.values(), reverse=True)[TOP_MCAP - 1] if len(mc) >= TOP_MCAP else None
    liq = []
    for c, r in rows.items():
        r["mrank"] = mrank.get(c)
        r["rk12"], r["rk20"] = rk12.get(c), rk20.get(c)
        why = []
        if c not in base_set:
            why.append("FIF<10%")
        else:
            if not (r["mrank"] and r["mrank"] <= TOP_MCAP and r["mcap"] > MIN_MCAP):
                why.append(f"市值第{r['mrank']}名")
            if not (r["rk12"] <= 0.2 or r["fif_m"] >= 8):
                why.append("近12月成交值")
            if not r["rk20"] < 0.8:
                why.append("近20日成交值")
        r["mcap_gap"] = (mc200 / r["mcap"] - 1) if mc200 and r["mcap"] else None
        r["liq_fail"] = "、".join(why)
        if not why:
            liq.append(c)

    # 四項指標
    for c in liq:
        r = rows[c]
        rs = [x for x in r["_rows"] if x[1]]
        rets = []
        for (d0, p0, *_), (d1, p1, *_) in zip(rs, rs[1:]):
            if d1 > px_day - timedelta(380):
                rets.append(p1 / (p0 * adj.get((c, d1), 1.0)) - 1)
        r["vol"] = ewma_vol(rets[-260:])
        items = div_items(c, px_day, recs)
        r["_items"] = items
        ys = []
        for k in range(3):
            dk = date(px_day.year - k, px_day.month, px_day.day)
            pd = max((x for x in rs if x[0] <= dk), default=None, key=lambda x: x[0])
            tot, n = window_sum(items, lq, k, pd[0] if pd else dk, c, splits)
            ys.append((tot / pd[1]) if pd and pd[1] else None)
            if k == 0:
                r["n_pay"] = n
                r["div1"] = tot
        r["dy"] = ys[0] or 0.0
        r["h1_zero"] = False
        if not june and fq.get(c) == 2 and lq[1] >= 2 and not any(per == (lq[0], 2) and v > 0 for per, v, *_ in items):
            # 12 月：觀測站登記半年配、但當年上半年沒配（廣達 2026、國巨／晶技 2025）→ 官方都沒選，股利率當 0（2026-12-29 反推，非規則書）
            r["dy"], r["h1_zero"] = 0.0, True
        r["dy3"] = st.mean([v for v in ys if v is not None]) if any(v is not None for v in ys) else None
        r["est"] = False
        if june:
            jy = june_dy(c, items, rs, px_day, base, quarters, splits)
            r["dy"], r["dy3"], r["est"], r["div1"] = jy
            r["n_pay"] = sum(1 for per, *_ in items if per[0] == base.year - 1)
            exs = [d for per, cash, d, k in items if per == (base.year - 1, 4) and k == "除息"]
            ex_all = [x["ex"] for x in recs.get(c, []) if x["per"] == (base.year - 1, 4) and x["ex"]]
            r["ex_fy"] = max(ex_all) if ex_all else (max(exs) if exs else None)
            r["annual"] = (fq.get(c) or (1 if r["n_pay"] <= 1 else 2)) == 1
        fy = []
        first_year = rs[0][0].year if rs else 9999
        for yy in range(base.year - 5, base.year):
            if yy < first_year - 1 and yy < 2021:
                continue
            tot = sum(cash for per, cash, d, _ in items if per[0] == yy)
            if yy >= first_year - 1 or tot:
                fy.append(tot)
        r["divs5"] = fy
        r["cv"] = (st.pstdev(fy) / st.mean(fy)) if len(fy) >= 3 and st.mean(fy) > 0 else None
        r["pe_diff"], r["pe_now"], r["pe5"] = pe_diff(c, rs, quarters, splits, sh_now=shares.get(c, (None,))[0],
                                                     px_day=px_day)
        r["roe_ok"], r["roe"] = roe3(c, quarters, lq)

    vr = pct_rank({c: rows[c]["vol"] for c in liq if rows[c]["vol"] is not None}, False)
    dr = pct_rank({c: rows[c]["dy3"] for c in liq if rows[c]["dy3"] is not None}, True)
    cr = pct_rank({c: rows[c]["cv"] if rows[c]["cv"] is not None else 999 for c in liq}, False)
    pr = pct_rank({c: rows[c]["pe_diff"] for c in liq if rows[c]["pe_diff"] is not None}, True)
    passed = []
    for c in liq:
        r = rows[c]
        r["rk_vol"], r["rk_dy3"], r["rk_cv"], r["rk_pe"] = vr.get(c), dr.get(c), cr.get(c), pr.get(c)
        why = []
        if not (r["rk_vol"] is not None and (r["rk_vol"] < 0.9 if june else r["rk_vol"] <= 0.9)):
            why.append("波動度")
        if not (r["rk_dy3"] is not None and r["rk_dy3"] <= 0.9):
            why.append("三年股利率")
        if not (r["cv"] is not None and r["rk_cv"] <= 0.9):
            why.append("股利變異")
        if not (r["rk_pe"] is not None and r["rk_pe"] <= 0.9):
            why.append("本益比差值")
        if not r["roe_ok"]:
            why.append("ROE")
        if june and base.year >= 2026 and r.get("annual") and r.get("ex_fy") and r["ex_fy"] < eff:
            why.append(f"年配且 {r['ex_fy']:%m/%d} 已除息（生效日前）")
        r["fail"] = "、".join(why)
        if not why:
            passed.append(c)

    # 選股
    dy = {c: rows[c]["dy"] for c in passed}
    rank = {c: i + 1 for i, c in enumerate(sorted(passed, key=lambda c: -dy[c]))}
    order = sorted(passed, key=lambda c: -dy[c])
    multi = {c for c in passed if rows[c]["n_pay"] > 1}
    if june:
        return finish_june(rows, order, rank, dy, hold, passed, liq, px_day, cut, base, eff, ann, hold_day, lq, fif_m,
                           names, mc200, root)
    A = [c for c in order if c in hold and c in multi]
    B = [c for c in order if c in hold and c not in multi][:max(0, KEEP - len(A))]
    C = [c for c in order if c not in hold and c in multi][:max(0, N - len(A) - len(B))]
    taken = set(A) | set(B) | set(C)
    rest = [c for c in order if c not in taken]
    D = rest[:max(0, N - len(taken))]
    sel = A + B + C + D
    grp = {**{c: "A" for c in A}, **{c: "B" for c in B}, **{c: "C" for c in C}, **{c: "D" for c in D}}
    # 信心
    d_in = [dy[c] for c in D]
    d_out = [dy[c] for c in rest[len(D):]]
    b_in = [dy[c] for c in B]
    for c in passed:
        rows[c]["rank"] = rank[c]
        rows[c]["grp"] = grp.get(c, "")
    for c in rest:
        if c in D:
            m = dy[c] / max(d_out) - 1 if d_out else None
        else:
            m = dy[c] / min(d_in) - 1 if d_in else None
        rows[c]["margin"] = m
    for c in sel:
        r = rows[c]
        r["conf"] = 1.0 if c not in D else conf_in(r.get("margin"))
    for c in hold:
        if c in sel or c not in rows:
            continue
        r = rows[c]
        r["margin"] = dy[c] / min(b_in) - 1 if c in dy and b_in and min(b_in) > 0 else None
        r["conf"] = conf_out(r["margin"])

    w = weights(rows, sel, hold, px_day, base, root)
    return {"etf": ETF, "index": INDEX, "cutoff": cut.isoformat(), "base": base.isoformat(), "eff": eff.isoformat(),
            "announce": ann.isoformat(), "price_day": px_day.isoformat(), "hold_day": hold_day.isoformat() if hold_day else None,
            "fin_q": f"{lq[0]}Q{lq[1]}", "fif_month": fif_m, "rows": rows, "liq": liq, "passed": passed, "sel": sel,
            "kind": "12月", "groups": {"A": A, "B": B, "C": C, "D": D}, "hold": hold, "names": names, "weights": w, "mc200": mc200,
            "_px": px_day, "_base": base}


def june_dy(c, items, rs, px_day, base, quarters, splits):
    """6 月版股利率：年度現金股利合計 ÷ 股價。Y-1＝去年度（還沒決議就用 去年 EPS × 前三年平均發放率 預估），
    Y-2、Y-3 用前兩年度 ÷ 前兩年同一天收盤。回傳 (Y-1 股利率, 三年平均, 是否預估, Y-1 股利)"""
    def fy_div(y, px_d):
        xs = [(cash, d) for per, cash, d, _ in items if per[0] == y]
        if not xs:
            return None
        return sum(cash / split_after(splits, c, d, px_d) for cash, d in xs)

    def eps(y):
        r = quarters.get(f"{y}Q4", {}).get(c)
        return _f(r.get("eps")) if r else None

    def px_at(k):
        dk = date(px_day.year - k, px_day.month, px_day.day)
        p = max((x for x in rs if x[0] <= dk), default=None, key=lambda x: x[0])
        return p
    y1 = base.year - 1
    p0 = px_at(0)
    d1 = fy_div(y1, p0[0])
    est = False
    if d1 is None:
        pays = []
        for y in (y1 - 3, y1 - 2, y1 - 1):
            dv, e = fy_div(y, p0[0]), eps(y)
            if dv is not None and e:
                pays.append(dv / e)
        e1 = eps(y1)
        if pays and e1 is not None:
            d1, est = e1 * st.mean(pays), True
    ys = [(d1 / p0[1]) if d1 is not None and p0[1] else None]
    for k in (1, 2):
        p = px_at(k)
        dv = fy_div(y1 - k, p[0]) if p else None
        ys.append(dv / p[1] if dv is not None and p and p[1] else None)
    vals = [v for v in ys if v is not None]
    return (ys[0] or 0.0), (st.mean(vals) if vals else None), est, d1


def finish_june(rows, order, rank, dy, hold, passed, liq, px_day, cut, base, eff, ann, hold_day, lq, fif_m, names,
                mc200, root):
    """6 月版選股：依股利率排序，既有成分股前 26 檔一定留；之後的既有成分股排名在 65 以內、
    且 36～65 名已留的不到 15 檔就留；其餘依股利率補滿 50 檔"""
    keep, fill = [], []
    for c in order:
        if c in hold and (len(keep) < 26 or (rank[c] <= 65 and sum(1 for k in keep if 35 < rank[k] <= 65) < 15)):
            keep.append(c)
    for c in order:
        if c not in keep and len(fill) < N - len(keep):
            fill.append(c)
    sel = keep + fill
    for c in passed:
        rows[c]["rank"] = rank[c]
        rows[c]["grp"] = "留" if c in keep else "補" if c in fill else ""
    out = [dy[c] for c in order if c not in sel]
    kept_min = min([dy[c] for c in keep] + [dy[c] for c in order if rank[c] == 65]) if keep else None
    for c in passed:
        r = rows[c]
        if c in fill:
            r["margin"] = dy[c] / max(out) - 1 if out else None
            r["conf"] = conf_in(r["margin"])
        elif c in keep:
            r["conf"] = 1.0
        else:
            r["margin"] = dy[c] / min(dy[x] for x in fill) - 1 if fill and min(dy[x] for x in fill) > 0 else None
    for c in hold:
        if c in sel or c not in rows:
            continue
        r = rows[c]
        if c in dy:
            r["margin"] = dy[c] / kept_min - 1 if kept_min else None
            r["conf"] = conf_out(r["margin"])
        else:
            r["conf"] = 0.9  # 沒通過篩選
    w = weights(rows, sel, hold, px_day, base, root)
    return {"etf": ETF, "index": INDEX, "kind": "6月", "cutoff": cut.isoformat(), "base": base.isoformat(),
            "eff": eff.isoformat(), "announce": ann.isoformat(), "price_day": px_day.isoformat(),
            "hold_day": hold_day.isoformat() if hold_day else None, "fin_q": f"{lq[0]}Q{lq[1]}", "fif_month": fif_m,
            "rows": rows, "liq": liq, "passed": passed, "sel": sel, "groups": {"留": keep, "補": fill},
            "hold": hold, "names": names, "weights": w, "mc200": mc200,
            "_px": px_day, "_base": base}


def conf_in(m):
    if m is None:
        return 0.3
    return 0.9 if m > 0.2 else 0.6 if m > 0.1 else 0.3


def conf_out(m):
    if m is None:
        return 0.3
    return 0.9 if m < -0.2 else 0.6 if m < -0.15 else 0.3


def pe_diff(c, rs, quarters, splits, sh_now, px_day):
    """本益比＝市值÷近四季歸屬母公司淨利（配股前的股價乘上之後的配股倍數），五年平均－近三個月平均。
    要有 504 天以上正本益比、近三個月至少 1 天"""
    if not sh_now:
        return None, None, None
    ni = {}
    for k, qs in quarters.items():
        r = qs.get(c)
        if r:
            v = _f(r.get("q_net_income_parent")) or _f(r.get("q_net_income"))
            if v is not None:
                y, s = int(k[:4]), int(k[-1])
                ni[(y, s)] = v
    if not ni:
        return None, None, None
    avail = sorted((q_avail(*q), q) for q in ni)
    lo5 = date(px_day.year - 5, px_day.month, px_day.day)
    lo3 = px_day - timedelta(91)
    sp = splits.get(c, [])
    all_pe, rec = [], []
    j, cur = 0, None
    for d, close, *_ in rs:
        if d < lo5 or not close:
            continue
        while j < len(avail) and avail[j][0] < d:
            cur = avail[j][1]
            j += 1
        if not cur:
            continue
        y, s = cur
        qs = []
        for _ in range(4):
            qs.append((y, s))
            y, s = (y, s - 1) if s > 1 else (y - 1, 4)
        if not all(q in ni for q in qs):
            continue
        ttm = sum(ni[q] for q in qs)
        if ttm <= 0:
            continue
        m = 1.0
        for sd, ratio in sp:
            if sd > d:
                m *= ratio
        pe = close / m * sh_now / (ttm * 1000)
        if 0 < pe < 1000:
            all_pe.append(pe)
            if d > lo3:
                rec.append(pe)
    if len(all_pe) < 504 or not rec:
        return None, (st.mean(rec) if rec else None), (st.mean(all_pe) if all_pe else None)
    return st.mean(all_pe) - st.mean(rec), st.mean(rec), st.mean(all_pe)


def roe3(c, quarters, lq):
    """近三年（各 4 季）合併總損益÷期末權益都 > 0"""
    out = []
    y, s = lq
    for k in range(3):
        ni, eq = 0.0, None
        yy, ss = y, s
        for i in range(4):
            r = quarters.get(f"{yy}Q{ss}", {}).get(c)
            if not r:
                return False, out
            v = _f(r.get("q_net_income"))
            if v is None:
                return False, out
            ni += v
            if i == 0:
                eq = _f(r.get("equity"))
            yy, ss = (yy, ss - 1) if ss > 1 else (yy - 1, 4)
        if not eq or eq <= 0:
            return False, out
        out.append(ni / eq)
        y, s = yy, ss
    return all(x > 0 for x in out), out


def vol_days(root, base, px_day):
    """算倍數用的均量日：調整前的量（Leo 2026-12-28）＝基準日起 5 個交易日（其他 ETF 多半之後才開始換股）；
    還沒到 5 天就用到價格日為止最近 5 天"""
    cal = R.Cal(root).days
    after = [d for d in cal if d >= base][:5]
    return after if len(after) == 5 else [d for d in cal if d <= px_day][-5:]


def weights(rows, sel, hold, px_day, base, root):
    """股利率加權＋四個上限、12 輪重分配；規模用既有持股市值推"""
    val = sum(sh * rows[c]["close"] for c, (sh, _) in hold.items() if c in rows and rows[c]["close"])
    wsum = sum(w for c, (_, w) in hold.items() if c in rows and rows[c]["close"])
    aum = val / (wsum / 100) if wsum > 50 else val  # 持股權重合計不到 100%（現金、期貨）→ 推回基金規模
    if not aum:
        return {"aum": None, "rows": {}}
    scale = math.ceil(aum * 1.2 / 250e8) * 250e8
    dy = {c: rows[c]["dy"] for c in sel}
    tot = sum(dy.values()) or 1
    w0 = {c: dy[c] / tot for c in sel}
    ff = {c: (rows[c]["mcap"] or 0) * (rows[c]["fif"] or 1) for c in sel}
    v3 = {c: rows[c]["v3"] for c in sel}
    sff, sv3 = sum(ff.values()) or 1, sum(v3.values()) or 1
    cap = {}
    for c in sel:
        cap[c] = min(0.10, (ff[c] / sff + v3[c] / sv3) / 2 * 5, 0.06 * (rows[c]["mcap"] or 0) / scale,
                     0.15 * ff[c] / scale)
    cur = {c: min(w0[c], cap[c]) for c in sel}
    over = sum(max(0, w0[c] - cap[c]) for c in sel)
    for _ in range(12):
        free = {c: cur[c] for c in sel if cur[c] < cap[c] - 1e-12}
        fs = sum(free.values())
        if over <= 1e-12 or not fs:
            break
        nxt = {c: cur[c] + (over * cur[c] / fs if c in free else 0) for c in sel}
        over = sum(max(0, nxt[c] - cap[c]) for c in sel)
        cur = {c: min(nxt[c], cap[c]) for c in sel}
    days = vol_days(root, base, px_day)
    dt = load_dt(root, days)
    vp = R.load_prices(root, R.Cal(root), days[0], days[-1]) if days else {}
    out = {}
    for c in set(sel) | set(hold):
        r = rows.get(c)
        if not r or not r["close"]:
            continue
        old = hold.get(c, (0, 0))[1] / 100 if c in hold else 0.0
        new = cur.get(c, 0.0)
        lots = aum * (new - old) / r["close"] / 1000
        if c in hold and c not in sel:
            lots = -hold[c][0] / 1000
        vols = [(x[3] - dt.get((c, x[0]), 0)) / 1000 for x in vp.get(c, {}).get("rows", [])]  # 扣當沖
        wv = sum(vols) / len(vols) if vols else None
        out[c] = {"w0": w0.get(c), "cap": cap.get(c), "w": new, "old": old, "lots": lots,
                  "x5": lots / wv if wv else None}
    return {"aum": aum, "scale": scale, "rows": out, "vol_days": [days[0].isoformat(), days[-1].isoformat()] if days else None}


def official_weights(res, root, act):
    """官方名單公布後：用官方 50 檔重算權重與買賣張數（預測紀錄不動）"""
    hold = res["hold"]
    sel = [c for c in hold if c not in act[1]] + sorted(c for c in act[0] if c not in hold)
    rows = res["rows"]
    for c in sel:  # 官方納入但我們沒算到股利率的，先給 0（標出來）
        if c in rows and rows[c].get("dy") is None:
            rows[c]["dy"] = 0.0
    sel = [c for c in sel if c in rows]
    return weights(rows, sel, hold, res["_px"], res["_base"], root)


# ---------- 網站 JSON、預測紀錄、對答案 ----------
def rnd(v, d=2):
    return None if v is None else round(v, d)


def official(root, eff):
    """data/etf/tip/results.csv：該次官方新增／剔除"""
    adds, dels, ok = set(), set(), False
    p = Path(root) / "data" / "etf" / "tip" / "results.csv"
    with p.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if "科技優息" not in r["index"] or not r["effective_date"]:
                continue
            if abs((_d(r["effective_date"]) - eff).days) > 7:
                continue
            ok = True
            if r["action"] == "add":
                adds.add(r["code"])
            elif r["action"] == "del":
                dels.add(r["code"])
    return (adds, dels) if ok else None


def to_json(res, root):
    rows, hold, sel, W = res["rows"], res["hold"], set(res["sel"]), res["weights"]["rows"]
    act = official(root, _d(res["eff"]))
    WO = official_weights(res, root, act) if act else None
    cols = ["code", "name", "status", "old", "grp", "rank", "dy", "npay", "conf", "margin", "close", "mcap", "mrank",
            "fif", "vol", "rk_vol", "dy3", "rk_dy3", "cv", "rk_cv", "pe_diff", "rk_pe", "roe", "fail", "w_old", "w_new",
            "lots", "x5", "divs", "off", "w_off", "lots_off", "x5_off"]
    out = []
    codes = list(res["liq"]) + [c for c in hold if c not in set(res["liq"])]
    for c in codes:
        r = rows.get(c, {"code": c, "name": res["names"].get(c, c)})
        old = c in hold
        status = "新增" if c in sel and not old else "剔除" if old and c not in sel else "續留" if old else ""
        fail = r.get("fail") or (("流動性：" + r["liq_fail"]) if r.get("liq_fail") else "")
        if r.get("h1_zero"):
            fail = (fail + "；" if fail else "") + "半年配但今年上半年沒配息，股利率當 0"
        if old and c not in rows:
            fail = "不在科技類母體或沒有股價"
        w = W.get(c, {})
        divs = "＋".join(f"{per[0] - 1911}Q{per[1]} {cash:g}" for per, cash, d, k in sorted(r.get("_items", []))
                        if qidx(*per) > qidx(int(res["fin_q"][:4]), int(res["fin_q"][-1])) - 4)
        out.append([c, r.get("name"), status, old, r.get("grp", ""), r.get("rank"), rnd((r.get("dy") or 0) * 100),
                    r.get("n_pay"), r.get("conf") if status in ("新增", "剔除") else None, rnd(r.get("margin"), 3),
                    r.get("close"), rnd(r["mcap"] / 1e8, 0) if r.get("mcap") else None, r.get("mrank"), r.get("fif"),
                    rnd(r.get("vol"), 4), rnd(r.get("rk_vol"), 3), rnd((r.get("dy3") or 0) * 100) if r.get("dy3") is not None else None,
                    rnd(r.get("rk_dy3"), 3), rnd(r.get("cv"), 3), rnd(r.get("rk_cv"), 3), rnd(r.get("pe_diff")),
                    rnd(r.get("rk_pe"), 3), [rnd(x * 100, 1) for x in r.get("roe", [])], fail,
                    rnd(w.get("old", 0) * 100) if old else None, rnd(w.get("w", 0) * 100) if c in sel else None,
                    rnd(w.get("lots"), 0), rnd(w.get("x5"), 1), divs])
        o = WO["rows"].get(c, {}) if WO else {}
        ost = None
        if act:
            ost = "新增" if c in act[0] else "剔除" if c in act[1] else "續留" if old else ""
        out[-1] += [ost, rnd(o.get("w", 0) * 100) if o and ost in ("新增", "續留") else None,
                    rnd(o.get("lots"), 0) if o else None, rnd(o.get("x5"), 1) if o else None]
    out.sort(key=lambda x: (x[5] is None, x[5] or 0))
    j = {"etf": ETF, "index": INDEX, "cutoff": res["cutoff"], "base": res["base"], "eff": res["eff"],
         "announce": res["announce"], "price_day": res["price_day"], "hold_day": res["hold_day"], "fin_q": res["fin_q"],
         "fif_month": res["fif_month"], "final": res["price_day"] >= res["base"], "n_liq": len(res["liq"]),
         "n_pass": len(res["passed"]), "groups": {k: len(v) for k, v in res["groups"].items()},
         "n_add": sum(1 for x in out if x[2] == "新增"), "n_del": sum(1 for x in out if x[2] == "剔除"),
         "aum": rnd(res["weights"].get("aum", 0) / 1e8, 0) if res["weights"].get("aum") else None,
         "scale": rnd(res["weights"].get("scale", 0) / 1e8, 0) if res["weights"].get("scale") else None,
         "kind": res.get("kind"), "vol_days": res["weights"].get("vol_days"),
         "updated": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "cols": cols, "rows": out, "log": read_log(root)}
    if act:
        j["official"] = {"add": sorted(act[0]), "del": sorted(act[1]),
                         "aum": rnd(WO["aum"] / 1e8, 0) if WO and WO.get("aum") else None,
                         "scale": rnd(WO["scale"] / 1e8, 0) if WO and WO.get("scale") else None}
    return j


def read_log(root):
    out = []
    for p in sorted((Path(root) / LOG).glob("pred_*.json")):
        pr = json.loads(p.read_text(encoding="utf-8"))
        ck = Path(root) / LOG / p.name.replace("pred_", "check_")
        item = {k: pr[k] for k in ("base", "eff", "saved", "add", "del")}
        if ck.exists():
            item["check"] = json.loads(ck.read_text(encoding="utf-8"))
        lc = Path(root) / LOG / p.name.replace("pred_", "lotcheck_")
        if lc.exists():
            item["lotcheck"] = json.loads(lc.read_text(encoding="utf-8"))
        out.append(item)
    bt = Path(root) / LOG / "backtest.json"
    return {"items": out, "backtest": json.loads(bt.read_text(encoding="utf-8")) if bt.exists() else None}


def compare(pred_add, pred_del, adds, dels):
    return {"actual_add": sorted(adds), "actual_del": sorted(dels),
            "hit_add": sorted(set(pred_add) & adds), "hit_del": sorted(set(pred_del) & dels),
            "miss_add": sorted(adds - set(pred_add)), "wrong_add": sorted(set(pred_add) - adds),
            "miss_del": sorted(dels - set(pred_del)), "wrong_del": sorted(set(pred_del) - dels)}


def log(root):
    """排程（平日晚上）：基準日收盤後到公告前，每天把定案預測寫進 pred_<基準日>.json；
    官方名單出來（data/etf/tip/results.csv）就對答案寫 check_<基準日>.json，並印出結果"""
    root = Path(root)
    today = datetime.now(TZ).date()
    (root / LOG).mkdir(parents=True, exist_ok=True)
    res = compute(root, today)
    base = _d(res["base"])
    if res["price_day"] >= res["base"] and today < _d(res["announce"]):
        hold, sel = set(res["hold"]), set(res["sel"])
        pr = {"base": res["base"], "cutoff": res["cutoff"], "eff": res["eff"], "saved": today.isoformat(),
              "add": sorted(sel - hold), "del": sorted(hold - sel),
              "names": {c: res["names"].get(c, c) for c in sel | hold},
              "lots": {c: rnd(v["lots"], 0) for c, v in res["weights"]["rows"].items()}}
        (root / LOG / f"pred_{base.isoformat()}.json").write_text(json.dumps(pr, ensure_ascii=False, indent=1),
                                                                   encoding="utf-8")
        print(f"00929 定審預測已記錄 {base}：新增 {len(pr['add'])}、剔除 {len(pr['del'])}")
    for p in sorted((root / LOG).glob("pred_*.json")):
        ck = root / LOG / p.name.replace("pred_", "check_")
        if ck.exists():
            continue
        pr = json.loads(p.read_text(encoding="utf-8"))
        act = official(root, _d(pr["eff"]))
        if not act:
            continue
        out = {"checked": today.isoformat(), **compare(pr["add"], pr["del"], *act)}
        ck.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        nm = pr.get("names", {})
        f = lambda xs: "、".join(f"{c}{nm.get(c, '')}" for c in xs) or "無"  # noqa: E731
        print(f"00929 {pr['base']} 對答案：新增中 {len(out['hit_add'])}/{len(act[0])}（漏 {f(out['miss_add'])}；"
              f"多 {f(out['wrong_add'])}）、剔除中 {len(out['hit_del'])}/{len(act[1])}（漏 {f(out['miss_del'])}；"
              f"多 {f(out['wrong_del'])}）")
    log_official(root, today)


def log_official(root, today):
    """官方名單出來後另存官方名單版權重／張數 off_<基準日>.json；換股結束後用 00929 實際持股對張數 lotcheck_<基準日>.json"""
    cal = R.Cal(root)
    for p in sorted((root / LOG).glob("pred_*.json")):
        pr = json.loads(p.read_text(encoding="utf-8"))
        eff = _d(pr["eff"])
        act = official(root, eff)
        if not act:
            continue
        off = root / LOG / p.name.replace("pred_", "off_")
        if not off.exists():
            res = compute(root, base=_d(pr["base"]))
            W = official_weights(res, root, act)
            j = {"base": pr["base"], "eff": pr["eff"], "announce": res["announce"], "saved": today.isoformat(),
                 "hold_day": res["hold_day"],
                 "aum": rnd(W["aum"] / 1e8, 0), "scale": rnd(W["scale"] / 1e8, 0), "vol_days": W["vol_days"],
                 "names": {c: res["names"].get(c, c) for c in W["rows"]},
                 "before": {c: res["hold"][c][0] for c in res["hold"]},
                 "rows": {c: {"w": rnd(v["w"] * 100, 3), "old": rnd(v["old"] * 100, 3), "lots": rnd(v["lots"], 0),
                              "x5": rnd(v["x5"], 1)} for c, v in W["rows"].items()}}
            off.write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"00929 {pr['base']} 官方名單版權重已存 {off.name}")
            export_targets(root, j, act)
        lc = root / LOG / p.name.replace("pred_", "lotcheck_")
        if lc.exists():
            continue
        j = json.loads(off.read_text(encoding="utf-8"))
        # 新增股公告日才開始買、大約分 8 個交易日買完（2026/12：12/28 起每天約 1/8）→ 公告日起第 8 個交易日的持股
        ann = _d(j["announce"])
        end = [d for d in cal.days if d >= ann][7:8]
        if not end:
            continue
        after, hd = holdings(root, end[0])
        if not hd or hd < end[0]:
            continue
        before = j["before"]
        add, dele = set(act[0]), set(act[1])
        items = []
        for c, v in j["rows"].items():
            if c not in add and c not in dele:
                continue
            real = (after.get(c, (0, 0))[0] - before.get(c, 0)) / 1000
            pred = v["lots"]
            items.append({"code": c, "name": j["names"].get(c, c), "act": "新增" if c in add else "剔除",
                          "pred": pred, "real": rnd(real, 0),
                          "err": rnd(pred / real - 1, 3) if real and pred is not None else None})
        # 續留股的股數變化（申贖或調權）
        stay = [c for c in before if c not in dele and c in after]
        chg = sorted(after[c][0] / before[c] - 1 for c in stay if before[c])
        out = {"checked": today.isoformat(), "after_day": hd.isoformat(), "items": items,
               "stay_median_chg": rnd(chg[len(chg) // 2], 4) if chg else None}
        lc.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        ok = [x for x in items if x["err"] is not None]
        within = sum(1 for x in ok if abs(x["err"]) <= 0.2)
        print(f"00929 {pr['base']} 張數對答案（官方名單版、{hd} 持股）：誤差 20% 內 {within}/{len(ok)} 檔")
        for x in sorted(items, key=lambda x: -abs(x["err"] or 0))[:8]:
            print(f"  {x['code']}{x['name']} {x['act']} 估 {x['pred']} 實 {x['real']} 誤差 {x['err']}")


def export_targets(root, j, act):
    """ETF 調整進度頁用：weights_<審核年月>.json，rows 的 tgt＝最終目標總張數（剔除 0），格式比照 data/review713"""
    rows = []
    for c, v in j["rows"].items():
        pre = j["before"].get(c, 0) / 1000
        kind = "新增" if c in act[0] else "剔除" if c in act[1] else "續留"
        tgt = 0 if kind == "剔除" else pre + (v["lots"] or 0)
        rows.append({"code": c, "name": j["names"].get(c, c), "kind": kind, "pre": round(pre), "tgt": round(tgt),
                     "lots": v["lots"], "w_pre": v["old"], "w_model": v["w"], "x5": v["x5"]})
    rows.sort(key=lambda r: ({"新增": 0, "剔除": 1}.get(r["kind"], 2), r["code"]))
    eff = _d(j["eff"])
    out = {"meta": {"etf": ETF, "review": f"{eff:%Y-%m}", "base": j["base"], "announce": j.get("announce"),
                    "eff": j["eff"], "hold_day": j["hold_day"], "aum_yi": j["aum"], "scale_yi": j["scale"],
                    "vol_days": j["vol_days"], "made": j["saved"],
                    "method": "官方 50 檔照 Leo 計算表算權重（股利率加權＋四個上限）；目標張數＝基準日持股＋買賣張數，剔除目標 0；"
                              "x5＝張數÷調整前 5 日均量（扣當沖）"},
           "rows": rows}
    (root / LOG / f"weights_{eff:%Y%m}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


def backtest(root):
    """歷次回測 → data/review929/backtest.json（5 年本益比、FIF 月報不夠的早期不準）"""
    root = Path(root)
    cal = R.Cal(root)
    out = []
    for y in range(2025, datetime.now(TZ).year + 1):
        for m in (5, 11):
            try:
                cut, base, eff, ann = schedule(cal, y, m)
            except IndexError:
                continue
            if base > cal.last:
                continue
            act = official(root, eff)
            if not act:
                continue
            res = compute(root, base=base)
            sel, hold = set(res["sel"]), set(res["hold"])
            nm = res["names"]
            c = compare(sorted(sel - hold), sorted(hold - sel), *act)
            f = lambda s: [[x, nm.get(x, x)] for x in s]  # noqa: E731
            out.append({"base": base.isoformat(), "n_add": len(act[0]), "n_del": len(act[1]),
                        "hit_add": len(c["hit_add"]), "hit_del": len(c["hit_del"]),
                        **{k: f(c[k]) for k in ("miss_add", "wrong_add", "miss_del", "wrong_del")}})
            print(out[-1])
    (root / LOG).mkdir(parents=True, exist_ok=True)
    (root / LOG / "backtest.json").write_text(json.dumps({"made": datetime.now(TZ).strftime("%Y-%m-%d"), "items": out},
                                                         ensure_ascii=False, indent=1), encoding="utf-8")


def check(res, root):
    rows = res["rows"]
    hold, sel = set(res["hold"]), set(res["sel"])
    print(f"基準日 {res['base']} 生效 {res['eff']} 流動性 {len(res['liq'])} 過篩 {len(res['passed'])} "
          " ".join(f"{k}{len(v)}" for k, v in res["groups"].items()))
    act = official(root, _d(res["eff"]))
    adds, dels = sel - hold, hold - sel
    nm = lambda c: f"{c}{res['names'].get(c, '')}"  # noqa: E731
    print("新增", " ".join(nm(c) for c in sorted(adds)))
    print("剔除", " ".join(nm(c) for c in sorted(dels)))
    if act:
        c = compare(adds, dels, *act)
        print(f"官方：新增中 {len(c['hit_add'])}/{len(act[0])} 剔除中 {len(c['hit_del'])}/{len(act[1])}")
        for k in ("miss_add", "wrong_add", "miss_del", "wrong_del"):
            for x in c[k]:
                r = rows.get(x, {})
                print(f"  {k} {nm(x)} grp={r.get('grp')} rank={r.get('rank')} dy={r.get('dy')} npay={r.get('n_pay')} ex={r.get('ex_fy')} "
                      f"fail={r.get('fail')} liq={r.get('liq_fail')}")


def write(root, out_path, today=None):
    try:
        j = to_json(compute(root, today), root)
    except Exception as e:  # noqa: BLE001  資料不齊時不要讓整個網站建置失敗
        print("review929_site:", repr(e), file=sys.stderr)
        return
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="審核基準日（6／12 月第 7 個交易日），回測用")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--log", action="store_true", help="排程：記錄定案預測、官方公告後對答案")
    ap.add_argument("--backtest", action="store_true")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    if a.log:
        log(root)
        return
    if a.backtest:
        backtest(root)
        return
    res = compute(root, base=_d(a.base) if a.base else None)
    if a.check:
        check(res, root)
        return
    j = to_json(res, root)
    print(json.dumps({k: j[k] for k in ("base", "eff", "price_day", "n_liq", "n_pass", "groups", "n_add", "n_del")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
