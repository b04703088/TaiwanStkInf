"""換頁加速：每頁 <head> 先抓資料、個股小檔。

1. inject(out)：在 _site 每頁 <head> 最前面插一段小程式，網頁一打開就平行抓這頁要用的 JSON，
   不用等 nav.js 下載、也不用先抓 days.json 才知道最新日期（最新日期在建置時就寫進去）。
   頁面自己的 fetch() 碰到同一個網址會直接拿這份（10 分鐘內同一分頁共用），頁面程式不用改。
   新頁面：在 PAGES 加一行它一進來就會抓的檔案；{daily} {broker} {trust} 會換成最新日期的檔名。

2. write_slices(out)：data/slice/<代號>.json，把重訊、內部人、分點（最新一天）、外資報告、CB、處置注意
   裡跟這檔有關的列切出來，格式跟原檔一樣（同樣的 cols、只留這檔的 rows）。
   news／insider／broker 頁看單一個股時先用小檔畫，全市場大檔在背景抓完再換上。
   要在各頁 JSON 都寫好之後跑。
"""
import json
from pathlib import Path

COMMON = ["data/asof.json", "data/liq.json", "data/health.json"]  # nav.js 每頁都抓
PAGES = {
    "alert.html": ["data/alert/alert.json", "data/alert/model.json"],
    "analyst.html": ["data/analyst/analyst.json", "data/days.json", "{daily}"],
    "broker.html": ["data/broker/days.json", "{broker}", "data/industry/industry.json"],
    "calendar.html": ["data/calendar.json"],
    "capital.html": ["data/capital.json"],
    "cb-broker.html": ["data/cb/broker.json"],
    "cb.html": ["data/cb/cb.json"],
    "chipdiff.html": ["data/chipdiff.json", "data/broker/conc.json"],
    "chips.html": ["data/chips/chips.json"],
    "commod.html": ["data/commod.json"],
    "supply.html": ["data/supply.json"],
    "net.html": ["data/supply_net.json"],
    "conc.html": ["data/broker/conc.json"],
    "cost.html": ["data/cost.json"],
    "daytrade.html": ["data/daytrade.json"],
    "digest.html": ["data/digest/index.json"],
    "etf.html": ["data/etf/active.json", "data/etf/rebalance.json", "data/etf/shift.json", "data/etf/tip.json",
                 "data/etf/aum.json", "data/etf/latest.json"],
    "etfcrowd.html": ["data/etf/crowd.json"],
    "events.html": ["data/events.json"],
    "flow.html": ["data/flow.json", "{daily}"],
    "fragility.html": ["data/fragility.json"],
    "futures.html": ["data/futures.json"],
    "gex.html": ["data/gex.json"],
    "heavy.html": ["data/heavy.json"],
    "index.html": ["data/broker/watch.json", "data/etf/shift.json", "data/etf/tip.json", "data/cb/cb.json",
                   "data/days.json", "{daily}"],
    "industry.html": ["data/industry/industry.json", "data/days.json", "{daily}"],
    "insider.html": ["data/insider/insider.json", "data/days.json", "data/insider/brokers.json", "{daily}"],
    "limitup.html": ["data/limitup.json"],
    "closegap.html": ["data/closegap.json"],
    "rebaltrack.html": ["data/rebaltrack.json"],
    "signal.html": ["data/signal.json"],
    "local.html": ["data/broker/local.json"],
    "margin.html": ["data/margin/market.json", "data/margin/stocks.json", "data/margin/delev.json",
                    "data/margin/level.json", "data/industry/industry.json"],
    "market.html": ["data/market.json", "data/rotation.json"],
    "memo.html": ["data/memo.json"],
    "newhigh.html": ["data/newhigh.json"],
    "news.html": ["data/mops/mops.json"],
    "ranking.html": ["data/days.json", "{daily}", "data/industry/industry.json"],
    "review.html": ["data/review.json"],
    "review713.html": ["data/review713.json"],
    "review929.html": ["data/review929.json"],
    "review918.html": ["data/review918.json"],
    "rotation.html": ["data/rotation.json"],
    "screen.html": ["data/screen/screen.json"],
    "settle.html": ["data/settle.json"],
    "treasury.html": ["data/treasury.json", "data/days.json", "{daily}"],
    "trust.html": ["data/trust/index.json", "{trust}", "data/industry/industry.json"],
    "txo.html": ["data/txo.json"],
    "us.html": ["data/us.json"],
    "watch.html": ["data/broker/watch.json", "data/industry/industry.json"],
}
for _p in ("cb-calendar", "cb-pipeline", "cb-active", "cb-bb", "cb-auction", "cb-listed"):  # 跟 cb.html 同一個檔
    PAGES[_p + ".html"] = PAGES["cb.html"]
# 看單一個股時（網址有 #s= 或 ?s=）先抓個股小檔
SLICE_PAGES = {"news.html", "insider.html", "broker.html"}

SNIPPET = """<script>
/* 換頁加速（scripts/preload_site.py 建置時插入）：一打開就平行抓這頁的資料，頁面自己 fetch 同一網址時直接拿這份 */
(() => {
  const f0 = window.fetch.bind(window), P = new Map(), TTL = 600e3;
  const key = u => { try { return new URL(u, location.href).href; } catch (e) { return null; } };
  window.TidePre = u => { const k = key(u); if (k && !P.has(k)) P.set(k, {t: Date.now(), p: f0(u, {cache: "no-cache"})}); };
  window.fetch = function (u, o) {
    if (typeof u === "string" && !(o && o.method && o.method !== "GET")) {
      const k = key(u), h = k && P.get(k);
      if (h) { if (Date.now() - h.t < TTL) return h.p.then(r => r.clone()); P.delete(k); }
    }
    return f0.apply(this, arguments);
  };
  __LIST__.forEach(TidePre);__SLICE__
})();
</script>
"""
SLICE_JS = """
  const sc = new URLSearchParams(location.hash.slice(1)).get("s") || new URLSearchParams(location.search).get("s");
  if (sc && !new URLSearchParams(location.search).get("date")) TidePre("data/slice/" + sc.trim().toUpperCase() + ".json");"""


def _latest(out: Path) -> dict:
    d = out / "data"
    rd = lambda p: json.loads((d / p).read_text(encoding="utf-8")) if (d / p).exists() else None  # noqa: E731
    days, bdays, tidx = rd("days.json"), rd("broker/days.json"), rd("trust/index.json")
    return {
        "{daily}": f"data/daily/{days[-1]}.json" if days else None,
        "{broker}": f"data/broker/{bdays[-1]}.json" if bdays else None,
        "{trust}": f"data/trust/{tidx['dates'][-1]}.json" if tidx and tidx.get("dates") else None,
    }


def inject(out: Path) -> int:
    lat = _latest(out)
    n = 0
    for f in sorted(out.glob("*.html")):
        urls = [lat.get(u, u) for u in PAGES.get(f.name, [])] + COMMON
        urls = [u for u in dict.fromkeys(urls) if u and (out / u).exists()]
        snip = (SNIPPET.replace("__LIST__", json.dumps(urls))
                .replace("__SLICE__", SLICE_JS if f.name in SLICE_PAGES else ""))
        s = f.read_text(encoding="utf-8")
        if "<head>" not in s or "preload_site.py" in s:
            continue
        # 放在 <meta charset> 後面（charset 要在前 1024 bytes 內）
        i = s.find(">", s.find("<meta charset")) + 1 if "<meta charset" in s else s.find("<head>") + 6
        f.write_text(s[:i] + "\n" + snip + s[i:], encoding="utf-8")
        n += 1
    return n


# ---------- 個股小檔 ----------
def _tab(t, code, col="code"):
    """{cols, rows} 只留這檔的列。"""
    if not t or "cols" not in t:
        return t
    i = t["cols"].index(col)
    return {**t, "rows": [r for r in t["rows"] if r[i] == code]}


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def write_slices(out: Path) -> int:
    d = out / "data"
    mops, ins, ibk = _load(d / "mops/mops.json"), _load(d / "insider/insider.json"), _load(d / "insider/brokers.json")
    an, cb, al = _load(d / "analyst/analyst.json"), _load(d / "cb/cb.json"), _load(d / "alert/alert.json")
    bdays = _load(d / "broker/days.json") or []
    bk = _load(d / f"broker/{bdays[-1]}.json") if bdays else None
    days = _load(d / "days.json") or []
    px = _load(d / f"daily/{days[-1]}.json") if days else None

    tr = (ins or {}).get("transfer") or {}
    newday = tr["rows"][0][tr["cols"].index("date")] if tr.get("rows") else None  # 全市場最新申報日（頁面標「新」用）
    codes = set()
    idx = {}  # 每個來源依代號分組，避免每檔都掃一次全表

    def group(name, t, col="code"):
        if not t or "cols" not in t:
            return
        i = t["cols"].index(col)
        g = idx.setdefault(name, {})
        for r in t["rows"]:
            g.setdefault(r[i], []).append(r)
            codes.add(r[i])

    for k in ("news", "meets", "divs"):
        group("mops." + k, (mops or {}).get(k))
    for k in ("trades", "transfer", "pledge"):
        group("ins." + k, (ins or {}).get(k))
    for k in ("cons", "reps"):
        group("an." + k, (an or {}).get(k))
    group("cb", cb)
    for k in ("disp", "att", "near", "cand"):
        group("al." + k, (al or {}).get(k))
    pxrow = {}
    if px:
        ci = {c: i for i, c in enumerate(px["columns"])}
        for r in px["rows"]:
            pxrow[r[ci["code"]]] = r
    bkg = {}
    if bk:
        si = bk["scols"].index("code")
        for r in bk["rows"]:
            bkg.setdefault(r[0], []).append(r)
        codes.update(s[si] for s in bk["stocks"])

    def sub(t, name, code):
        return {**t, "rows": idx.get(name, {}).get(code, [])} if t and "cols" in t else t

    sd = d / "slice"
    sd.mkdir(parents=True, exist_ok=True)
    n = 0
    for code in sorted(c for c in codes if c):
        o = {}
        if mops:
            o["mops"] = {**{k: v for k, v in mops.items() if k not in ("news", "meets", "divs")},
                         **{k: sub(mops.get(k), "mops." + k, code) for k in ("news", "meets", "divs")}}
        if ins:
            o["insider"] = {**{k: v for k, v in ins.items() if k not in ("trades", "transfer", "pledge")},
                            **{k: sub(ins.get(k), "ins." + k, code) for k in ("trades", "transfer", "pledge")},
                            "newday": newday}
        if ibk:
            o["ibk"] = {
                "match": {k: v for k, v in (ibk.get("match") or {}).items() if k.split("|")[0] == code},
                "known": {code: ibk["known"][code]} if code in (ibk.get("known") or {}) else {},
                "live": [x for x in ibk.get("live") or [] if x.get("code") == code],
                "recent": {code: ibk["recent"][code]} if code in (ibk.get("recent") or {}) else {},
                "recent_days": ibk.get("recent_days"),
            }
        if an:
            o["analyst"] = {"generated": an.get("generated"), "cons": sub(an.get("cons"), "an.cons", code),
                            "reps": sub(an.get("reps"), "an.reps", code),
                            "names": {code: an["names"][code]} if code in (an.get("names") or {}) else {}}
        if cb:
            o["cb"] = {k: v for k, v in sub(cb, "cb", code).items() if k != "banks"}  # 行庫明細很大，個股時間軸用不到
        if al:
            o["alert"] = {**{k: v for k, v in al.items() if k not in ("disp", "att", "near", "cand", "names")},
                          **{k: sub(al.get(k), "al." + k, code) for k in ("disp", "att", "near", "cand")},
                          "names": {code: al["names"][code]} if code in (al.get("names") or {}) else {}}
        if bk:
            si = bk["scols"].index("code")
            pos = next((i for i, s in enumerate(bk["stocks"]) if s[si] == code), None)
            if pos is not None:
                rows = bkg.get(pos, [])
                used = sorted({r[3] for r in rows})
                remap = {b: i for i, b in enumerate(used)}
                o["broker"] = {"date": bk["date"], "brokers": [bk["brokers"][b] for b in used], "scols": bk["scols"],
                               "stocks": [bk["stocks"][pos]], "rcols": bk.get("rcols"),
                               "rows": [[0, r[1], r[2], remap[r[3]], *r[4:]] for r in rows]}
        if px and code in pxrow:
            o["px"] = {"date": days[-1], "columns": px["columns"], "rows": [pxrow[code]]}
        (sd / f"{code}.json").write_text(json.dumps(o, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        n += 1
    return n
