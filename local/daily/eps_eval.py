"""單季 EPS 算法比對：潮汐季報（GitHub main 原始檔）用幾種算法算 q_eps，跟 FinMind 單季 EPS 比。

用法：python eps_eval.py <finmind_eps.csv> [起季 2019Q2] [迄季 2026Q3]
finmind_eps.csv 欄位：code, year, season, eps（FinMind 財報單季 EPS）
只讀不寫；輸出各算法每季不一致（差 >0.02）筆數，以及 eps_eval_detail.csv。
"""
import csv, io, sys, urllib.request

RAW = "https://raw.githubusercontent.com/b04703088/TaiwanStkInf/main/data/financials/quarterly/{y}Q{s}.csv"


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def load(y, s, cache={}):
    k = (y, s)
    if k not in cache:
        try:
            t = urllib.request.urlopen(RAW.format(y=y, s=s), timeout=60).read().decode("utf-8-sig")
            cache[k] = {r["code"]: r for r in csv.DictReader(io.StringIO(t))}
        except Exception:
            cache[k] = {}
    return cache[k]


def implied(r):
    ni, e = num(r.get("net_income_parent")), num(r.get("eps"))
    return ni / e if ni is not None and e and abs(e) >= 0.3 else None


def cands(r, p):
    e, pe = num(r.get("eps")), num(p.get("eps")) if p else None
    ni, pni = num(r.get("net_income_parent")), num(p.get("net_income_parent")) if p else None
    qn = ni - pni if ni is not None and pni is not None else None
    c, pc = num(r.get("capital")), num(p.get("capital")) if p else None
    s, ps = implied(r), implied(p) if p else None
    old = e - pe if e is not None and pe is not None else None
    cap_chg = bool(c and pc and abs(c / pc - 1) > 0.005)
    imp_chg = bool(s and ps and abs(s / ps - 1) > 0.03)
    imp_chg_cap = imp_chg and bool(c and abs(s / (c / 10) - 1) < 0.02)
    by_imp = qn * e / ni if qn is not None and e is not None and ni else None   # 單季淨利 ÷ 累計加權股數
    by_cap = qn / (c / 10) if qn is not None and c else None
    out = {"old": old}
    out["pr157"] = by_cap if (cap_chg or imp_chg_cap) and by_cap is not None else old
    out["imp_if_impchg"] = by_imp if imp_chg and by_imp is not None else old
    out["imp_if_impchg_cap"] = by_imp if imp_chg_cap and by_imp is not None else old
    out["imp_if_any"] = by_imp if (cap_chg or imp_chg) and by_imp is not None else old
    # 前季累計 EPS 依加權股數比例換算到本季股數基礎再相減（等同 by_imp，但只在股數變動 >3% 且雙方 EPS 夠大時）
    out["imp_always"] = by_imp if by_imp is not None else old
    big = bool(s and ps and abs(s / ps - 1) > 0.2)   # 分割、面額變更、大幅配股（例：6669 2026Q3、4763 2025Q2）
    season = int(r.get("season") or 0)
    r_all = imp_chg_cap or big
    out["R_all"] = by_imp if r_all and by_imp is not None else old
    r_q23 = big or (imp_chg_cap and season in (2, 3))
    out["R_q23"] = by_imp if r_q23 and by_imp is not None else old
    out["big_only"] = by_imp if big and by_imp is not None else old
    return out


def main():
    fm_path = sys.argv[1]
    a = sys.argv[2] if len(sys.argv) > 2 else "2019Q2"
    b = sys.argv[3] if len(sys.argv) > 3 else "2026Q3"
    fm = {}
    for r in csv.DictReader(open(fm_path, encoding="utf-8-sig")):
        fm[(r["code"], int(r["year"]), int(r["season"]))] = num(r["eps"])
    ay, as_ = map(int, a.split("Q")); by, bs = map(int, b.split("Q"))
    qs = []
    y, s = ay, as_
    while (y, s) <= (by, bs):
        if s > 1:
            qs.append((y, s))
        y, s = (y, s + 1) if s < 4 else (y + 1, 1)
    names = None
    tot = {}
    detail = []
    for y, s in qs:
        cur, prev = load(y, s), load(y, s - 1)
        cnt, n = {}, 0
        for code, r in cur.items():
            f = fm.get((code, y, s))
            if f is None:
                continue
            n += 1
            c = cands(r, prev.get(code))
            names = list(c)
            for k, v in c.items():
                bad = v is None or abs(round(v, 2) - f) > 0.02
                cnt[k] = cnt.get(k, 0) + bad
                tot[k] = tot.get(k, 0) + bad
            if any(v is not None and abs(round(v, 2) - f) > 0.02 for v in c.values()):
                detail.append({"q": f"{y}Q{s}", "code": code, "finmind": f, **{k: None if v is None else round(v, 2) for k, v in c.items()}})
        print(f"{y}Q{s} n={n} " + " ".join(f"{k}={cnt.get(k, 0)}" for k in names or []), flush=True)
    print("合計 " + " ".join(f"{k}={tot[k]}" for k in names or []))
    with open("eps_eval_detail.csv", "w", newline="", encoding="utf-8-sig") as fp:
        w = csv.DictWriter(fp, fieldnames=["q", "code", "finmind"] + (names or []))
        w.writeheader(); w.writerows(detail)


if __name__ == "__main__":
    main()
