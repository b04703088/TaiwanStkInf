"""收盤利差頁（closegap.html）用的 JSON。

利差＝收盤競價價 ÷ 13:25 前最後一筆成交價 − 1（data/closegap/，由 fetch_close_spread.py 從 FinMind 整天逐筆算）。
跟盤中偵測 App「尾盤利差」分頁同一個定義，這裡是盤後的全市場版本，加上隔天怎麼收斂。

  data/closegap.json
    days   最近 DAYS 個有資料的交易日（YYYYMMDD）
    cols   rows 的欄位
    rows   {日期: [[...], ...]}  只放 |利差| ≥ 1% 的股票／ETF
             gap      利差 %
             auc      收盤競價量（張）；auc_pct 佔當天成交量 %
             delay    1＝延緩收盤（競價成交時間晚於 13:30:30）
             etf      ETF 當天持股增減合計（張；主動＋現金申贖被動 ETF，實物申贖除外；ETF 還沒公布是 null）
             liq      當天以前近 5 日均成交值（億）
             o/o5/o30/c  隔天開盤第一筆、09:05、09:30、收盤 相對今天收盤 %；hi/lo 隔天 09:30 前最高／最低 %
             back     隔天開盤回吐利差幾成（%，100＝開回 13:25 前價；負的＝繼續往利差方向開）
    stats  歷史統計，依 方向×利差級距×ETF 推×流動性×股票/ETF 分格，網頁照篩選加總
             格式 [dir, gb, eb, lb, kind, n, Σo, Σo30, Σc, 反向賺o, 反向賺o30, 反向賺c, Σback]
    gb     利差級距（下限 %）
    lb     流動性級距（億）
    from/to 統計期間
"""
import csv
import json
import re
from pathlib import Path

DAYS = 20
GB = [1, 1.5, 3, 5]           # |利差| 級距下限 %
LB = [0, 1, 5, 20]            # 近 5 日均成交值級距（億）
ETF_PUSH = 0.3                # ETF 同方向買（賣）超 ≥ 收盤競價量 30% 算「ETF 推的」
COLS = ["code", "name", "pre", "pre_t", "close", "gap", "auc", "auc_pct", "delay", "etf", "liq",
        "o", "o5", "o30", "hi", "lo", "c", "back"]


def _f(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def daily(data_dir):
    """{YYYYMMDD: {code: (name, close, volume 股, value 元)}}（只讀需要的年份）。"""
    out = {}
    for f in sorted(Path(data_dir).glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv")):
        if not re.fullmatch(r"\d{8}", f.stem):
            continue
        out[f.stem] = f
    return out


def _read_day(f):
    m = {}
    with f.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            m[r["code"]] = (r["name"], _f(r["close"]), _f(r["volume"]) or 0, _f(r["value"]) or 0)
    return m


def etf_flows(data_dir, root, n_days, tdays=None):
    """{(YYYYMMDD, code): ETF 持股增減合計（股）}。

    只算「前一份持股＝前一交易日」的一天期增減（同 ETF 買賣超頁「投信非ETF」、盤後重點）。
    ETF 漏了幾天才又公布（例：國泰官網擋 12/11～12/15）時，那段跨多天的增減不能全算在公布那一天，略過。"""
    import etf_site
    p = etf_site.build_active(Path(data_dir), max_n=n_days + 5, exclude=etf_site.inkind_etfs(root), fund=False)
    tdays = sorted(tdays if tdays is not None else daily(data_dir))
    prev = {d: tdays[i - 1] for i, d in enumerate(tdays) if i}
    one_day = set()   # (ETF 索引, YYYYMMDD)
    for i, e in enumerate(p["etfs"]):
        ds = [d.replace("-", "") for d in e["dates"]]
        one_day |= {(i, d1) for d0, d1 in zip(ds, ds[1:]) if prev.get(d1) == d0}
    out = {}
    for r in p["rows"]:
        d = r[2].replace("-", "")
        if (r[0], d) not in one_day:
            continue
        k = (d, r[3])
        out[k] = out.get(k, 0) + r[4]
    return out, {d for _, d in one_day}


def _bucket(v, cuts):
    k = 0
    for i, c in enumerate(cuts):
        if v >= c:
            k = i
    return k


def build(data_dir, root=None):
    data_dir = Path(data_dir)
    root = Path(root) if root else data_dir.parent
    files = sorted((data_dir / "closegap").glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"))
    if not files:
        return None
    dfiles = daily(data_dir)
    tdays = sorted(dfiles)
    cg_days = [f.stem for f in files]
    first = cg_days[0]
    need = [d for d in tdays if d >= first]
    # 近 5 日均成交值要往前多讀 5 天
    i0 = max(0, tdays.index(need[0]) - 5) if need else 0
    px = {d: _read_day(dfiles[d]) for d in tdays[i0:]}
    nxt = {d: tdays[i + 1] for i, d in enumerate(tdays[:-1])}
    try:
        flows, etf_days = etf_flows(data_dir, root, len(cg_days), tdays)
    except Exception as e:  # noqa: BLE001
        print("closegap: ETF 持股增減算不出來", repr(e))
        flows, etf_days = {}, set()

    def liq(d, code):
        i = tdays.index(d)
        vs = [px[x].get(code, (0, 0, 0, 0))[3] for x in tdays[max(i0, i - 5):i] if x in px]
        return sum(vs) / len(vs) / 1e8 if vs else None

    def pct(a, b):
        return None if a is None or not b else round((a / b - 1) * 100, 2)

    rows, stats = {}, {}
    recent = set(cg_days[-DAYS:])
    for f in files:
        d = f.stem
        today, nd = px.get(d, {}), nxt.get(d)
        tomo = px.get(nd, {}) if nd else {}
        out = []
        with f.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                code = r["code"]
                pre, close, gap = _f(r["pre"]), _f(r["close"]), _f(r["gap"])
                if not pre or not close or gap is None or (r.get("auc_t") or "") > "13:40":
                    continue  # 13:40 後才成交的不是收盤競價（少數怪資料）
                if code not in today:
                    continue  # 興櫃（逐筆檔裡有，不是收盤競價）
                name, _, vol, _ = today[code]
                auc = int(_f(r["auc_lots"]) or 0)
                e = flows.get((d, code))
                etf = round(e / 1000) if e is not None else (0 if d in etf_days else None)
                no = _f(r.get("n_open"))
                back = None if no is None or close == pre else round((close - no) / (close - pre) * 100)
                row = [code, name, pre, r["pre_t"], close, round(gap, 2), auc,
                       round(auc * 1000 / vol * 100, 1) if vol else None,
                       1 if (r.get("auc_t") or "") > "13:30:30" else 0, etf, None,
                       pct(no, close), pct(_f(r.get("n_0905")), close), pct(_f(r.get("n_0930")), close),
                       pct(_f(r.get("n_hi30")), close), pct(_f(r.get("n_lo30")), close),
                       pct((tomo.get(code) or (0, None))[1], close), back]
                lq = liq(d, code)
                row[10] = None if lq is None else round(lq, 2)
                if d in recent:
                    out.append(row)
                # 歷史統計：隔天有開盤價的才算
                if row[11] is None:
                    continue
                sg = 1 if gap > 0 else -1
                push = etf is not None and auc and etf * sg >= auc * ETF_PUSH
                key = (0 if sg > 0 else 1, _bucket(abs(gap), GB), 1 if push else 0, _bucket(lq or 0, LB),
                       1 if code.startswith("00") else 0)
                s = stats.setdefault(key, [0, 0.0, 0.0, 0.0, 0, 0, 0, 0.0])
                o, o30, c = row[11], row[13], row[16]
                s[0] += 1
                s[1] += o
                s[2] += o30 if o30 is not None else o
                s[3] += c if c is not None else o
                s[4] += o * sg < 0
                s[5] += (o30 if o30 is not None else o) * sg < 0
                s[6] += (c if c is not None else o) * sg < 0
                s[7] += back or 0
        if d in recent:
            rows[d] = out
    days = [d for d in cg_days if d in recent]
    return {"days": days, "cols": COLS, "rows": rows, "gb": GB, "lb": LB, "etf_push": ETF_PUSH,
            "from": cg_days[0], "to": cg_days[-1],
            "stats": [list(k) + [v[0]] + [round(x, 2) for x in v[1:4]] + v[4:7] + [round(v[7])] for k, v in sorted(stats.items())]}


def write(data_dir, out_path, root=None):
    p = build(data_dir, root)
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
    p = build(root / "data", root)
    print(json.dumps({k: (v if k not in ("rows",) else {d: len(x) for d, x in v.items()}) for k, v in (p or {}).items() if k != "stats"}, ensure_ascii=False)[:2000])
    print("stats cells", len((p or {}).get("stats", [])))
