"""離線評估：00919 換股期間，名單內每檔「TWAP 連續規律單」vs「同張數＋同方向累積量」兩種算法，對 ETF 實際持股變化。
python twap_volume_eval.py            # 用 logs/tape_*.csv（盤中能拿到的每秒資料）＋桌面\\tick 逐筆（上限參考）
不動任何設定、不寫任何 logs 檔，只印結果。"""
import csv
import glob
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import monitor  # noqa: E402
import twap  # noqa: E402

# 00919 2026/12 官方：8 進 8 出＋既有股大幅調整（方向＝00919 要買 add／賣 del）
LIST = {"3036": "add", "2376": "add", "3702": "add", "2451": "add", "3260": "add", "2548": "add", "2851": "add", "8926": "add",
        "2211": "del", "2379": "del", "2618": "del", "2891": "del", "3293": "del", "4763": "del", "4915": "del", "6890": "del",
        "2882": "add", "2382": "add", "1402": "add", "2105": "add", "2542": "add", "2887": "add",
        "2883": "del", "2881": "del", "2855": "del", "4938": "del"}
WANT = {"add": 1, "del": 2}
DAYS = sys.argv[1:] or None


def tape_rows(ds):
    p = os.path.join(monitor.LOGS, f"tape_{ds}.csv")
    out = defaultdict(list)
    if not os.path.exists(p):
        return out
    with open(p, encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            c = r.get("code")
            if c not in LIST:
                continue
            t = r["time"]
            if not ("09:00:30" <= t < "13:25:00"):
                continue
            try:
                out[c].append((t, float(r["dv"] or 0), float(r["last_vol"] or 0), int(r["tick_type"] or 0)))
            except ValueError:
                pass
    return out


def tick_rows(ds):
    try:
        import build_profile
        import pandas as pd
        src = build_profile.tick_dir()
        fp = src and os.path.join(src, ds + ".parquet")
        if not fp or not os.path.exists(fp):
            return None
        df = pd.read_parquet(fp)
        df = df[df["stock_id"].astype(str).isin(LIST)]
        t = pd.to_datetime(df["ts"]) if "ts" in df.columns else None
        if t is not None:
            if t.dt.tz is not None:
                t = t.dt.tz_convert("Asia/Taipei")
            elif len(t) and t.dt.hour.min() < 5:
                t = t + pd.Timedelta(hours=8)
            hms = t.dt.strftime("%H:%M:%S")
        else:
            hms = df["Time"].astype(str).str[:8]
        tt = df["tick_type"] if "tick_type" in df.columns else df.get("TickType")
        out = defaultdict(list)
        for c, h, v, k in zip(df["stock_id"].astype(str), hms, df["volume"].astype(float), tt.astype(int)):
            if "09:00:30" <= h < "13:25:00":
                out[c].append((h, v, k))
        return out
    except Exception as e:
        print("讀逐筆失敗", ds, e)
        return None


def main():
    cfg = monitor.load_config()
    days = DAYS or sorted(os.path.basename(p)[5:13] for p in glob.glob(os.path.join(monitor.LOGS, "tape_2026121[6-9].csv"))
                          + glob.glob(os.path.join(monitor.LOGS, "tape_202612[23]?.csv")))
    tot = defaultdict(lambda: [0, 0, 0, 0, 0])      # 方法 -> [檔日數, 方向對, 抓到幾成合計, 有真值檔日, 誤判散戶]
    print("日期 代號 方向｜00919實際｜A 連續規律單 淨張｜S 張數｜B 每秒資料同張數同方向（扣反向）｜C 逐筆同張數同方向（扣反向）｜反向/同向")
    for ds in days:
        tape = tape_rows(ds)
        if not tape:
            continue
        ticks = tick_rows(ds)
        fin = monitor.twap_final(ds, cfg, set(LIST))
        etf = monitor.etf_changes(ds, set(LIST))
        # 用當天偵測到的規律單張數當 S（同一檔可能多個）
        det = twap.TwapDetector(cfg, {}, defaultdict(str))
        det.sides = monitor._AllSides()
        twap.replay_into(det, os.path.join(monitor.LOGS, f"tape_{ds}.csv"), set(LIST))
        for c, side in LIST.items():
            truth = sum(v for n, v in etf.get(c, []) if n.startswith("00919"))
            want, opp = WANT[side], 3 - WANT[side]
            sizes = sorted({p["size"] for p in det.pats.get(c, []) if (p["ext"] > p["ins"]) == (want == 1)})
            f = fin.get(c, {"buy": 0, "sell": 0})
            a = f["buy"] - f["sell"]
            rows = tape.get(c, [])
            clean = [r for r in rows if r[1] == r[2] and r[1] > 0]
            cf = len(clean) / len(rows) if rows else 0
            b = c_ = 0
            noise = []
            for s in sizes:
                d1 = sum(1 for r in clean if r[2] == s and r[3] == want)
                d2 = sum(1 for r in clean if r[2] == s and r[3] == opp)
                b += max(0, d1 - d2) * s / max(cf, 0.3)
                noise.append(f"{s:g}張 {d2}/{d1}")
                if ticks is not None:
                    k1 = sum(1 for h, v, k in ticks.get(c, []) if v == s and k == want)
                    k2 = sum(1 for h, v, k in ticks.get(c, []) if v == s and k == opp)
                    c_ += max(0, k1 - k2) * s
            sgn = 1 if want == 1 else -1
            b, c_ = b * sgn, c_ * sgn
            print(f"{ds} {c} {side}｜{truth:+,.0f}｜{a:+,.0f}｜{','.join(f'{s:g}' for s in sizes) or '—'}｜{b:+,.0f}｜"
                  + (f"{c_:+,.0f}" if ticks is not None else "無逐筆") + f"｜{'; '.join(noise)}")
            if truth:
                for m, v in (("A", a), ("B", b), ("C", c_ if ticks is not None else None)):
                    if v is None:
                        continue
                    t = tot[m]
                    t[0] += 1
                    t[1] += 1 if v and (v > 0) == (truth > 0) else 0
                    t[2] += min(max(v / truth, -1), 2)
                    t[3] += 1
    print("\n方法｜檔日數｜方向對｜平均抓到實際的幾成（上限 200%）")
    for m, (n, ok, r, k, _) in sorted(tot.items()):
        print(f"{m}｜{n}｜{ok}｜{r / max(k, 1):.0%}")


if __name__ == "__main__":
    main()
