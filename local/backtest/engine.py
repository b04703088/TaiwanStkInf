"""回測引擎：公式算出每天的訊號 → 依進出場規則算每筆報酬 → 統計。

訊號在 T 日收盤後成立（公式裡用到 [T+1] 的，代表要等 T+1 開盤後才知道）。
報酬一律用還原價計算（除權息不會變成假漲跌），顯示的進出場價是原始價。
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from formula import Evaluator, Program, unparse


@dataclass
class Settings:
    start: str = "2023-01-01"
    end: str = "2099-12-31"
    direction: str = "空"          # 多 / 空
    entry: str = "T+1開盤"         # T+1開盤 / T收盤
    hold: int = 0                  # 進場後第幾個交易日出場；0 = 進場當天（只適用 T+1開盤 → 收盤當沖）
    exit_at: str = "收盤"          # 收盤 / 開盤
    cost_pct: float = 0.3          # 來回成本（%），當沖約 0.15 稅 + 手續費
    baseline_value: float = 5e7    # 對照組：T 日成交金額 ≥ 這個數的全部股票做同樣操作
    max_per_day: int = 0           # 每天最多幾筆（0 = 不限），超過時取 T 日成交金額最大的


@dataclass
class Result:
    trades: pd.DataFrame
    daily: pd.Series
    base_daily: pd.Series
    stats: dict
    base_stats: dict
    yearly: pd.DataFrame
    monthly: pd.DataFrame
    today: pd.DataFrame
    today_date: pd.Timestamp
    pending_terms: list
    future_refs: list
    warnings: list = field(default_factory=list)


def _offsets(s: Settings):
    e_off = 1 if s.entry == "T+1開盤" else 0
    x_off = e_off + s.hold
    if s.entry == "T+1開盤" and s.hold == 0 and s.exit_at == "開盤":
        raise ValueError("T+1 開盤進場、當天開盤出場等於沒交易，出場請選收盤或持有天數 ≥ 1")
    if s.entry == "T收盤" and s.hold == 0:
        raise ValueError("T 收盤進場，持有天數至少要 1")
    return e_off, x_off


def trade_returns(data, s: Settings):
    """回傳 (進場還原價, 出場還原價, 進場原始價, 出場原始價)，都對齊到 T 那一列。"""
    e_off, x_off = _offsets(s)
    ent_adj = data.field("還原開盤價" if s.entry == "T+1開盤" else "還原收盤價").shift(-e_off)
    ext_adj = data.field("還原收盤價" if s.exit_at == "收盤" else "還原開盤價").shift(-x_off)
    ent_raw = data.field("開盤價" if s.entry == "T+1開盤" else "收盤價").shift(-e_off)
    ext_raw = data.field("收盤價" if s.exit_at == "收盤" else "開盤價").shift(-x_off)
    sign = -1.0 if s.direction == "空" else 1.0
    ret = (ext_adj / ent_adj - 1) * sign - s.cost_pct / 100
    return ret, ent_raw, ext_raw, e_off, x_off


def _stats(tr, daily):
    if tr.empty:
        return {"交易筆數": 0}
    r = tr["報酬"]
    win, loss = r[r > 0], r[r <= 0]
    curve = (1 + daily).cumprod()
    dd = curve / curve.cummax() - 1
    active = daily[daily != 0]
    years = max((daily.index[-1] - daily.index[0]).days / 365.25, 1 / 365)
    return {
        "交易筆數": int(len(r)),
        "有訊號天數": int(tr["T日"].nunique()),
        "勝率": float((r > 0).mean()),
        "平均報酬": float(r.mean()),
        "中位報酬": float(r.median()),
        "平均賺": float(win.mean()) if len(win) else 0.0,
        "平均賠": float(loss.mean()) if len(loss) else 0.0,
        "盈虧比": float(win.mean() / -loss.mean()) if len(win) and len(loss) and loss.mean() < 0 else np.nan,
        "日勝率": float((active > 0).mean()) if len(active) else np.nan,
        "累積報酬": float(curve.iloc[-1] - 1),
        "年化報酬": float(curve.iloc[-1] ** (1 / years) - 1) if curve.iloc[-1] > 0 else -1.0,
        "最大回撤": float(dd.min()),
        "最差一天": float(daily.min()),
        "最好一天": float(daily.max()),
        "夏普(年化)": float(daily.mean() / daily.std() * np.sqrt(252)) if daily.std() > 0 else np.nan,
    }


def _daily(tr, dates):
    """依「出場日」（實際賺賠那天）把當天出場的部位平均。"""
    d = tr.groupby("出場日")["報酬"].mean() if len(tr) else pd.Series(dtype=float)
    return d.reindex(dates).fillna(0.0)


def run(text, data, settings: Settings, params=None):
    prog = Program(text)
    ev = Evaluator(prog, data, params)
    sig = ev.signal()
    ret, ent_raw, ext_raw, e_off, x_off = trade_returns(data, settings)

    dates = data.dates_all
    in_rng = (dates >= pd.Timestamp(settings.start)) & (dates <= pd.Timestamp(settings.end))
    # 只算出場價已知的日子
    rng_dates = dates[in_rng]
    last_ok = dates[: len(dates) - x_off] if x_off else dates
    rng_dates = rng_dates[rng_dates.isin(last_ok)]

    S = sig.loc[rng_dates] & ret.loc[rng_dates].notna()
    value = data.field("成交金額")

    def collect(mask, max_per_day=0):
        st = mask.stack()
        st = st[st]
        idx = st.index
        if not len(idx):
            return pd.DataFrame(columns=["T日", "代號", "報酬", "出場日"])
        t, c = idx.get_level_values(0), idx.get_level_values(1)
        df = pd.DataFrame({"T日": t, "代號": c})
        df["報酬"] = ret.stack().reindex(idx).values
        df["T成交金額(億)"] = value.stack().reindex(idx).values / 1e8
        df["出場日"] = dates[np.minimum(dates.get_indexer(df["T日"]) + x_off, len(dates) - 1)]
        if max_per_day:
            df = (df.sort_values("T成交金額(億)", ascending=False)
                    .groupby("T日").head(max_per_day).sort_values(["T日", "代號"]))
        return df.reset_index(drop=True)

    tr = collect(S, settings.max_per_day)
    if len(tr):
        pos = dates.get_indexer(tr["T日"])
        tr.insert(2, "名稱", data.names.reindex(tr["代號"]).values)
        tr["進場日"] = dates[np.minimum(pos + e_off, len(dates) - 1)]
        key = pd.MultiIndex.from_arrays([tr["T日"], tr["代號"]])
        tr["進場價"] = ent_raw.stack().reindex(key).values
        tr["出場價"] = ext_raw.stack().reindex(key).values
        tr["T漲跌幅"] = data.field("漲跌幅").stack().reindex(key).values
        tr = tr[["T日", "代號", "名稱", "進場日", "進場價", "出場日", "出場價", "報酬", "T漲跌幅", "T成交金額(億)"]]
    pnl_dates = dates[dates.get_indexer(rng_dates) + x_off] if len(rng_dates) else rng_dates
    daily = _daily(tr, pnl_dates)

    base_mask = (value.loc[rng_dates] >= settings.baseline_value) & ret.loc[rng_dates].notna()
    if settings.direction == "空" and settings.entry == "T+1開盤" and settings.hold == 0:
        base_mask &= data.field("買賣當沖").shift(-1).loc[rng_dates] == 1
    btr = collect(base_mask)
    base_daily = _daily(btr, pnl_dates)

    # 年度、月度
    yearly = pd.DataFrame()
    monthly = pd.DataFrame()
    if len(tr):
        g = tr.groupby(tr["出場日"].dt.year)["報酬"]
        yearly = pd.DataFrame({
            "筆數": g.size(), "勝率": g.apply(lambda x: (x > 0).mean()),
            "平均報酬": g.mean(), "中位報酬": g.median(),
            "有訊號天數": tr.groupby(tr["出場日"].dt.year)["T日"].nunique(),
            "年報酬(等權複利)": daily.groupby(daily.index.year).apply(lambda x: (1 + x).prod() - 1),
            "對照組年報酬": base_daily.groupby(base_daily.index.year).apply(lambda x: (1 + x).prod() - 1),
        }).dropna(subset=["筆數"])
        yearly.index.name = "年"
        m = daily.groupby([daily.index.year, daily.index.month]).apply(lambda x: (1 + x).prod() - 1)
        monthly = m.unstack()
        monthly.index.name, monthly.columns.name = "年", "月"

    # 最新一天的候選：拿掉要等 T+1 才知道的條件
    terms = prog.and_terms()
    now_terms, pending = [], []
    for t in terms:
        (pending if prog.future_refs(t) else now_terms).append(t)
    last = dates[-1]
    if now_terms:
        m = None
        for t in now_terms:
            x = ev.signal(t).loc[last]
            m = x if m is None else (m & x)
        codes = m[m].index
    else:
        codes = pd.Index([])
    today = pd.DataFrame({
        "代號": codes,
        "名稱": data.names.reindex(codes).values,
        "收盤價": data.field("收盤價").loc[last].reindex(codes).values,
        "漲跌幅": data.field("漲跌幅").loc[last].reindex(codes).values,
        "成交金額(億)": value.loc[last].reindex(codes).values / 1e8,
    }).sort_values("成交金額(億)", ascending=False)

    fut = sorted(prog.future_refs(prog.ret))
    warns = list(prog.warnings)
    if fut and settings.entry == "T+1開盤":
        warns.append("條件用到 T+1 的資料（" + "、".join(fut[:4]) + "），實際要等開盤後才能確認再下單；"
                     "回測用開盤價成交，結果會偏樂觀。")
    if pd.Timestamp(settings.start) < pd.Timestamp("2023-01-03"):
        warns.append("籌碼／當沖資料 2023-01 才開始，2022 的「買賣當沖」一律當 0。")

    return Result(
        trades=tr, daily=daily, base_daily=base_daily,
        stats=_stats(tr, daily), base_stats=_stats(btr, base_daily),
        yearly=yearly, monthly=monthly, today=today, today_date=last,
        pending_terms=[unparse(t) for t in pending], future_refs=fut, warnings=warns,
    )
