# -*- coding: utf-8 -*-
"""潮汐：分點排行（本機 Streamlit）。  streamlit run broker_app.py

左上：某檔股票在一段期間的分點買超／賣超排行
右上：點分點那一列（任一格）→ 該分點在各價位的買賣（分價）
下方：選一個價位 → 在這個價位買、賣的分點
右下：K 線＋點選分點每天買賣超、累計
資料：data/agg、data/detail（fetch_broker.py 下載）；K 線、法人等來自 ../backtest/cache。
"""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import streamlit as st

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
CACHE = DATA / "by_stock"


def backtest_dir():
    s = HERE.parent / "tide" / "settings.json"
    try:
        f = json.loads(s.read_text(encoding="utf-8-sig")).get("folders", {}).get("backtest")
        if f:
            return Path(f)
    except Exception:  # noqa
        pass
    return HERE.parent / "backtest"


BT = backtest_dir() / "cache"


# ---------------------------------------------------------------- 讀資料
def day_files(kind):
    return {pd.Timestamp(p.stem).date(): p for p in sorted((DATA / kind).glob("*.parquet"))}


@st.cache_data(ttl=600)
def available_days():
    return sorted(day_files("agg"))


@st.cache_data(ttl=3600)
def stock_names():
    p = BT / "prices.parquet"
    if not p.exists():
        return {}
    px = pd.read_parquet(p, columns=["date", "code", "name"])
    px = px.sort_values("date").drop_duplicates("code", keep="last")
    return dict(zip(px["code"].astype(str), px["name"]))


@st.cache_data(ttl=600, show_spinner="整理這檔的歷史分點（第一次較久，之後會快）…")
def stock_hist(sid, _version):
    """單檔全部日子 × 分點 合計（快取在 data/by_stock/<代號>.parquet，只補新日子）。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    cp = CACHE / f"{sid}.parquet"
    old = pd.read_parquet(cp) if cp.exists() else pd.DataFrame()
    have = set(pd.to_datetime(old["date"]).dt.date) if len(old) else set()
    files = day_files("agg")
    parts = []
    for d, p in files.items():
        if d in have:
            continue
        df = pq.read_table(p, filters=[("stock_id", "=", sid)],
                           columns=["broker_id", "broker", "buy", "sell", "buy_amt", "sell_amt"]).to_pandas()
        df.insert(0, "date", pd.Timestamp(d))
        parts.append(df)
    if parts:
        new = pd.concat([old] + parts, ignore_index=True).sort_values(["date", "broker_id"])
        new.to_parquet(cp, index=False)
        old = new
    return old


def load_detail(sid, d0, d1, broker_id=None):
    filt = [("stock_id", "=", sid)]
    if broker_id:
        filt.append(("broker_id", "=", broker_id))
    parts = []
    for d, p in day_files("detail").items():
        if d0 <= d <= d1:
            df = pq.read_table(p, filters=filt, columns=["broker_id", "broker", "price", "buy", "sell"]).to_pandas()
            df.insert(0, "date", pd.Timestamp(d))
            parts.append(df)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["date", "broker_id", "broker", "price", "buy", "sell"])


@st.cache_data(ttl=3600)
def prices(sid):
    p = BT / "prices.parquet"
    if not p.exists():
        return pd.DataFrame()
    df = pd.read_parquet(p, filters=[("code", "=", sid)])
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date")


@st.cache_data(ttl=3600)
def chips(sid):
    p = BT / "chips.parquet"
    if not p.exists():
        return pd.DataFrame()
    df = pd.read_parquet(p, filters=[("code", "=", sid)])
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date")


def find_stock(q, names):
    """代號或名稱都可：先比代號，再比名稱（完全相同 > 開頭相同 > 包含）。回傳 (代號, 符合清單)。"""
    q = q.strip()
    if not q:
        return "3105", []
    tok = q.split()[0]
    if tok in names or tok.isascii():
        return tok, [tok]
    key = tok.lower()
    exact = [c for c, n in names.items() if str(n).lower() == key]
    head = [c for c, n in names.items() if str(n).lower().startswith(key) and c not in exact]
    part = [c for c, n in names.items() if key in str(n).lower() and c not in exact and c not in head]
    hits = exact + sorted(head, key=len) + sorted(part, key=len)
    return (hits[0] if hits else st.session_state.get("sid", "3105")), hits


# ---------------------------------------------------------------- 畫面
st.set_page_config(page_title="分點排行", layout="wide")
st.markdown("""<style>
.block-container{padding-top:1rem;padding-bottom:0}
div[data-testid="stHorizontalBlock"]{gap:.6rem}
</style>""", unsafe_allow_html=True)

days = available_days()
if not days:
    st.error(f"找不到分點資料（{DATA / 'agg'}）。先跑 fetch_broker.py。")
    st.stop()

names = stock_names()
c1, c2, c3, c4, c5 = st.columns([2.2, 1.4, 1.4, 1.6, 2])
with c1:
    q = st.text_input("股票代號", value="3105", key="q", label_visibility="collapsed",
                      placeholder="代號或名稱，如 3105、穩懋")
    sid, hits = find_stock(q, names)
    st.session_state["sid"] = sid
    if len(hits) > 1:
        st.caption("也符合：" + "、".join(f"{c} {names[c]}" for c in hits[1:8]))
    elif q.strip() and not hits and not q.strip().split()[0].isascii():
        st.caption(f"找不到「{q.strip()}」")
with c2:
    d1 = st.date_input("迄", value=days[-1], min_value=days[0], max_value=days[-1], label_visibility="collapsed")
with c3:
    span = st.selectbox("期間", ["1日", "5日", "10日", "20日", "60日", "120日", "240日", "自訂"],
                        label_visibility="collapsed")
with c4:
    side = st.radio("方向", ["買超", "賣超"], horizontal=True, label_visibility="collapsed")
with c5:
    unit_amt = st.toggle("只看金額前 15", value=True)

valid = [d for d in days if d <= d1]
if not valid:
    st.warning("這段期間沒有資料")
    st.stop()
d1 = valid[-1]
if span == "自訂":
    d0 = st.date_input("起", value=valid[max(0, len(valid) - 5)], min_value=days[0], max_value=d1)
    d0 = min([d for d in days if d >= d0] or [d1])
else:
    n = int(span[:-1])
    d0 = valid[max(0, len(valid) - n)]

st.markdown(f"#### {sid} {names.get(sid, '')}　`{d0:%Y%m%d}-{d1:%Y%m%d}`")

hist = stock_hist(sid, len(days))
if hist.empty:
    st.warning("這檔沒有分點資料")
    st.stop()
hist["date"] = pd.to_datetime(hist["date"])
rng = hist[(hist["date"] >= pd.Timestamp(d0)) & (hist["date"] <= pd.Timestamp(d1))]

# 排行表
g = rng.groupby("broker_id").agg(broker=("broker", "last"), buy=("buy", "sum"), sell=("sell", "sum"),
                                  buy_amt=("buy_amt", "sum"), sell_amt=("sell_amt", "sum"))
g["net"] = g["buy"] - g["sell"]
cum = hist[hist["date"] <= pd.Timestamp(d1)].groupby("broker_id").apply(
    lambda x: (x["buy"] - x["sell"]).sum(), include_groups=False)
g["cum"] = cum.reindex(g.index).fillna(0)
pos = g.loc[g["net"] > 0, "net"].sum()
neg = -g.loc[g["net"] < 0, "net"].sum()
g["share"] = np.where(g["net"] > 0, g["net"] / pos if pos else 0, -g["net"] / neg if neg else 0) * 100
tbl = pd.DataFrame({
    "分點代號": g.index,
    "券商分點名稱": g["broker"],
    "買進張數": (g["buy"] / 1000).round(0),
    "賣出張數": (g["sell"] / 1000).round(0),
    "淨買賣超張數": (g["net"] / 1000).round(0),
    "買進均價": (g["buy_amt"] / g["buy"].replace(0, np.nan)).round(2),
    "賣出均價": (g["sell_amt"] / g["sell"].replace(0, np.nan)).round(2),
    "換手量市佔(%)": g["share"].round(1),
    "買賣張數總和": ((g["buy"] + g["sell"]) / 1000).round(0),
    "淨買賣超金額(千)": ((g["buy_amt"] - g["sell_amt"]) / 1000).round(0),
    "累計持有張數": (g["cum"] / 1000).round(0),
}).reset_index(drop=True)
tbl = tbl.sort_values("淨買賣超張數", ascending=(side == "賣超")).reset_index(drop=True)
if side == "買超":
    tbl = tbl[tbl["淨買賣超張數"] > 0]
else:
    tbl = tbl[tbl["淨買賣超張數"] < 0]
show = tbl.head(15) if unit_amt else tbl
first_day = hist["date"].min().date()

left, right = st.columns([1.9, 1])
with left:
    ev = st.dataframe(show, hide_index=True, width="stretch", height=420,
                      on_select="rerun", selection_mode=["single-row", "single-cell"], key="rank",
                      column_config={
                          "買進張數": st.column_config.NumberColumn(format="%,d"),
                          "賣出張數": st.column_config.NumberColumn(format="%,d"),
                          "淨買賣超張數": st.column_config.NumberColumn(format="%,d"),
                          "買賣張數總和": st.column_config.NumberColumn(format="%,d"),
                          "淨買賣超金額(千)": st.column_config.NumberColumn(format="%,d"),
                          "累計持有張數": st.column_config.NumberColumn(
                              format="%,d", help=f"{first_day} 起累計淨買賣超（不是真正庫存）"),
                      })
    # 點那一列任何一格（或左邊小方塊）都算選這個分點
    sel = ev.selection if ev and ev.selection else {}
    r_rows = list(sel.get("rows") or [])
    r_cell = [c[0] for c in (sel.get("cells") or [])]
    prev = st.session_state.get("rank_prev", ([], []))
    if r_cell and (r_cell != prev[1] or not r_rows):
        rows = r_cell          # 剛點了某一格 → 用那一格的列
    elif r_rows and (r_rows != prev[0] or not r_cell):
        rows = r_rows          # 剛勾了左邊小方塊
    else:
        rows = st.session_state.get("rank_last", [])
    st.session_state["rank_prev"] = (r_rows, r_cell)
    st.session_state["rank_last"] = rows
    rows = [r for r in rows if r < len(show)]
    pick = show.iloc[rows[0]] if rows else (show.iloc[0] if len(show) else None)

px = prices(sid)
ch = chips(sid)

with right:
    if pick is not None:
        bid, bname = pick["分點代號"], pick["券商分點名稱"]
        st.markdown(f"<div style='background:#f25c54;color:#fff;padding:4px 8px;border-radius:4px'>"
                    f"{bname}（{bid}）分價</div>", unsafe_allow_html=True)
        det = load_detail(sid, d0, d1, bid)
        pv = det.groupby("price")[["buy", "sell"]].sum().div(1000).round(0).sort_index(ascending=False)
        mark = {}
        last = px[px["date"] == pd.Timestamp(d1)]
        if len(last):
            r = last.iloc[-1]
            for k, lab in (("high", "高"), ("open", "開"), ("low", "低"), ("close", "收")):
                mark.setdefault(round(float(r[k]), 2), lab)
            mark.setdefault(round(float(r["close"] - r["change"]), 2), "平")
        pv.index = [f"{p:g} {mark.get(round(p, 2), '')}".strip() for p in pv.index]
        pv = pv.reset_index().rename(columns={"index": "價格", "buy": "買", "sell": "賣"})
        mx = float(max(pv["買"].max(), pv["賣"].max(), 1)) if len(pv) else 1
        st.dataframe(pv, hide_index=True, width="stretch", height=390, column_config={
            "買": st.column_config.ProgressColumn(format="%d", min_value=0, max_value=mx, color="red"),
            "賣": st.column_config.ProgressColumn(format="%d", min_value=0, max_value=mx, color="green")})

# 下方：價位 → 分點；右下：K 線
bl, br = st.columns([1.9, 1])
with bl:
    det_all = load_detail(sid, d0, d1)
    prices_list = sorted(det_all["price"].unique(), reverse=True) if len(det_all) else []
    if prices_list:
        default = float(px[px["date"] == pd.Timestamp(d1)]["close"].iloc[-1]) if len(px[px["date"] == pd.Timestamp(d1)]) else prices_list[0]
        idx = int(np.argmin([abs(p - default) for p in prices_list]))
        p_sel = st.selectbox("股價", prices_list, index=idx, format_func=lambda p: f"{p:g}")
        at = det_all[det_all["price"] == p_sel].groupby(["broker_id", "broker"])[["buy", "sell"]].sum().div(1000).round(0).reset_index()
        b = at[at["buy"] > 0].sort_values("buy", ascending=False)[["broker_id", "broker", "buy"]]
        s = at[at["sell"] > 0].sort_values("sell", ascending=False)[["broker_id", "broker", "sell"]]
        b.columns, s.columns = ["代號", "券商名稱", "買張"], ["代號", "券商名稱", "賣張"]
        x1, x2 = st.columns(2)
        mx2 = float(max(b["買張"].max() if len(b) else 1, s["賣張"].max() if len(s) else 1))
        x1.dataframe(b, hide_index=True, width="stretch", height=330, column_config={
            "買張": st.column_config.ProgressColumn(format="%d", min_value=0, max_value=mx2, color="red")})
        x2.dataframe(s, hide_index=True, width="stretch", height=330, column_config={
            "賣張": st.column_config.ProgressColumn(format="%d", min_value=0, max_value=mx2, color="green")})

with br:
    if len(px) and pick is not None:
        import plotly.graph_objects as go
        from plotly.subplots import make_subplots
        k = px[px["date"] <= pd.Timestamp(d1)].tail(60)
        bh = hist[hist["broker_id"] == pick["分點代號"]].assign(net=lambda x: (x["buy"] - x["sell"]) / 1000)
        bh = bh.groupby("date")["net"].sum()
        full = bh.reindex(pd.to_datetime(px["date"]), fill_value=0)
        cumv = full.cumsum().reindex(k["date"])
        netk = full.reindex(k["date"])
        xs = k["date"].dt.strftime("%Y%m%d")
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.68, 0.32], vertical_spacing=0.03,
                            specs=[[{}], [{"secondary_y": True}]])
        fig.add_trace(go.Candlestick(x=xs, open=k["open"], high=k["high"], low=k["low"], close=k["close"],
                                     increasing_line_color="#e0383e", decreasing_line_color="#1a9850",
                                     increasing_fillcolor="#e0383e", decreasing_fillcolor="#1a9850",
                                     showlegend=False), 1, 1)
        for w, c in ((5, "#3b6fd8"), (20, "#e5a50a")):
            fig.add_trace(go.Scatter(x=xs, y=px.set_index("date")["close"].rolling(w).mean().reindex(k["date"]),
                                     line=dict(width=1, color=c), name=f"{w}MA"), 1, 1)
        fig.add_trace(go.Bar(x=xs, y=netk, marker_color=np.where(netk >= 0, "#f28ab2", "#7fc97f"),
                             name="買賣超(張)"), 2, 1)
        fig.add_trace(go.Scatter(x=xs, y=cumv, line=dict(color="#3b3bd8", width=1.2), name="累計"),
                      2, 1, secondary_y=True)
        fig.update_layout(height=420, margin=dict(l=4, r=4, t=24, b=4), xaxis_rangeslider_visible=False,
                          showlegend=False, title=dict(text=f"{pick['券商分點名稱']} 買賣超／累計（近 60 日）",
                                                       font=dict(size=13)))
        fig.update_xaxes(type="category", nticks=6)
        st.plotly_chart(fig, width="stretch")

# 底部狀態列：法人等
if len(ch):
    r = ch[(ch["date"] >= pd.Timestamp(d0)) & (ch["date"] <= pd.Timestamp(d1))]
    if len(r):
        t = r.sum(numeric_only=True) / 1000
        vol = px[(px["date"] >= pd.Timestamp(d0)) & (px["date"] <= pd.Timestamp(d1))]["volume"].sum() / 1000
        st.caption(f"外資 {t.get('f_net', 0):,.0f}｜投信 {t.get('t_net', 0):,.0f}｜自營 {t.get('d_net', 0):,.0f}｜"
                   f"當沖 {t.get('dt_vol', 0):,.0f}｜借賣 {t.get('sbl_sell', 0):,.0f}｜成交 {vol:,.0f} 張"
                   f"　（{d0:%Y%m%d}-{d1:%Y%m%d}，單位張；融資券未接）")
