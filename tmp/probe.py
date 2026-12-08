import re, sys
sys.path.insert(0, ".")
import etf_common as C
B = "https://www.schroders.com"
for u in ["/zh-tw/tw/individual/etf/dealing-documents/", "/zh-tw/tw/individual/fund-centre/etf/"]:
    try:
        t = C.http(B + u, as_json=False)
    except Exception as e:
        print("ERR", u, e); continue
    print("==", u, len(t))
    for m in sorted(set(re.findall(r'https?://[a-z0-9\.\-]*schroders[^"\'\s<>\\]*', t))):
        if "mybrand" not in m and "analytics" not in m:
            print("  url", m)
    for m in sorted(set(re.findall(r'<script[^>]+src="([^"]+)"', t)))[:40]:
        print("  js", m)
    for k in ("pcf", "PCF", "申購買回清單", "00419", "xlsx", "csv", "fundcentre", "fund-centre-api", "apiBase", "baseUrl"):
        for m in list(re.finditer(re.escape(k), t))[:2]:
            print("  ctx", k, repr(t[max(0, m.start()-200):m.end()+200]))
