import re, json, sys, urllib.request, urllib.parse
H = {"Referer": "https://mopsov.twse.com.tw/mops/web/t05sb12", "User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded"}
def post(u, data):
    req = urllib.request.Request(u, data=data.encode(), headers=H)
    return urllib.request.urlopen(req, timeout=120).read().decode("utf-8", "replace")
base = "encodeURIComponent=1&step=1&firstin=1&off=1"
tries = [
  ("f1-otc-123", f"{base}&FILITER=1&TYPEK=otc&DIV_TIME=1&DIV_TIME=2&DIV_TIME=3"),
  ("f1-otc-2", f"{base}&FILITER=1&TYPEK=otc&DIV_TIME=2"),
  ("f1-otc-amp", f"{base}&FILITER=1&TYPEK=otc&DIV_TIME=" + urllib.parse.quote("1&2&3")),
  ("f2-otc", f"{base}&FILITER=2&TYPEK=otc&DIV_LEVEL=1"),
]
for name, data in tries:
    for host in ["https://mopsov.twse.com.tw/mops/web/ajax_t05sb12"]:
        try:
            t = post(host, data)
            txt = re.sub(r"<[^>]+>", "|", t); txt = re.sub(r"\s+", " ", txt); txt = re.sub(r"(\| ?)+", "|", txt)
            print("==", name, len(t), "3680" in t)
            print(txt[:2500])
            i = txt.find("3680")
            if i >= 0: print("…3680:", txt[i-200:i+400])
        except Exception as e:
            print("==", name, "ERR", e)
try:
    t = urllib.request.urlopen(urllib.request.Request("https://mopsov.twse.com.tw/mops/web/t05sb12", headers=H), timeout=60).read().decode("utf-8","replace")
    print("== page", len(t)); print(re.sub(r"\s+"," ",t)[:6000])
except Exception as e: print("page ERR", e)
