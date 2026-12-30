"""類似股票（相近同業）：產業鏈節點重疊＋財報結構＋法說主題＋年報整理，給產業神經圖用。

演算法（2026-12-30 跟 Leo 一輪輪修出來的版本，細節見各函式註解）
  財報   近四季單季合計（data/financials/quarterly，只算一般業、營收 ≥3 億）：毛利率、費用率（毛利率−營益率）、資產/營收
  節點   data/industry/chain.csv ＋ config/industry_manual.csv（手動補的缺漏標籤，可刪）
         節點權重＝log(總檔數÷掛該節點的檔數)：IC設計這種大節點權重低，記憶體、隨身碟這種窄節點權重高
  重疊度 共同權重 ÷ max(較少一方權重, 0.5×較多一方權重)；任一方掛 >20 個節點時改用 ÷√(兩邊相乘)，擋住大同這類多角化公司
  補位   節點不重疊時，兩家法說 memo 講同一組具體主題（Jaccard ≥0.5）也可入選
  加分   法說主題相同 ＋0.15×J；年報整理（config/company）標籤加權 Jaccard×0.4、互相點名（母子、客戶、供應商）＋0.25，
         年報加分上限 0.35（避免有年報檔的公司互相偏高）
  門檻   重疊度 ≥0.3；財務距離 ≤3（共用權重 ≥8 或標籤相似 ≥0.25 時放寬到 3＋3×重疊度）
  排序   財務距離 ＋ 4×(1−重疊度)，取前 5，不夠像就少列
"""
import collections
import csv
import json
import math
import re
from pathlib import Path

SPEC = {"ai_server", "asic", "cowos", "hbm", "cpo", "switch", "cooling", "power", "pcb", "conn", "leo", "robot",
        "compound", "foundry", "grid", "drone"}
BIG = 20


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def tier(g, ox):
    if g >= 45 and ox < 20:
        return "M"
    return "A" if g >= 55 else "B" if g >= 35 else "C" if g >= 20 else "D" if g >= 10 else "E"


TIER_NAME = {"M": "高毛利低費用（晶圓／記憶體／利基零件；或機房、電信）", "A": "軟體／IP／平台", "B": "軟硬整合／高附加價值",
             "C": "自有產品製造", "D": "硬體轉售／代工", "E": "組裝／通路／低毛利"}


def load_fin(data_dir):
    qd = Path(data_dir) / "financials" / "quarterly"
    files = sorted(qd.glob("[0-9][0-9][0-9][0-9]Q[1-4].csv"))
    tabs = []
    for p in files:
        with p.open(encoding="utf-8") as fp:
            tabs.append((p.stem, list(csv.DictReader(fp))))
    if not tabs:
        return {}, []
    mx = max(len(t) for _, t in tabs)
    tabs = [t for t in tabs if len(t[1]) >= 0.8 * mx][-4:]  # 申報還沒齊的最新一季不用
    Q = [q for q, _ in tabs]
    d = collections.defaultdict(dict)
    for q, rows in tabs:
        for r in rows:
            d[r["code"]][q] = r
    out = {}
    for code, qs in d.items():
        if len(qs) < len(Q) or qs[Q[-1]]["type"] != "一般":
            continue

        def s(k):
            v = [_f(qs[q][k]) for q in Q]
            return None if any(x is None for x in v) else sum(v)
        rev, gp, op = s("q_revenue"), s("q_gross_profit"), s("q_operating_income")
        if not rev or rev <= 0 or gp is None or op is None:
            continue
        ta = _f(qs[Q[-1]]["total_assets"])
        r = dict(name=qs[Q[-1]]["name"], rev=rev / 1e5, gm=gp / rev * 100, opex=(gp - op) / rev * 100, ai=(ta / rev if ta else None))
        if r["rev"] >= 3 and -20 <= r["gm"] <= 99.5:
            out[code] = r
    return out, Q


def load_nodes(root, data_dir):
    nk = collections.defaultdict(set)
    for p in (Path(data_dir) / "industry" / "chain.csv", Path(root) / "config" / "industry_manual.csv"):
        if p.exists():
            with p.open(encoding="utf-8") as fp:
                for r in csv.DictReader(fp):
                    nk[r["code"]].add((r["industry"], r["node"]))
    return nk


def tag_tokens(d):
    toks = set()
    for t in d.get("tags") or []:
        for x in re.split("[／/、]", re.sub(r"（.*?）|\(.*?\)", "", t.get("tag") or "")):
            if x.strip():
                toks.add(x.strip())
    return toks


def compute(root, data_dir, companies, memo_links):
    """companies {代號: config/company dict}；memo_links [(代號, 主題)] 只放法說 memo 強連結。回傳 ({代號: 資料}, 季別)"""
    R, Q = load_fin(data_dir)
    nk_all = load_nodes(root, data_dir)
    NK = {c: nk_all[c] for c in R if nk_all.get(c)}
    TH = collections.defaultdict(set)
    for c, t in memo_links:
        if t in SPEC:
            TH[c].add(t)
    DF = collections.Counter(k for v in NK.values() for k in v)
    NN = len(NK) or 1
    IW = {k: math.log(NN / d) for k, d in DF.items()}
    WT = {c: sum(IW[k] for k in v) for c, v in NK.items()}
    CT = {c: tag_tokens(d) for c, d in companies.items()}
    CX = {c: json.dumps({k: d.get(k) for k in ("business", "chain", "customers", "suppliers", "watch")}, ensure_ascii=False)
          for c, d in companies.items()}
    TDF = collections.Counter(t for v in CT.values() for t in v)
    TN = max(len(CT), 1)
    TW = {t: math.log(TN / d) for t, d in TDF.items()}
    base = {c: re.sub(r"[-*].*$", "", r["name"]) for c, r in R.items()}

    def shw(a, b):
        return sum(IW[k] for k in NK[a] & NK[b])

    def osim(a, b):
        A, B = NK[a], NK[b]
        sh = A & B
        if not sh:
            return 0
        w, wa, wb = sum(IW[k] for k in sh), WT[a], WT[b]
        if max(len(A), len(B)) > BIG:
            return w / math.sqrt(wa * wb)
        return w / max(min(wa, wb), 0.5 * max(wa, wb))

    def tsim(a, b):
        A, B = TH.get(a, set()), TH.get(b, set())
        k = len(A & B)
        return k / len(A | B) if k else 0

    def ctag(a, b):
        A, B = CT.get(a), CT.get(b)
        if not A or not B:
            return 0
        u = sum(TW[t] for t in A | B)
        return sum(TW[t] for t in A & B) / u if u else 0

    def crel(a, b):
        nb, na = base[b], base[a]
        return 1 if (a in CX and len(nb) >= 2 and nb in CX[a]) or (b in CX and len(na) >= 2 and na in CX[b]) else 0

    def dist(a, b):
        a, b = R[a], R[b]
        la, lb = math.log(a["ai"] or 1), math.log(b["ai"] or 1)
        return abs(a["gm"] - b["gm"]) / 8 + abs(a["opex"] - b["opex"]) / 8 + abs(la - lb) / 0.7

    out = {}
    codes = sorted(NK)
    for a in codes:
        cand = []
        for b in codes:
            if b == a:
                continue
            s = osim(a, b)
            t = tsim(a, b)
            if s < 0.3 and t >= 0.5:
                s = 0.3 + 0.2 * t
            if s <= 0 and t <= 0:
                ct = ctag(a, b)
                if ct <= 0:
                    continue
            else:
                ct = ctag(a, b)
            cr = crel(a, b)
            s = min(1, s + 0.15 * t + min(0.35, 0.4 * ct + 0.25 * cr * (s > 0 or ct > 0)))
            if s < 0.3:
                continue
            d = dist(a, b)
            cap = 3 + 3 * min(s, 1) if shw(a, b) >= 8 or ct >= 0.25 else 3
            if d > cap:
                continue
            cand.append((d + 4 * (1 - s), b, s))
        cand.sort()
        r = R[a]
        out[a] = {"tier": tier(r["gm"], r["opex"]), "gm": round(r["gm"], 1), "opex": round(r["opex"], 1),
                  "peers": [[b, round(s, 2)] for _, b, s in cand[:5]]}
    return out, Q
