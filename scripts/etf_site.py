"""把 data/etf/ 的每日持股整理成網頁用的 JSON：最新一份持股 + 與該 ETF 前一份持股的股數差異。

每檔 ETF 各自與「自己的前一份」持股比較（各投信公告進度不同，同一天不一定都有資料）。
差異是原始股數增減（含申購贖回造成的同比例增減），不做任何過濾。
只公布權重、不公布股數的投信（國泰），股數為 null，只判斷新增／剔除；
權重變動可能只是股價漲跌，不當成買賣。

輸出 data/etf/latest.json：
  etfs: [{code, name, issuer, kind, date, prev, aum, units, prev_units}]
  cols: ["e", "code", "name", "sh", "w", "psh", "pw", "px", "cls", "d"]
  rows: 每列一檔（ETF × 成分股），e 是 etfs 的索引；
        sh / w:   最新股數、權重（剔除者為 0；投信未公布股數為 null）
        psh / pw: 前一份股數、權重（新增者為 0；沒有前一份為 null）
        cls: new 新增 / removed 剔除 / add 增加 / cut 減少 / same 不變 /
             nw 續抱但未公布股數（無法判斷增減）/ null 沒有前一份可比
        d:   股數增減 = sh − psh
        px:  該 ETF 資料日的收盤價（剔除者用前一份資料日；海外股、查無價格為 null）
        chg: 該股在 ETF 資料日的當日漲跌幅（%）；該日沒有行情（海外股、停牌）為 null
        vr:  增減股數 ÷ 期間 (前一份, 最新] 該股成交股數（扣除現股當沖；當沖資料未到的那天用全部成交量），%；
             0 或查無成交為 null
"""
import csv
import re
import json
from pathlib import Path
from datetime import date, timedelta

COLS = ["e", "code", "name", "sh", "w", "psh", "pw", "px", "cls", "d", "chg", "vr"]


def _num(s):
    try:
        return float(s) if s not in (None, "") else None
    except ValueError:
        return None


def read_holdings(path):
    with open(path, encoding="utf-8") as fp:
        return {r["code"]: {"name": r["name"], "sh": _num(r["shares"]), "w": _num(r["weight"])}
                for r in csv.DictReader(fp)}


def date_of(path):
    s = Path(path).stem
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def classify(prev, cur):
    """prev / cur：該成分股在前一份 / 最新持股中的資料（dict），不在持股中為 None。
    回傳 (類別, 股數增減)；股數未公布時增減為 None。"""
    if prev is None:
        return "new", cur["sh"]
    if cur is None:
        return "removed", (-prev["sh"] if prev["sh"] is not None else None)
    if prev["sh"] is None or cur["sh"] is None:
        return "nw", None
    d = cur["sh"] - prev["sh"]
    if d == 0:
        return "same", 0
    return ("add" if d > 0 else "cut"), d


class PriceBook:
    """收盤價查詢：{日期: {代號: 收盤價}}，該日沒有行情檔就用之前最近一天。"""

    def __init__(self, data_dir):
        self.files = sorted(Path(data_dir).glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)
        self.cache = {}

    def get(self, d):
        if not d:
            return {}
        if d not in self.cache:
            target = d.replace("-", "") + ".csv"
            f = next((f for f in reversed(self.files) if f.name <= target), None)
            prices = {}
            if f:
                with f.open(encoding="utf-8") as fp:
                    prices = {r["code"]: float(r["close"]) for r in csv.DictReader(fp) if r.get("close")}
            self.cache[d] = prices
        return self.cache[d]


class DayBook:
    """單日行情：{代號: (漲跌幅%, 成交股數, 現股當沖股數)}，只取剛好那天的檔（沒開盤就是空的）。"""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.days = sorted(date_of(f) for f in self.data_dir.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"))
        self.cache = {}
        # 除權息參考價：上櫃股價檔在除權息日 change 是空的，用前一天收盤算會少掉配息（如 6488 2026-12-29）
        self.ref = {}
        ev = self.data_dir / "adjust" / "events.csv"
        if ev.exists():
            with ev.open(encoding="utf-8") as fp:
                for r in csv.DictReader(fp):
                    if _num(r.get("ref_price")):
                        self.ref[(r["date"], r["code"])] = _num(r["ref_price"])

    def _prev_close(self, d):
        i = self.days.index(d) if d in self.days else 0
        if i == 0:
            return {}
        f = self.data_dir / self.days[i - 1][:4] / (self.days[i - 1].replace("-", "") + ".csv")
        with f.open(encoding="utf-8") as fp:
            return {r["code"]: _num(r.get("close")) for r in csv.DictReader(fp)}

    def get(self, d):
        if d not in self.cache:
            name = d.replace("-", "") + ".csv"
            f = self.data_dir / d[:4] / name
            out = {}
            if f.exists():
                dt = {}
                cf = self.data_dir / "chips" / d[:4] / name
                if cf.exists():
                    with cf.open(encoding="utf-8") as fp:
                        dt = {r["code"]: int(float(r["dt_vol"])) for r in csv.DictReader(fp) if r.get("dt_vol")}
                prev = None
                with f.open(encoding="utf-8") as fp:
                    for r in csv.DictReader(fp):
                        close, chg, vol = _num(r.get("close")), _num(r.get("change")), _num(r.get("volume"))
                        # 基準：除權息參考價 > 收盤−漲跌 > 前一交易日收盤
                        base = self.ref.get((d, r["code"]))
                        if base is None and close and chg is not None:
                            base = close - chg
                        if base is None and close:
                            if prev is None:
                                prev = self._prev_close(d)
                            base = prev.get(r["code"])
                        pct = round((close / base - 1) * 100, 2) if close and base and base > 0 else None
                        v = int(vol or 0)
                        out[r["code"]] = (pct, v, min(dt.get(r["code"], 0), v) if dt else 0)
            self.cache[d] = out
        return self.cache[d]

    def between(self, d0, d1):
        """交易日 d0 < 日期 ≤ d1（沒有 d0 就只有 d1）。"""
        return [d for d in self.days if (d0 is None or d > d0) and d <= d1] if d1 else []


def build_latest(data_dir):
    data_dir = Path(data_dir)
    etf_dir = data_dir / "etf"
    summary = {}
    if (etf_dir / "summary.csv").exists():
        with (etf_dir / "summary.csv").open(encoding="utf-8") as fp:
            summary = {(r["date"], r["etf"]): r for r in csv.DictReader(fp)}
    with (etf_dir / "etf_list.csv").open(encoding="utf-8") as fp:
        etf_list = list(csv.DictReader(fp))

    prices = PriceBook(data_dir)
    book = DayBook(data_dir)
    etfs, rows = [], []
    for info in etf_list:
        code = info["etf"]
        files = sorted((etf_dir / code).glob("[0-9]*.csv"))
        if not files:
            continue
        d1 = date_of(files[-1])
        cur = read_holdings(files[-1])
        d0 = date_of(files[-2]) if len(files) > 1 else None
        prev = read_holdings(files[-2]) if d0 else None
        s1, s0 = summary.get((d1, code), {}), (summary.get((d0, code), {}) if d0 else {})
        e = len(etfs)
        etfs.append({"code": code, "name": info["name"], "issuer": info["issuer_name"], "kind": info["kind"],
                     "date": d1, "prev": d0, "aum": _num(s1.get("aum")),
                     "units": _num(s1.get("units")), "prev_units": _num(s0.get("units"))})
        px1, px0 = prices.get(d1), prices.get(d0)
        day1, span = book.get(d1), [book.get(x) for x in book.between(d0, d1)]
        for c in sorted(set(cur) | set(prev or {}), key=lambda c: -((cur.get(c) or {}).get("w") or 0)):
            a, b = (prev or {}).get(c), cur.get(c)
            if prev is None:
                cls, d = None, None
            else:
                cls, d = classify(a, b)
            ref = b or a
            rows.append([e, c, ref["name"],
                         b["sh"] if b else 0, b["w"] if b else 0,
                         (a["sh"] if a else 0) if prev is not None else None,
                         (a["w"] if a else 0) if prev is not None else None,
                         px1.get(c) if b else px0.get(c), cls, d,
                         (day1.get(c) or (None,))[0], _vol_ratio(d, c, span)])
    return {"etfs": etfs, "cols": COLS, "rows": rows}


def _vol_ratio(d, code, span):
    if not d:
        return None
    net = sum(day[code][1] - day[code][2] for day in span if code in day)
    return round(d / net * 100, 2) if net > 0 else None


def write_latest(data_dir, out_path):
    payload = build_latest(data_dir)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


# ---------------- AUM 排行 ----------------
AUM_COLS = ["etf", "name", "cat", "aum", "nav", "units", "du", "flow", "flow5", "daum", "prem", "tracked",
            "prem5", "holders", "dhold"]


def tdcc_holders(data_dir):
    """集保股權分散表最近兩週 → ({etf: 受益人數}, {etf: 較前一週增減 %}, 資料日期)。"""
    files = sorted((Path(data_dir) / "tdcc").glob("[0-9]*.csv"))[-2:]
    weeks = []
    for f in files:
        with f.open(encoding="utf-8") as fp:
            weeks.append({r["code"]: int(r["holders"]) for r in csv.DictReader(fp) if r["holders"].isdigit()})
    if not weeks:
        return {}, {}, None
    cur, prev = weeks[-1], (weeks[-2] if len(weeks) > 1 else {})
    d = {c: round((n / prev[c] - 1) * 100, 2) for c, n in cur.items() if prev.get(c)}
    return cur, d, files[-1].stem


def build_aum(data_dir, flow_days=5):
    """data/etf/aum/ 最新一天 → 排行資料；另算較前一份的規模變化、近 N 份的資金流入合計。

    flow5 只加總「實際有的」日檔（最多 flow_days 份），n_flow 告訴前端是幾天。
    """
    data_dir = Path(data_dir)
    files = sorted((data_dir / "etf" / "aum").glob("[0-9]*.csv"))
    if not files:
        return None

    def read(f):
        with f.open(encoding="utf-8") as fp:
            return {r["etf"]: r for r in csv.DictReader(fp)}

    latest, prev = read(files[-1]), (read(files[-2]) if len(files) > 1 else {})
    recent = [read(f) for f in files[-flow_days:]]
    tracked = set()
    lst = data_dir / "etf" / "etf_list.csv"
    if lst.exists():
        with lst.open(encoding="utf-8") as fp:
            tracked = {r["etf"] for r in csv.DictReader(fp)}
    holders, dhold, tdcc_date = tdcc_holders(data_dir)
    rows = []
    for code, r in latest.items():
        aum = _num(r["aum"])
        p = prev.get(code)
        flow5 = sum(_num(day[code]["flow"]) or 0 for day in recent if code in day)
        prems = [_num(day[code]["premium"]) for day in recent if code in day]
        prems = [x for x in prems if x is not None]
        rows.append([code, r["name"], r["category"], aum, _num(r["nav"]), _num(r["units"]),
                     _num(r["units_change"]), _num(r["flow"]), flow5,
                     (aum - _num(p["aum"])) if p else None, _num(r["premium"]), code in tracked,
                     round(sum(prems) / len(prems), 2) if prems else None, holders.get(code), dhold.get(code)])
    rows.sort(key=lambda x: -(x[3] or 0))
    return {"date": date_of(files[-1]), "prev": date_of(files[-2]) if len(files) > 1 else None,
            "n_flow": len(recent), "tdcc": tdcc_date, "cols": AUM_COLS, "rows": rows}


def write_aum(data_dir, out_path):
    payload = build_aum(data_dir)
    if payload is None:
        return None
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


# ---------------- 臺灣指數公司 定期審核行事曆 ----------------
def build_tip(data_dir, root):
    """data/etf/tip/schedule.csv + 追蹤 ETF 對應 → 網頁 JSON。
    ETF 對應：證交所上市 ETF 的標的指數名稱比對；config/tip_index_etf.csv（index,etf）可手動補。"""
    import sys
    sys.path.insert(0, str(Path(root)))
    from fetch_tip_schedule import match_etfs
    tip = Path(data_dir) / "etf" / "tip"
    if not (tip / "schedule.csv").exists():
        return None
    with (tip / "schedule.csv").open(encoding="utf-8") as fp:
        sched = list(csv.DictReader(fp))
    etf_rows = []
    if (tip / "etf_index.csv").exists():
        with (tip / "etf_index.csv").open(encoding="utf-8") as fp:
            etf_rows = list(csv.DictReader(fp))
    overrides = {}
    ov = Path(root) / "config" / "tip_index_etf.csv"
    if ov.exists():
        with ov.open(encoding="utf-8-sig") as fp:
            for r in csv.DictReader(fp):
                if (r.get("index") or "").strip() and (r.get("etf") or "").strip():
                    overrides.setdefault(r["index"].strip(), []).append(r["etf"].strip())
    # 名稱優先用每日行情檔的交易所簡稱（證交所 ETF 基本資料的名稱常帶「ETF基金」）
    names = {}
    pf = sorted(Path(data_dir).glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)
    if pf:
        with pf[-1].open(encoding="utf-8") as fp:
            names = {r["code"]: r["name"] for r in csv.DictReader(fp)}
    for e in etf_rows:
        names.setdefault(e["etf"], e["name"])
    from fetch_tip_schedule import index_key
    # 定審結果：(指數, 生效日) → 納入／刪除
    results = {}
    if (tip / "results.csv").exists():
        with (tip / "results.csv").open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                g = results.setdefault((index_key(r["index"]), r["effective_date"]),
                                       {"index": r["index"], "ann": r["announce_date"], "eff": r["effective_date"],
                                        "src": r["source_id"], "add": [], "del": []})
                if r["action"] in ("add", "del"):
                    g[r["action"]].append([r["code"], names.get(r["code"]) or r["name"]])
    all_idx = sorted({r["index"] for r in sched} | {g["index"] for g in results.values()})
    mapping = match_etfs(all_idx, etf_rows, overrides)
    sources = {}
    if (tip / "sources.json").exists():
        sources = json.loads((tip / "sources.json").read_text(encoding="utf-8"))
    from datetime import date as _date
    by_idx = {}
    for k, g in results.items():
        by_idx.setdefault(k[0], []).append((k, g))

    def find_result(r):
        """同一指數、結果公告日最接近排程公告日的那一份（前 5 天～後 10 天內）。
        實際公告可能提前一兩天，或遇颱風等因素順延（日程表不另更新）。"""
        a0 = _date.fromisoformat(r["announce_date"])
        best = None
        for k, g in by_idx.get(index_key(r["index"]), []):
            if k in used_res or not g["ann"]:
                continue
            gap = (_date.fromisoformat(g["ann"]) - a0).days
            if -5 <= gap <= 10 and (best is None or abs(gap) < best[0]):
                best = (abs(gap), k, g)
        return best

    rows, used_res = [], set()
    for r in sched:
        hit = find_result(r)
        g = hit[2] if hit else None
        if hit:
            used_res.add(hit[1])
        moved = bool(g and (g["ann"] != r["announce_date"] or (g["eff"] and g["eff"] != r["effective_date"])))
        rows.append([r["index"], g["ann"] if moved else r["announce_date"], (g["eff"] or r["effective_date"]) if moved else r["effective_date"],
                     r["schedule"], r["source_id"], mapping.get(r["index"], []),
                     g["add"] if g else None, g["del"] if g else None, g["src"] if g else None,
                     [r["announce_date"], r["effective_date"]] if moved else None])
    for k, g in results.items():  # 不在日程表裡的（例如臺灣50 等合編指數）
        if k not in used_res:
            rows.append([g["index"], g["ann"], g["eff"], "", None, mapping.get(g["index"], []), g["add"], g["del"], g["src"], None])
    # 提供者：臺灣指數公司自編、富時合編（臺灣50 等，結果也由 TIP 轉公告）
    FTSE = ("臺灣50指數", "臺灣中型100指數", "臺灣資訊科技指數", "臺灣發達指數", "臺灣高股息指數", "臺灣永續指數",
            "臺灣就業99指數", "臺灣高薪100指數")
    for r in rows:
        r.append("FTSE" if any(index_key(r[0]) == index_key(f) for f in FTSE) or "富時" in r[0] else "TIP")
    rows += msci_rows(data_dir, names, etf_rows)
    used = sorted({c for r in rows for c in r[5]})
    updated = max((v.get("file_date", "") for v in sources.values()), default="")
    return {"updated": updated, "cols": ["index", "ann", "eff", "sched", "src", "etfs", "add", "del", "rsrc", "orig", "prov"], "rows": rows,
            "etfs": {c: names.get(c, "") for c in used},
            "pdf": "https://backend.taiwanindex.com.tw/api/downloadFile/TechnicalNotices/{}/tw"}


def msci_rows(data_dir, names, etf_rows):
    """MSCI Taiwan Index 季度審核（fetch_msci.py）→ 與 TIP 行事曆相同格式的列。"""
    d = Path(data_dir) / "etf" / "msci"
    import html as _html
    etfs = sorted({e["etf"] for e in etf_rows
                   if re.sub(r"\s+", "", _html.unescape(e["index"])).replace("®", "").upper() in ("MSCI臺灣指數", "MSCI台灣指數")})
    label = "MSCI 臺灣指數（MSCI Taiwan Index）"
    pdf = "https://app2.msci.com/eqb/gimi/stdindex/MSCI_{}_STPublicList.pdf"
    mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    groups = {}
    if (d / "results.csv").exists():
        with (d / "results.csv").open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                g = groups.setdefault(r["review"], {"ann": r["announce_date"], "eff": r["effective_date"], "add": [], "del": []})
                if r["action"] in ("add", "del"):
                    g[r["action"]].append([r["code"], names.get(r["code"], "") or r["en_name"], r["en_name"]])
    out = []
    for review, g in sorted(groups.items()):
        y, m = review.split("-")
        out.append([label, g["ann"], g["eff"], "MSCI", None, etfs, g["add"], g["del"],
                    pdf.format(f"{mon[int(m) - 1]}{y[2:]}"), None, "MSCI"])
    if (d / "schedule.csv").exists():
        with (d / "schedule.csv").open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                if r["review"] not in groups:
                    out.append([label, r["announce_date"], r["effective_date"], "MSCI", None, etfs, None, None, None, None, "MSCI"])
    return out


def write_tip(data_dir, root, out_path):
    payload = build_tip(data_dir, root)
    if payload is None:
        return None
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


# ---------------- ETF 買賣超（主動式＋現金申贖的被動式） ----------------
ACTIVE_COLS = ["e", "n", "date", "code", "d", "da", "px", "u", "t"]
# u、t 只有「投信非ETF」列有：u＝當天未公布 ETF 對該股的持股；t＝當天投信買賣超總數（證交所，股）。
# 非ETF 推估值 |d| < 1000 股時 d 記 0（只為了帶 t，網頁會把投信總數顯示出來）


def _units_book(data_dir):
    """{(ETF, 日期): 受益單位數}：summary.csv 優先，沒有就用證交所 ETF 淨值揭露（data/etf/aum/）。"""
    data_dir = Path(data_dir)
    book = {}
    for f in sorted((data_dir / "etf" / "aum").glob("[0-9]*.csv")):
        with f.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                if _num(r.get("units")):
                    book[(r["etf"], r["date"])] = _num(r["units"])
    sp = data_dir / "etf" / "summary.csv"
    if sp.exists():
        with sp.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                if _num(r.get("units")):
                    book[(r["etf"], r["date"])] = _num(r["units"])
    return book


def inkind_etfs(root):
    """config/etf_inkind.csv：實物申贖的 ETF（申購買回直接收付股票，持股增減不是市場上的買賣，排除）。"""
    p = Path(root) / "config" / "etf_inkind.csv"
    if not p.exists():
        return set()
    with p.open(encoding="utf-8-sig") as fp:
        return {r["etf"].strip() for r in csv.DictReader(fp) if (r.get("etf") or "").strip()}


def build_active(data_dir, max_n=20, exclude=(), fund=True):
    """每檔主動式 ETF、以及現金申贖的被動式 ETF（exclude 列的實物申贖除外）最近 max_n 次持股變化（台股）→ 網頁 JSON。
    d：原始股數增減；da：扣除申購贖回後的增減 = 本次股數 − 前次股數 × (本次單位數 ÷ 前次單位數)，單位數缺漏時為 null。
    n：該 ETF 由新到舊第幾次變化（0 = 最新一次），網頁用來取「近 N 次」。"""
    data_dir = Path(data_dir)
    etf_dir = data_dir / "etf"
    with (etf_dir / "etf_list.csv").open(encoding="utf-8") as fp:
        actives = [r for r in csv.DictReader(fp) if r["kind"] in ("active", "passive") and r["etf"] not in exclude]
    prices, units = PriceBook(data_dir), _units_book(data_dir)
    first = None
    tw = re.compile(r"^\d{4,6}[A-Z]?$")
    etfs, rows, names, days, held = [], [], {}, set(), {}
    for info in actives:
        files = sorted((etf_dir / info["etf"]).glob("[0-9]*.csv"))[-(max_n + 1):]
        if len(files) < 2:
            if files:  # 新上市只有一份持股：還不能算增減，但「投信非ETF」推估要知道它持有什麼
                held[("new", info["etf"])] = [(date_of(files[0]), read_holdings(files[0]))]
            continue
        e = len(etfs)
        snaps = [(date_of(f), read_holdings(f)) for f in files]
        held[len(etfs)] = snaps
        etfs.append({"code": info["etf"], "name": info["name"], "issuer": info["issuer_name"],
                     "kind": info["kind"], "date": date_of(files[-1]), "n": len(files) - 1, "dates": [d for d, _ in snaps]})
        first = min(first or snaps[0][0], snaps[0][0])
        for k in range(1, len(snaps)):
            (d0, h0), (d1, h1) = snaps[k - 1], snaps[k]
            u0, u1 = units.get((info["etf"], d0)), units.get((info["etf"], d1))
            ratio = (u1 / u0) if u0 and u1 else None
            px = prices.get(d1)
            n = len(snaps) - 1 - k
            days.add(d1)
            for c in set(h0) | set(h1):
                if not tw.match(c):
                    continue
                a, b = (h0.get(c) or {}).get("sh"), (h1.get(c) or {}).get("sh")
                if (c in h0 and a is None) or (c in h1 and b is None):
                    continue
                a, b = a or 0, b or 0
                d = b - a
                da = (b - a * ratio) if ratio is not None else None
                if d == 0 and (da is None or abs(da) < 1):
                    continue
                names[c] = (h1.get(c) or h0.get(c))["name"]
                rows.append([e, n, d1, c, round(d), None if da is None else round(da), px.get(c) or prices.get(d0).get(c)])
    if days and fund:
        _add_fund(data_dir, etfs, rows, names, held, prices, max(days), max_n)
        if etfs[-1]["kind"] == "fund":
            first = min(first, etfs[-1]["dates"][0])
    vdays, vol, dt = active_volumes(data_dir, names, first, max(days) if days else None)
    return {"etfs": etfs, "names": names, "cols": ACTIVE_COLS, "rows": rows, "latest": max(days) if days else None,
            "days": vdays, "vol": vol, "dt": dt, "dt_days": [d for d, ok in zip(vdays, dt.pop("_ok", [])) if ok],
            "inkind": sorted(exclude), "tr": intraday_excess(data_dir, names)}


INTRADAY_TIMES = ["10:00", "10:30", "11:00", "11:30", "12:00", "12:30", "13:00"]


def intraday_excess(data_dir, codes, n=5):
    """fetch_etf_intraday.py 的時點價格 → 各時點到收盤「個股漲跌 − 加權指數漲跌」（%）。
    回傳 {"times": [...], "days": {日期: {"idx": [指數各時點到收盤 %], "s": {代號: [超額 %，缺為 null]}}}}，只留最近 n 天。"""
    d = Path(data_dir) / "etf" / "intraday"
    out = {"times": INTRADAY_TIMES, "days": {}}
    cols = ["p" + t.replace(":", "") for t in INTRADAY_TIMES]
    for f in sorted(d.glob("[0-9]*.csv"))[-n:]:
        with f.open(encoding="utf-8") as fp:
            rows = {r["code"]: r for r in csv.DictReader(fp)}
        ix = rows.get("TAIEX")
        if not ix or not _num(ix.get("close")):
            continue
        ic = _num(ix["close"])
        iret = [(ic / _num(ix[c]) - 1) * 100 if _num(ix.get(c)) else None for c in cols]
        s = {}
        for code, r in rows.items():
            close = _num(r.get("close"))
            if code == "TAIEX" or code not in codes or not close:
                continue
            v = [None if not _num(r.get(c)) or ir is None else round((close / _num(r[c]) - 1) * 100 - ir, 2)
                 for c, ir in zip(cols, iret)]
            if any(x is not None for x in v):
                s[code] = v
        day = f"{f.stem[:4]}-{f.stem[4:6]}-{f.stem[6:8]}"
        out["days"][day] = {"idx": [None if x is None else round(x, 2) for x in iret], "s": s}
    return out


FUND_CODE = "非ETF"


def _chips_days(data_dir, until, n):
    """data/chips 最近 n 個 ≤ until 的交易日（有法人買賣超檔的日子）。"""
    hi = until.replace("-", "") + ".csv"
    fs = sorted((f for f in (Path(data_dir) / "chips").glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv") if f.name <= hi),
                key=lambda f: f.name)
    return fs[-(n + 1):]


def _add_fund(data_dir, etfs, rows, names, held, prices, until, max_n):
    """投信非 ETF 部分（Leo：封閉型基金等）＝ 投信買賣超 − 當天各 ETF 持股增減，當成一檔虛擬 ETF 加進 rows。
    只扣「前一交易日 → 當天」一天期的 ETF 增減；ETF 當天沒公布（或跨多天才公布）時，
    它在那天的買賣會混進推估值，把該 ETF 對這檔股票的持股記在 u（股數），網頁標「部分 ETF 未公布」。
    實物申贖 ETF 不扣（申購買回不經市場、不在投信買賣超裡）。"""
    files = _chips_days(data_dir, until, max_n)
    if len(files) < 2:
        return
    tdays = [date_of(f) for f in files]
    prev = dict(zip(tdays[1:], tdays[:-1]))
    one_day = {}  # (e, 日期) → 該 ETF 有乾淨的一天期增減
    for e, snaps in held.items():
        for (d0, _), (d1, _) in zip(snaps, snaps[1:]):
            if prev.get(d1) == d0:
                one_day[(e, d1)] = True
    etf_sum = {}
    for x in rows:
        if one_day.get((x[0], x[2])):
            etf_sum[(x[2], x[3])] = etf_sum.get((x[2], x[3]), 0) + x[4]
    tw = re.compile(r"^[1-9]\d{3}$")
    fe = len(etfs)
    out_days = []
    for f in files[1:]:
        d = date_of(f)
        with f.open(encoding="utf-8") as fp:
            tnet = {r["code"]: (_num(r.get("t_net")), r.get("name") or "") for r in csv.DictReader(fp) if tw.match(r["code"])}
        if not tnet:
            continue
        unk = {}
        for e, snaps in held.items():
            if one_day.get((e, d)) or snaps[0][0] >= d:
                continue
            h = next((h for dd, h in reversed(snaps) if dd <= d), snaps[0][1])
            for c, v in h.items():
                if v.get("sh"):
                    unk[c] = unk.get(c, 0) + v["sh"]
        out_days.append(d)
        px = prices.get(d)
        for c, (t, nm) in tnet.items():
            if t is None:
                continue
            r = t - etf_sum.get((d, c), 0)
            if abs(r) < 1000:
                if not t:
                    continue
                r = 0
            names.setdefault(c, nm or c)
            rows.append([fe, d, d, c, round(r), round(r), px.get(c), round(unk.get(c, 0)), round(t)])
    if not out_days:
        return
    order = {d: len(out_days) - 1 - i for i, d in enumerate(out_days)}
    for x in rows[::-1]:
        if x[0] != fe:
            break
        x[1] = order[x[1]]
    etfs.append({"code": FUND_CODE, "name": "投信非ETF（封閉型等）", "issuer": "投信", "kind": "fund",
                 "date": out_days[-1], "n": len(out_days), "dates": [prev[out_days[0]]] + out_days})


def active_volumes(data_dir, codes, after, until):
    """每日行情檔的成交股數：交易日 after < 日期 ≤ until，只取 codes 裡的股票。
    回傳 (交易日清單, {代號: [每日成交股數，對齊交易日清單；查無為 0]}, {代號: [每日現股當沖股數]})。
    當沖股數取自 data/chips（fetch_chips.py，交易所 T+2 定案）；dt["_ok"] 標記哪幾天有當沖資料。
    網頁用來算「買超佔成交量」：各 ETF 一段公布期間 (前次, 本次] 的增減 ÷ 同期間該股成交量（可扣除當沖）。"""
    if not after or not until:
        return [], {}, {}
    lo, hi = after.replace("-", "") + ".csv", until.replace("-", "") + ".csv"
    files = sorted((f for f in Path(data_dir).glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv") if lo < f.name <= hi),
                   key=lambda f: f.name)
    days, vol, dt, ok = [], {c: [] for c in codes}, {c: [] for c in codes}, []
    for f in files:
        with f.open(encoding="utf-8") as fp:
            v = {r["code"]: int(float(r["volume"])) for r in csv.DictReader(fp) if r["code"] in vol and r.get("volume")}
        cf = Path(data_dir) / "chips" / f.parent.name / f.name
        t = {}
        if cf.exists():
            with cf.open(encoding="utf-8") as fp:
                t = {r["code"]: int(float(r["dt_vol"])) for r in csv.DictReader(fp) if r["code"] in vol and r.get("dt_vol")}
        days.append(date_of(f))
        ok.append(bool(t))
        for c in vol:
            vol[c].append(v.get(c, 0))
            dt[c].append(min(t.get(c, 0), v.get(c, 0)))
    keep = [c for c, xs in vol.items() if any(xs)]
    out_dt = {c: dt[c] for c in keep if any(dt[c])}
    out_dt["_ok"] = ok
    return days, {c: vol[c] for c in keep}, out_dt


def write_active(data_dir, out_path, root=None):
    payload = build_active(data_dir, exclude=inkind_etfs(root or Path(data_dir).parent))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


# ---------------- 主動式 ETF 主動調倉偵測 ----------------
# 申購贖回只會讓每檔持股「同比例」放大縮小；經理人主動調倉則是有的加、有的減，還有新增／剔除。
# 判定：先用受益單位數變化（沒有就用續抱股股數比例的中位數）當作申贖造成的比例 r，
#   每檔續抱股偏離 x = 本次股數 ÷ (前次股數 × r) − 1，
#   加碼側 = Σ 前次權重 × x（x > 0）＋ 新增股權重；減碼側 = Σ 前次權重 × |x|（x < 0）＋ 剔除股權重；
#   雙向換手 = min(加碼側, 減碼側)（% 基金規模）。
# 只有一邊動（申購的錢還沒買完、贖回只賣一部分）不會讓兩邊都大，所以不會誤判。
# 回測（2025/05～2026/11 全部主動式 ETF、約 5,600 次持股公布）：≥ 10% 約 45 次，幾乎都是
# 00984A 每月初、00993A 雙週的換股，以及 00404A／00980A 的大換股；5～10% 是較小的調整。
SHIFT_BIG, SHIFT_MID, SHIFT_MOVE = 10.0, 5.0, 0.02
# 分段換股：連續每次公布雙向換手都 ≥ 2%（最多 5 次）就合起來算；回測 00982A 2025/11/18–20 三天各 < 10%、合計 29%。
SHIFT_RUN, SHIFT_RUN_MAX, SHIFT_RUN_GAIN = 2.0, 5, 2.0


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2) if n else None


def shift_score(h0, h1, units_ratio=None, tw_only=True):
    """兩份持股（read_holdings 的 dict）→ 調倉指標 dict；可比較的續抱股不足 5 檔（如未公布股數）回傳 None。"""
    tw = re.compile(r"^\d{4,6}[A-Z]?$")
    keep = lambda c: not tw_only or tw.match(c)
    both = [c for c in h0 if c in h1 and keep(c) and h0[c]["sh"] and h1[c]["sh"]]
    if len(both) < 5:
        return None
    r, src = (units_ratio, "units") if units_ratio else (_median([h1[c]["sh"] / h0[c]["sh"] for c in both]), "median")
    buy = sell = 0.0
    moves = []
    for c in both:
        x = h1[c]["sh"] / (h0[c]["sh"] * r) - 1
        w = h0[c]["w"] or 0
        if x > 0:
            buy += w * x
        else:
            sell += -w * x
        if abs(x) > SHIFT_MOVE:
            moves.append((c, h1[c]["name"], round(x * 100, 1), h0[c]["w"], h1[c]["w"]))
    adds = [(c, h1[c]["name"], h1[c]["w"]) for c in h1 if c not in h0 and keep(c) and (h1[c]["w"] or h1[c]["sh"])]
    drops = [(c, h0[c]["name"], h0[c]["w"]) for c in h0 if c not in h1 and keep(c)]
    buy += sum(w or 0 for _, _, w in adds)
    sell += sum(w or 0 for _, _, w in drops)
    score = min(buy, sell)
    return {"score": round(score, 1), "buy": round(buy, 1), "sell": round(sell, 1), "ratio": round(r, 4), "src": src,
            "cont": len(both), "up": sum(1 for m in moves if m[2] > 0), "dn": sum(1 for m in moves if m[2] < 0),
            "two": bool((adds or any(m[2] > 0 for m in moves)) and (drops or any(m[2] < 0 for m in moves))),
            "adds": sorted(adds, key=lambda a: -(a[2] or 0)), "drops": sorted(drops, key=lambda a: -(a[2] or 0)),
            "moves": sorted(moves, key=lambda m: -abs(m[2] * (m[3] or 0)))}


def _shift_runs(dates, steps, pair_score):
    """把「連續幾天都在調倉」合併成一次事件：有些 ETF（如 00982A、00985A、00993A）會把一次換股分 2～4 天做，
    每天的雙向換手都不到門檻，合起來才看得出來。
    dates[i] 是第 i 份持股日期，steps[i] 是第 i−1 → i 份的 shift_score（steps[0] 為 None），
    pair_score(i, j) 算第 i 份 → 第 j 份的分數。連續每天 ≥ SHIFT_RUN 的公布（最多 SHIFT_RUN_MAX 次）算一段，
    整段的分數 ≥ SHIFT_MID 且比段內單日最高多 SHIFT_RUN_GAIN 以上才合併。回傳 [(起 i, 迄 j, 分數 dict)]。"""
    runs, i, n = [], 1, len(steps)
    while i < n:
        if not (steps[i] and steps[i]["score"] >= SHIFT_RUN):
            i += 1
            continue
        j = i
        while j + 1 < n and steps[j + 1] and steps[j + 1]["score"] >= SHIFT_RUN and j + 1 - i < SHIFT_RUN_MAX:
            j += 1
        if j > i:
            m = pair_score(i - 1, j)
            top = max(steps[k]["score"] for k in range(i, j + 1))
            if m and m["score"] >= SHIFT_MID and m["score"] >= top + SHIFT_RUN_GAIN:
                m["days"] = j - i + 1
                m["parts"] = [[dates[k], steps[k]["score"]] for k in range(i, j + 1)]
                runs.append((i, j, m))
        i = j + 1
    return runs


def etf_shift_steps(code, files, units):
    """一檔 ETF 的持股檔（已排序）→ (日期, 單日分數, 兩份比較函式)。"""
    hs = [(date_of(f), read_holdings(f)) for f in files]

    def pair(i, j):
        u0, u1 = units.get((code, hs[i][0])), units.get((code, hs[j][0]))
        return shift_score(hs[i][1], hs[j][1], (u1 / u0) if u0 and u1 else None)
    dates = [d for d, _ in hs]
    return dates, [None] + [pair(k - 1, k) for k in range(1, len(hs))], pair


def latest_shift(code, files, units, back=SHIFT_RUN_MAX + 1):
    """最新一次公布的調倉分數；若最近幾天是分段換股，回傳合併後的分數（帶 days、parts）。"""
    files = files[-(back + 1):]
    if len(files) < 2:
        return None
    dates, steps, pair = etf_shift_steps(code, files, units)
    runs = _shift_runs(dates, steps, pair)
    if runs and runs[-1][1] == len(steps) - 1:
        return runs[-1][2]
    return steps[-1]


def build_shift(data_dir, min_score=SHIFT_MID, max_moves=16, two_days=92):
    """每檔主動式 ETF 全部歷史持股逐次比較：雙向換手 ≥ min_score 的列為事件，另附每檔最新一次的分數。
    Leo 2026-11-20：同一次公布「有加碼也有減碼」（扣除申贖後偏離 > 2% 或新增／剔除，two=True）就要提醒、不設門檻，
    所以最近 two_days 天內這種都列入事件；更早的只留 ≥ min_score（控制檔案大小）。
    分幾天做完的換股（見 _shift_runs）合併成一筆事件（days > 1，prev 是開始換股前那份持股），段內的單日事件不另列。"""
    data_dir = Path(data_dir)
    etf_dir = data_dir / "etf"
    with (etf_dir / "etf_list.csv").open(encoding="utf-8") as fp:
        actives = [r for r in csv.DictReader(fp) if r["kind"] == "active"]
    units = _units_book(data_dir)
    events, etfs = [], []
    for info in actives:
        code = info["etf"]
        files = sorted((etf_dir / code).glob("[0-9]*.csv"))
        if len(files) < 2:
            continue
        dates, steps, pair = etf_shift_steps(code, files, units)
        runs = _shift_runs(dates, steps, pair)
        in_run = {k for i, j, _ in runs for k in range(i, j + 1)}
        cut = (date.fromisoformat(dates[-1]) - timedelta(days=two_days)).isoformat()
        keep = lambda k, s: s["score"] >= min_score or (s["two"] and dates[k] >= cut)
        mine = [(k, k, s) for k, s in enumerate(steps) if s is not None and k not in in_run and keep(k, s)]
        mine += [r for r in runs if keep(r[1], r[2])]
        for i, j, s in sorted(mine, key=lambda x: x[1]):
            s["moves"] = s["moves"][:max_moves]  # 只留影響最大（權重 × 偏離）的幾檔，控制檔案大小
            events.append(dict(etf=code, date=dates[j], prev=dates[i - 1], **s))
        n_cmp = sum(1 for s in steps if s is not None)
        if n_cmp:
            last_k = max(k for k, s in enumerate(steps) if s is not None)
            last = next((s for i, j, s in runs if j == last_k), steps[last_k])
            last_i = next((i for i, j, _ in runs if j == last_k), last_k)
            ev_big = [e["date"] for e in events if e["etf"] == code and e["score"] >= SHIFT_BIG]
            etfs.append({"code": code, "name": info["name"], "issuer": info["issuer_name"], "since": dates[0],
                         "n": n_cmp, "big": len(ev_big), "last_big": ev_big[-1] if ev_big else None,
                         "date": dates[last_k], "prev": dates[last_i - 1], "score": last["score"],
                         "days": last.get("days", 1), "two": last["two"]})
    events.sort(key=lambda e: (e["date"], e["score"]), reverse=True)
    return {"big": SHIFT_BIG, "mid": SHIFT_MID, "move": SHIFT_MOVE * 100, "run": SHIFT_RUN, "two_from": (date.fromisoformat(max((e["date"] for e in etfs), default="2000-01-01")) - timedelta(days=two_days)).isoformat(),
            "latest": max((e["date"] for e in etfs), default=None), "etfs": etfs, "events": events}


def write_shift(data_dir, out_path):
    payload = build_shift(data_dir)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


# ---------------- 投信買賣超拆三塊：被動式 ETF／主動式 ETF／非 ETF ----------------
def build_trust_split(data_dir, root=None, days=60):
    """每天投信買賣超金額（億元，股數 × 當天收盤，只算 4 碼個股）拆成
    被動式 ETF（現金申贖）＋主動式 ETF＋非 ETF（＝投信合計 − 兩種 ETF，Leo 指定當成封閉型基金等）。
    ETF 只算「前一交易日 → 當天」一天期的持股增減（同 _add_fund）；當天沒公布或跨多天才公布的 ETF
    記在 miss（代號），它那天的買賣會混進非 ETF。實物申贖 ETF 不算（申購買回不經市場、不在投信買賣超裡）。
    回傳 {日期: [合計, 被動, 主動, 非ETF, [未公布 ETF 代號…]]}。"""
    data_dir = Path(data_dir)
    files = _chips_days(data_dir, "9999-12-31", days)
    if len(files) < 2:
        return {}
    tdays = [date_of(f) for f in files]
    prev = dict(zip(tdays[1:], tdays[:-1]))
    want = set(tdays[1:])
    exclude = inkind_etfs(root or data_dir.parent)
    etf_dir = data_dir / "etf"
    with (etf_dir / "etf_list.csv").open(encoding="utf-8") as fp:
        etfs = [r for r in csv.DictReader(fp) if r["kind"] in ("active", "passive") and r["etf"] not in exclude]
    tw = re.compile(r"^[1-9]\d{3}$")
    prices = PriceBook(data_dir)
    lo = tdays[0].replace("-", "") + ".csv"
    amt = {d: {"passive": 0.0, "active": 0.0} for d in want}
    miss = {d: [] for d in want}
    for info in etfs:
        fs = sorted(f for f in (etf_dir / info["etf"]).glob("[0-9]*.csv"))
        if not fs:
            continue
        k0 = max(0, next((i for i, f in enumerate(fs) if f.name >= lo), len(fs)) - 1)
        fs = fs[k0:]
        dates = [date_of(f) for f in fs]
        clean = set()
        h0 = read_holdings(fs[0])
        for f, d0, d1 in zip(fs[1:], dates, dates[1:]):
            h1 = read_holdings(f)
            if d1 in want and prev.get(d1) == d0:
                clean.add(d1)
                px, s = prices.get(d1), 0.0
                for c in set(h0) | set(h1):
                    if not tw.match(c):
                        continue
                    a, b = (h0.get(c) or {}).get("sh"), (h1.get(c) or {}).get("sh")
                    if (c in h0 and a is None) or (c in h1 and b is None) or not px.get(c):
                        continue
                    s += ((b or 0) - (a or 0)) * px[c]
                amt[d1][info["kind"]] += s
            h0 = h1
        for d in want:
            if d > dates[0] and d not in clean:
                miss[d].append(info["etf"])
    out = {}
    for f in files[1:]:
        d = date_of(f)
        px = prices.get(d)
        tot = 0.0
        with f.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                t = _num(r.get("t_net"))
                if t and tw.match(r["code"]) and px.get(r["code"]):
                    tot += t * px[r["code"]]
        p, a = amt[d]["passive"], amt[d]["active"]
        out[d] = [round(tot / 1e8, 2), round(p / 1e8, 2), round(a / 1e8, 2), round((tot - p - a) / 1e8, 2), sorted(miss[d])]
    return out
