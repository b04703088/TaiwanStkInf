import io, os, sys, time, requests, pandas as pd
tok = os.environ.get("FINMIND_TOKEN", "")
s = requests.Session(); s.headers["Authorization"] = f"Bearer {tok}"
for d in sys.argv[1:]:
    t = time.time()
    r = s.get("https://api.finmindtrade.com/api/v4/storage_objects", params={"dataset": "TaiwanStockPriceTick", "date": d}, timeout=120)
    print(d, r.status_code, r.headers.get("Content-Type"), len(r.content), r.content[:300] if "json" in r.headers.get("Content-Type","") else "")
    body = r.content
    if "json" in r.headers.get("Content-Type", ""):
        j = r.json(); url = (j.get("data") or {}).get("url") if isinstance(j.get("data"), dict) else j.get("url")
        if not url: continue
        body = s.get(url, timeout=600).content
    df = pd.read_parquet(io.BytesIO(body))
    print("bytes", len(body), "rows", len(df), "sec", round(time.time()-t, 1))
    print(df.dtypes); print(df.head(3).to_string())
    x = df[df.stock_id.astype(str) == "7769"]
    print(x.tail(8).to_string()); print(x.head(5).to_string())
