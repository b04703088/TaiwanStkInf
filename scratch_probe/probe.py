import re, json, sys, urllib.request
sys.path.insert(0, '.')
import etf_common as C
H = {"Referer": "https://mops.twse.com.tw/mops/", "User-Agent": "Mozilla/5.0"}
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=30).read().decode("utf-8", "replace")
idx = get("https://mops.twse.com.tw/mops/")
js = set(re.findall(r'(?:src|href)="([^"]+\.js)"', idx))
print("JS", js)
seen = set()
todo = ["https://mops.twse.com.tw" + (j if j.startswith("/") else "/mops/" + j) for j in js]
while todo:
    u = todo.pop()
    if u in seen or len(seen) > 400: continue
    seen.add(u)
    try: t = get(u)
    except Exception as e: print("ERR", u, e); continue
    for m in re.finditer(r'["\'](\.{0,2}/?[\w./-]+\.js)["\']', t):
        p = m.group(1)
        base = u.rsplit("/", 1)[0]
        nu = base + "/" + p.lstrip("./") if not p.startswith("/") else "https://mops.twse.com.tw" + p
        if "mops.twse.com.tw" in nu and nu not in seen: todo.append(nu)
    for m in re.finditer(r't05sb12', t):
        print("== HIT", u, m.start()); print(t[max(0, m.start()-1500):m.start()+3000]); print()
for body in [{"companyId": "3680"}, {"companyId": "3680", "year": "115"}, {"co_id": "3680"},
             {"companyId": "3680", "queryType": "1"}, {"marketKind": "otc"}, {}]:
    try:
        d = C.http("https://mops.twse.com.tw/mops/api/t05sb12", body=body, headers=H, retries=1)
        print("POST", body, json.dumps(d, ensure_ascii=False)[:3000])
    except Exception as e:
        print("POST", body, "ERR", e)
