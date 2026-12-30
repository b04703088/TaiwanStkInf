"""庫藏股 × 分點：從買回期間的分點買超推定公司派（公司實際下單買回）的分點。

法規（上市上櫃公司買回本公司股份辦法第 7 條）
  每日買回數量不得超過計畫買回總數量的 1/3（每日不超過 20 萬股的不受此限），
  而且最多委任 2 家證券經紀商。→ 單日買超遠超過上限的分點不是（或不只是）公司在買；最多 2 家券商。

有逐日分點資料（data/treasury/broker_daily.csv）時用「時段比對」（2026-12-30 起，見 match_segments）：
  1. 每個候選分點找「連續買進的時段」：時段頭尾都是淨買超、淨買超天數 ≥ 時段交易日一半、
     淨賣超合計 ≤ 淨買超合計的 15%、每天的淨買超 ≤ 單日上限 × 1.2（同分點其他客戶的單留一點寬容）。
     時段張數 Q＝時段內淨買超合計；估均價＝Σ 每天淨買超 × 當天成交均價 ÷ 淨買超合計（不是分點實際成交價）。
  2. 單一時段，或兩家不同券商的時段（可接力、可重疊），合計張數跟實際買回張數差 ≤ 10%、
     估均價跟公告均價差 ≤ 3%。分數＝張數誤差＋均價誤差＋時段外同分點又淨買超的張數 ÷ 實際張數 × 0.5
     ＋（1 − 時段買進 ÷ 該分點整段買進）× 0.05（平常就大量進出這檔的大分點，切一小段出來湊巧吻合的機會高）。
  3. 時段跟組合都是事後挑的，容易湊巧吻合。2026-12-30 用 558 個已結束計畫、把實際張數故意改成 0.8 倍／1.25 倍去比對
     （錯的答案），看各門檻湊巧吻合的比例，訂出：
       高：分數 ≤ 0.03、張數差 ≤ 10%、均價差 ≤ 3%，而且沒有別組分點分數差不到 0.02（真答案 55%；錯答案 2～3%）
       中：分數 ≤ 0.06（真答案約 70%；錯答案約 10～15%）
       低：分數 ≤ 0.15；其餘不列
  沒有逐日資料的計畫（還沒回補）才用下面的整段比對，而且最多「中」。

整段比對（舊作法）

輸入
  programs   data/treasury/programs.csv（fetch_treasury.py）
  brokers    data/treasury/brokers.csv（fetch_treasury_broker.py）：每個計畫「買回期間」與「買回前 60 天」的買超前 15 名
  days       data/treasury/broker_days.csv（同上）：候選分點在買回期間每天淨買／淨賣的天數

公司買回的特徵：整段期間幾乎每天都是淨買超，偶爾同分點其他客戶賣出，但賣超的天數和張數都少。

已結束的計畫（有公告實際買回張數 B）
  1. 候選：買回期間買超 ≥ B 的 10%，而且買進賣出很一面倒：
       有每日資料時：淨買超天數 ≥ 有進出天數的一半、淨賣超那幾天的賣超合計 ≤ 淨買超那幾天買超合計的 15%、
                     賣出張數 ≤ 買進的 35%
       （公司沒下單的日子，同分點其他客戶零星賣幾張也會算一天淨賣超，所以賣超看張數不看天數）
       還沒有每日資料時：只看賣出張數 ≤ 買進的 35%
     買回前 60 天就已經買超達到期間買超一半以上的分點，是本來就常買這檔的人，排除；
     但買回前那段如果跟同一家公司的上一次買回期間重疊（連續買回），就不做這個排除。
  2. 從買超最多的候選開始納入，合計達到 B 的 85% 就停，最多 3 個分點。買超超過 B 也算（同分點還有別的買盤）。
  3. 吻合度 = 納入分點買超合計 ÷ B。
       高：吻合度 0.85～2，而且納入的分點都有每日資料、天天在買
       中：吻合度 ≥ 0.6（含超過 2 倍、或還沒有每日資料）
       低：吻合度 ≥ 0.3；其餘不列

執行中的計畫（還沒有實際張數）
  列出這家公司過去比對到（高、中）的分點在本次期間的買超，另外列最多 2 個符合上面「一面倒」條件的可疑分點。
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict

MIN_SHARE = 0.10      # 候選分點買超至少佔實際買回張數的比例
MAX_SELL = 0.35       # 賣出 ÷ 買進 上限
BUY_DAYS = 0.50       # 淨買超天數 ÷ 有進出天數 下限（過半）
SELL_NET = 0.15       # 淨賣超日賣超合計 ÷ 淨買超日買超合計 上限
ENOUGH = 0.85         # 合計達到實際張數的這個比例就停
HIGH_MAX = 2.0        # 吻合度超過這個倍數降為「中」
MAX_PICK = 2          # 法規：最多委任 2 家證券經紀商
CAP_TOL = 1.2         # 單日淨買超 ≤ 單日上限 × 這個倍數
SEG_BUY_DAYS = 0.5    # 時段內淨買超天數 ÷ 交易日 下限
SEG_SELL = 0.15       # 時段內淨賣超合計 ÷ 淨買超合計 上限
Q_TOL, PX_TOL = 0.10, 0.03          # 中
Q_LO, PX_LO = 0.25, 0.06            # 時段組合的張數、均價誤差上限（超過不列）
SC_HI, SC_MID, SC_LO = 0.03, 0.06, 0.15   # 分數上限：高／中／低
ALT_GAP = 0.02        # 別組分點的分數跟最佳差不到這麼多 → 分不出來，最多「中」
OUT_W = 0.5           # 時段外淨買超的懲罰權重
CONC_W = 0.05         # 時段買進只佔該分點整段買進一小部分（平常就大量進出這檔的分點）的懲罰權重


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _windows(brokers):
    """{(market, code, board_date): {"in": {"d1", "d2", "rows":[…]}, "pre": {…}}}"""
    out = defaultdict(dict)
    for r in brokers:
        w = out[(r["market"], r["code"], r["board_date"])].setdefault(r["win"], {"d1": r["d1"], "d2": r["d2"], "rows": []})
        if r.get("bid"):
            w["rows"].append({"bid": r["bid"], "broker": r["broker"], "buy": _f(r["buy"]),
                              "sell": _f(r["sell"]), "net": _f(r["net"])})
    return out


def _days(days):
    """{(market, code, board_date, bid): (有進出天數, 淨買天數, 淨賣天數, 淨買日買超, 淨賣日賣超)}"""
    return {(r["market"], r["code"], r["board_date"], r["bid"]):
            tuple(int(_f(r[k])) for k in ("days", "buy_days", "sell_days", "buy_net", "sell_net")) for r in days}


def one_sided(r, d):
    """買超是否一面倒（公司買回的樣子）。d = _days 的值或 None"""
    if r["net"] <= 0 or r["sell"] > MAX_SELL * r["buy"]:
        return False
    if d is None:
        return True
    n, b, _, bn, sn = d
    return n > 0 and b >= BUY_DAYS * n and sn <= SELL_NET * bn


def _overlaps_other(p, programs_by_code, d1, d2):
    """d1～d2 是否跟同一家公司另一次買回期間重疊"""
    for q in programs_by_code.get(p["code"], []):
        if q is p or not q["start"]:
            continue
        if q["start"] <= d2 and (q["end"] or "9") >= d1:
            return True
    return False


def _entry(r, d):
    """[bid, broker, net, buy, sell, 天數, 淨買天數, 淨賣天數]（沒有每日資料時後三欄 None）"""
    return [r["bid"], r["broker"], int(r["net"]), int(r["buy"]), int(r["sell"])] + (list(d[:3]) if d else [None] * 3)


def match_program(p, win, days, programs_by_code):
    """已結束的計畫 → {"m": [entry…], "cov": 吻合度, "conf": 高/中/低, "d2"} 或 None"""
    lots = _f(p.get("bought_shares")) / 1000
    w_in = win.get("in")
    if lots <= 0 or not w_in or not w_in["rows"]:
        return None
    pre = win.get("pre")
    pre_net = {}
    if pre and not _overlaps_other(p, programs_by_code, pre["d1"], pre["d2"]):
        pre_net = {r["bid"]: r["net"] for r in pre["rows"]}
    key = (p["market"], p["code"], p["board_date"])
    cands = [r for r in w_in["rows"]
             if r["net"] >= MIN_SHARE * lots and one_sided(r, days.get(key + (r["bid"],)))
             and pre_net.get(r["bid"], 0) < 0.5 * r["net"]]
    cands.sort(key=lambda r: -r["net"])
    picked, tot = [], 0.0
    for r in cands[:MAX_PICK]:
        picked.append(r)
        tot += r["net"]
        if tot >= ENOUGH * lots:
            break
    if not picked:
        return None
    cov = tot / lots
    all_daily = all(key + (r["bid"],) in days for r in picked)
    conf = ("高" if ENOUGH <= cov <= HIGH_MAX and all_daily else
            "中" if cov >= 0.6 else "低" if cov >= 0.3 else "")
    if not conf:
        return None
    return {"m": [_entry(r, days.get(key + (r["bid"],))) for r in picked],
            "cov": round(cov, 3), "conf": conf, "d2": w_in["d2"]}


def daily_cap(p):
    """單日上限（張）：計畫張數的 1/3，但 200 張（20 萬股）以內不受限"""
    return max(_f(p.get("plan_shares")) / 1000 / 3, 200.0)


def _daily(daily):
    """{(market, code, board_date): {bid: {date: (買, 賣, 均價)}}}"""
    out = defaultdict(lambda: defaultdict(dict))
    for r in daily:
        out[(r["market"], r["code"], r["board_date"])][r["bid"]][r["date"]] = (_f(r["buy"]), _f(r["sell"]), _f(r.get("px")))
    return out


def _series(dd, tds):
    """某分點逐日資料 → 依交易日排的 [(日期, 買, 賣, 淨, 均價)]（沒進出的日子補 0）"""
    return [(d,) + (dd[d][:2] if d in dd else (0.0, 0.0)) + ((dd[d][0] - dd[d][1]) if d in dd else 0.0,)
            + (dd[d][2] if d in dd else 0.0,) for d in tds]


def segments(ser, cap, lots):
    """連續買進的時段 → [{i, j, q, pos, px, buy, sell, n, bd, sd}]（見模組說明 1.）"""
    out, lim = [], cap * CAP_TOL
    for i, (_, _, _, ni, _) in enumerate(ser):
        if ni <= 0 or ni > lim:
            continue
        pos = neg = buy = sell = pxw = pxq = 0.0
        bd = sd = 0
        for j in range(i, len(ser)):
            _, b, s_, n, px = ser[j]
            if n > lim:
                break
            buy += b
            sell += s_
            if n > 0:
                pos += n
                bd += 1
                if px:
                    pxw += n * px
                    pxq += n
            elif n < 0:
                neg -= n
                sd += 1
            if pos - neg > lots * (1 + Q_LO) or pos > 3 * lots:
                break
            if n > 0 and bd >= SEG_BUY_DAYS * (j - i + 1) and neg <= SEG_SELL * pos:
                out.append({"i": i, "j": j, "q": pos - neg, "pos": pos, "px": pxw / pxq if pxq else 0.0,
                            "buy": buy, "sell": sell, "n": j - i + 1, "bd": bd, "sd": sd})
    return out


def match_segments(p, ser, firm, pre_net, lots):
    """時段比對 → (最佳組合, 分數表) ；ser = {bid: _series}，firm = {bid: 券商代號}
    回傳 [(score, qerr, perr, [(bid, seg)…])…]，每組分點只留最好的一個，依分數排"""
    cap = daily_cap(p)
    A = _f(p.get("avg_price"))
    tot = {b: sum(x[3] for x in s) for b, s in ser.items()}
    tbuy = {b: sum(x[1] for x in s) for b, s in ser.items()}
    segs = {}
    for b, s in ser.items():
        ss = [g for g in segments(s, cap, lots) if g["q"] >= 0.05 * lots and pre_net.get(b, 0) < 0.5 * g["q"]]
        for g in ss:
            g["out"] = max(0.0, tot[b] - g["q"]) / lots
            g["pen"] = OUT_W * g["out"] + CONC_W * (1 - g["buy"] / tbuy[b])
        if ss:
            segs[b] = sorted(ss, key=lambda g: g["q"])
    best = {}

    def consider(parts):
        q = sum(g["q"] for _, g in parts)
        qerr = abs(q - lots) / lots
        if qerr > Q_LO:
            return
        pw = sum(g["pos"] for _, g in parts if g["px"])
        perr = abs(sum(g["pos"] * g["px"] for _, g in parts if g["px"]) / pw - A) / A if A and pw else None
        if perr is not None and perr > PX_LO:
            return
        sc = qerr + (perr or 0) + sum(g["pen"] for _, g in parts) + 0.02 * (len(parts) - 1)
        k = tuple(sorted(b for b, _ in parts))
        if k not in best or sc < best[k][0]:
            best[k] = (sc, qerr, perr, parts, sum(g["out"] for _, g in parts))

    bids = list(segs)
    for b in bids:
        for g in segs[b]:
            consider([(b, g)])
    for x in range(len(bids)):
        for y in range(x + 1, len(bids)):
            a, b = bids[x], bids[y]
            if firm.get(a, a) == firm.get(b, b):
                continue
            # 兩段的組合很多（一檔可能上千萬組），這裡直接算分數，只把這對分點最好的一組交給 consider
            sb = segs[b]
            qs = [g["q"] for g in sb]
            top, arg = 9.0, None
            for ga in segs[a]:
                qa, pa, wa, ea = ga["q"], ga["pos"], ga["pos"] * ga["px"] if ga["px"] else 0.0, ga["pen"]
                ka = ga["pos"] if ga["px"] else 0.0
                for gb in sb[bisect_left(qs, (1 - Q_LO) * lots - qa):bisect_right(qs, (1 + Q_LO) * lots - qa)]:
                    sc = abs(qa + gb["q"] - lots) / lots + ea + gb["pen"]
                    if sc >= top:
                        continue
                    if A:
                        kw = ka + (gb["pos"] if gb["px"] else 0.0)
                        if kw:
                            pe = abs((wa + (gb["pos"] * gb["px"] if gb["px"] else 0.0)) / kw - A) / A
                            if pe > PX_LO:
                                continue
                            sc += pe
                            if sc >= top:
                                continue
                    top, arg = sc, (ga, gb)
            if arg:
                consider([(a, arg[0]), (b, arg[1])])
    return sorted(best.values(), key=lambda t: t[0])


def _seg_entry(bid, name, g, ser):
    """[bid, broker, 時段淨買超, 買, 賣, 時段交易日, 淨買天數, 淨賣天數, 起日, 迄日, 估均價]"""
    return [bid, name, int(round(g["q"])), int(g["buy"]), int(g["sell"]), g["n"], g["bd"], g["sd"],
            ser[g["i"]][0], ser[g["j"]][0], round(g["px"], 2) if g["px"] else None]


def match_daily(p, win, daily, firm, tds, programs_by_code):
    """有逐日資料的已結束計畫 → {"m", "cov", "conf", "d2", "px", "qerr", "perr", "alt"} 或 None"""
    lots = _f(p.get("bought_shares")) / 1000
    w_in = win.get("in")
    if lots <= 0 or not w_in:
        return None
    pre = win.get("pre")
    pre_net = {}
    if pre and not _overlaps_other(p, programs_by_code, pre["d1"], pre["d2"]):
        pre_net = {r["bid"]: r["net"] for r in pre["rows"]}
    names = {r["bid"]: r["broker"] for r in w_in["rows"]}
    t = [d for d in tds if w_in["d1"] <= d <= w_in["d2"]]
    ser = {b: _series(dd, t) for b, dd in daily.items()}
    res = match_segments(p, ser, firm, pre_net, lots)
    if not res:
        return None
    sc, qerr, perr, parts, out = res[0]
    has_px = perr is not None
    alt = [r for r in res[1:] if r[0] < sc + ALT_GAP]
    fits = qerr <= Q_TOL and (not has_px or perr <= PX_TOL)
    if fits and has_px and sc <= SC_HI and not alt:
        conf = "高"
    elif fits and sc <= SC_MID:
        conf = "中"
    elif sc <= SC_LO:
        conf = "低"
    else:
        return None
    parts = sorted(parts, key=lambda bg: bg[1]["i"])
    m = [_seg_entry(b, names.get(b, b), g, ser[b]) for b, g in parts]
    pw = sum(g["pos"] for _, g in parts if g["px"])
    return {"m": m, "cov": round(sum(g["q"] for _, g in parts) / lots, 3), "conf": conf, "d2": w_in["d2"],
            "px": round(sum(g["pos"] * g["px"] for _, g in parts if g["px"]) / pw, 2) if pw else None,
            "qerr": round(qerr, 3), "perr": round(perr, 4) if has_px else None, "out": round(out, 3), "sc": round(sc, 3),
            "alt": [["、".join(names.get(b, b) for b, _ in r[3]), round(r[0], 3)] for r in alt[:3]]}


def build(programs, brokers, days=(), daily=(), firm=None, tdays=()):
    """→ (brk, co)
    daily  broker_daily.csv 的列；firm {分點代號: 券商代號}；tdays 交易日
    brk  {"代號|決議日": {...}}  已結束：match_daily（有逐日資料）或 match_program 的結果；執行中：{"live": [entry + [已知]], "d2"}
    co   {"代號": [[bid, broker, 比對到次數, 最近決議日, 合計買超張數]]}  依次數、張數排序
    """
    win = _windows(brokers)
    dd = _days(days)
    dly = _daily(daily)
    firm = firm or {}
    tds = sorted(tdays) or sorted({r["date"] for r in daily})
    by_code = defaultdict(list)
    for p in programs:
        by_code[p["code"]].append(p)

    brk, agg = {}, defaultdict(dict)
    for p in programs:
        if not p.get("bought_shares"):
            continue
        key = (p["market"], p["code"], p["board_date"])
        w = win.get(key, {})
        if key in dly:
            m = match_daily(p, w, dly[key], firm, tds, by_code)
        else:
            m = match_program(p, w, dd, by_code)
            if m and m["conf"] == "高":
                m["conf"] = "中"   # 沒有逐日資料，看不出時段、單日上限、均價
        if not m:
            continue
        brk[f'{p["code"]}|{p["board_date"]}'] = m
        if m["conf"] in ("高", "中"):
            for e in m["m"]:
                a = agg[p["code"]].setdefault(e[0], [e[0], e[1], 0, "", 0])
                a[2] += 1
                a[3] = max(a[3], p["board_date"])
                a[4] += e[2]
    co = {c: sorted(v.values(), key=lambda a: (-a[2], -a[4])) for c, v in agg.items()}

    for p in programs:
        if p.get("bought_shares"):
            continue
        key = (p["market"], p["code"], p["board_date"])
        w_in = win.get(key, {}).get("in")
        if not w_in:
            continue
        rows = {r["bid"]: r for r in w_in["rows"]}
        known = [a[0] for a in co.get(p["code"], [])]
        live = []
        for a in co.get(p["code"], []):
            r = rows.get(a[0])
            live.append((_entry(r, dd.get(key + (r["bid"],))) if r else [a[0], a[1]] + [None] * 6) + [1])
        lim = daily_cap(p) * CAP_TOL
        over = {b for b, x in dly.get(key, {}).items() if any(v[0] - v[1] > lim for v in x.values())}
        sus = [r for r in w_in["rows"] if r["bid"] not in known and r["bid"] not in over
               and one_sided(r, dd.get(key + (r["bid"],))) and (key + (r["bid"],)) in dd]
        sus.sort(key=lambda r: -r["net"])
        live += [_entry(r, dd.get(key + (r["bid"],))) + [0] for r in sus[:2]]
        if live:
            brk[f'{p["code"]}|{p["board_date"]}'] = {"live": live, "d2": w_in["d2"]}
    return brk, co
