"""潮汐回測（本機介面）。啟動：雙擊 start.bat，或 python -m streamlit run app.py"""
import datetime as dt
import re
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import data as D
import engine
import formula
import sync

HERE = Path(__file__).resolve().parent
STRAT = HERE / "strategies"
STRAT.mkdir(exist_ok=True)

# 顏色：策略＝藍、對照組＝灰；台股習慣 紅＝賺、綠＝賠
BLUE, GRAY, RED, GREEN = "#257de0", "#9c9c9c", "#d93a3b", "#1a9a3c"

st.set_page_config(page_title="潮汐回測", layout="wide")


@st.cache_resource(show_spinner="讀取資料中…")
def load_data(universe, stamp):
    return D.Data(universe)


def cache_stamp():
    p = D.CACHE / "prices.parquet"
    return p.stat().st_mtime if p.exists() else 0


def pct(x, nd=2):
    return "—" if x is None or pd.isna(x) else f"{x * 100:.{nd}f}%"


# ------------------------------------------------------------ 側欄：資料
with st.sidebar:
    st.header("資料")
    if D.has_cache():
        d0 = load_data("普通股（4碼、非0開頭）", cache_stamp())
        st.caption(f"最新資料日：**{d0.last_date:%Y-%m-%d}**")
    else:
        st.warning("還沒有資料，按下面的按鈕下載（第一次約 3～5 分鐘）")
    if st.button("更新資料（從潮汐 repo）", use_container_width=True):
        with st.status("同步中…", expanded=True) as box:
            try:
                sync.run(progress=box.write)
                box.update(label="同步完成", state="complete")
                st.cache_resource.clear()
            except Exception as e:  # noqa: BLE001
                box.update(label=f"同步失敗：{e}", state="error")
    universe = st.selectbox("股票範圍", list(D.UNIVERSES))
    st.divider()
    st.caption("每天盤後潮汐 repo 約 21:00 前更新完，晚上按一次「更新資料」就好。")

if not D.has_cache():
    st.stop()

data = load_data(universe, cache_stamp())

tab_bt, tab_cmp, tab_help = st.tabs(["回測", "多策略比較", "語法與欄位"])


# ------------------------------------------------------------ 共用：進出場設定
def settings_form(key):
    c = st.columns(4)
    start = c[0].date_input("開始", dt.date(2023, 1, 1), key=f"{key}s")
    end = c[1].date_input("結束", data.last_date.date(), key=f"{key}e")
    direction = c[2].radio("方向", ["空", "多"], horizontal=True, key=f"{key}d")
    cost = c[3].number_input("來回成本 %", 0.0, 5.0, 0.3, 0.05, key=f"{key}c",
                             help="當沖：證交稅 0.15% ＋ 手續費兩邊（看折數）。非當沖賣出稅 0.3%。")
    c = st.columns(4)
    entry = c[0].radio("進場", ["T+1開盤", "T收盤"], horizontal=True, key=f"{key}en",
                       help="訊號在 T 日收盤後成立。T+1 開盤＝隔天開盤價成交。")
    hold = c[1].number_input("持有幾個交易日", 0, 120, 0, key=f"{key}h",
                             help="0＝進場當天收盤出場（當沖）。1＝進場隔天出場，以此類推。")
    exit_at = c[2].radio("出場價", ["收盤", "開盤"], horizontal=True, key=f"{key}x")
    maxn = c[3].number_input("每天最多幾筆（0＝不限）", 0, 500, 0, key=f"{key}m",
                             help="超過時取 T 日成交金額最大的幾檔")
    base = st.number_input("對照組：T 日成交金額 ≥（元）", 0, 10**11, 50_000_000, 10_000_000, key=f"{key}b",
                           help="對照組＝這些股票全部做同樣的進出場，用來看策略有沒有比「全部都做」好")
    return engine.Settings(start=str(start), end=str(end), direction=direction, entry=entry,
                           hold=int(hold), exit_at=exit_at, cost_pct=float(cost),
                           baseline_value=float(base), max_per_day=int(maxn))


def equity_fig(series, title, log=False):
    fig = go.Figure()
    for name, s, color in series:
        curve = (1 + s).cumprod()
        fig.add_trace(go.Scatter(x=curve.index, y=curve.values, name=name, mode="lines",
                                 line=dict(color=color, width=2),
                                 hovertemplate="%{x|%Y-%m-%d}<br>" + name + "：%{y:.3f}<extra></extra>"))
    fig.update_layout(title=title, height=380, margin=dict(l=10, r=10, t=40, b=10), hovermode="x unified",
                      legend=dict(orientation="h", y=1.08, x=1, xanchor="right"),
                      yaxis_title="淨值（起始 1）")
    if log:
        fig.update_yaxes(type="log")
    return fig


def strategy_files():
    return sorted(p.stem for p in STRAT.glob("*.txt"))


# ------------------------------------------------------------ 回測分頁
with tab_bt:
    files = strategy_files()
    left, right = st.columns([3, 2])
    with left:
        cur = st.selectbox("策略", files + ["＋ 新策略"], key="cur")
        text0 = (STRAT / f"{cur}.txt").read_text(encoding="utf-8") if cur in files else \
            "# 新策略\n參數 門檻 = 50000000\n\nreturn (成交金額[T] > 門檻) & (收盤價[T] > 開盤價[T])\n"
        text = st.text_area("公式（可直接貼你平常的寫法）", text0, height=380, key=f"txt_{cur}")
        c = st.columns([2, 1, 1])
        newname = c[0].text_input("檔名", "" if cur in files else "我的策略", key=f"nm_{cur}",
                                  placeholder="另存新檔時填", label_visibility="collapsed")
        if c[1].button("存檔", use_container_width=True, disabled=cur not in files):
            (STRAT / f"{cur}.txt").write_text(text, encoding="utf-8")
            st.toast("已存檔")
        if c[2].button("另存新檔", use_container_width=True):
            nm = re.sub(r'[\\/:*?"<>|]', "_", newname.strip())
            if nm:
                (STRAT / f"{nm}.txt").write_text(text, encoding="utf-8")
                st.toast(f"已存成 {nm}.txt")
                st.rerun()
            else:
                st.error("先填檔名")
    with right:
        params = {}
        try:
            prog = formula.Program(text)
            if prog.params:
                st.markdown("**參數**")
                pc = st.columns(2)
                for i, (k, v) in enumerate(prog.params.items()):
                    step = 10 ** max(len(str(int(abs(v)))) - 2, 0) if abs(v) >= 100 else (0.01 if abs(v) < 1 else 0.1)
                    params[k] = pc[i % 2].number_input(k, value=float(v), step=float(step), key=f"p_{cur}_{k}",
                                                       format="%.4g")
            st.caption(f"定義 {len(prog.defs)} 個變數")
        except formula.FormulaError as e:
            st.error(f"公式錯誤：{e}")
            prog = None
    with st.expander("進出場設定", expanded=True):
        s = settings_form("bt")
    run = st.button("▶ 執行回測", type="primary", disabled=prog is None)

    if run:
        try:
            with st.spinner("計算中…"):
                st.session_state["res"] = (cur, engine.run(text, data, s, params))
        except (formula.FormulaError, ValueError) as e:
            st.error(str(e))
            st.session_state.pop("res", None)

    if "res" in st.session_state:
        name, r = st.session_state["res"]
        st.subheader(f"結果：{name}")
        for w in r.warnings:
            st.warning(w)
        a, b = r.stats, r.base_stats
        if not a.get("交易筆數"):
            st.info("這段期間沒有任何訊號")
        else:
            cols = st.columns(6)
            items = [("交易筆數", f"{a['交易筆數']:,}", f"{a['有訊號天數']} 天有訊號"),
                     ("勝率", pct(a["勝率"], 1), f"對照組 {pct(b.get('勝率'), 1)}"),
                     ("平均每筆", pct(a["平均報酬"]), f"中位 {pct(a['中位報酬'])}"),
                     ("累積報酬", pct(a["累積報酬"], 0), f"年化 {pct(a['年化報酬'], 0)}"),
                     ("最大回撤", pct(a["最大回撤"], 1), f"最差一天 {pct(a['最差一天'])}"),
                     ("盈虧比", f"{a['盈虧比']:.2f}", f"夏普 {a['夏普(年化)']:.2f}")]
            for col, (lab, val, sub) in zip(cols, items):
                col.metric(lab, val)
                col.caption(sub)
            st.caption("淨值＝每天把資金平分給當天出場的所有部位、扣成本後複利，日期是實際賺賠那天（不是訊號日）；沒部位的天數報酬為 0。"
                       "持有超過 1 天時，重疊的部位沒有另外扣資金，只能當參考。")
            logy = st.toggle("對數座標", value=a["累積報酬"] > 3)
            st.plotly_chart(equity_fig([("策略", r.daily, BLUE), ("對照組", r.base_daily, GRAY)],
                                       "淨值走勢", logy), use_container_width=True)
            curve = (1 + r.daily).cumprod()
            ddf = go.Figure(go.Scatter(x=curve.index, y=(curve / curve.cummax() - 1).values, fill="tozeroy",
                                       line=dict(color=GREEN, width=1.5), name="回撤",
                                       hovertemplate="%{x|%Y-%m-%d} 回撤 %{y:.1%}<extra></extra>"))
            ddf.update_layout(title="回撤", height=220, margin=dict(l=10, r=10, t=40, b=10), yaxis_tickformat=".0%")
            st.plotly_chart(ddf, use_container_width=True)

            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**每年**")
                y = r.yearly.copy()
                st.dataframe(y.style.format({"勝率": "{:.1%}", "平均報酬": "{:.2%}", "中位報酬": "{:.2%}",
                                             "年報酬(等權複利)": "{:.1%}", "對照組年報酬": "{:.1%}"}),
                             use_container_width=True)
            with c2:
                st.markdown("**每筆報酬分布**")
                h = go.Figure(go.Histogram(x=r.trades["報酬"] * 100, nbinsx=80, marker_color=BLUE,
                                           hovertemplate="%{x}%：%{y} 筆<extra></extra>"))
                h.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="報酬 %", bargap=0.05)
                st.plotly_chart(h, use_container_width=True)
            if len(r.monthly):
                st.markdown("**每月報酬**（紅＝賺、綠＝賠）")
                m = r.monthly
                lim = float(m.abs().max().max() or 0.01)
                hm = go.Figure(go.Heatmap(z=m.values, x=[f"{c}月" for c in m.columns], y=[str(i) for i in m.index],
                                          zmin=-lim, zmax=lim, colorscale=[[0, GREEN], [0.5, "#eeeeee"], [1, RED]],
                                          text=[[pct(v, 1) if pd.notna(v) else "" for v in row] for row in m.values],
                                          texttemplate="%{text}", hovertemplate="%{y} %{x}：%{text}<extra></extra>",
                                          xgap=2, ygap=2, showscale=False))
                hm.update_layout(height=60 + 40 * len(m), margin=dict(l=10, r=10, t=10, b=10),
                                 yaxis=dict(autorange="reversed"))
                st.plotly_chart(hm, use_container_width=True)

            st.markdown(f"**逐筆明細**（{len(r.trades):,} 筆）")
            q = st.text_input("搜尋代號或名稱", key="q")
            t = r.trades
            if q:
                t = t[t["代號"].str.contains(q) | t["名稱"].fillna("").str.contains(q)]
            t = t.sort_values("T日", ascending=False).assign(報酬=t["報酬"] * 100, T漲跌幅=t["T漲跌幅"] * 100)
            nc = st.column_config.NumberColumn
            dc = st.column_config.DateColumn
            st.dataframe(t, use_container_width=True, height=400, hide_index=True, column_config={
                "報酬": nc("報酬 %", format="%.2f"), "T漲跌幅": nc("T漲跌幅 %", format="%.2f"),
                "T成交金額(億)": nc(format="%.2f"), "進場價": nc(format="%.2f"), "出場價": nc(format="%.2f"),
                "T日": dc(format="YYYY-MM-DD"), "進場日": dc(format="YYYY-MM-DD"), "出場日": dc(format="YYYY-MM-DD")})
            st.download_button("下載明細 CSV", r.trades.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{name}_trades.csv", mime="text/csv")

        st.subheader(f"最新一天（{r.today_date:%Y-%m-%d}）的候選")
        if r.pending_terms:
            st.info("下面是收盤後已成立的；明天開盤還要確認：" + "、".join(r.pending_terms))
        st.dataframe(r.today.style.format({"漲跌幅": "{:.2%}", "成交金額(億)": "{:.2f}", "收盤價": "{:.2f}"}),
                     use_container_width=True, hide_index=True)


# ------------------------------------------------------------ 比較分頁
with tab_cmp:
    pick = st.multiselect("選幾個策略一起比（用同一組進出場設定、各自檔案裡的參數預設值）", strategy_files(),
                          default=strategy_files()[:3])
    with st.expander("進出場設定", expanded=False):
        s2 = settings_form("cmp")
    if st.button("▶ 比較", type="primary", disabled=not pick):
        rows, series = [], []
        palette = [BLUE, "#f47230", "#00b894", "#6a4ce2", "#ec4647", "#008a17", "#ee7fac", "#f2a600"]
        bar = st.progress(0.0)
        base = None
        for i, nm in enumerate(pick):
            try:
                r = engine.run((STRAT / f"{nm}.txt").read_text(encoding="utf-8"), data, s2)
            except Exception as e:  # noqa: BLE001
                st.error(f"{nm}：{e}")
                continue
            a = r.stats
            rows.append({"策略": nm, "筆數": a.get("交易筆數", 0), "勝率": a.get("勝率"), "平均每筆": a.get("平均報酬"),
                         "中位每筆": a.get("中位報酬"), "累積報酬": a.get("累積報酬"), "年化": a.get("年化報酬"),
                         "最大回撤": a.get("最大回撤"), "夏普": a.get("夏普(年化)")})
            series.append((nm, r.daily, palette[i % len(palette)]))
            base = r.base_daily
            bar.progress((i + 1) / len(pick))
        if rows:
            df = pd.DataFrame(rows).set_index("策略")
            st.dataframe(df.style.format({"勝率": "{:.1%}", "平均每筆": "{:.2%}", "中位每筆": "{:.2%}",
                                          "累積報酬": "{:.0%}", "年化": "{:.0%}", "最大回撤": "{:.1%}", "夏普": "{:.2f}"}),
                         use_container_width=True)
            if base is not None:
                series.append(("對照組", base, GRAY))
            st.plotly_chart(equity_fig(series, "淨值走勢", log=True), use_container_width=True)


# ------------------------------------------------------------ 說明分頁
with tab_help:
    st.markdown("### 公式寫法")
    st.code(formula.__doc__.split("寫法", 1)[1].strip("\n"), language="text")
    st.markdown("### 可用的資料欄位")
    fl = pd.DataFrame([{"欄位": k, "說明": v} for k, v in D.FIELDS.items()])
    st.dataframe(fl, use_container_width=True, hide_index=True, height=600)
    st.markdown("英文或簡稱也可以：" + "、".join(f"`{k}`→{v}" for k, v in D.ALIASES.items()))
