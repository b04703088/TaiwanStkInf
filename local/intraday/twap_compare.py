"""離線比對兩版 twap.py：python twap_compare.py <舊版 twap.py 資料夾> <新版資料夾> logs/tape_YYYYMMDD.csv
用 monitor 的設定、名單、股票資訊，回放同一份逐秒紀錄，列名單內每檔的組數、已成交張數，以及全部組數。"""
import importlib.util
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import monitor  # noqa: E402


def load(folder):
    spec = importlib.util.spec_from_file_location("twap_" + str(abs(hash(folder))), os.path.join(folder, "twap.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def run(mod, cfg, info, sides, tape):
    det = mod.TwapDetector(cfg, info, sides)
    al = []
    mod.replay_into(det, tape, show=al.append)
    end = max((p["last"] for v in det.pats.values() for p in v), default=0)
    out = {}
    for c, pats in det.pats.items():
        pr = [det.projection(p, end) for p in pats]
        out[c] = (len(pats), sum(x["done"] for x in pr), sorted(Counter(int(p["size"]) for p in pats).items()),
                  [f"{x['gap']:.0f}s×{x['size']:g} {mod.hms(x['start'])[:5]}~{mod.hms(x['last'])[:5]} n{x['n']}" for x in pr][:6])
    return out, Counter(a["type"] for a in al)


def main():
    old_dir, new_dir, tape = sys.argv[1:4]
    cfg = monitor.load_config()
    info = monitor.load_universe(cfg)
    sides = load(old_dir).load_list(os.path.join(HERE, "twap_list.txt"))
    allc = {}
    import csv
    with open(tape, encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            allc.setdefault(r["code"], "")
    for c, s in sides.items():
        allc[c] = s
    res = {}
    for tag, d in (("舊", old_dir), ("新", new_dir)):
        res[tag] = run(load(d), cfg, info, allc, tape)
        print(f"{tag}版：全部 {sum(v[0] for v in res[tag][0].values())} 組、{len(res[tag][0])} 檔；警示 {dict(res[tag][1])}")
    print("\n名單內：代號 side｜舊 組數/已成交｜新 組數/已成交｜新版各組")
    for c, s in sorted(sides.items(), key=lambda x: (x[1], x[0])):
        o = res["舊"][0].get(c, (0, 0, [], []))
        n = res["新"][0].get(c, (0, 0, [], []))
        print(f"{c} {s}｜{o[0]}/{o[1]:,.0f}｜{n[0]}/{n[1]:,.0f}｜{'; '.join(n[3])}")
    print("\n名單外已成交變最多的 10 檔（舊→新）：")
    diff = sorted(((res["新"][0].get(c, (0, 0))[1] - res["舊"][0].get(c, (0, 0))[1], c) for c in allc if c not in sides), reverse=True)[:10]
    for d, c in diff:
        print(f"  {c} {res['舊'][0].get(c, (0, 0))[1]:,.0f} → {res['新'][0].get(c, (0, 0))[1]:,.0f}")


if __name__ == "__main__":
    main()
