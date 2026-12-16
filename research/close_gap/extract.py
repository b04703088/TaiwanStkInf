"""收盤競價跳空事件：逐日下載 FinMind 整天 tick，找 收盤競價價 vs 13:25 前最後一筆 |跳空|>=2% 的股票，
存 T 日資訊＋T+1 每分鐘 K（含開盤第一筆）。用法: python extract.py 2024 out/"""
import datetime as dt, io, os, sys, time
import numpy as np, pandas as pd, requests

Y = int(sys.argv[1]); OUT = sys.argv[2]; os.makedirs(OUT, exist_ok=True)
TH = 0.02
s = requests.Session(); s.headers["Authorization"] = f"Bearer {os.environ['FINMIND_TOKEN']}"

def get_day(d):
    for k in range(6):
        try:
            r = s.get("https://api.finmindtrade.com/api/v4/storage_objects",
                      params={"dataset": "TaiwanStockPriceTick", "date": d.isoformat()}, timeout=180)
            if r.status_code == 404:
                return None
            if r.status_code != 200:
                raise RuntimeError(f"{r.status_code} {r.text[:200]}")
            body = r.content
            if "json" in r.headers.get("Content-Type", ""):
                j = r.json(); data = j.get("data")
                url = data.get("url") if isinstance(data, dict) else j.get("url")
                if not url:
                    return None
                body = s.get(url, timeout=600).content
            if not body:
                return None
            df = pd.read_parquet(io.BytesIO(body))
            if df.empty:
                return None
            t = df["Time"].astype(str)
            sec = t.str[0:2].astype(int) * 3600 + t.str[3:5].astype(int) * 60 + t.str[6:8].astype(int)
            return pd.DataFrame({"sid": df["stock_id"].astype(str), "sec": sec.values, "tm": t.values,
                                 "p": df["deal_price"].astype(float).values, "v": df["volume"].astype(np.int64).values})
        except Exception as e:
            print(d, "retry", k, e, flush=True); time.sleep(10 * (k + 1))
    raise RuntimeError(f"fail {d}")

T925 = 13 * 3600 + 25 * 60; T1400 = 14 * 3600; T0900 = 9 * 3600
def day_summary(df):
    df = df[(df.sec >= T0900) & (df.sec < T1400)]  # 去掉盤後定價 14:30
    cont = df[df.sec < T925]; auc = df[df.sec >= T925]
    g = cont.groupby("sid", sort=False)
    pre = g["p"].last(); pre_t = g["tm"].last(); vol_c = g["v"].sum()
    val_c = (cont.p * cont.v).groupby(cont.sid).sum()
    ga = auc.groupby("sid"); cls = ga["p"].last(); vol_a = ga["v"].sum(); auc_t = ga["tm"].last()
    p1300 = cont[cont.sec <= 13 * 3600].groupby("sid")["p"].last()
    hi = cont.groupby("sid")["p"].max(); lo = cont.groupby("sid")["p"].min()
    op = df.groupby("sid")["p"].first()
    x = pd.DataFrame({"pre": pre, "pre_t": pre_t, "close": cls, "auc_t": auc_t, "auc_vol": vol_a, "cont_vol": vol_c,
                      "cont_val": val_c, "p1300": p1300, "hi": hi, "lo": lo, "open": op}).dropna(subset=["pre", "close"])
    x["gap"] = x.close / x.pre - 1
    return x

def bars(df, sids):
    d = df[df.sid.isin(sids) & (df.sec >= T0900) & (df.sec < T1400)].copy()
    d["m"] = (d.sec - T0900) // 60  # 0=09:00
    first = d.groupby("sid").head(1)[["sid", "p", "v", "tm"]].rename(columns={"p": "op1", "v": "opv", "tm": "opt"})
    b = d.groupby(["sid", "m"]).agg(o=("p", "first"), h=("p", "max"), l=("p", "min"), c=("p", "last"), v=("v", "sum")).reset_index()
    return b, first

d = dt.date(Y, 1, 1) if Y > 2020 else dt.date(2020, 3, 23)
end = dt.date(Y + 1, 1, 15)
pending = None; ev_rows = []; bar_rows = []
while d <= end:
    if d.weekday() < 5:
        t0 = time.time(); df = get_day(d)
        if df is not None:
            if pending is not None:
                pdate, pev = pending
                b, first = bars(df, set(pev.index))
                b["date"] = pdate.isoformat(); first["date"] = pdate.isoformat()
                bar_rows.append(b); ev_rows.append(pev.join(first.set_index("sid")[["op1", "opv", "opt"]]).assign(date=pdate.isoformat(), next_date=d.isoformat()))
                pending = None
            if d.year == Y:
                sm = day_summary(df)
                ev = sm[(sm.gap.abs() >= TH) & (sm.auc_vol > 0)]
                pending = (d, ev)
                print(d, len(df), "events", len(ev), round(time.time() - t0, 1), flush=True)
            elif pending is None:
                break
    d += dt.timedelta(days=1)
E = pd.concat(ev_rows).reset_index().rename(columns={"index": "sid"}) if ev_rows else pd.DataFrame()
E.to_csv(f"{OUT}/events_{Y}.csv", index=False)
if bar_rows:
    pd.concat(bar_rows).to_parquet(f"{OUT}/bars_{Y}.parquet", index=False)
print("done", len(E))
