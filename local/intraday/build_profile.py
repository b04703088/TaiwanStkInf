"""大盤盤中成交值分布：每分鐘通常已成交全天的幾成（給 monitor.py 估大盤當日預估量用）

讀逐筆資料庫（local/tick 每天併好的 data/ticks_day/<YYYYMMDD>.parquet，全市場一天一檔），
取最近 20 個交易日，只算上市櫃股票＋ETF（代號清單用 monitor 的 cache/daily_*.csv，興櫃量單位不同要排除），
每天算「到每分鐘為止的累積成交值 ÷ 全天」，取中位數，存 volume_profile.csv（time, frac）。

用法：python build_profile.py [ticks_day 資料夾]
      不給就找 桌面\\tick\\data\\ticks_day。monitor.py --calibrate（每晚排程）也會順便重算。
需要 pandas、pyarrow（回測／逐筆工具已經裝過）。
"""
import csv
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "volume_profile.csv")
DAYS = 20


def tick_dir():
    home = os.path.expanduser("~")
    for desk in ("Desktop", "桌面", os.path.join("OneDrive", "Desktop"), os.path.join("OneDrive", "桌面")):
        p = os.path.join(home, desk, "tick", "data", "ticks_day")
        if os.path.isdir(p):
            return p
    return None


def listed_codes():
    files = sorted(glob.glob(os.path.join(HERE, "cache", "daily_*.csv")))
    if not files:
        return None
    with open(files[-1], encoding="utf-8-sig") as f:
        return {r["code"] for r in csv.DictReader(f)
                if (len(r["code"]) == 4 and r["code"].isdigit()) or r["code"].startswith("00")}


def build(src=None, quiet=False):
    import pandas as pd
    src = src or tick_dir()
    if not src or not os.path.isdir(src):
        return "找不到逐筆資料夾（桌面\\tick\\data\\ticks_day）"
    codes = listed_codes()
    if not codes:
        return "cache 裡沒有每日收盤檔（先開一次 monitor.py）"
    files = sorted(glob.glob(os.path.join(src, "[0-9]" * 8 + ".parquet")))[-DAYS:]
    if len(files) < 5:
        return f"逐筆只有 {len(files)} 天，至少要 5 天"
    minutes = [f"{h:02d}:{m:02d}" for h in range(9, 14) for m in range(60) if h * 60 + m <= 13 * 60 + 30]
    curves = []
    for fp in files:
        df = pd.read_parquet(fp)
        # 兩種格式：local/tick 併檔（ts, stock_id, price, volume, tick_type）或 FinMind 原始（deal_price, Time）
        px = "price" if "price" in df.columns else "deal_price"
        df = df[df["stock_id"].astype(str).isin(codes)]
        if df.empty:
            continue
        df["val"] = df[px].astype(float) * df["volume"].astype(float)
        if "ts" in df.columns:
            t = pd.to_datetime(df["ts"])
            if t.dt.tz is not None:
                t = t.dt.tz_convert("Asia/Taipei")
            elif t.dt.hour.min() < 5:                   # 沒時區又是 UTC 的話補 8 小時
                t = t + pd.Timedelta(hours=8)
            df["m"] = t.dt.strftime("%H:%M")
        else:
            df["m"] = df["Time"].astype(str).str[:5]
        by = df.groupby("m")["val"].sum()
        tot = by.sum()
        if tot <= 0:
            continue
        cum = by.reindex(minutes, fill_value=0).cumsum() / tot
        curves.append(cum)
    if len(curves) < 5:
        return f"可用天數只有 {len(curves)} 天"
    med = pd.concat(curves, axis=1).median(axis=1)
    # 每分鐘結束時的累積 → 存成「HH:MM 這一分鐘結束」= 下一分鐘開頭
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "frac"])
        w.writerow(["09:00", 0])
        for m, v in med.items():
            h, mm = int(m[:2]), int(m[3:]) + 1
            h, mm = h + mm // 60, mm % 60
            w.writerow([f"{h:02d}:{mm:02d}", round(float(v), 4)])
    msg = (f"已用 {len(curves)} 天逐筆算好 volume_profile.csv：09:05 {med.get('09:04', 0):.0%}、10:00 {med.get('09:59', 0):.0%}、"
           f"12:00 {med.get('11:59', 0):.0%}、13:24 {med.get('13:24', 0):.0%}")
    if not quiet:
        print(msg)
    return msg


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else None, quiet=True) or "")
