"""投信 TWAP／同步大單偵測（monitor.py 會載入，也可以單獨拿逐秒資料回放）

依據 2026/6 00919 換股的逐筆分析（start_twap.md）：
  - 開始那一刻常有好幾檔成分股「同一秒」一起出大單（一籃子下單）
  - 之後每檔固定一個張數，約每 19～40 秒（多半 30 秒，落在每分鐘 :01–02、:31–32 秒）成交一筆，做到 13:22 左右
  - 平常日也有 5～14% 的檔日看起來像規律單，所以要「好幾檔一起出現」才報投信開始

輸入是一筆一筆的快照（monitor.py 統一格式）：code ts cumvol last_vol tick_type price。
相鄰兩筆快照的累積量差 dv＝這段時間的成交張數；Sponsor Pro 每秒一筆，
TWAP 單那一秒通常只有它一筆，所以 last_vol（最後一筆張數）就是 TWAP 張數。
"""
import datetime as dt
from collections import defaultdict, deque

TZ = dt.timezone(dt.timedelta(hours=8))
SIDE_NAME = {"add": "納入", "del": "剔除", "": ""}
SIDE_TICK = {"add": 1, "del": 2}       # 納入看外盤、剔除看內盤
TYPES = ("同步大單", "TWAP規律單", "投信開始TWAP")


def hms(ts):
    return dt.datetime.fromtimestamp(ts, TZ).strftime("%H:%M:%S")


def load_list(path):
    """twap_list.txt：一行「代號 add/del 備註」，# 開頭是註解"""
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


class TwapDetector:
    def __init__(self, cfg, info, sides):
        self.cfg, self.info, self.sides = cfg, info, sides
        self.prev = {}                              # code -> (ts, cumvol)
        self.obs = defaultdict(deque)               # code -> deque[(ts, size, dv, tick_type, price)]
        self.state = {}                             # code -> (size, gap, start_ts)
        self.big = deque()                          # (ts, code, dv, tick_type, price)
        self.last_big = {}                          # code -> (ts, dv, tick_type)
        self.sync_last = 0
        self.basket_done = defaultdict(int)         # side -> 已報到幾檔

    def name(self, code):
        return self.info.get(code, {}).get("name", "")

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
        size = q.get("last_vol") or dv
        o = self.obs[code]
        o.append((ts, size, dv, q.get("tick_type") or 0, q.get("price")))
        keep = self.cfg["twap_window_min"] * 60 + 60
        while o and ts - o[0][0] > keep:
            o.popleft()
        out = []
        avg = self.info.get(code, {}).get("avg_vol", 0)
        tt = q.get("tick_type") or 0
        want = SIDE_TICK.get(self.sides[code])
        if (dv >= max(self.cfg["big_min_lots"], avg * self.cfg["big_pct_avg_vol"] / 100)
                and not (want and tt and tt != want)        # 大單要是 ETF 方向（納入外盤、剔除內盤）
                and not (code in self.state and size == self.state[code][0])):  # 已知的 TWAP 單不算
            self.big.append((ts, code, dv, tt, q.get("price")))
            self.last_big[code] = (ts, dv, tt)
        a = self.check_twap(code, ts, q.get("price"), size) if size >= self.cfg["twap_min_lots"] else None
        if a:
            out.append(a)
        return out

    # ---- 單檔規律單 ----
    def find_pattern(self, code, ts, size):
        """最近 N 分鐘裡張數＝size 的成交，間隔是否幾乎固定"""
        c = self.cfg
        hits = [(t, tt) for t, sz, dv, tt, _ in self.obs[code] if sz == size and ts - t <= c["twap_window_min"] * 60]
        ts_ = []
        for t, _ in hits:                           # 3 秒內重複的算同一筆
            if not ts_ or t - ts_[-1] > 3:
                ts_.append(t)
        if len(ts_) < c["twap_min_hits"]:
            return None
        gaps = [b - a for a, b in zip(ts_, ts_[1:])]
        g = sorted(gaps)[len(gaps) // 2]
        lo, hi = c["twap_gap_range"]
        if not lo <= g <= hi:
            return None
        tol = max(2, 0.1 * g)
        ok = 0
        for x in gaps:                              # 中間漏抓一筆也算（間隔是中位數的 2 倍）
            k = max(1, round(x / g))
            if k <= 2 and abs(x - k * g) <= tol:
                ok += 1
        if ok / len(gaps) < c["twap_regular_ratio"]:
            return None
        ext = sum(1 for _, tt in hits if tt == 1)
        ins = sum(1 for _, tt in hits if tt == 2)
        return len(ts_), size, g, ts_[0], ext, ins

    def check_twap(self, code, ts, price, size):
        best = self.find_pattern(code, ts, size)
        if not best:
            return None
        n, size, gap, start, ext, ins = best
        old = self.state.get(code)
        if old and old[0] == size:
            return None
        self.state[code] = (size, gap, start)
        side = self.sides.get(code, "")
        d = "外盤為主" if ext > ins else "內盤為主" if ins > ext else "內外盤不明"
        warn = ""
        if side in SIDE_TICK and ext + ins and (ext > ins) != (side == "add"):
            warn = "（方向跟名單相反）"
        return {"code": code, "name": self.name(code), "price": price or "", "chg": None, "ts": ts,
                "type": "TWAP規律單",
                "detail": f"{SIDE_NAME[side]} 每 {gap:.0f} 秒 {size:,.0f} 張，{hms(start)} 起 {n} 筆，{d}{warn}"}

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
        for code, (size, gap, start) in self.state.items():
            if ts - start <= win * 3:
                by_side[self.sides.get(code, "")].append((start, code, size, gap))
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
