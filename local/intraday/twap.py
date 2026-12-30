"""投信 TWAP／同步大單偵測（monitor.py 會載入，也可以單獨拿逐秒資料回放）

依據 2026/6 00919 換股的逐筆分析（start_twap.md）：
  - 開始那一刻常有好幾檔成分股「同一秒」一起出大單（一籃子下單）
  - 之後每檔固定一個張數，約每 19～40 秒（多半 30 秒，落在每分鐘 :01–02、:31–32 秒）成交一筆，做到 13:22 左右
  - 平常日也有 5～14% 的檔日看起來像規律單，所以要「好幾檔一起出現」才報投信開始

輸入是一筆一筆的快照（monitor.py 統一格式）：code ts cumvol last_vol tick_type price。
相鄰兩筆快照的累積量差 dv＝這段時間的成交張數；Sponsor Pro 每秒一筆，
TWAP 單那一秒通常只有它一筆，所以 last_vol（最後一筆張數）就是 TWAP 張數。
"""
import bisect
import datetime as dt
from collections import Counter, defaultdict, deque

TZ = dt.timezone(dt.timedelta(hours=8))
SIDE_NAME = {"add": "納入", "del": "剔除", "": ""}
SIDE_TICK = {"add": 1, "del": 2}       # 納入看外盤、剔除看內盤
TYPES = ("同步大單", "TWAP規律單", "投信開始TWAP")


def hms(ts):
    return dt.datetime.fromtimestamp(ts, TZ).strftime("%H:%M:%S")


def in_auction(ts):
    """開盤 09:00:30 前、收盤 13:25 後是集合競價撮合（一次成交一大筆），不算大單／TWAP"""
    t = dt.datetime.fromtimestamp(ts, TZ)
    sec = t.hour * 3600 + t.minute * 60 + t.second
    return sec < 9 * 3600 + 30 or sec >= 13 * 3600 + 25 * 60


def load_list(path):
    """twap_list.txt：一行「代號 add/del ETF代號(選填，多檔用 + 連) 標籤(選填)」，# 開頭是註解"""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                ln = ln.split("#")[0].split()
                if ln:
                    side = ln[1].lower() if len(ln) > 1 and ln[1].lower() in ("add", "del") else ""
                    out[ln[0]] = side
    except FileNotFoundError:
        pass
    return out


def load_list_etf(path):
    """twap_list.txt 第三欄若是 ETF 代號（例：3680 add 00929），晚上對答案就對那檔 ETF 的持股變化；沒寫的對 00919"""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                ln = ln.split("#")[0].split()
                if len(ln) > 2 and ln[2].startswith("00") and ln[2][:4].isdigit():
                    out[ln[0]] = ln[2].upper()
    except FileNotFoundError:
        pass
    return out


def load_list_label(path):
    """twap_list.txt 第四欄起＝警示上的標籤（例：3264 add 00918 00918預測 → 警示寫「納入（00918預測）」）"""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                ln = ln.split("#")[0].split()
                if len(ln) > 3:
                    out[ln[0]] = " ".join(ln[3:])
    except FileNotFoundError:
        pass
    return out


class TwapDetector:
    """同一檔可以同時有好幾組規律單（不同張數，或同張數不同節奏），每組各自追蹤、推估全天張數。"""

    def __init__(self, cfg, info, sides):
        self.cfg, self.info, self.sides = cfg, info, sides
        self.etf = {}                               # code -> 對答案用的 ETF（twap_list.txt 第三欄，多檔用 + 連）
        self.label = {}                             # code -> 警示標籤（第四欄起）
        self.prev = {}                              # code -> (ts, cumvol)
        # 同張數同方向累積（12/22 Leo「全部都怪 改吧」）：每檔整天「這一秒只有一筆成交」的 (張數, 內外盤) 次數
        # 12/16～12/21 對 00919 實際：連續規律單只抓到 31%，這個方法 46%，方向一樣對
        self.cnt = defaultdict(Counter)             # code -> Counter[(size, tick_type)]
        self.nsec = Counter()                       # code -> 有成交的秒數
        self.nclean = Counter()                     # code -> 只有一筆成交的秒數
        self.obs = defaultdict(deque)               # code -> deque[(ts, size, dv, tick_type, price)]
        self.pats = defaultdict(list)               # code -> [組]（dict：size gap start last n ext ins）
        self.big = deque()                          # (ts, code, dv, tick_type, price)
        self.last_big = {}                          # code -> (ts, dv, tick_type)
        self.sync_last = 0
        self.basket_done = defaultdict(int)         # side -> 已報到幾檔
        self.left_factor = {}                       # 估的小時 -> 剩餘張數實現率（沒有歷史就 1）

    def name(self, code):
        return self.info.get(code, {}).get("name", "")

    @property
    def state(self):
        """相容舊介面：每檔最早開始的那組 (size, gap, start)"""
        out = {}
        for code, ps in self.pats.items():
            if ps:
                p = min(ps, key=lambda p: p["start"])
                out[code] = (p["size"], p["gap"], p["start"])
        return out

    def end_ts(self, ts):
        """TWAP 每天做到幾點（預設 13:25 前，之後是收盤競價）"""
        hh, mm = (int(x) for x in self.cfg["twap_end"].split(":"))
        d = dt.datetime.fromtimestamp(ts, TZ)
        return d.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()

    def projection(self, p, ts):
        """已成交、預估全天、剩下幾張。還在做的組：剩下次數＝(結束時間−最後一筆)÷間隔"""
        done = p["n"] * p["size"]
        # 快照會漏一兩筆，3 倍間隔就判停太快（12/18 Leo：還沒停就變灰）
        active = ts - p["last"] <= max(6 * p["gap"], 120) + 5
        left_n = max(0, int((self.end_ts(ts) - p["last"]) // p["gap"])) if active else 0
        left_raw = left_n * p["size"]
        # 很多組會提早停：剩下的張數乘上「過去這個時段估的剩餘實際做到幾成」（monitor 晚上對答案算出來）
        f = self.left_factor.get(dt.datetime.fromtimestamp(ts, TZ).hour, 1.0) if left_raw else 1.0
        left = left_raw * f
        return {"size": p["size"], "gap": p["gap"], "start": p["start"], "last": p["last"], "n": p["n"],
                "done": done, "left": left, "left_raw": left_raw, "est": done + left, "active": active,
                "dir": 1 if p["ext"] > p["ins"] else 2 if p["ins"] > p["ext"] else 0}

    def vol_est(self, code, ts):
        """同張數同方向累積：用今天偵測到的規律單張數 S，數「這一秒只有一筆 S 張」的外盤（或內盤）次數，
        扣掉反方向同張數的次數（散戶雙向都有），再除以「只有一筆成交的秒數比例」補回同秒混單漏掉的。
        方向：名單 add＝外盤、del＝內盤；方向未定的用規律單多數方向。回傳 (已做張數 帶正負, 估全天, 張數清單) 或 None"""
        pats = self.pats.get(code, [])
        if not pats:
            return None
        side = self.sides.get(code, "")
        if side in SIDE_TICK:
            want = SIDE_TICK[side]
        else:
            ext, ins = sum(p["ext"] for p in pats), sum(p["ins"] for p in pats)
            if ext == ins:
                return None
            want = 1 if ext > ins else 2
        sizes = sorted({p["size"] for p in pats if (p["ext"] > p["ins"]) == (want == 1)})
        if not sizes or not self.nsec[code]:
            return None
        cf = max(self.nclean[code] / self.nsec[code], 0.3)
        c = self.cnt[code]
        done = sum(max(0, c[(sz, want)] - c[(sz, 3 - want)]) * sz for sz in sizes) / cf
        done = done if want == 1 else -done
        d = dt.datetime.fromtimestamp(ts, TZ)
        t0 = d.replace(hour=9, minute=0, second=30, microsecond=0).timestamp()
        frac = min(1.0, (ts - t0) / (self.end_ts(ts) - t0)) if ts > t0 else 0
        return done, (done / frac if frac >= 0.05 else None), sizes

    def summary(self, code, ts):
        return [self.projection(p, ts) for p in sorted(self.pats.get(code, []), key=lambda p: p["start"])]

    # ---- 每筆快照 ----
    def update(self, q):
        code, cum = q["code"], q["cumvol"]
        if code not in self.sides or cum is None:
            return []
        ts = q["ts"]
        p = self.prev.get(code)
        self.prev[code] = (ts, cum)
        if p is None or cum <= p[1] or ts < p[0]:
            return []
        dv = cum - p[1]
        if in_auction(ts):
            return []                                # 競價撮合那一筆不是投信的單
        size = q.get("last_vol") or dv
        tt = q.get("tick_type") or 0
        if True:                                     # 同張數同方向累積用（見 vol_est）
            self.nsec[code] += 1
            if size == dv:
                self.nclean[code] += 1
                if tt:
                    self.cnt[code][(size, tt)] += 1
        o = self.obs[code]
        o.append((ts, size, dv, tt, q.get("price")))
        keep = self.cfg["twap_window_min"] * 60 + 60
        while o and ts - o[0][0] > keep:
            o.popleft()
        out = []
        avg = self.info.get(code, {}).get("avg_vol", 0)
        want = SIDE_TICK.get(self.sides[code])
        known = self.extend(code, ts, size, tt)      # 接上已知的組
        if (dv >= max(self.cfg["big_min_lots"], avg * self.cfg["big_pct_avg_vol"] / 100)
                and not (want and tt and tt != want)        # 大單要是 ETF 方向（納入外盤、剔除內盤）
                and not known                               # 已知的 TWAP 單不算
                and want):                                  # 同步大單只看名單（納入／剔除）；其他股票大單太常見
            self.big.append((ts, code, dv, tt, q.get("price")))
            self.last_big[code] = (ts, dv, tt)
        if not known and size >= self.cfg["twap_min_lots"]:
            a = self.check_twap(code, ts, q.get("price"), size)
            if a:
                out.append(a)
        return out

    def extend(self, code, ts, size, tt):
        """這筆是不是某一組的下一筆（間隔 1～2 倍 ±容許秒數）"""
        tol = self.cfg["twap_tol_sec"]
        for p in self.pats.get(code, []):
            if p["size"] != size:
                continue
            x = ts - p["last"]
            k = round(x / p["gap"])
            if 1 <= k <= 4 and abs(x - k * p["gap"]) <= tol:
                p["last"], p["n"] = ts, p["n"] + 1
                p["ext" if tt == 1 else "ins" if tt == 2 else "unk"] += 1
                return True
            if abs(x) <= 2:                             # 同一筆（同一秒重複快照）
                return True
        return False

    # ---- 單檔規律單 ----
    def find_pattern(self, code, ts, size):
        """最近 N 分鐘裡張數＝size 的成交（扣掉已知組的），找「從最新一筆往回、間隔固定」的最長序列。
        同張數的零股散單很多時（例如 1 張），隨便哪個間隔都對得上 → 用機率擋掉：
        偶然對上的機率 ≈ 候選間隔數 × (該張數出現密度 × 容許寬度)^(筆數−1)，要小於 twap_max_chance。"""
        c = self.cfg
        win = c["twap_window_min"] * 60
        tol = c["twap_tol_sec"]
        mine = [p for p in self.pats.get(code, []) if p["size"] == size]
        times, tts = [], []
        for t, sz, dv, tt, _ in self.obs[code]:
            if sz == size and ts - t <= win:
                if any(t <= p["last"] + tol and abs((t - p["last"]) - round((t - p["last"]) / p["gap"]) * p["gap"]) <= tol for p in mine):
                    continue                            # 已知那組已收進去的，不再拿來找新組
                # （12/18：原本連「組停了之後」落在舊節奏上的也排除，extend 又只接 4 倍間隔內 → 停一下再開就永遠接不回來）
                if times and t - times[-1] <= 2:        # 2 秒內重複的算同一筆
                    continue
                times.append(t)
                tts.append(tt)
        if len(times) < c["twap_min_hits"]:
            return None
        span = max(ts - times[0], 60)
        dens = len(times) / span
        p1 = min(1.0, dens * (2 * tol + 1))
        lo, hi = c["twap_gap_range"]
        cands = (hi - lo + 1) * min(3, len(times))
        if cands * p1 ** (len(times) - 1) > c["twap_max_chance"]:
            return None                                 # 全部都對上也不夠顯著（散單太密），不用找
        best = None
        for anchor_i in range(len(times) - 1, max(-1, len(times) - 4), -1):
            anchor = times[anchor_i]
            for g in range(lo, hi + 1):
                ref, idx, miss, misses = anchor, [anchor_i], 0, 0
                j = anchor_i - 1
                while True:
                    exp = ref - g
                    if exp < times[0] - tol:
                        break
                    k = bisect.bisect_left(times, exp - tol, 0, max(j + 1, 0))
                    if k <= j and abs(times[k] - exp) <= tol:
                        ref, j, miss = times[k], k - 1, 0
                        idx.append(k)
                    else:
                        miss += 1
                        if miss > 1:
                            break
                        misses += 1
                        ref = exp
                n = len(idx)
                if n < c["twap_min_hits"]:
                    continue
                score = n - misses                       # 漏越多越差：真 29 秒的序列用 14 秒去套會一半落空
                if best is None or score > best[0] or (score == best[0] and n > best[1]):
                    best = (score, n, g, idx)
        if not best:
            return None
        _, n, g, idx = best
        if cands * p1 ** (n - 1) > c["twap_max_chance"]:
            return None
        idx.sort()
        pts = [times[i] for i in idx]
        steps = [(b - a) / max(1, round((b - a) / g)) for a, b in zip(pts, pts[1:])]
        g = sorted(steps)[len(steps) // 2]
        ext = sum(1 for i in idx if tts[i] == 1)
        ins = sum(1 for i in idx if tts[i] == 2)
        return n, size, g, pts[0], pts[-1], ext, ins, pts

    def check_twap(self, code, ts, price, size):
        best = self.find_pattern(code, ts, size)
        if not best:
            return None
        n, size, gap, start, last, ext, ins, pts = best
        for p in self.pats[code]:                       # 同張數同節奏已經有了（例如斷掉又接上）→ 併回去
            r = gap / p["gap"]
            harm = any(abs(r - k) <= 0.06 * k or abs(1 / r - k) <= 0.06 * k for k in (1, 2, 3))
            if p["size"] == size and harm:
                new = sum(1 for t in pts if t > p["last"] + 2)   # 停了又開：只加舊組之後的筆數（原本取 max 會少算）
                if new:
                    p["n"] += new
                    p["unk"] += new
                    p["last"] = max(p["last"], last)
                    p["gap"] = gap                      # 節奏改了（例如 31→61 秒）照新節奏估
                return None
        p = {"size": size, "gap": gap, "start": start, "last": last, "n": n, "ext": ext, "ins": ins, "unk": n - ext - ins}
        self.pats[code].append(p)
        pr = self.projection(p, ts)
        side = self.sides.get(code, "")
        d = "外盤為主" if ext > ins else "內盤為主" if ins > ext else "內外盤不明"
        warn = ""
        if side in SIDE_TICK and ext + ins and (ext > ins) != (side == "add"):
            warn = "（方向跟名單相反）"
        k = len(self.pats[code])
        return {"code": code, "name": self.name(code), "price": price or "", "chg": None, "ts": ts,
                "type": "TWAP規律單",
                "detail": f"{SIDE_NAME[side]}{'（%s）' % self.label[code] if code in self.label else ''}{'第 %d 組 ' % k if k > 1 else ''}每 {gap:.0f} 秒 {size:,.0f} 張，{hms(start)} 起 {n} 筆，{d}{warn}；"
                          f"已成交 {pr['done']:,.0f} 張，做到 {self.cfg['twap_end']} 估全天 {pr['est']:,.0f} 張、還剩 {pr['left']:,.0f} 張"}

    # ---- 跨股：同步大單、投信開始 TWAP ----
    def cross_check(self, ts):
        out = []
        c = self.cfg
        while self.big and ts - self.big[0][0] > 60:
            self.big.popleft()
        if self.big and ts - self.sync_last > 60:
            last = self.big[-1][0]
            grp = {}
            for t, code, dv, tt, px in self.big:
                if abs(t - last) <= c["sync_sec"] and t > self.sync_last:
                    if code not in grp or dv > grp[code][0]:
                        grp[code] = (dv, tt, px)
            if len(grp) >= c["sync_min"]:
                self.sync_last = last
                sides = defaultdict(int)
                for code in grp:
                    sides[self.sides.get(code, "")] += 1
                parts = [f"{code}{self.name(code)} {dv:,.0f}張{'外' if tt == 1 else '內' if tt == 2 else ''}"
                         for code, (dv, tt, px) in sorted(grp.items(), key=lambda x: -x[1][0])]
                tag = "、".join(f"{SIDE_NAME[k]}{v}檔" for k, v in sides.items() if k)
                out.append({"code": "", "name": tag or "名單", "price": "", "chg": 0, "ts": last, "type": "同步大單",
                            "detail": f"{hms(last)} 前後 {c['sync_sec']} 秒 {len(grp)} 檔：" + "、".join(parts)})
        win = c["twap_window_min"] * 60
        by_side = defaultdict(list)
        for code, (size, gap, start) in self.state.items():   # 每檔最早的那組
            if ts - start <= win * 3:
                if self.sides.get(code) in SIDE_TICK:          # 投信一籃子只看名單；其他股票的規律單各自報
                    by_side[self.sides[code]].append((start, code, size, gap))
        for side, lst in by_side.items():
            lst.sort()
            # 開始時間落在同一個 10 分鐘內的最多幾檔
            best = []
            for i in range(len(lst)):
                grp = [x for x in lst[i:] if x[0] - lst[i][0] <= win]
                if len(grp) > len(best):
                    best = grp
            n = len(best)
            done = self.basket_done[side]
            if n >= c["twap_basket_min"] and (done == 0 or n >= done * 2):
                self.basket_done[side] = n
                gaps = sorted(g for _, _, _, g in best)
                parts = "、".join(f"{code}{self.name(code)} {size:,.0f}張" for _, code, size, _ in best)
                out.append({"code": "", "name": SIDE_NAME[side] or "名單", "price": "", "chg": 0, "ts": ts,
                            "type": "投信開始TWAP",
                            "detail": f"{n} 檔出現規律單，最早 {hms(best[0][0])}，間隔約 {gaps[len(gaps)//2]:.0f} 秒：{parts}"})
        return out


def replay_into(det, path, codes=None, show=None):
    """把逐秒紀錄（monitor 的 logs/tape_日期.csv）餵進 det，回傳筆數；show(alert) 可印出過程"""
    import csv
    import os
    import re
    ds = re.search(r"(\d{8})", os.path.basename(path)).group(1)
    base = dt.datetime(int(ds[:4]), int(ds[4:6]), int(ds[6:]), tzinfo=TZ).timestamp()
    num = lambda v: float(v) if v not in ("", None) else None
    n = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            if codes and r.get("code") not in codes:
                continue
            try:
                hh, mm, ss = r["time"].split(":")
                q = {"code": r["code"], "ts": base + int(hh) * 3600 + int(mm) * 60 + float(ss),
                     "cumvol": num(r["cum_vol"]), "last_vol": num(r["last_vol"]),
                     "tick_type": int(r["tick_type"] or 0), "price": num(r["price"])}
            except (KeyError, ValueError):
                continue
            n += 1
            for a in det.update(q):
                if show:
                    show(a)
    det.big.clear()                                  # 回放的大單不拿來報同步大單
    return n


# ---- 回放：python twap.py logs/tape_20261214.csv [代號 ...] ----
def replay(path, codes=None):
    import os
    import monitor
    cfg = dict(monitor.DEFAULT_CONFIG)
    try:
        cfg.update(monitor.json.load(open(os.path.join(monitor.HERE, "config.json"), encoding="utf-8")))
    except (OSError, ValueError):
        pass
    for k, old in monitor.OLD_DEFAULTS.items():
        if cfg.get(k) == old:
            cfg[k] = monitor.DEFAULT_CONFIG[k]
    sides = load_list(os.path.join(monitor.HERE, "twap_list.txt"))
    codes = set(codes or [])
    for c in codes:
        sides.setdefault(c, "")
    det = TwapDetector(cfg, {}, sides)
    last = [0]

    def show(a):
        print(hms(a["ts"]), a["code"], a["detail"])
    replay_into(det, path, codes or None, show)
    last = max((p["last"] for ps in det.pats.values() for p in ps), default=0)
    print(f"\n== 到 {hms(last)} 各組 ==")
    for c in sorted(det.pats):
        for p in det.summary(c, last):
            print(f"{c} 每 {p['gap']:.1f} 秒 {p['size']:g} 張  {hms(p['start'])}～{hms(p['last'])} {p['n']} 筆 "
                  f"{'外' if p['dir'] == 1 else '內' if p['dir'] == 2 else '?'}  已 {p['done']:,.0f}／估全天 {p['est']:,.0f}／剩 {p['left']:,.0f}"
                  + ("" if p["active"] else "（已停）"))


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法：python twap.py logs/tape_YYYYMMDD.csv [代號 ...]")
    else:
        replay(sys.argv[1], sys.argv[2:])
