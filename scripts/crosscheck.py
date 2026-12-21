#!/usr/bin/env python3
"""資料交叉驗證：本來可以互相印證的數字，對不上就報出來（資料健檢 health.py 的「交叉驗證」區）。

原始資料彼此對照（data/，最近 DAYS 個交易日）
  x-inst-sum     三大法人合計 ＝ 外資 ＋ 外資自營商 ＋ 投信 ＋ 自營商（每檔）
  x-inst-vol     單一法人買賣超股數 > 當天成交股數（多半是鉅額交易或公開收購，只提醒）
  x-margin-eq    融資／融券：今日餘額 ＝ 前日餘額 ＋ 買進 − 賣出 − 現金(券)償還（每檔）
  x-margin-sum   融資融券合計（margin/summary.csv）＝ 個股加總；融資水位 level.csv ＝ summary.csv
  x-inst-amt     證交所／櫃買公布的法人買賣金額 ≈ 個股買賣超張數 × 收盤 加總（櫃買官方不含 ETF）
  x-fut-oi       期貨法人未平倉：淨額 ＝ 多方 − 空方
  x-closegap     收盤利差的收盤價 ＝ 當天收盤價
網站 JSON 對原始資料、各頁同一個數字（有給 site_dir 才查，網站建置時跑）
  x-site-daily   每日行情 JSON ＝ 股價 CSV
  x-site-chips   法人籌碼頁個股張數 ＝ chips CSV；大盤法人金額 ＝ 大盤頁
  x-site-trust   投信頁張數 ＝ chips CSV；被動＋主動＋非ETF ＝ 合計
  x-site-margin  融資券頁餘額 ＝ margin CSV；大盤頁融資金額 ＝ summary.csv
  x-site-market  大盤頁加權指數、成交值、漲跌家數 ＝ 指數檔／股價 CSV
  x-site-etf     ETF 持股頁本次／前次股數 ＝ ETF 持股 CSV
  x-site-closegap 收盤利差頁「ETF 增減」＝ 各 ETF 一天期持股增減加總（實物申贖除外）
  x-site-liq     成交值濾網 ＝ 近 5 日平均成交值

等級：error ＝ 同一個數字兩邊不一樣（程式或資料錯）；warn ＝ 定義接近、差太多值得看。
"""
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

DAYS = 5          # 原始資料查最近幾個交易日
SHOW = 5          # 訊息裡列幾個例子
# 官方法人金額 vs 張數 × 收盤：2025-12～2026-12 實測 250 天的最大差距再放寬
INST_AMT_TOL = {("TWSE", "f"): (60e8, 0.06), ("TWSE", "t"): (12e8, 0.10),
                ("TPEx", "f"): (15e8, 0.10), ("TPEx", "t"): (4e8, 0.10)}


def _f(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = s.strip()
    try:
        return float(s) if s else None
    except ValueError:
        return None


def _read(p):
    with open(p, encoding="utf-8-sig") as fp:
        return list(csv.DictReader(fp))


def _iso(ymd):
    return f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"


class Ctx:
    def __init__(self, data_dir, site_dir=None, root=None):
        self.data = Path(data_dir)
        self.site = Path(site_dir) / "data" if site_dir else None
        self.root = Path(root) if root else self.data.parent
        files = sorted((f for f in self.data.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv") if re.fullmatch(r"\d{8}", f.stem)),
                       key=lambda p: p.name)
        self.price_files = {f.stem: f for f in files}
        self.tdays = [f.stem for f in files]
        self._px, self._chips, self._margin = {}, {}, {}

    def recent(self, n=DAYS):
        return self.tdays[-n:]

    def px(self, ymd):
        if ymd not in self._px:
            f = self.price_files.get(ymd)
            self._px[ymd] = {r["code"].strip(): r for r in _read(f)} if f else {}
        return self._px[ymd]

    def chips(self, ymd):
        if ymd not in self._chips:
            f = self.data / "chips" / ymd[:4] / f"{ymd}.csv"
            self._chips[ymd] = {r["code"].strip(): r for r in _read(f)} if f.exists() else None
        return self._chips[ymd]

    def margin(self, ymd):
        if ymd not in self._margin:
            f = self.data / "margin" / ymd[:4] / f"{ymd}.csv"
            self._margin[ymd] = {r["code"].strip(): r for r in _read(f)} if f.exists() else None
        return self._margin[ymd]

    def sjson(self, rel):
        p = self.site / rel if self.site else None
        if not p or not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))


class Out:
    def __init__(self):
        self.items = []

    def add(self, key, name, bad, n_checked, date=None, level="error", note="", path=None):
        """bad：[(說明字串), …]。"""
        if n_checked == 0 and not bad:
            return
        if bad:
            msg = f"{len(bad)} 筆對不上（共查 {n_checked} 筆）：" + "；".join(bad[:SHOW]) + ("…" if len(bad) > SHOW else "")
            if note:
                msg += f"。{note}"
            lv = level
        else:
            msg, lv = f"一致（查 {n_checked} 筆）", "ok"
        it = {"kind": "xcheck", "id": key, "name": name, "level": lv, "date": date, "msg": msg, "src": []}
        if path is not None:
            it["_path"] = Path(path)
        self.items.append(it)


def _n(x, nd=0):
    return f"{x:,.{nd}f}" if x is not None else "空"


# ───────────── 原始資料彼此對照 ─────────────
def chk_inst_sum(c, o):
    bad, n, last = [], 0, None
    for d in c.recent():
        rows = c.chips(d)
        if not rows:
            continue
        last = d
        for code, r in rows.items():
            v = [_f(r.get(k)) for k in ("f_net", "fd_net", "t_net", "d_net", "inst_net")]
            if any(x is None for x in v):
                continue
            n += 1
            if abs(sum(v[:4]) - v[4]) > 0.5:
                bad.append(f"{_iso(d)} {code} 外{_n(v[0])}+外自{_n(v[1])}+投{_n(v[2])}+自{_n(v[3])}≠合計{_n(v[4])}")
    o.add("x-inst-sum", "三大法人合計＝各法人加總", bad, n, last and _iso(last))


def chk_inst_vol(c, o):
    bad, n, d = [], 0, None
    for d in c.recent(1):
        rows, px = c.chips(d), c.px(d)
        for code, r in (rows or {}).items():
            vol = _f((px.get(code) or {}).get("volume"))
            if vol is None:
                continue
            for k, nm in (("f_net", "外資"), ("t_net", "投信"), ("d_net", "自營商")):
                x = _f(r.get(k))
                if x is None:
                    continue
                n += 1
                if abs(x) > vol + 1000:
                    bad.append(f"{code}{r.get('name', '')} {nm} {x / 1000:+,.0f} 張 > 成交 {vol / 1000:,.0f} 張")
    o.add("x-inst-vol", "法人買賣超不超過成交量", bad, n, d and _iso(d), level="warn",
          note="成交量不含鉅額交易，公開收購、鉅額轉讓會這樣；不是這兩種就是資料錯")


def chk_margin(c, o):
    bad, n, last = [], 0, None
    sums = defaultdict(float)
    for d in c.recent():
        rows = c.margin(d)
        if not rows:
            continue
        last = d
        for code, r in rows.items():
            v = {k: _f(r.get(k)) for k in ("fin_prev", "fin_buy", "fin_sell", "fin_cash", "fin_bal",
                                            "sht_prev", "sht_buy", "sht_sell", "sht_cash", "sht_bal")}
            if None not in (v["fin_prev"], v["fin_buy"], v["fin_sell"], v["fin_cash"], v["fin_bal"]):
                n += 1
                if abs(v["fin_prev"] + v["fin_buy"] - v["fin_sell"] - v["fin_cash"] - v["fin_bal"]) > 0.5:
                    bad.append(f"{_iso(d)} {code} 融資 前日{_n(v['fin_prev'])}+買{_n(v['fin_buy'])}−賣{_n(v['fin_sell'])}"
                               f"−現償{_n(v['fin_cash'])}≠餘額{_n(v['fin_bal'])}")
            if None not in (v["sht_prev"], v["sht_buy"], v["sht_sell"], v["sht_cash"], v["sht_bal"]):
                n += 1
                if abs(v["sht_prev"] - v["sht_buy"] + v["sht_sell"] - v["sht_cash"] - v["sht_bal"]) > 0.5:
                    bad.append(f"{_iso(d)} {code} 融券 前日{_n(v['sht_prev'])}−買{_n(v['sht_buy'])}+賣{_n(v['sht_sell'])}"
                               f"−現券{_n(v['sht_cash'])}≠餘額{_n(v['sht_bal'])}")
            if v["fin_bal"] is not None:
                sums[(_iso(d), r["market"], "fin")] += v["fin_bal"]
            if v["sht_bal"] is not None:
                sums[(_iso(d), r["market"], "sht")] += v["sht_bal"]
    o.add("x-margin-eq", "融資券餘額＝前日＋買−賣−償還", bad, n, last and _iso(last))

    sp, lp = c.data / "margin" / "summary.csv", c.data / "margin" / "level.csv"
    if not sp.exists():
        return
    summ = _read(sp)
    want = {_iso(d) for d in c.recent()}
    bad, n = [], 0
    for r in summ:
        if r["date"] not in want:
            continue
        for k, col, tol in (("fin", "fin_lots", 0.001), ("sht", "sht_lots", 0.01)):
            s = sums.get((r["date"], r["market"], k))
            x = _f(r.get(col))
            if s is None or x is None:
                continue
            n += 1
            if abs(x - s) > max(1, tol * s):
                bad.append(f"{r['date']} {r['market']} {'融資' if k == 'fin' else '融券'}合計 {_n(x)} 張，個股加總 {_n(s)} 張")
    if lp.exists():
        lv = {(r["date"], r["market"]): r for r in _read(lp)}
        for r in summ:
            if r["date"] not in want or (r["date"], r["market"]) not in lv:
                continue
            l = lv[(r["date"], r["market"])]
            for col in ("fin_lots", "fin_amount", "sht_lots"):
                n += 1
                if _f(l.get(col)) != _f(r.get(col)):
                    bad.append(f"{r['date']} {r['market']} 融資水位 {col} {l.get(col)} ≠ 融資融券合計 {r.get(col)}")
    o.add("x-margin-sum", "融資券大盤合計＝個股加總", bad, n, last and _iso(last), path=sp)


def official_inst(data_dir):
    """data/market/inst.csv → {(日期, 市場): {f, t, d}}（元；f 含外資自營商）。"""
    p = Path(data_dir) / "market" / "inst.csv"
    out = {}
    for r in (_read(p) if p.exists() else []):
        v = [_f(r.get(k)) for k in ("f", "fd", "t", "d_self", "d_hedge")]
        if None in v:
            continue
        out[(r["date"], r["market"])] = {"f": v[0] + v[1], "t": v[2], "d": v[3] + v[4]}
    return out


def chk_inst_amt(c, o):
    off = official_inst(c.data)
    bad, n, last = [], 0, None
    for d in c.recent():
        rows, px = c.chips(d), c.px(d)
        if not rows or not px:
            continue
        s = defaultdict(float)
        for code, r in rows.items():
            cl = _f((px.get(code) or {}).get("close"))
            if not cl or (r["market"] == "TPEx" and code.startswith("0")):
                continue
            s[(r["market"], "f")] += ((_f(r.get("f_net")) or 0) + (_f(r.get("fd_net")) or 0)) * cl
            s[(r["market"], "t")] += (_f(r.get("t_net")) or 0) * cl
        for (m, k), (ab, rel) in INST_AMT_TOL.items():
            a = (off.get((_iso(d), m)) or {}).get(k)
            if a is None:
                continue
            n += 1
            last = d
            if abs(a - s[(m, k)]) > max(ab, rel * abs(a)):
                bad.append(f"{_iso(d)} {'上市' if m == 'TWSE' else '上櫃'}{'外資' if k == 'f' else '投信'} 官方 {a / 1e8:+,.1f} 億，"
                           f"個股張數×收盤 {s[(m, k)] / 1e8:+,.1f} 億")
    o.add("x-inst-amt", "官方法人金額≈個股張數×收盤", bad, n, last and _iso(last), level="warn",
          note="差太多代表某一邊漏抓個股或抓錯日期", path=c.data / "market" / "inst.csv")


def chk_futures(c, o):
    p = c.data / "futures" / "inst.csv"
    if not p.exists():
        return
    rows = _read(p)
    want = {_iso(d) for d in c.recent()}
    bad, n = [], 0
    for r in rows:
        if r["date"] not in want:
            continue
        L, S, N = _f(r.get("oi_long")), _f(r.get("oi_short")), _f(r.get("oi_net"))
        if None in (L, S, N):
            continue
        n += 1
        if abs(L - S - N) > 0.5:
            bad.append(f"{r['date']} {r['product']} {r['who']} 多{_n(L)}−空{_n(S)}≠淨{_n(N)}")
    o.add("x-fut-oi", "期貨法人未平倉 淨＝多−空", bad, n, max(want) if want else None, path=p)


def chk_closegap_raw(c, o):
    bad, n, last = [], 0, None
    for d in c.recent():
        f = c.data / "closegap" / d[:4] / f"{d}.csv"
        if not f.exists():
            continue
        last = d
        px = c.px(d)
        for r in _read(f):
            p = px.get(r["code"])
            if not p:
                continue   # 興櫃（逐筆檔有、股價檔沒有），網頁也不顯示
            n += 1
            if _f(r.get("close")) != _f(p.get("close")):
                bad.append(f"{_iso(d)} {r['code']} 利差檔收盤 {r.get('close')} ≠ 股價檔 {p.get('close')}")
    o.add("x-closegap", "收盤利差收盤價＝當天收盤價", bad, n, last and _iso(last))


# ───────────── 網站 JSON 對原始資料 ─────────────
def chk_site_daily(c, o):
    d = c.tdays[-1] if c.tdays else None
    j = c.sjson(f"daily/{_iso(d)}.json") if d else None
    if not j:
        return
    px, cols, bad, n = c.px(d), j["columns"], [], 0
    for row in j["rows"]:
        r = dict(zip(cols, row))
        p = px.get(r["code"])
        n += 1
        if not p:
            bad.append(f"{r['code']} 網站有、股價檔沒有")
            continue
        for k in ("close", "volume", "value"):
            if _f(p.get(k)) != _f(r.get(k)):
                bad.append(f"{r['code']} {k} 網站 {r.get(k)}，CSV {p.get(k)}")
    o.add("x-site-daily", "每日行情網頁＝股價檔", bad, n, _iso(d))


def chk_site_chips(c, o):
    j = c.sjson("chips/chips.json")
    if not j:
        return
    d = j["date"].replace("-", "")
    rows, px = c.chips(d) or {}, c.px(d)
    bad, n = [], 0
    for row in j["rows"]:
        r = dict(zip(j["cols"], row))
        raw = rows.get(r["code"])
        if not raw:
            continue
        for k, cols in (("f1", ("f_net", "fd_net")), ("t1", ("t_net",)), ("d1", ("d_net",)), ("i1", ("inst_net",))):
            vs = [_f(raw.get(x)) for x in cols]
            if vs[0] is None or r.get(k) is None:
                continue
            n += 1
            if abs(round(sum(v or 0 for v in vs) / 1000) - r[k]) > 1:
                bad.append(f"{r['code']} {k} 網站 {r[k]} 張，CSV {sum(v or 0 for v in vs) / 1000:,.0f} 張")
        cl = _f((px.get(r["code"]) or {}).get("close"))
        if r.get("close") is not None and cl is not None:
            n += 1
            if cl != r["close"]:
                bad.append(f"{r['code']} 收盤 網站 {r['close']}，股價檔 {cl}")
    # 法人籌碼頁的大盤法人金額 vs 大盤頁（同一份官方金額）
    m = c.sjson("market.json")
    flow = {x[0]: x for x in ((m or {}).get("ov") or {}).get("flow") or []}
    for x in j.get("market") or []:
        f = flow.get(x[0])
        if not f or len(x) < 8 or not x[7]:
            continue
        for i, nm in ((1, "外資"), (2, "投信"), (3, "自營商")):
            n += 1
            if f[i] is not None and x[i] is not None and abs(f[i] - x[i]) > 0.15:
                bad.append(f"{x[0]} {nm} 法人籌碼頁 {x[i]:+,.1f} 億，大盤頁 {f[i]:+,.1f} 億")
    o.add("x-site-chips", "法人籌碼頁＝chips CSV＝大盤頁", bad, n, j["date"])


def chk_site_trust(c, o):
    idx = c.sjson("trust/index.json")
    if not idx or not idx.get("dates"):
        return
    d = idx["dates"][-1]
    j = c.sjson(f"trust/{d}.json")
    rows = c.chips(d.replace("-", "")) or {}
    bad, n = [], 0
    four = 0.0
    for row in (j or {}).get("rows", []):
        r = dict(zip(j["cols"], row))
        raw = rows.get(r["code"])
        n += 1
        if not raw:
            bad.append(f"{r['code']} 投信頁有、chips 沒有")
            continue
        if round((_f(raw.get("t_net")) or 0) / 1000) != r["t"]:
            bad.append(f"{r['code']} 投信頁 {r['t']} 張，CSV {(_f(raw.get('t_net')) or 0) / 1000:,.0f} 張")
        if re.fullmatch(r"[1-9]\d{3}", r["code"]) and r.get("amt") is not None:
            four += r["amt"]
    seen = {row[0] for row in (j or {}).get("rows", [])}
    miss = [k for k, r in rows.items() if _f(r.get("t_net")) and k not in seen and _f((c.px(d.replace("-", "")).get(k) or {}).get("close"))]
    for k in miss:
        bad.append(f"{k} 投信有買賣但投信頁沒列")
    sp = (idx.get("split") or {}).get(d)
    if sp:
        n += 2
        if abs(sp[1] + sp[2] + sp[3] - sp[0]) > 0.03:
            bad.append(f"{d} 被動 {sp[1]} ＋主動 {sp[2]} ＋非ETF {sp[3]} ≠ 合計 {sp[0]} 億")
        if j and abs(four - sp[0]) > 0.05 + 0.002 * abs(sp[0]):
            bad.append(f"{d} 投信拆分合計 {sp[0]} 億 ≠ 投信頁個股（4 碼）加總 {four:.2f} 億")
    o.add("x-site-trust", "投信頁＝chips CSV、拆分加總一致", bad, n, d)


def chk_site_margin(c, o):
    j = c.sjson("margin/stocks.json")
    if not j:
        return
    d = j["date"].replace("-", "")
    rows = c.margin(d) or {}
    bad, n = [], 0
    for row in j["rows"]:
        r = dict(zip(j["cols"], row))
        raw = rows.get(r["code"])
        if not raw:
            continue
        for k, col in (("fin", "fin_bal"), ("sht", "sht_bal")):
            if r.get(k) is None or _f(raw.get(col)) is None:
                continue
            n += 1
            if _f(raw.get(col)) != r[k]:
                bad.append(f"{r['code']} {'融資' if k == 'fin' else '融券'}餘額 網站 {r[k]}，CSV {raw.get(col)}")
    m = c.sjson("market.json")
    kpi = ((m or {}).get("ov") or {}).get("kpi") or {}
    sp = c.data / "margin" / "summary.csv"
    if kpi.get("mg") and sp.exists():
        dd, v = kpi["mg"]
        amt = sum(_f(r["fin_amount"]) or 0 for r in _read(sp) if r["date"] == dd)
        n += 1
        if amt and abs(amt / 1e8 - v) > 0.15:
            bad.append(f"{dd} 大盤頁融資餘額 {v} 億，融資融券合計 {amt / 1e8:,.1f} 億")
    o.add("x-site-margin", "融資券頁＝margin CSV", bad, n, j["date"])


def chk_site_market(c, o):
    m = c.sjson("market.json")
    kpi = ((m or {}).get("ov") or {}).get("kpi")
    if not kpi:
        return
    d = kpi["date"].replace("-", "")
    px = c.px(d)
    bad, n = [], 0
    tp = c.data / "market" / "taiex.csv"
    tx = {r["date"]: _f(r["close"]) for r in _read(tp)} if tp.exists() else {}
    if kpi["date"] in tx:
        n += 1
        if abs(tx[kpi["date"]] - kpi["taiex"]) > 0.01:
            bad.append(f"加權指數 大盤頁 {kpi['taiex']}，指數檔 {tx[kpi['date']]}")
    if px:
        val = sum(_f(r.get("value")) or 0 for r in px.values()) / 1e8
        n += 1
        if kpi.get("val") is not None and abs(val - kpi["val"]) > max(2, 0.001 * val):
            bad.append(f"成交值 大盤頁 {kpi['val']} 億，股價檔上市櫃加總 {val:,.0f} 億")
        stk = [r for r in px.values() if re.fullmatch(r"[1-9]\d{3}", r["code"].strip())]
        up = sum(1 for r in stk if (_f(r.get("change")) or 0) > 0)
        dn = sum(1 for r in stk if (_f(r.get("change")) or 0) < 0)
        n += 2
        if kpi.get("up") is not None and (up, dn) != (kpi["up"], kpi["dn"]):
            bad.append(f"漲跌家數 大盤頁 {kpi['up']}／{kpi['dn']}，股價檔 {up}／{dn}")
    o.add("x-site-market", "大盤頁指數、成交值、漲跌家數", bad, n, kpi["date"])


def chk_site_etf(c, o):
    j = c.sjson("etf/latest.json")
    if not j:
        return
    cache, bad, n = {}, [], 0

    def hold(code, d):
        if not d:
            return None
        k = (code, d)
        if k not in cache:
            f = c.data / "etf" / code / f"{d.replace('-', '')}.csv"
            cache[k] = {r["code"].strip(): _f(r.get("shares")) for r in _read(f)} if f.exists() else None
        return cache[k]

    for row in j["rows"]:
        r = dict(zip(j["cols"], row))
        e = j["etfs"][r["e"]]
        h, ph = hold(e["code"], e.get("date")), hold(e["code"], e.get("prev"))
        if h is None:
            bad.append(f"{e['code']} 找不到 {e.get('date')} 持股檔")
            continue
        for v, hh, nm in ((r.get("sh"), h, "本次"), (r.get("psh"), ph, "前次")):
            if hh is None:
                continue
            x = hh.get(r["code"])
            n += 1
            if (x or 0) != (v or 0):
                bad.append(f"{e['code']} {r['code']} {nm}股數 網站 {_n(v)}，CSV {_n(x)}")
    o.add("x-site-etf", "ETF 持股頁＝ETF 持股 CSV", bad, n, max((e["date"] for e in j["etfs"]), default=None))


def etf_one_day_flows(c, days):
    """{(YYYYMMDD, code): 一天期 ETF 持股增減（股）}，ETF 範圍同收盤利差頁（主動＋被動，實物申贖除外）。"""
    inkind = set()
    ip = c.root / "config" / "etf_inkind.csv"
    if ip.exists():
        inkind = {(r.get("etf") or "").strip() for r in _read(ip)}
    lst = c.data / "etf" / "etf_list.csv"
    etfs = [r["etf"] for r in _read(lst) if r["kind"] in ("active", "passive") and r["etf"] not in inkind] if lst.exists() else []
    prev = {d: c.tdays[i - 1] for i, d in enumerate(c.tdays) if i}
    days = set(days)
    out = defaultdict(float)
    for e in etfs:
        fs = sorted((c.data / "etf" / e).glob("[0-9]*.csv"))[-40:]
        cache = {}
        for f0, f1 in zip(fs, fs[1:]):
            if f1.stem not in days or prev.get(f1.stem) != f0.stem:
                continue
            for f in (f0, f1):
                if f not in cache:
                    cache[f] = {r["code"].strip(): _f(r.get("shares")) for r in _read(f)}
            h0, h1 = cache[f0], cache[f1]
            for code in set(h0) | set(h1):
                a, b = h0.get(code, 0), h1.get(code, 0)
                if a is None or b is None:
                    continue
                out[(f1.stem, code)] += b - a
    return out


def chk_site_closegap(c, o):
    j = c.sjson("closegap.json")
    if not j or not j.get("days"):
        return
    days = j["days"][-DAYS:]
    flows = etf_one_day_flows(c, days)
    ie, ic = j["cols"].index("etf"), j["cols"].index("close")
    bad, n = [], 0
    for d in days:
        px = c.px(d)
        for r in j["rows"].get(d, []):
            cl = _f((px.get(r[0]) or {}).get("close"))
            n += 1
            if cl is not None and cl != r[ic]:
                bad.append(f"{_iso(d)} {r[0]}{r[1]} 收盤 利差頁 {r[ic]}，股價檔 {cl}")
            if r[ie] is None:
                continue
            exp = round(flows.get((d, r[0]), 0) / 1000)
            n += 1
            if exp != r[ie]:
                bad.append(f"{_iso(d)} {r[0]}{r[1]} ETF 增減 利差頁 {r[ie]:+,} 張，持股檔一天期加總 {exp:+,} 張")
    o.add("x-site-closegap", "收盤利差頁收盤價、ETF 增減", bad, n, _iso(days[-1]))


def chk_site_liq(c, o):
    j = c.sjson("liq.json")
    if not j:
        return
    k = j.get("n") or 5
    days = [d for d in c.tdays if _iso(d) <= j["date"]][-k:]
    acc = defaultdict(float)
    for d in days:
        for code, r in c.px(d).items():
            acc[code] += _f(r.get("value")) or 0
    bad, n = [], 0
    for code, v in j["v"].items():
        if code not in acc:
            continue
        e = acc[code] / len(days) / 1e8
        n += 1
        if abs(e - v) > 0.002 + 0.005 * e:
            bad.append(f"{code} 濾網 {v} 億，近 {len(days)} 日平均 {e:.3f} 億")
    o.add("x-site-liq", "成交值濾網＝近 5 日平均成交值", bad, n, j["date"])


RAW = [chk_inst_sum, chk_inst_vol, chk_margin, chk_inst_amt, chk_futures, chk_closegap_raw]
SITE = [chk_site_daily, chk_site_chips, chk_site_trust, chk_site_margin, chk_site_market, chk_site_etf,
        chk_site_closegap, chk_site_liq]


def check(data_dir, site_dir=None, root=None):
    """回傳健檢 items（kind＝xcheck）。單一檢查出例外只記一筆 warn，不影響其他檢查。"""
    c, o = Ctx(data_dir, site_dir, root), Out()
    for fn in RAW + (SITE if site_dir else []):
        try:
            fn(c, o)
        except Exception as e:  # noqa: BLE001
            o.items.append({"kind": "xcheck", "id": fn.__name__.replace("chk_", "x-").replace("_", "-"),
                            "name": fn.__doc__ or fn.__name__, "level": "warn", "date": None,
                            "msg": f"檢查本身出錯：{e!r}", "src": []})
    return o.items


if __name__ == "__main__":
    import argparse
    import sys
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", help="網站輸出資料夾（例：_site），給了才查網站 JSON")
    a = ap.parse_args()
    root = Path(__file__).resolve().parents[1]
    items = check(root / "data", a.site, root)
    for i in items:
        print(f"{i['level']:5} {i['id']:16} {i['name']}  {i['msg']}")
    sys.exit(1 if any(i["level"] == "error" for i in items) else 0)
