"""法說會資料 → 產業神經網絡圖（site/net.html 用的 data/supply_net.json）

做法（全自動，每天建置時重算）
  1. 每家公司取最新一份法說 memo（data/conf/memo）與簡報全文（data/conf/text）。
  2. 主題、客戶用 config/supply_net.json 的關鍵字比對：
     - memo 條列有提到 → 強連結（2），附那一句當證據；
     - memo 沒提、但簡報全文提到 ≥3 次 → 弱連結（1），附全文第一個出現處前後的字。
  3. memo 裡點名的其他台股（名稱 ≥3 字，避免誤判）→ 公司對公司連結。

輸出 {date, groups[{id,title,themes[{id,title}]}], cust[名稱], cos{代號:[名稱, 法說日, tone, headline, memo key, 收盤, 今日%, 5日%]},
      links[[代號, 節點 id, 強度, 證據]]}   節點 id：主題 id，或 "c:客戶名"，或 "s:代號"
"""
import csv
import json
import re
from pathlib import Path

import kline_site
import us_site

ASCII = re.compile(r"[A-Za-z0-9 .\-+/]+")


def _pat(k):
    if ASCII.fullmatch(k):
        return re.compile(r"(?<![A-Za-z0-9])" + re.escape(k.strip()) + r"(?![A-Za-z0-9])")
    return re.compile(re.escape(k))


def _clean(t):
    return re.sub(r"\*\*|^[-\s]+", "", t).strip()


def _snip(text, m, w=46):
    a, b = max(0, m.start() - w), min(len(text), m.end() + w)
    s = re.sub(r"\s+", " ", text[a:b]).strip()
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def load_cfg(root):
    cfg = json.loads((Path(root) / "config" / "supply_net.json").read_text(encoding="utf-8"))
    nodes = []
    for g in cfg["groups"]:
        for t in g["themes"]:
            nodes.append((t["id"], [_pat(k) for k in t["kw"]]))
    for name, kws in cfg["customers"]:
        nodes.append(("c:" + name, [_pat(k) for k in kws]))
    return cfg, nodes


def latest_memos(data_dir):
    """{代號: (key, header dict, body)} 每家最新一份。"""
    out = {}
    for p in sorted((Path(data_dir) / "conf" / "memo").glob("*.md")):
        txt = p.read_text(encoding="utf-8")
        m = re.match(r"---\n(.*?)\n---\n(.*)", txt, re.S)
        if not m:
            continue
        hd = dict(re.findall(r"^(\w+):\s*(.*)$", m.group(1), re.M))
        code = hd.get("code") or p.stem[:4]
        if code not in out or hd.get("date", "") >= out[code][1].get("date", ""):
            out[code] = (p.stem, hd, m.group(2))
    return out


def link_one(nodes, body, full):
    """回傳 {節點: (強度, 證據)}"""
    lines = [_clean(x) for x in body.splitlines() if x.strip().startswith("-")]
    res = {}
    for nid, pats in nodes:
        ev = next((ln for ln in lines if any(p.search(ln) for p in pats)), None)
        if ev:
            res[nid] = (2, ev)
            continue
        if not full:
            continue
        ms = [m for p in pats for m in p.finditer(full)]
        if len(ms) >= 3:
            m = min(ms, key=lambda x: x.start())
            res[nid] = (1, _snip(full, m))
    return res


def build(root, data_dir, prices):
    cfg, nodes = load_cfg(root)
    memos = latest_memos(data_dir)
    names = {}
    off = Path(data_dir) / "industry" / "official.csv"
    if off.exists():
        with off.open(encoding="utf-8") as fp:
            names = {r["code"]: r["name"] for r in csv.DictReader(fp)}
    rows, _ = prices
    events = kline_site.load_events(data_dir)
    # 用來找 memo 點名的其他公司（名稱 ≥3 字、不含 -KY 等尾巴差異）
    by_name = {}
    for c, n in names.items():
        base = re.sub(r"[-*].*$", "", n)
        if len(base) >= 3:
            by_name[base] = c
    name_re = re.compile("|".join(sorted(map(re.escape, by_name), key=len, reverse=True))) if by_name else None
    cos, links = {}, []
    for code, (key, hd, body) in sorted(memos.items()):
        tp = Path(data_dir) / "conf" / "text" / f"{key}.txt"
        full = tp.read_text(encoding="utf-8", errors="ignore") if tp.exists() else ""
        for nid, (s, ev) in link_one(nodes, body, full).items():
            links.append([code, nid, s, ev])
        if name_re:
            seen = set()
            for ln in body.splitlines():
                if not ln.strip().startswith("-"):
                    continue
                for m in name_re.finditer(ln):
                    c2 = by_name[m.group(0)]
                    if c2 != code and c2 not in seen:
                        seen.add(c2)
                        links.append([code, "s:" + c2, 2, _clean(ln)])
        px = [None, None, None]
        s = rows.get(code)
        if s and s["rows"]:
            ser = us_site.tw_series(s["rows"], events.get(code))
            ds = sorted(ser)
            cl = lambda k: ser[ds[-1 - k]][1] if len(ds) > k else None  # noqa: E731
            pct = lambda a, b: None if a is None or not b else round((a / b - 1) * 100, 2)  # noqa: E731
            px = [s["rows"][-1][4], pct(cl(0), cl(1)), pct(cl(0), cl(5))]
        cos[code] = [hd.get("name") or names.get(code, code), hd.get("date", ""), hd.get("tone", ""), hd.get("headline", ""), key] + px
    # 被點名但自己沒有 memo 的公司也要有名字
    for _c, nid, _s, _e in links:
        if nid.startswith("s:") and nid[2:] not in cos:
            cos[nid[2:]] = [names.get(nid[2:], nid[2:]), "", "", "", ""] + [None, None, None]
    last = max((s["rows"][-1][0] for s in rows.values() if s["rows"]), default=None)
    return {"date": us_site.iso(last) if last else None,
            "groups": [{"id": g["id"], "title": g["title"], "themes": [{"id": t["id"], "title": t["title"]} for t in g["themes"]]}
                       for g in cfg["groups"]],
            "cust": [n for n, _ in cfg["customers"]], "cos": cos, "links": links}


def write_net(data_dir, root, out_path, prices=None):
    data_dir = Path(data_dir)
    if prices is None:
        prices = kline_site.load_prices(data_dir)
    payload = build(root, data_dir, prices)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return payload


if __name__ == "__main__":
    import sys
    from collections import Counter
    root = Path(__file__).resolve().parent.parent
    p = write_net(root / "data", root, sys.argv[1] if len(sys.argv) > 1 else root / "_site" / "data" / "supply_net.json")
    c = Counter((l[1], l[2]) for l in p["links"])
    print(p["date"], "公司", len(p["cos"]), "連結", len(p["links"]))
    print(Counter(l[2] for l in p["links"]), Counter(l[1] for l in p["links"] if l[1].startswith("s:")).most_common(10))
