import os, urllib.request, urllib.error
t=os.environ["FINMIND_TOKEN"].strip()
for u in ["https://api.finmindtrade.com/api/v4/storage_objects?dataset=TaiwanStockPriceTick&date=2026-12-17",
          "https://api.web.finmindtrade.com/v2/user_info?token="+t]:
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers={"Authorization":"Bearer "+t,"User-Agent":"Mozilla/5.0"}),timeout=60)
        b=r.read(); print(r.status, r.headers.get("Content-Type"), b[:300].replace(t.encode(),b"TOKEN"))
    except urllib.error.HTTPError as e:
        print(e.code, e.read()[:400])
