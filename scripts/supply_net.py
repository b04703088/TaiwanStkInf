"""法說會＋年報整理 → 產業神經網絡圖（site/net.html 用的 data/supply_net.json）

v2（2026-12-31）起另外吃 config/company/*.json（逐家讀年報整理）：族群標籤、營收占比、具名客戶／供應商，
並附上類似股票（scripts/peers.py）。版本說明在 config/supply_net.json 的 version。

做法（全自動，每天建置時重算）
  1. 每家公司取最新一份法說 memo（data/conf/memo）與簡報全文（data/conf/text）。
  2. 主題、客戶用 config/supply_net.json 的關鍵字比對：
     - memo 條列有提到 → 強連結（2），附那一句當證據；
     - memo 沒提、但簡報全文提到 ≥3 次 → 弱連結（1），附全文第一個出現處前後的字。
  3. memo 裡點名的其他台股（名稱 ≥3 字，避免誤判）→ 公司對公司連結。

輸出 {date, version, stats, groups[{id,title,themes[{id,title}]}], cust[名稱],
      cos{代號:[名稱, 法說日, tone, headline, memo key, 收盤, 今日%, 5日%]},
      yr{代號:{biz, chain, top[最大客戶名, %], n10 客戶數}}  年報整理摘要
      peers{代號:{tier, gm, opex, peers[[代號, 重疊度]]}}
      links[[代號, 節點 id, 強度, 證據, 來源, 占比]]}
        節點 id：主題 id／"c:國外客戶"／"s:代號"（法說點名、年報具名客戶或供應商）
        來源："m:<memo key>" 法說 memo、"t:<memo key>" 簡報全文、"y:<頁碼>" 年報原文、"yi:<頁碼>" 年報推論、
              "yc:<頁碼>" 年報客戶、"ys:<頁碼>" 年報供應商；占比＝年報營收占比（純度）或客戶／供應商占比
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


CODE_NAME = re.compile(r"^(客戶|廠商|供應商|公司|甲|乙|丙|丁|戊|[A-Z]\s*(公司|客戶)|其他|無單一|前十|合計)")


def load_companies(root):
    out = {}
    for p in sorted((Path(root) / "config" / "company").glob("[0-9]*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if d.get("code"):
            out[d["code"]] = d
    return out


def _page(src):
    return (src or "").strip()


def year_links(nodes, d, by_name_all, code):
    """一家年報整理 → 連線。主題：標籤（原文／推論）或營收占比品項比對到主題關鍵字；客戶、供應商：具名才連。"""
    out = {}
    pats = dict(nodes)
    tags = d.get("tags") or []
    mix = d.get("revenue_mix") or []
    for nid, ps in nodes:
        if nid.startswith("c:"):
            continue
        pct, items = 0.0, []
        pers = [m.get("period") or "" for m in mix if m.get("pct") is not None]
        lastp = max(pers) if pers else ""
        for m in mix:
            if (m.get("period") or "") != lastp:  # 只用最新一期，避免兩年度重複加總
                continue
            if m.get("pct") is not None and any(p.search(m.get("item") or "") for p in ps):
                pct += float(m["pct"])
                items.append(m)
        tg = [t for t in tags if any(p.search(t.get("tag") or "") for p in ps)]
        if not tg and not items:
            continue
        orig = [t for t in tg if t.get("basis") == "原文"]
        if orig or items:
            t = orig[0] if orig else None
            ev = ("族群標籤「" + t["tag"] + "」") if t else ""
            if items:
                ev += ("；" if ev else "") + "營收占比：" + "、".join(f"{m['item']} {m['pct']}%" for m in items[:3])
            src = (t or items[0]).get("src", "")
            out[nid] = [2, ev, "y:" + _page(src), round(min(pct, 100), 1) if items else None]
        else:
            t = tg[0]
            out[nid] = [1, "族群標籤「" + t["tag"] + "」（推論：" + (t.get("src") or "") + "）", "yi:", None]
    res = [[code, nid] + v for nid, v in out.items()]
    # 具名客戶、供應商
    for role, key in (("yc", "customers"), ("ys", "suppliers")):
        seen = set()
        for x in d.get(key) or []:
            nm = (x.get("name") or "").strip()
            if not nm or CODE_NAME.match(nm) or len(nm) > 20:
                continue
            pct = x.get("pct")
            lab = ("客戶" if role == "yc" else "供應商") + f"：{nm}" + (f" {pct}%" if pct is not None else "") + (f"（{x['note']}）" if x.get("note") else "")
            hit = None
            if role == "yc":
                for cid, ps in nodes:
                    if cid.startswith("c:") and any(p.search(nm) for p in ps):
                        hit = cid
                        break
            if not hit:
                for base, c2 in by_name_all:
                    if c2 != code and base in nm:
                        hit = "s:" + c2
                        break
            if hit and hit not in seen:
                seen.add(hit)
                res.append([code, hit, 2, lab, role + ":" + _page(x.get("src")), pct])
    return res


def build(root, data_dir, prices):
    import peers as peers_mod
    cfg, nodes = load_cfg(root)
    memos = latest_memos(data_dir)
    comps = load_companies(root)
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
    # 年報客戶／供應商比對用（≥2 字，長的先比）
    by_name_all = sorted(((re.sub(r"[-*].*$", "", n), c) for c, n in names.items() if len(re.sub(r"[-*].*$", "", n)) >= 2),
                         key=lambda x: -len(x[0]))
    cos, links = {}, []
    for code, (key, hd, body) in sorted(memos.items()):
        tp = Path(data_dir) / "conf" / "text" / f"{key}.txt"
        full = tp.read_text(encoding="utf-8", errors="ignore") if tp.exists() else ""
        for nid, (st, ev) in link_one(nodes, body, full).items():
            links.append([code, nid, st, ev, ("m:" if st == 2 else "t:") + key, None])
        if name_re:
            seen = set()
            for ln in body.splitlines():
                if not ln.strip().startswith("-"):
                    continue
                for m in name_re.finditer(ln):
                    c2 = by_name[m.group(0)]
                    if c2 != code and c2 not in seen:
                        seen.add(c2)
                        links.append([code, "s:" + c2, 2, _clean(ln), "m:" + key, None])
        cos[code] = [hd.get("name") or names.get(code, code), hd.get("date", ""), hd.get("tone", ""), hd.get("headline", ""), key]
    yr = {}
    for code, d in sorted(comps.items()):
        links += year_links(nodes, d, by_name_all, code)
        cs = [x for x in d.get("customers") or [] if x.get("pct") is not None]
        top = max(cs, key=lambda x: x["pct"]) if cs else None
        yr[code] = {"biz": d.get("business") or "", "chain": d.get("chain") or "",
                    "top": [top["name"], top["pct"]] if top else None,
                    "n10": sum(1 for x in cs if x["pct"] >= 10), "upd": d.get("updated") or ""}
        if code not in cos:
            cos[code] = [d.get("name") or names.get(code, code), "", "", "", ""]
    for l in links:
        if l[1].startswith("s:") and l[1][2:] not in cos:
            cos[l[1][2:]] = [names.get(l[1][2:], l[1][2:]), "", "", "", ""]
    for code, v in cos.items():
        px = [None, None, None]
        s_ = rows.get(code)
        if s_ and s_["rows"]:
            ser = us_site.tw_series(s_["rows"], events.get(code))
            ds = sorted(ser)
            cl = lambda k: ser[ds[-1 - k]][1] if len(ds) > k else None  # noqa: E731
            pct = lambda a, b: None if a is None or not b else round((a / b - 1) * 100, 2)  # noqa: E731
            px = [s_["rows"][-1][4], pct(cl(0), cl(1)), pct(cl(0), cl(5))]
        v += px
    try:
        pr, Q = peers_mod.compute(root, data_dir, comps, [(l[0], l[1]) for l in links if l[2] == 2 and l[4].startswith("m:")])
    except Exception as e:  # 類似股票算不出來不影響神經圖
        print("peers failed:", e)
        pr, Q = {}, []
    for c, v in pr.items():
        for p_, _s in v["peers"]:
            if p_ not in cos:
                cos[p_] = [names.get(p_, p_), "", "", "", "", None, None, None]
    last = max((s["rows"][-1][0] for s in rows.values() if s["rows"]), default=None)
    stats = {"memo": len(memos), "year": len(comps), "cos": len({l[0] for l in links}), "links": len(links),
             "fin_q": Q, "peers": len(pr), "manual": sum(1 for _ in (Path(root) / "config" / "industry_manual.csv").open(encoding="utf-8")) - 1
             if (Path(root) / "config" / "industry_manual.csv").exists() else 0}
    return {"date": us_site.iso(last) if last else None, "version": cfg.get("version"), "history": cfg.get("history"), "stats": stats,
            "groups": [{"id": g["id"], "title": g["title"], "themes": [{"id": t["id"], "title": t["title"]} for t in g["themes"]]}
                       for g in cfg["groups"]],
            "cust": [n for n, _ in cfg["customers"]], "tiers": peers_mod.TIER_NAME, "cos": cos, "yr": yr, "peers": pr, "links": links}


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
    print(p["date"], p["stats"])
    print(Counter(l[4].split(":")[0] for l in p["links"]), Counter(l[1] for l in p["links"] if l[1].startswith("c:")).most_common(10))
