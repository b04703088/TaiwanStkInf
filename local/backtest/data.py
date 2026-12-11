"""讀 cache/*.parquet，按需要轉成寬表（日期 × 股票代號），給公式引擎用。"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"

UNIVERSES = {
    "普通股（4碼、非0開頭）": r"^[1-9]\d{3}$",
    "普通股＋ETF": r"^([1-9]\d{3}|00\d{2,4}[A-Z]?)$",
}

# 欄位名稱 → (說明, 取得方式)。英文別名也能用。
FIELDS = {
    "開盤價": "原始開盤價",
    "最高價": "原始最高價",
    "最低價": "原始最低價",
    "收盤價": "原始收盤價",
    "平盤價": "當天漲跌幅的基準價（=收盤價−漲跌，除權息日是參考價）",
    "漲跌": "收盤價−平盤價（元）",
    "漲跌幅": "漲跌 ÷ 平盤價",
    "開盤位階": "開盤價 ÷ 平盤價 − 1（開盤跳空幅度）",
    "還原開盤價": "還原權息後開盤價", "還原最高價": "還原權息後最高價",
    "還原最低價": "還原權息後最低價", "還原收盤價": "還原權息後收盤價",
    "成交股數": "成交股數", "成交張數": "成交股數 ÷ 1000",
    "成交金額": "成交金額（元，交易所每日收盤行情）",
    "成交金額_不含鉅額": "同成交金額（交易所每日收盤行情的成交金額，視為不含鉅額）",
    "成交筆數": "成交筆數",
    "外資買賣超": "外資（不含自營）買賣超，張", "外資自營買賣超": "外資自營商買賣超，張",
    "投信買賣超": "投信買賣超，張", "自營商買賣超": "自營商買賣超，張",
    "三大法人買賣超": "三大法人合計買賣超，張",
    "借券賣出": "借券賣出，張", "借券還券": "借券還券，張", "借券餘額": "借券賣出餘額，張",
    "當沖張數": "現股當沖成交張數", "當沖買進金額": "現股當沖買進金額（元）",
    "當沖賣出金額": "現股當沖賣出金額（元）",
    "當沖比": "當沖張數 ÷ 成交張數",
    "漲停價": "平盤價 × 1.1 依升降單位無條件捨去", "跌停價": "平盤價 × 0.9 依升降單位無條件進位",
    "漲停": "收盤鎖漲停 =1（最高價＝漲停價且收盤＝漲停價），否則 0",
    "觸及漲停": "盤中最高價碰到漲停價 =1（收盤不一定在漲停）",
    "跌停": "收盤鎖跌停 =1", "觸及跌停": "盤中最低價碰到跌停價 =1",
    "買賣當沖": "當天在交易所「當沖標的」名單內 =1，否則 0（籌碼資料 2023 起；2022 一律 0）",
}
ALIASES = {
    "open": "開盤價", "high": "最高價", "low": "最低價", "close": "收盤價",
    "adj_open": "還原開盤價", "adj_high": "還原最高價", "adj_low": "還原最低價", "adj_close": "還原收盤價",
    "volume": "成交股數", "value": "成交金額", "change": "漲跌",
    "開盤": "開盤價", "收盤": "收盤價", "最高": "最高價", "最低": "最低價",
    "成交量": "成交張數", "成交值": "成交金額",
    "可當沖": "買賣當沖", "外資": "外資買賣超", "投信": "投信買賣超", "自營商": "自營商買賣超",
}

_PX = {"開盤價": "open", "最高價": "high", "最低價": "low", "收盤價": "close", "漲跌": "change",
       "成交股數": "volume", "成交金額": "value", "成交筆數": "transactions"}
_CH = {"外資買賣超": "f_net", "外資自營買賣超": "fd_net", "投信買賣超": "t_net", "自營商買賣超": "d_net",
       "三大法人買賣超": "inst_net", "借券賣出": "sbl_sell", "借券還券": "sbl_ret", "借券餘額": "sbl_bal",
       "當沖張數": "dt_vol", "當沖買進金額": "dt_buy", "當沖賣出金額": "dt_sell"}
_SHARES = {"f_net", "fd_net", "t_net", "d_net", "inst_net", "sbl_sell", "sbl_ret", "sbl_bal", "dt_vol"}


def _tick(p):
    return np.select([p < 10, p < 50, p < 100, p < 500, p < 1000], [0.01, 0.05, 0.1, 0.5, 1.0], 5.0)


def _limit_price(ref, up=True):
    """同 scripts/limitup_site.py：ref×1.1 依升降單位捨去（跌停 ×0.9 進位），跨單位分界時用新單位再算一次。"""
    raw = ref.values * (1.1 if up else 0.9)
    rnd = (lambda x: np.floor(x + 1e-6)) if up else (lambda x: np.ceil(x - 1e-6))
    t = _tick(raw)
    p = rnd(raw / t) * t
    t2 = _tick(p)
    p = np.where(t2 != t, rnd(raw / t2) * t2, p)
    return pd.DataFrame(np.round(p, 2), index=ref.index, columns=ref.columns)


def _eq(a, b):
    return (a - b).abs() < 1e-6


def has_cache():
    return (CACHE / "prices.parquet").exists()


class Data:
    def __init__(self, universe="普通股（4碼、非0開頭）", start=None, end=None):
        pat = re.compile(UNIVERSES.get(universe, universe))
        px = pd.read_parquet(CACHE / "prices.parquet")
        px = px[px["code"].map(lambda c: bool(pat.match(c)))]
        self.dates_all = pd.DatetimeIndex(sorted(px["date"].unique()))
        self._px = px
        self._ch = None
        self._cache = {}
        self.codes = pd.Index(sorted(px["code"].unique()))
        self.names = px.drop_duplicates("code", keep="last").set_index("code")["name"]
        self.market = px.drop_duplicates("code", keep="last").set_index("code")["market"]
        self.last_date = self.dates_all[-1]

    # ------------------------------------------------------------ 寬表
    def _wide(self, df, col):
        w = df.pivot(index="date", columns="code", values=col)
        return w.reindex(index=self.dates_all, columns=self.codes).astype(float)

    def _chips(self):
        if self._ch is None:
            ch = pd.read_parquet(CACHE / "chips.parquet")
            self._ch = ch[ch["code"].isin(self.codes)]
        return self._ch

    def _factor(self):
        """還原因子寬表：價格(t) × F(t) = 還原價。F(t) = 所有事件日 > t 的因子連乘。"""
        if "_F" in self._cache:
            return self._cache["_F"]
        ev = pd.read_parquet(CACHE / "events.parquet")
        ev = ev[ev["code"].isin(self.codes)]
        pos = self.dates_all.searchsorted(ev["date"].values)
        ev = ev.assign(pos=pos)
        ev = ev[ev["pos"] < len(self.dates_all)]
        L = np.zeros((len(self.dates_all), len(self.codes)))
        cidx = self.codes.get_indexer(ev["code"])
        np.add.at(L, (ev["pos"].values, cidx), np.log(ev["factor"].values))
        # 事件日 d 之前（< d）的價格要乘 f：S(t) = sum_{d > t} log f
        rev = np.cumsum(L[::-1], axis=0)[::-1]          # sum_{d >= t}
        S = np.vstack([rev[1:], np.zeros((1, L.shape[1]))])  # sum_{d > t}
        F = pd.DataFrame(np.exp(S), index=self.dates_all, columns=self.codes)
        self._cache["_F"] = F
        return F

    def field(self, name):
        name = ALIASES.get(name, name)
        if name in self._cache:
            return self._cache[name]
        if name in _PX:
            w = self._wide(self._px, _PX[name])
        elif name == "成交金額_不含鉅額":
            w = self.field("成交金額")
        elif name == "成交張數":
            w = self.field("成交股數") / 1000
        elif name == "平盤價":
            w = self.field("收盤價") - self.field("漲跌")
        elif name == "漲跌幅":
            w = self.field("漲跌") / self.field("平盤價")
        elif name == "開盤位階":
            w = self.field("開盤價") / self.field("平盤價") - 1
        elif name.startswith("還原") and name[2:] in ("開盤價", "最高價", "最低價", "收盤價"):
            w = self.field(name[2:]) * self._factor()
        elif name in _CH:
            col = _CH[name]
            w = self._wide(self._chips(), col)
            if col in _SHARES:
                w = w / 1000
        elif name in ("漲停價", "跌停價"):
            w = _limit_price(self.field("平盤價"), up=name == "漲停價")
        elif name == "漲停":
            lu = self.field("漲停價")
            w = (_eq(self.field("最高價"), lu) & _eq(self.field("收盤價"), lu)).astype(float)
        elif name == "觸及漲停":
            w = _eq(self.field("最高價"), self.field("漲停價")).astype(float)
        elif name == "跌停":
            ld = self.field("跌停價")
            w = (_eq(self.field("最低價"), ld) & _eq(self.field("收盤價"), ld)).astype(float)
        elif name == "觸及跌停":
            w = _eq(self.field("最低價"), self.field("跌停價")).astype(float)
        elif name == "當沖比":
            w = self.field("當沖張數") / self.field("成交張數")
        elif name == "買賣當沖":
            w = self._wide(self._chips(), "dt_vol").notna().astype(float)
        else:
            raise KeyError(name)
        w = w.replace([np.inf, -np.inf], np.nan)
        self._cache[name] = w
        return w

    def is_field(self, name):
        return ALIASES.get(name, name) in FIELDS
