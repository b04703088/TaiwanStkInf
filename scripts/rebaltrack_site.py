"""ETF 調整進度追蹤頁（rebaltrack.html）用的 JSON：被動 ETF 每次換股，每天各成分股買賣多少、完成幾成、累積利差。

事件從哪來
  official  臺灣指數公司定審結果（data/etf/tip/results.csv）對到追蹤的 ETF：新增／刪除名單是官方的。
  detected  沒有官方結果的指數（MSCI、富時、臺灣50 等）：ETF 每日持股的成分股名單有變動（同時有進有出，或一次變 3 檔以上）。

每天調整了多少（扣掉申購贖回）
  r ＝ 當天持股股數 ÷ 前一天持股股數 的中位數（只看不在新增／刪除名單的股票，代表申購贖回造成的整體增減）
  調整股數 ＝ 當天股數 − r × 前一天股數；張數 ＝ ÷ 1000（ETF 持股檔的日期＝成交日）
  佔量 ＝ 調整張數 ÷ 當天成交張數

期間
  開始＝生效日（或第一次名單變動）前 12 個交易日起，第一天有刪除股被賣 ≥ 3%（扣申贖）或新增股出現；
  結束＝最後一天新增股買進 ≥ 2%（以當天持股計）或刪除股還在賣。最新一天還有動作＝進行中。

完成幾成
  刪除股：1 − 現在股數 ÷（開始前股數 × 期間累積 r）
  新增股：換完＝100%；進行中目標不知道 → 用刪除股的平均完成度估（同一籃子一起換）；
          沒有刪除股就用天數 ÷ 這檔 ETF 過去換股天數中位數估，標「估」。

累積利差（Leo 2026-12-22 定義）：從調整開始前一天收盤算，每天 還原收盤價 ÷ 基準日還原收盤價 − 1（%）。
  還原用 adjust.py（data/adjust/events.csv），期間除權息不會被算成下跌。基準日＝期間第一天的前一個交易日（base_day）。

  data/rebaltrack.json
    asof   最新持股日
    cols   rows 欄位；day 是每天 [調整張數, 佔量%, 從基準日收盤算的累積漲跌%]
    events [{etf, name, index, kind, ann, eff, start, end, status, base_day, days, n_add, n_del,
             add_prog, del_prog, add_gap, del_gap, buy, sell, rows}]
"""
import csv
import json
import re
import sys
from pathlib import Path
from statistics import median

STOCK = re.compile(r"^\d{4}[A-Z]?$")
SINCE = "20250101"       # 只做這天以後生效／變動的事件
BACK = 12                # 生效日前最多往回找幾個交易日開始
FWD = 25                 # 生效日後最多看幾個交易日
DEL_START = 0.05         # 刪除股一天被賣 ≥ 5% 算開始（提前賣）
DEL_EARLY = 0.02         # 而且刪除股當天合計賣掉 ≥ 全部刪除股市值 2%（零星賣不算）
ACT_PEAK = 0.15          # 新增＋刪除股單日調整金額 ≥ 高峰那天 15% 算有在換
ADJ_MIN = 0.10           # 其他成分股期間累積調整 ≥ 開始前股數 10% 列為「調權重」
ADJ_TOP = 15
MERGE_BACK = 15          # 均量往前併換股期間，最多往前 15 個交易日（避免一路串到好幾個月前）
COLS = ["type", "code", "name", "base", "now", "cum", "prog", "est", "cumgap", "day", "tgt",
        "left", "avgv", "vdays", "vfrom", "vto"]
# left：還剩張數（正＝還要買、負＝還要賣）；avgv：調整前 5 日均量（張，扣當沖）；vdays：|left| ÷ avgv（約幾天量）
# vfrom/vto：均量取的期間。同一檔股票有好幾檔 ETF 換股期間重疊或相連，取最早那次開始前的 5 個交易日
# est：0＝實際（刪除股、已換完）；1＝照刪除股進度或天數估；2＝有權重邏輯的目標張數（tgt）算出來的


def _f(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _ymd(s):
    return s.replace("-", "")


def load_holdings(etf_dir):
    """[(YYYYMMDD, {code: shares}), ...]，名稱另回。成分股少於前一天 7 成的日子（來源只給部分持股）丟掉。"""
    days, names = [], {}
    for f in sorted(etf_dir.glob("[0-9]*.csv")):
        if not re.fullmatch(r"\d{8}", f.stem):
            continue
        m = {}
        with f.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                c = (r.get("code") or "").strip()
                sh = _f(r.get("shares"))
                if STOCK.match(c) and sh and sh > 0:
                    m[c] = m.get(c, 0) + sh
                    names.setdefault(c, r.get("name") or "")
        if m:
            days.append((f.stem, m))
    # 前後兩天都比它多很多（少於 7 成）＝來源只給部分持股，丟掉；最新一天只比前一天
    n = [len(m) for _, m in days]
    keep = []
    for i, x in enumerate(days):
        nb = [n[j] for j in (i - 1, i + 1) if 0 <= j < len(n)]
        if nb and all(n[i] < 0.7 * v for v in nb):
            continue
        keep.append(x)
    return keep, names


class Prices:
    def __init__(self, data_dir):
        self.dir = Path(data_dir)
        self.cache = {}
        self.names = {}

    def get(self, d):
        if d not in self.cache:
            f = self.dir / d[:4] / f"{d}.csv"
            m = {}
            if f.exists():
                with f.open(encoding="utf-8") as fp:
                    for r in csv.DictReader(fp):
                        m[r["code"]] = (_f(r["close"]), _f(r["volume"]) or 0)
                        self.names[r["code"]] = r["name"]
            self.cache[d] = m
        return self.cache[d]


def tip_events(root, data_dir):
    """{ETF: [(公告日, 生效日, 指數, [新增], [刪除])]}，臺灣指數公司定審結果。"""
    import sys
    sys.path.insert(0, str(Path(root)))
    from fetch_tip_schedule import match_etfs
    tip = Path(data_dir) / "etf" / "tip"
    if not (tip / "results.csv").exists() or not (tip / "etf_index.csv").exists():
        return {}
    groups = {}
    with (tip / "results.csv").open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if not r.get("effective_date") or r["action"] not in ("add", "del"):
                continue
            g = groups.setdefault((r["index"], r["effective_date"]), {"ann": r["announce_date"], "add": [], "del": []})
            g[r["action"]].append(r["code"])
    with (tip / "etf_index.csv").open(encoding="utf-8") as fp:
        etf_rows = list(csv.DictReader(fp))
    overrides = {}
    ov = Path(root) / "config" / "tip_index_etf.csv"
    if ov.exists():
        with ov.open(encoding="utf-8-sig") as fp:
            for r in csv.DictReader(fp):
                if (r.get("index") or "").strip() and (r.get("etf") or "").strip():
                    overrides.setdefault(r["index"].strip(), []).append(r["etf"].strip())
    mapping = match_etfs(sorted({k[0] for k in groups}), etf_rows, overrides)
    out = {}
    for (idx, eff), g in groups.items():
        if _ymd(eff) < SINCE:
            continue
        for e in mapping.get(idx, []):
            out.setdefault(e, []).append((_ymd(g["ann"] or eff), _ymd(eff), idx, g["add"], g["del"]))
    return out


def load_targets(data_dir):
    """{(ETF, 生效年月 YYYYMM): (來源說明, 更新日, {代號: 目標張數})}：有權重邏輯的 ETF 才有。
    00919：data/review919/weights_<YYYYMM>.json（定審頁權重模型，rows.T，剔除 outs＝0）
    00713：data/review713/weights_<YYYYMM>.json（換股節奏推算，rows.tgt）"""
    out = {}
    for f in sorted((Path(data_dir) / "review919").glob("weights_*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        t = {r["code"]: float(r["T"]) for r in j.get("rows", []) if r.get("T") is not None}
        t.update({r["code"]: 0.0 for r in j.get("outs", [])})
        out[("00919", f.stem[-6:])] = ("00919 定審頁權重模型（股利率加權、15%／65% 上限、0.5% 下限）", j.get("updated", ""), t)
    for etf, d, label in (("00713", "review713", "換股前持股＋已做天數平均每天張數 × 8 天（元大固定 8 個交易日換完）"),
                          ("00929", "review929", "00929 定審頁權重模型（官方 50 檔）")):
        for f in sorted((Path(data_dir) / d).glob("weights_*.json")):
            j = json.loads(f.read_text(encoding="utf-8"))
            t = {r["code"]: float(r["tgt"]) for r in j.get("rows", []) if r.get("tgt") is not None}
            m = j.get("meta", {})
            out[(etf, f.stem[-6:])] = (m.get("method_short") or label, m.get("made") or j.get("updated", ""), t)
    return out


class DayTrade:
    """{YYYYMMDD: {code: 當沖量（股）}}，data/chips/<年>/。"""
    def __init__(self, data_dir):
        self.dir = Path(data_dir) / "chips"
        self.cache = {}

    def get(self, d):
        if d not in self.cache:
            f = self.dir / d[:4] / f"{d}.csv"
            m = {}
            if f.exists():
                with f.open(encoding="utf-8") as fp:
                    m = {r["code"]: _f(r.get("dt_vol")) or 0 for r in csv.DictReader(fp)}
            self.cache[d] = m
        return self.cache[d]


def add_volume_days(events, tds, prices, dts):
    """每列加還剩張數、調整前 5 日均量（扣當沖）、約幾天量。"""
    iv = {}
    for e in events:
        for x in e["rows"]:
            iv.setdefault(x[1], []).append((e["start"], e["end"]))
    pos = {d: i for i, d in enumerate(tds)}
    for e in events:
        for x in e["rows"]:
            typ, c, now, cum, prog, est, tgt = x[0], x[1], x[4], x[5], x[6], x[7], x[10]
            if tgt is not None:
                left = tgt - now
            elif typ == "del":
                left = -now
            elif typ == "add" and e["status"] == "ongoing" and prog and 0 < prog < 100:
                left = round(cum / (prog / 100) - cum)
            elif typ == "add":
                left = 0
            else:
                left = None
            # 重疊或相連的換股期間往前併，取最早的開始日
            s0 = e["start"]
            while True:
                i0 = pos.get(s0)
                prev = tds[i0 - 1] if i0 else s0
                lim = tds[max(0, i0 - MERGE_BACK)] if i0 is not None else s0
                cand = [a for a, b in iv.get(c, []) if lim <= a < s0 and b >= prev]
                if not cand:
                    break
                s0 = min(cand)
            i0 = pos.get(s0)
            avgv = vf = vt = None
            if i0 is not None and i0 >= 5:
                win = tds[i0 - 5:i0]
                vs = []
                for d in win:
                    p = prices.get(d).get(c)
                    if p and p[1]:
                        vs.append((p[1] - dts.get(d).get(c, 0)) / 1000)
                if vs:
                    avgv, vf, vt = round(sum(vs) / len(vs)), win[0], win[-1]
            vd = round(abs(left) / avgv, 2) if left is not None and avgv else None
            x += [None if left is None else round(left), avgv, vd, vf, vt]


def detected_events(days, official_anchor_idx):
    """成分股名單變動的群（相隔 ≤ 10 個交易日併成一群）→ [(錨點 index, 新增, 刪除)]。"""
    ch = []
    for i in range(1, len(days)):
        a = set(days[i][1]) - set(days[i - 1][1])
        d = set(days[i - 1][1]) - set(days[i][1])
        # 消失又在 5 天內回來／出現又在 5 天內消失的不算（來源缺資料）
        later = [set(x[1]) for x in days[i + 1:i + 6]]
        a = {c for c in a if all(c in s for s in later)}
        d = {c for c in d if not any(c in s for s in later)}
        if a or d:
            ch.append((i, a, d))
    groups = []
    for i, a, d in ch:
        if groups and i - groups[-1][-1][0] <= 10:
            groups[-1].append((i, a, d))
        else:
            groups.append([(i, a, d)])
    out = []
    for g in groups:
        adds = set().union(*[x[1] for x in g])
        dels = set().union(*[x[2] for x in g])
        adds, dels = adds - dels, dels - adds
        i0 = g[0][0]
        if days[i0][0] < SINCE:
            continue
        if not ((adds and dels) or len(adds) + len(dels) >= 3):
            continue
        if len(dels) > 0.5 * len(days[max(0, i0 - 1)][1]) or len(adds) > 0.5 * len(days[i0][1]):
            continue  # 一半以上成分股換掉＝來源格式變了，不是換股
        if any(abs(i0 - j) <= 10 for j in official_anchor_idx):
            continue
        out.append((i0, sorted(adds), sorted(dels)))
    return out


def ratios(days, lo, hi, skip):
    """每天申購贖回比例 r（i 從 lo+1 到 hi）。"""
    r = {}
    for i in range(lo + 1, hi + 1):
        p, c = days[i - 1][1], days[i][1]
        xs = [c[k] / p[k] for k in c if k in p and k not in skip and p[k] > 0]
        r[i] = median(xs) if xs else 1.0
    return r


def build_event(days, anchor, adds, dels, prices, adj_ev, past_len, latest, targets=None):
    n = len(days)
    lo, hi = max(0, anchor - BACK), min(n - 1, anchor + FWD)
    if lo >= hi:
        return None
    skip = set(adds) | set(dels)
    r = ratios(days, lo, hi, skip)

    def adj(i, c):
        p = days[i - 1][1].get(c, 0)
        return days[i][1].get(c, 0) - r[i] * p, p

    def px(i, c):
        v = prices.get(days[i][0]).get(c)
        return v[0] if v and v[0] else 0

    # 每天新增＋刪除股調整金額（取絕對值）
    act = {i: sum(abs(adj(i, c)[0]) * px(i, c) for c in skip) for i in range(lo + 1, hi + 1)}
    peak = max(act.values()) if act else 0
    if peak <= 0:
        return None
    big = [i for i in act if act[i] >= ACT_PEAK * peak]
    # 開始：調整金額到高峰的 15%，或更早有刪除股單日被賣 ≥ 5% 且刪除股合計賣 ≥ 2%（提前賣）
    start = big[0]
    base0 = days[lo][1]
    tot_del = sum(base0.get(c, 0) * px(lo, c) for c in dels)
    for i in range(lo + 1, start):
        sold = sum(-adj(i, c)[0] * px(i, c) for c in dels if adj(i, c)[0] < 0)
        if tot_del > 0 and sold >= DEL_EARLY * tot_del and \
                any((lambda x, p: p > 0 and -x >= DEL_START * p)(*adj(i, c)) for c in dels):
            start = i
            break
    # Leo 2026-12-22：有新增股的，起始日＝投信第一天買進新增股（提前零星賣的日子不算進期間）
    first_buy = next((i for i in range(lo + 1, hi + 1)
                      if any(days[i][1].get(c, 0) > 0 and days[i - 1][1].get(c, 0) == 0 for c in adds)), None)
    if first_buy is not None and first_buy <= big[-1]:
        start = first_buy
    end = big[-1]
    base_i = start - 1
    base = days[base_i][1]
    rng = list(range(start, end + 1))
    last = n - 1
    dels_left = any(days[last][1].get(c, 0) > 0.01 * base.get(c, 0) for c in dels if base.get(c, 0) > 0)
    fresh = days[last][0] >= latest
    ongoing = fresh and (end == last or (dels_left and end >= last - 2))
    if ongoing:
        end = last
    R = 1.0
    for i in rng:
        R *= r[i]

    rows = []

    def close_adj(i, c):
        """還原權息收盤價（除權息當天不會被當成下跌）。"""
        v = prices.get(days[i][0]).get(c)
        if not v or not v[0]:
            return None
        d = days[i][0]
        return v[0] * adjust.factor_after(adj_ev, c, f"{d[:4]}-{d[4:6]}-{d[6:]}")

    def row(typ, c):
        b = base.get(c, 0)
        now = days[end][1].get(c, 0)
        p0 = close_adj(base_i, c)
        cells, cum, cr = [], 0.0, None
        for i in rng:
            x, _ = adj(i, c)
            px = prices.get(days[i][0]).get(c)
            vol = px[1] if px else 0
            p1 = close_adj(i, c)
            cr = round((p1 / p0 - 1) * 100, 2) if p0 and p1 else None
            lots = x / 1000
            cum += lots
            cells.append([round(lots), round(x / vol * 100, 1) if vol else None, cr])
        prog = None
        if typ == "del" and b > 0:
            prog = max(0.0, min(1.0, 1 - now / (b * R)))
        tgt = None
        if targets is not None and ongoing:
            tgt = 0 if typ == "del" else targets.get(c)
        if tgt is not None and typ != "del":
            b_l = b * R / 1000
            need = tgt - b_l
            prog = max(0.0, min(1.0, (now / 1000 - b_l) / need)) if abs(need) >= 1 else 1.0
        return [typ, c, "", round(b / 1000), round(now / 1000), round(cum), prog, 2 if tgt is not None and typ != "del" else 0,
                cr, cells, None if tgt is None else round(tgt)]

    for typ, cs in (("add", adds), ("del", dels)):
        for c in cs:
            if typ == "del" and base.get(c, 0) == 0:
                continue
            x = row(typ, c)
            rows.append(x)
    del_prog = [x[6] for x in rows if x[0] == "del" and x[6] is not None]
    dp = sum(del_prog) / len(del_prog) if del_prog else None
    for x in rows:
        if x[0] == "add" and x[7] != 2:
            if not ongoing:
                x[6] = 1.0
            elif dp is not None:
                x[6], x[7] = dp, 1
            else:
                x[6], x[7] = min(0.95, len(rng) / max(past_len, len(rng) + 1)), 1
    # 其他成分股調權重
    others = []
    for c in base:
        if c in skip:
            continue
        b = base[c]
        tot = sum(adj(i, c)[0] for i in rng)
        if b > 0 and abs(tot) >= ADJ_MIN * b:
            px = prices.get(days[end][0]).get(c)
            others.append((abs(tot) * (px[0] if px and px[0] else 0), c))
    picked = [c for _, c in sorted(others, reverse=True)[:ADJ_TOP]]
    if targets is not None and ongoing:  # 有權重邏輯目標的續留股：目標跟開始前差 ≥ 5% 都列
        for c, t in targets.items():
            b = base.get(c, 0) / 1000
            if c not in skip and c not in picked and b > 0 and abs(t - b) >= 0.05 * b:
                picked.append(c)
    for c in picked:
        x = row("adj", c)
        rows.append(x)
    for x in rows:
        if x[6] is not None:
            x[6] = round(x[6] * 100, 1)

    def amt(sign):
        t = 0.0
        for x in rows:
            for k, i in enumerate(rng):
                lots = x[9][k][0]
                px = prices.get(days[i][0]).get(x[1])
                if px and px[0] and lots * sign > 0:
                    t += lots * 1000 * px[0]
        return round(t / 1e8, 2)

    def avg(typ, k):
        xs = [x[k] for x in rows if x[0] == typ and x[k] is not None]
        return round(sum(xs) / len(xs), 2) if xs else None

    return {"start": days[start][0], "end": days[end][0], "status": "ongoing" if ongoing else "done",
            "days": [days[i][0] for i in rng], "base_day": days[base_i][0],
            "n_add": sum(1 for x in rows if x[0] == "add"), "n_del": sum(1 for x in rows if x[0] == "del"),
            "add_prog": avg("add", 6), "del_prog": avg("del", 6), "add_gap": avg("add", 8), "del_gap": avg("del", 8),
            "buy": amt(1), "sell": -amt(-1), "rows": rows}


def build(root):
    root = Path(root)
    data = root / "data"
    etf_dir = data / "etf"
    lst = etf_dir / "etf_list.csv"
    if not lst.exists():
        return None
    with lst.open(encoding="utf-8") as fp:
        passives = [(r["etf"], r["name"]) for r in csv.DictReader(fp) if r["kind"] == "passive"]
    idx_name = {}
    ip = etf_dir / "tip" / "etf_index.csv"
    if ip.exists():
        with ip.open(encoding="utf-8") as fp:
            idx_name = {r["etf"]: r["index"] for r in csv.DictReader(fp)}
    tip = tip_events(root, data)
    tgts = load_targets(data)
    prices = Prices(data)
    sys.path.insert(0, str(root))
    global adjust
    import adjust
    adj_ev = adjust.load_events(data / "adjust" / "events.csv")
    events, asof = [], ""
    # 全市場交易日：持股最新一天要是最近 3 個交易日內才算「進行中」（來源停更的 ETF 不算）
    tds = sorted(f.stem for f in data.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv") if re.fullmatch(r"\d{8}", f.stem))
    latest = tds[-3] if len(tds) >= 3 else ""
    for etf, ename in passives:
        if not (etf_dir / etf).is_dir():
            continue
        days, hnames = load_holdings(etf_dir / etf)
        if len(days) < 3:
            continue
        asof = max(asof, days[-1][0])
        dates = [d for d, _ in days]
        cands = []
        for ann, eff, idx, adds, dels in tip.get(etf, []):
            if eff < dates[0] or eff > dates[-1] and ann > dates[-1]:
                continue
            # 生效日在資料裡的位置（沒有就取之後第一天）
            a = next((i for i, d in enumerate(dates) if d >= eff), len(dates) - 1)
            pre = days[max(0, a - BACK - 1)][1]
            dl = [c for c in dels if c in pre or c in days[max(0, a - 1)][1]]
            ad = [c for c in adds if c not in pre]
            if not dl and not ad:
                continue
            cands.append((a, ad, dl, "official", ann, eff, idx))
        for a, ad, dl in detected_events(days, [c[0] for c in cands]):
            cands.append((a, ad, dl, "detected", "", "", idx_name.get(etf, "")))
        cands.sort()
        past = []
        for a, ad, dl, kind, ann, eff, idx in cands:
            tg = tgts.get((etf, (eff or "")[:6]))
            ev = build_event(days, a, ad, dl, prices, adj_ev, median(past) if past else 5, latest, tg[2] if tg else None)
            if not ev:
                continue
            if ev["status"] == "done":
                past.append(len(ev["days"]))
            for x in ev["rows"]:
                x[2] = prices.names.get(x[1]) or hnames.get(x[1], "")
            if tg and ev["status"] == "ongoing":
                ev.update({"tgt_src": tg[0], "tgt_made": tg[1]})
            ev.update({"etf": etf, "name": ename, "index": idx if idx and idx != "不適用" else "",
                       "kind": kind, "ann": ann, "eff": eff})
            events.append(ev)
    events.sort(key=lambda e: (e["status"] != "ongoing", e["end"]), reverse=False)
    add_volume_days(events, tds, prices, DayTrade(data))
    ongoing = [e for e in events if e["status"] == "ongoing"]
    done = sorted([e for e in events if e["status"] != "ongoing"], key=lambda e: e["end"], reverse=True)
    return {"asof": asof, "cols": COLS, "events": ongoing + done}


def write(root, out_path):
    p = build(root)
    if p is None:
        return None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(p, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return p


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    root = Path(__file__).resolve().parent.parent
    p = build(root)
    for e in p["events"][:40]:
        print(e["etf"], e["kind"], e["eff"], e["start"], e["end"], e["status"], len(e["days"]), "add", e["n_add"], e["add_prog"],
              "del", e["n_del"], e["del_prog"], "gap", e["add_gap"], e["del_gap"], "amt", e["buy"], e["sell"], )
    print(len(p["events"]), "events", len(json.dumps(p, ensure_ascii=False)) // 1024, "KB")
