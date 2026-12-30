"""config/supply/*.json（每條供應鏈一個檔）→ 網頁用 data/supply.json（產業分類 → 供應鏈圖分頁）

鏈的檔案格式（手動維護，見 config/supply/leo.json）
  layers   四層：gate 部署閘門／product 終端客戶×產品／sub 子系統零組件／up 上游瓶頸
  sources  {代號: {grade A/B/C, label, date, url 或 memo（法說 memo 的 key）}}
           A＝公司法說、重訊、call memo、自有研究；B＝賣方研究報告；C＝新聞、群組、單一點名
  nodes    {id, layer, title, sub, codes[台股], spec[{text, src}], timeline[{date, text, src}], view（Leo 的判斷）,
            stocks{代號: [{text, src}]}}
  edges    {from, to, type supply/gate/up, grade, src, note}
  updates  [{date, text}]  本版更新

建置時自動補上
  px     {代號: [名稱, 收盤, 今日%, 5 日%]}（還原權息）
  names  {代號: 名稱}  沒有行情的（興櫃等）
  auto   {代號: [{date, memo, text}]}  法說 memo 裡提到鏈關鍵字的句子，且鏈檔還沒引用那份 memo → A 級候選
  tp     {代號: [日期, 券商, 評等, 目標價]}  近 90 天最新一筆外資報告（鉅亨網新聞整理）
"""
import csv
import json
import re
from datetime import date, timedelta
from pathlib import Path

import kline_site
import us_site


def _r(x, n=2):
    return None if x is None else round(x, n)


def _pct(a, b):
    return None if a is None or not b else (a / b - 1) * 100


def load_chains(root):
    out = []
    for p in sorted((Path(root) / "config" / "supply").glob("*.json")):
        out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def chain_codes(ch):
    s = set()
    for n in ch["nodes"]:
        s.update(n.get("codes") or [])
    return s


def memo_hits(data_dir, code, keywords, skip, limit=2):
    """法說 memo 中提到關鍵字的條列（最新的 memo 先）。"""
    d = Path(data_dir) / "conf" / "memo"
    out = []
    for p in sorted(d.glob(f"{code}2*.md"), reverse=True):
        if p.stem in skip:
            continue
        txt = p.read_text(encoding="utf-8")
        m = re.search(r"^date:\s*(\S+)", txt, re.M)
        for line in txt.splitlines():
            t = line.strip()
            if not t.startswith("-") or not any(k.lower() in t.lower() for k in keywords):
                continue
            t = re.sub(r"\*\*|^-\s*", "", t)
            out.append({"date": m.group(1) if m else "", "memo": p.stem, "text": t})
            if len(out) >= limit:
                return out
    return out


def latest_tp(data_dir, codes, today):
    out, cut = {}, (today - timedelta(days=90)).isoformat()
    for p in sorted((Path(data_dir) / "analyst").glob("reports_*.csv")):
        with p.open(encoding="utf-8") as fp:
            for r in csv.DictReader(fp):
                c = r["code"]
                if c not in codes or r["date"] < cut or not (r["target"] or r["rating"]):
                    continue
                if c not in out or r["date"] >= out[c][0]:
                    out[c] = [r["date"], r["broker"], r["rating"], float(r["target"]) if r["target"] else None]
    return out


def build(root, data_dir, prices, today):
    chains = load_chains(root)
    if not chains:
        return None
    rows, _days = prices
    events = kline_site.load_events(data_dir)
    codes, auto = set(), {}
    for ch in chains:
        cs = chain_codes(ch)
        codes |= cs
        used = {s.get("memo") for s in ch["sources"].values() if s.get("memo")}
        for c in sorted(cs):
            h = memo_hits(data_dir, c, ch.get("keywords") or [], used)
            if h:
                auto[c] = h
    px = {}
    for c in sorted(codes):
        s = rows.get(c)
        if not s or not s["rows"]:
            continue
        ser = us_site.tw_series(s["rows"], events.get(c))
        ds = sorted(ser)
        cl = lambda k: ser[ds[-1 - k]][1] if len(ds) > k else None  # noqa: E731
        px[c] = [s["name"], s["rows"][-1][4], _r(_pct(cl(0), cl(1))), _r(_pct(cl(0), cl(5)))]
    names = {}
    off = Path(data_dir) / "industry" / "official.csv"
    if off.exists():
        with off.open(encoding="utf-8") as fp:
            names = {r["code"]: r["name"] for r in csv.DictReader(fp) if r["code"] in codes}
    last = max((s["rows"][-1][0] for s in rows.values() if s["rows"]), default=None)
    return {"date": us_site.iso(last) if last else None, "chains": chains, "px": px, "auto": auto,
            "names": {c: names[c] for c in sorted(codes - set(px)) if c in names}, "tp": latest_tp(data_dir, codes, today)}


def write_supply(data_dir, root, out_path, prices=None, today=None):
    data_dir = Path(data_dir)
    if prices is None:
        prices = kline_site.load_prices(data_dir)
    today = date.fromisoformat(today) if isinstance(today, str) else (today or date.today())
    payload = build(root, data_dir, prices, today)
    if payload is None:
        return None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


if __name__ == "__main__":
    import sys
    root = Path(__file__).resolve().parent.parent
    p = write_supply(root / "data", root, sys.argv[1] if len(sys.argv) > 1 else root / "_site" / "data" / "supply.json")
    if p:
        print(p["date"], [c["id"] for c in p["chains"]], "px", len(p["px"]), "auto", {k: len(v) for k, v in p["auto"].items()},
              "tp", len(p["tp"]))
