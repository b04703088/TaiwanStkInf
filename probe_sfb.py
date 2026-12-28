import json, re, sys, urllib.parse, urllib.request
import etf_common as C
def st(u, **kw):
    try:
        t = C.http(u, as_json=False, retries=1, **kw)
        print("OK", u, len(t)); return t
    except Exception as e:
        print("ERR", u, str(e)[:200]); return None
for u in ["https://www.sfb.gov.tw/ch/home.jsp?id=1016&parentpath=0,6,52", "https://www.sfb.gov.tw/ch/index.jsp",
          "https://www.fsc.gov.tw/ch/index.jsp", "https://www.sfb.gov.tw/en/home.jsp?id=1016&parentpath=0,6,52"]:
    t = st(u)
    if t:
        for l in re.findall(r'href="([^"]+?\.(?:ods|xlsx|xls|csv))"', t)[:40]:
            print("   ", urllib.parse.unquote(l))
t = st("https://stat.fsc.gov.tw/api/swagger/openapi.json")
if t:
    try:
        d = json.loads(t); print(list(d.get("paths", {}))[:50])
    except Exception as e: print(t[:500])
for q in ["申報案件", "申報生效", "募集發行", "公司債"]:
    t = st("https://data.gov.tw/api/v2/rest/dataset?" + urllib.parse.urlencode({"q": q, "limit": 30}))
    if t:
        try:
            d = json.loads(t)
            for x in (d.get("result") or {}).get("data", d.get("result") if isinstance(d.get("result"), list) else [])[:30]:
                print("   ", json.dumps(x, ensure_ascii=False)[:250])
        except Exception: print(t[:800])
for ds in ["11406", "best"]:
    pass
t = st("https://stat.fsc.gov.tw/api/v1/public/datasets?keyword=%E7%94%B3%E5%A0%B1")
if t: print(t[:3000])
