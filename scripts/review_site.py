"""00919（臺灣指數公司 特選臺灣上市上櫃精選高息指數，IX0170）定期審核自算 → data/review.json

依編製規則 V1.2.0（Leo 提供的 PDF）用本站已有資料推估：
  採樣母體  上市櫃普通股（4 碼、非 0 開頭、非 91 開頭 TDR），發行市值前 300 大
            發行股數：內部人持股月報 issued（data/insider/irb110，扣掉掛牌特別股）→ 集保總股數 → 季報股本÷10
  流動性    日平均成交金額指標＝min(近 1 個月, 近 6 個月日均成交值)；> 8,000 萬（既有成分股 > 6,000 萬），不足 150 檔依指標補齊
  獲利      近四季稅後淨利（歸屬母公司，單季加總）> 0 且權益 > 0（＝ROE 為正）
  股利率    近四季現金股利（不含資本公積配發）÷ 審核資料截止日收盤
            近四季現金股利：取最近 f 次，f 依觀測站 t05sb12 公告的盈餘分派頻率（每年 1／每半會計年度 2／每季 4，
            data/dividend/freq.csv）；查不到才用近一年除息次數猜；除息事件（data/adjust/events.csv，只算截止日前已除息；
            2026/12 對答案改的）＋重訊「董事會決議股利分派」還沒除息的（data/mops/news），取最近 f 次加總
  預估股利率（12 月定審）＝股利率 ×（1＋前三季累計 EPS 年成長率）
  選股      前 20 名納入；既有成分股排名 61 名後刪除；21～60 名既有優先；發行市值前 50 大至少 7 檔、前 150 大至少 20 檔；
            12 月定審至多換 8 檔（超過時取預估股利率前 32 檔既有＋非既有補滿 40 檔）
  權重      股利率加權，個股上限 15%、前五大合計 65%、下限 0.5%；投資金額 ≤ 發行市值 6%（以 00919 目前規模的 1.2 倍、
            進位到 250 億估）。規則裡「依流動量指標調整」的公式沒公開，這裡沒做，權重與張數只是粗估。
  沒做      自由流通量係數 < 10% 排除、管理股票排除（本站沒有資料）

用法：python scripts/review_site.py [--cutoff 2025-11-28] [--check]   # --check 跟實際 00919 持股異動比對
"""
import argparse
import csv
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ETF = "00919"
INDEX = "特選臺灣上市上櫃精選高息指數"
N = 40
DIV_KINDS = ("除息", "除權息")
TZ = timezone(timedelta(hours=8))


def _f(v):
    try:
        x = float(str(v).replace(",", ""))
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _d(s):
    return date.fromisoformat(s[:10]) if "-" in s else date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def common(code):
    return bool(re.fullmatch(r"[1-9]\d{3}", code)) and not code.startswith("91")


# ---------- 交易日 ----------
class Cal:
    def __init__(self, root):
        self.days = sorted(_d(p.stem) for y in (root / "data").glob("20[0-9][0-9]") for p in y.glob("[0-9]*.csv"))
        self.set = set(self.days)
        self.last = self.days[-1]
        self.hol = set()
        p = root / "data" / "calendar" / "holidays.csv"
        if p.exists():
            with p.open(encoding="utf-8") as fp:
                self.hol = {r["date"] for r in csv.DictReader(fp)}

    def is_td(self, d):
        if d <= self.last:
            return d in self.set
        return d.weekday() < 5 and d.isoformat() not in self.hol and d.strftime("%m-%d") != "01-01"

    def month(self, y, m):
        d, out = date(y, m, 1), []
        while d.month == m:
            if self.is_td(d):
                out.append(d)
            d += timedelta(1)
        return out

    def shift(self, d, n):
        while n:
            d += timedelta(1)
            if self.is_td(d):
                n -= 1
        return d


def review_for(cal, today):
    """今天要看的那一次定審：生效日還沒過的最近一次。回傳 (kind, cutoff, base, eff)"""
    out = []
    for y in (today.year - 1, today.year, today.year + 1):
        may = cal.month(y, 5)
        out.append(("5月", may[9], may[16]))
        out.append(("12月", cal.month(y, 11)[-1], cal.month(y, 12)[6]))
    for kind, cut, base in sorted(out, key=lambda r: r[1]):
        eff = cal.shift(base, 6)
        if eff >= today:
            return kind, cut, base, eff
    raise ValueError("no review")


# ---------- 資料 ----------
def load_prices(root, cal, start, end):
    px = {}
    for d in cal.days:
        if not (start <= d <= end):
            continue
        with (root / "data" / str(d.year) / f"{d:%Y%m%d}.csv").open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                c = r["code"]
                if not common(c):
                    continue
                p = px.setdefault(c, {"name": r["name"], "mkt": r["market"], "rows": []})
                p["name"] = r["name"]
                p["rows"].append((d, _f(r["close"]), _f(r["value"]) or 0.0, _f(r["volume"]) or 0.0))
    return px


def load_quarters(root):
    q = {}
    for p in (root / "data" / "financials" / "quarterly").glob("*Q*.csv"):
        with p.open(encoding="utf-8") as fp:
            q[p.stem] = {r["code"]: r for r in csv.DictReader(fp)}
    return q


def qkey(y, s):
    return f"{y}Q{s}"


def prev_q(y, s, n=1):
    for _ in range(n):
        y, s = (y, s - 1) if s > 1 else (y - 1, 4)
    return y, s


def load_shares(root, cutoff, quarters, last_q):
    sh = {}
    capq = quarters.get(qkey(*last_q), {})
    for c, r in capq.items():
        cap = _f(r.get("capital"))
        if cap:
            sh[c] = (cap * 100, "股本÷10")
    tdcc = sorted(p for p in (root / "data" / "tdcc").glob("*.csv") if p.stem <= f"{cutoff:%Y%m%d}")
    if tdcc:
        with tdcc[-1].open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                v = _f(r["shares"])
                if v and common(r["code"]):
                    sh[r["code"]] = (v, "集保")
    ym = f"{cutoff:%Y%m}"
    files = sorted((root / "data" / "insider" / "irb110").glob("*.csv"), key=lambda p: p.stem)
    before = [p for p in files if p.stem[:6] <= ym]
    after = [p for p in files if p.stem[:6] > ym]
    # 截止日前最近兩個月；回測時沒有更早的月報，就用之後最早的（面額不是 10 元的只能靠這個）
    order = list(reversed(after[:2])) + before[-4:] if after and not before else before[-4:]
    for p in order:
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                v = _f(r["issued"])
                if v:
                    sh[r["code"]] = (v, "內部人月報")
    return strip_preferred(root, sh, cutoff)


def strip_preferred(root, sh, cutoff):
    """內部人月報 issued 含特別股（金控、中租、裕融…），指數的發行市值只算普通股：
    截止日當天有掛牌交易的特別股（代號 4 碼＋英文字母），扣掉它的股數（集保，取最接近截止日的一期）。
    2026-12-30 查到：富邦金、國泰金、台新新光金等市值因此多算約 10%。"""
    ym = cutoff.strftime("%Y%m%d")
    days = sorted(p for p in (root / "data" / str(cutoff.year)).glob("*.csv") if p.stem <= ym)
    if not days:
        return sh
    with days[-1].open(encoding="utf-8") as fp:
        prefs = {r["code"] for r in csv.DictReader(fp) if re.fullmatch(r"[1-9]\d{3}[A-Z]", r["code"])}
    if not prefs:
        return sh
    tdcc = sorted((root / "data" / "tdcc").glob("*.csv"), key=lambda p: p.stem)
    if not tdcc:
        return sh
    before = [p for p in tdcc if p.stem <= ym]
    f = before[-1] if before else tdcc[0]
    pref_sh = {}
    with f.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if r["code"] in prefs:
                pref_sh[r["code"][:4]] = pref_sh.get(r["code"][:4], 0) + (_f(r["shares"]) or 0)
    for c, n in pref_sh.items():
        if c in sh and sh[c][1] == "內部人月報" and sh[c][0] > n:
            sh[c] = (sh[c][0] - n, "內部人月報－特別股")
    return sh


def load_div_events(root):
    ev, par = {}, {}
    p = root / "data" / "adjust" / "events.csv"
    with p.open(encoding="utf-8") as fp:
        rows = list(csv.DictReader(fp))
    for r in rows:  # 面額變更：之前的每股股利要換算成新面額
        f = _f(r["factor"])
        if r["kind"] == "面額變更" and f:
            par.setdefault(r["code"], []).append((_d(r["date"]), f))
    for r in rows:
        cash = _f(r["cash"])
        if r["kind"] in DIV_KINDS and cash and cash > 0:
            d = _d(r["date"])
            for pd, f in par.get(r["code"], []):
                if pd > d:
                    cash *= f
            ev.setdefault(r["code"], []).append((d, cash))
    mx = root / "data" / "mops" / "exright.csv"
    if mx.exists():  # 除權息預告表（還沒進 events.csv 的）
        with mx.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                cash = _f(r["cash"])
                if cash and cash > 0 and "息" in r["kind"]:
                    d = _d(r["ex_date"])
                    lst = ev.setdefault(r["code"], [])
                    if not any(abs((d - e[0]).days) <= 3 for e in lst):
                        lst.append((d, cash))
    return ev, par


DECL_RE = re.compile(r"(\d{2,3})年\s*(第[1-4一二三四]季|上半年|下半年|年度)?[^・]*・現金\s*([\d.]+)\s*元")


def load_declarations(root, cutoff):
    """重訊：董事會決議股利分派（非代子公司），{code: [(公告日, 期別, 現金)]}"""
    out = {}
    for p in sorted((root / "data" / "mops" / "news").glob("*.csv")):
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                if r["cat"] != "div" or r.get("sub") == "1" or "代" in r["subject"][:3]:
                    continue
                if "除息基準日" in r["subject"] or "除權息基準日" in r["subject"]:
                    continue
                m = DECL_RE.search(r["summary"] or "")
                if not m:
                    continue
                d = _d(r["date"])
                if d > cutoff:
                    continue
                out.setdefault(r["code"], []).append((d, f"{m.group(1)}{m.group(2) or ''}", float(m.group(3))))
    return out


def load_declared(root):
    """data/dividend/declared.csv（fetch_dividend.py）：{code: [(期間起, 期間迄, 決議日, 現金, 其中資本公積, 期別)]}"""
    p = root / "data" / "dividend" / "declared.csv"
    out = {}
    if not p.exists():
        return out
    with p.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if not (r["end"] and r["board"]):
                continue
            cash = sum(_f(r[k]) or 0 for k in ("cash_earn", "cash_legal", "cash_capres"))
            out.setdefault(r["code"], []).append((_d(r["start"]) if r["start"] else None, _d(r["end"]), _d(r["board"]),
                                                  cash, _f(r["cash_capres"]) or 0, r["period"]))
    return out


def dividend_declared(code, cutoff, declared):
    """用股利分派情形：最近一期（截止日前已決議）往回一年內各期的現金股利加總。回傳 (合計, 明細, 期數, 資本公積, 最近一期) 或 None"""
    rows = [r for r in declared.get(code, []) if r[2] <= cutoff]
    if not rows:
        return None
    last = max(r[1] for r in rows)
    if last < cutoff - timedelta(550):
        return None
    per = {}
    for r in rows:
        if r[1] > last - timedelta(360):
            k = (r[1], r[5])
            a = per.setdefault(k, [0.0, 0.0])
            a[0] += r[3]
            a[1] += r[4]
    use = sorted(per.items())
    tot = sum(v[0] for _, v in use)
    cap = sum(v[1] for _, v in use)
    note = "＋".join(f"{e.year - 1911}{p if p != '年度' else '年'} {v[0]:g}" for (e, p), v in use)
    return tot, note, len(use), cap, last


FREQ_N = {"每年": 1, "每半會計年度": 2, "每季": 4}


def load_freq(root):
    """data/dividend/freq.csv（fetch_dividend.py，觀測站 t05sb12）：{code: 1/2/4}"""
    p = root / "data" / "dividend" / "freq.csv"
    if not p.exists():
        return {}
    with p.open(encoding="utf-8") as fp:
        return {r["code"]: FREQ_N[r["freq"]] for r in csv.DictReader(fp) if r["freq"] in FREQ_N}


def dividend_4q(code, cutoff, events, decls, fq=None):
    """近四季現金股利：(合計, 明細文字, 次數)。fq＝公司公告的分派頻率（1／2／4），沒有就看近一年除息次數"""
    evs = sorted(e for e in events.get(code, []) if e[0] <= cutoff)  # 2026/12 對答案：截止日後才除息的不算（群聯 12/15 除息不該算進去）
    past = [e for e in evs if cutoff - timedelta(365) < e[0] <= cutoff]
    items = [(e[0], e[1], f"{e[0]:%m/%d}除息") for e in evs if e[0] > cutoff - timedelta(400)]
    for d, per, cash in sorted(decls.get(code, [])):
        if d < cutoff - timedelta(200):
            continue
        hit = any(e[0] >= d and abs(e[1] - cash) < max(0.011, cash * 0.01) for e in evs)
        if not hit:
            items.append((d, cash, f"{per}已決議"))
    n = len(past)
    f = fq or (1 if n <= 1 else 2 if n == 2 else 4)
    if f == 1 and not past:  # 近一年沒除息：只有已決議才算
        items = [i for i in items if i[0] > cutoff - timedelta(365)]
    items.sort()
    use = items[-f:]
    if not use:
        return 0.0, "", f
    return sum(i[1] for i in use), "＋".join(f"{i[2]} {i[1]:g}" for i in use), f


def holdings(root, d):
    fs = sorted(p for p in (root / "data" / "etf" / ETF).glob("*.csv") if p.stem <= f"{d:%Y%m%d}")
    if not fs:
        return {}, None
    with fs[-1].open(encoding="utf-8") as fp:
        return {r["code"]: (_f(r["shares"]) or 0, _f(r["weight"]) or 0) for r in csv.DictReader(fp)}, _d(fs[-1].stem)


# ---------- 計算 ----------
def compute(root, today=None, cutoff=None):
    root = Path(root)
    cal = Cal(root)
    today = today or datetime.now(TZ).date()
    if cutoff:
        kind = "12月" if cutoff.month in (11, 12) else "5月"
        base = cal.month(cutoff.year, 12)[6] if kind == "12月" else cal.month(cutoff.year, 5)[16]
        eff = cal.shift(base, 6)
    else:
        kind, cutoff, base, eff = review_for(cal, today)
    data_day = min(cutoff, cal.last)  # 截止日還沒收盤時先用最新收盤
    px = load_prices(root, cal, cutoff - timedelta(200), data_day)
    quarters = load_quarters(root)
    last_q = (cutoff.year, 3) if kind == "12月" else (cutoff.year - 1, 4)
    shares = load_shares(root, cutoff, quarters, last_q)
    events, par = load_div_events(root)
    decls = load_declarations(root, cutoff)
    declared = load_declared(root)
    freqs = load_freq(root)
    hold, hold_day = holdings(root, cutoff)

    m1 = (cutoff.replace(day=1) - timedelta(1)).replace(day=min(cutoff.day, 28)) if False else None
    d1 = date(cutoff.year, cutoff.month, 1) if kind == "12月" else cutoff - timedelta(30)
    d6 = date(cutoff.year + (cutoff.month - 6) // 12, (cutoff.month - 6) % 12 + 1, 1) if kind == "12月" else cutoff - timedelta(182)
    del m1

    rows = []
    for c, p in px.items():
        rs = [r for r in p["rows"] if r[1]]
        if not rs or rs[-1][0] < data_day - timedelta(20):
            continue
        close = rs[-1][1]
        sh = shares.get(c)
        if not sh:
            continue
        v1 = [r[2] for r in p["rows"] if r[0] >= d1]
        v6 = [r[2] for r in p["rows"] if r[0] >= d6]
        a1 = sum(v1) / len(v1) if v1 else 0
        a6 = sum(v6) / len(v6) if v6 else 0
        s6 = sorted(v6)
        med6 = (s6[len(s6) // 2] + s6[(len(s6) - 1) // 2]) / 2 if s6 else 0
        vol5 = sum(r[3] for r in p["rows"][-5:]) / max(1, len(p["rows"][-5:]))
        vol20 = sum(r[3] for r in p["rows"][-20:]) / max(1, len(p["rows"][-20:]))
        rows.append({"code": c, "name": p["name"], "mkt": "上市" if p["mkt"] == "TWSE" else "上櫃", "close": close,
                     "shares": sh[0], "mcap": sh[0] * close, "liq": min(a1, a6), "a1": a1, "a6": a6, "med6": med6,
                     "vol5": vol5, "vol20": vol20, "old": c in hold})
    rows.sort(key=lambda r: -r["mcap"])
    for i, r in enumerate(rows, 1):
        r["mrank"] = i
    universe = rows[:300]

    # 流動性
    for r in universe:
        r["liq_ok"] = r["liq"] > (6e7 if r["old"] else 8e7)
    if sum(r["liq_ok"] for r in universe) < 150:
        for r in sorted(universe, key=lambda r: -r["liq"])[:150]:
            r["liq_ok"] = True

    # 獲利、股利
    for r in universe:
        c = r["code"]
        lq = last_q  # 這季財報還沒進來（例如金控晚交）就往前用一季，並標註
        if c not in quarters.get(qkey(*lq), {}) and c in quarters.get(qkey(*prev_q(*lq)), {}):
            lq = prev_q(*lq)
        qs = [qkey(*prev_q(*lq, k)) for k in range(4)]
        cur_q, prv_q = qkey(*lq), qkey(lq[0] - 1, lq[1])
        r["fin_q"] = cur_q
        ni = [_f(quarters.get(q, {}).get(c, {}).get("q_net_income_parent")) for q in qs]
        eq = _f(quarters.get(cur_q, {}).get(c, {}).get("equity_parent"))
        r["ni4"] = sum(ni) if all(x is not None for x in ni) else None
        r["roe"] = r["ni4"] / eq * 100 if r["ni4"] is not None and eq and eq > 0 else None
        r["roe_ok"] = r["roe"] is not None and r["roe"] > 0
        e1 = _f(quarters.get(cur_q, {}).get(c, {}).get("eps"))
        e0 = _f(quarters.get(prv_q, {}).get(c, {}).get("eps"))
        r["eps"], r["eps0"] = e1, e0
        if e0 is not None:  # 面額變更：去年同期 EPS 換成新面額（例：材料-KY 2025 年 10 元改 1 元）
            for pd, f in par.get(c, []):
                if date(last_q[0] - 1, 10, 1) < pd <= date(last_q[0], 11, 14):
                    e0 *= f
        r["g"] = growth(e1, e0)
        dd = dividend_declared(c, cutoff, declared)
        r["capres"], r["div_src"] = 0.0, "除息紀錄"
        if dd:
            div, det, freq, r["capres"], lastp = dd
            div -= r["capres"]  # 2026/12 對答案：資本公積配發的現金不算股利（長華* 因此不該納入）
            r["div_src"] = "股利分派"
        else:
            div, det, freq = dividend_4q(c, cutoff, events, decls, freqs.get(c))
            lastp = None
        r["may_x"] = ""
        if kind == "5月" and freq == 1:  # 年配息：截止日前董事會沒決議、或生效日前已除息 → 排除
            if dd and lastp < date(cutoff.year - 1, 12, 31):
                r["may_x"] = "未決議"
            elif any(cutoff - timedelta(60) < e[0] <= eff for e in events.get(c, [])):
                r["may_x"] = "生效前除息"
        r["div"], r["div_note"], r["freq"] = div, det, freq
        r["y"] = div / r["close"] * 100 if r["close"] else 0
        r["py"] = r["y"] * (1 + min(r["g"], GCAP)) if kind == "12月" and r["g"] is not None else r["y"]
        r["eps_ok"] = not (kind == "12月" and NEG == "exclude" and (e0 is None or e0 <= 0))
        r["ok"] = r["liq_ok"] and r["roe_ok"] and div > 0 and r["eps_ok"] and not r["may_x"]

    ok = sorted((r for r in universe if r["ok"]), key=lambda r: -r["py"])
    for i, r in enumerate(ok, 1):
        r["rank"] = i
    sel = select(ok, kind)
    for r in universe:
        r["sel"] = r["code"] in sel
    aum, planned = weights(universe, sel, hold, px, root, cutoff)

    # 結果
    out_old = [c for c in hold if c not in sel]
    names = {r["code"]: r["name"] for r in rows}
    for c in hold:
        names.setdefault(c, c)
    return {
        "kind": kind, "cutoff": cutoff.isoformat(), "base": base.isoformat(), "eff": eff.isoformat(),
        "price_day": data_day.isoformat(), "hold_day": hold_day.isoformat() if hold_day else None,
        "aum": aum, "planned": planned, "fin_q": qkey(*last_q), "universe": universe, "sel": sel, "hold": hold, "out": out_old, "names": names,
        "rows_all": {r["code"]: r for r in rows},
    }


import os
GCAP = float(os.environ.get("GCAP", "1.0"))  # Leo 2026-11-30：成長率上限 100%
NEG = os.environ.get("NEG", "exclude")  # Leo 2026-11-30：去年同期 EPS ≤ 0 不計算、直接不通過


def growth(e1, e0):
    """前三季累計 EPS 年成長率（規則沒寫去年是負數或很小時怎麼處理）"""
    if e1 is None or e0 is None:
        return None
    if e0 <= 0:
        if NEG == "zero":
            return 0.0
        if NEG == "none":
            return None
        if e0 == 0:
            return None
    g = (e1 - e0) / abs(e0)
    return g


def select(ok, kind):
    by = {r["code"]: r for r in ok}
    top20 = [r["code"] for r in ok if r["rank"] <= 20]
    cand = [r for r in ok if 20 < r["rank"] <= 60]
    sel = top20 + [r["code"] for r in cand if r["old"]]
    sel += [r["code"] for r in cand if not r["old"]]
    sel = sel[:N]
    if len(sel) < N:  # 候選不夠就往後補（規則沒寫，照排名）
        sel += [r["code"] for r in ok if r["code"] not in sel][:N - len(sel)]
    sel = fix_size(sel, ok, by, keep_new=None)
    old_n = sum(1 for r in ok if r["old"])
    new_in = [c for c in sel if not by[c]["old"]]
    if kind == "12月" and len(new_in) > 8:
        olds = [r["code"] for r in ok if r["old"]][:32]
        news = [r["code"] for r in ok if not r["old"]][:N - len(olds)]
        sel = sorted(olds + news, key=lambda c: by[c]["rank"])
        sel = fix_size(sel, ok, by, keep_new=len(news))
    del old_n
    return sel


def fix_size(sel, ok, by, keep_new):
    """發行市值前 50 大至少 7 檔、前 150 大至少 20 檔：從排名最後、不在門檻內的換成門檻內排名最前的"""
    for lim, need in ((50, 7), (150, 20)):
        while sum(1 for c in sel if by[c]["mrank"] <= lim) < need:
            pool = [r for r in ok if r["code"] not in sel and r["mrank"] <= lim]
            if keep_new is not None:  # 維持替換檔數：既有換既有、新換新
                pass
            drop = [c for c in sorted(sel, key=lambda c: -by[c]["rank"]) if by[c]["mrank"] > lim and (keep_new is not None or by[c]["rank"] > 20)]
            if not pool or not drop:
                break
            if keep_new is not None:
                pair = None
                for d in drop:
                    for p in pool:
                        if p["old"] == by[d]["old"]:
                            pair = (d, p["code"])
                            break
                    if pair:
                        break
                if not pair:
                    break
                d, a = pair
            else:
                d, a = drop[0], pool[0]["code"]
            sel = [a if c == d else c for c in sel]
    return sel


def weights(universe, sel, hold, px, root, cutoff):
    by = {r["code"]: r for r in universe}
    aum = 0.0
    for c, (sh, _w) in hold.items():
        r = by.get(c)
        p = px.get(c)
        close = r["close"] if r else (p["rows"][-1][1] if p and p["rows"] else None)
        if close:
            aum += sh * close
    planned = math.ceil(aum * 1.2 / 2.5e10) * 2.5e10 if aum else 0
    w = {c: by[c]["y"] for c in sel}
    tot = sum(w.values()) or 1
    w = {c: v / tot for c, v in w.items()}
    caps = {c: min(0.15, (by[c]["mcap"] * 0.06 / planned) if planned else 0.15) for c in sel}
    for _ in range(50):
        over = {c for c in w if w[c] > caps[c] + 1e-12}
        top5 = sorted(w, key=lambda c: -w[c])[:5]
        t5 = sum(w[c] for c in top5)
        if not over and t5 <= 0.65 + 1e-9:
            break
        for c in over:
            w[c] = caps[c]
        if t5 > 0.65 + 1e-9:
            k = 0.65 / t5
            for c in top5:
                w[c] *= k
        fixed = over | (set(top5) if t5 > 0.65 + 1e-9 else set())
        free = [c for c in w if c not in fixed]
        rest = 1 - sum(w[c] for c in fixed)
        ft = sum(w[c] for c in free) or 1
        for c in free:
            w[c] = w[c] / ft * rest
    for c in w:
        w[c] = max(w[c], 0.005)
    t = sum(w.values())
    w = {c: v / t for c, v in w.items()}
    for r in universe:
        c = r["code"]
        r["w"] = w.get(c)
        r["hold_sh"] = hold.get(c, (0, 0))[0]
        r["hold_w"] = hold.get(c, (0, 0))[1]
        tgt = aum * w[c] / r["close"] if c in w and r["close"] else 0
        r["tgt_sh"] = tgt
        r["chg_sh"] = tgt - r["hold_sh"] if (c in w or r["hold_sh"]) else None
    return aum, planned


def build(root, today=None, cutoff=None):
    j = compute(root, today, cutoff)
    U = j["universe"]
    rnd = lambda v, n=2: None if v is None else round(v, n)
    cols = ["code", "name", "mkt", "rank", "mrank", "py", "y", "g", "div", "div_note", "close", "liq", "roe", "old", "sel",
            "status", "w", "hold_w", "lots", "days", "ok", "why", "capres", "src", "fq", "eps0", "eps1", "mcap", "amt", "x20"]
    out = []
    for r in U:
        why = []
        if not r["liq_ok"]:
            why.append("流動性")
        if not r["roe_ok"]:
            why.append("ROE")
        if r["div"] <= 0:
            why.append("無股利")
        if not r.get("eps_ok", True):
            why.append("去年同期EPS≤0")
        if r.get("may_x"):
            why.append(r["may_x"])
        st = "續留" if r["old"] and r["sel"] else "新增" if r["sel"] else "剔除" if r["old"] else ""
        chg = r.get("chg_sh")
        lots = round(chg / 1000) if chg is not None else None
        days = round(chg / r["vol5"], 2) if chg is not None and r["vol5"] else None
        amt = rnd(chg * r["close"] / 1e8) if chg is not None else None
        x20 = round(chg / r["vol20"], 2) if chg is not None and r["vol20"] else None
        out.append([r["code"], r["name"], r["mkt"], r.get("rank"), r["mrank"], rnd(r["py"]), rnd(r["y"]),
                    rnd(r["g"] * 100, 1) if r["g"] is not None else None, rnd(r["div"], 3), r["div_note"], r["close"],
                    rnd(r["liq"] / 1e8), rnd(r["roe"]), r["old"], r["sel"], st, rnd(r["w"] * 100 if r["w"] else None),
                    rnd(r["hold_w"]) if r["old"] else None, lots, days, r["ok"], "、".join(why), rnd(r["capres"], 3),
                    r["div_src"], r["fin_q"], r["eps0"], r["eps"], rnd(r["mcap"] / 1e8, 0), amt, x20])
    # 已不在母體前 300 的既有成分股
    inu = {r["code"] for r in U}
    for c, (sh, w) in j["hold"].items():
        if c in inu:
            continue
        a = j["rows_all"].get(c)
        days = round(-sh / a["vol5"], 2) if a and a["vol5"] else None
        x20 = round(-sh / a["vol20"], 2) if a and a["vol20"] else None
        amt = rnd(-sh * a["close"] / 1e8) if a and a["close"] else None
        out.append([c, j["names"].get(c, c), a["mkt"] if a else "", None, a["mrank"] if a else None, None, None, None, None,
                    "", a["close"] if a else None, rnd(a["liq"] / 1e8) if a else None, None, True, False, "剔除", None,
                    rnd(w), round(-sh / 1000), days, False, "市值不在前 300", None, "", "", None, None,
                    rnd(a["mcap"] / 1e8, 0) if a else None, amt, x20])
    out.sort(key=lambda r: (r[3] is None, r[3] or 0, r[4] or 9999))
    return {"etf": ETF, "index": INDEX, "kind": j["kind"], "cutoff": j["cutoff"], "base": j["base"], "eff": j["eff"],
            "price_day": j["price_day"], "hold_day": j["hold_day"], "fin_q": j["fin_q"],
            "final": j["price_day"] >= j["cutoff"], "aum": round(j["aum"] / 1e8), "planned": round(j["planned"] / 1e8),
            "n_pass": sum(1 for r in U if r["ok"]), "updated": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
            "n_add": sum(1 for r in out if r[15] == "新增"), "n_del": sum(1 for r in out if r[15] == "剔除"),
            "gcap": GCAP, "cols": cols, "rows": out}


def write(root, out_path, today=None):
    try:
        j = build(root, today)
    except Exception as e:  # noqa: BLE001  資料不齊時不要讓整個網站建置失敗
        print("review_site:", e, file=sys.stderr)
        return
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def check(root, cutoff):
    """回測：跟審核後實際持股比"""
    j = build(root, cutoff=cutoff)
    root = Path(root)
    after, ad = holdings(root, _d(j["eff"]) + timedelta(20))
    before, _ = holdings(root, cutoff)
    act_add = {c for c in after if c not in before}
    act_del = {c for c in before if c not in after}
    est_add = {r[0] for r in j["rows"] if r[15] == "新增"}
    est_del = {r[0] for r in j["rows"] if r[15] == "剔除"}
    nm = {r[0]: r[1] for r in j["rows"]}
    f = lambda s: " ".join(f"{c}{nm.get(c, '')}" for c in sorted(s))
    print(f"{j['kind']}定審 截止 {j['cutoff']}，比對 {ad}")
    print(f"新增 估 {len(est_add)} 中 {len(est_add & act_add)}／實際 {len(act_add)}  漏：{f(act_add - est_add)}  誤：{f(est_add - act_add)}")
    print(f"剔除 估 {len(est_del)} 中 {len(est_del & act_del)}／實際 {len(act_del)}  漏：{f(act_del - est_del)}  誤：{f(est_del - act_del)}")
    for r in j["rows"]:
        if r[0] in (act_add | act_del | est_add | est_del):
            print("  ", r[0], r[1], "排名", r[3], "市值", r[4], "預估", r[5], "股利率", r[6], "g", r[7], r[9], r[15], r[21])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cutoff")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    if a.check:
        check(root, _d(a.cutoff))
        return
    j = build(root, cutoff=_d(a.cutoff) if a.cutoff else None)
    for r in j["rows"][:70]:
        print(r)


if __name__ == "__main__":
    main()
