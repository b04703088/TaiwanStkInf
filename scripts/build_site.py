"""產生 GitHub Pages 網站：site/ 的頁面 + data/ 最近 N 個交易日轉成 JSON。

輸出 _site/：
  index.html, ranking.html ...        從 site/ 複製
  data/days.json                     可用日期（由舊到新）
  data/daily/YYYY-MM-DD.json         當日全市場 {date, columns, rows}
  data/etf/latest.json               各 ETF 最新持股與前一份的差異（見 scripts/etf_site.py）
  data/etf/aum.json                  全體 ETF 規模排行（fetch_etf_aum.py 的最新一天）
  data/etf/tip.json                  臺灣指數公司定期審核行事曆（見 fetch_tip_schedule.py）
  data/etf/shift.json                主動式 ETF 主動調倉偵測（扣除申贖後的雙向換手，見 scripts/etf_site.py build_shift）
  data/etf/active.json               主動式＋現金申贖被動式 ETF 每次持股變化（台股，含扣除申贖的增減、成交量與當沖量）
  data/calendar.json                 指數調整行事曆：審核日、預估審核、ETF 換股期間（見 scripts/calendar_site.py）
  data/review713.json                00713 定審預估：照 Leo 計算表邏輯自算新增／剔除（見 scripts/review713_site.py）
  data/review918.json                00918 定審預估：Leo 計算表匯入的預測＋持股／官方對答案（見 scripts/review918_site.py）
  data/review929.json                00929 定審預估：照 Leo 計算表邏輯自算新增／剔除、權重（見 scripts/review929_site.py）
  data/review919/weights_*.json      00919 換股權重估計（套 0.5% 下限，Leo 計算表＋規則書；快照）
  data/review.json                   00919 定審預估：照臺灣指數公司編製規則自算新增／剔除、預估股利率排名（見 scripts/review_site.py）
  data/events.json                   市場行事曆：美台經濟數據、央行、財報法說、結算、指數、出關、除權息（見 scripts/events_site.py）
  data/health.json                   資料健檢結果（見 scripts/health.py）
  data/broker/days.json, <日期>.json  券商分點前 15 大（見 scripts/broker_site.py）
  data/broker/conc.json              每檔前 15 大分點集中度 1／5／20 日（有全分點資料時加買賣家數）（見 scripts/conc_site.py）
  data/broker/watch.json             重點分點（config/broker_watch.csv）近 60 個交易日
  data/broker/local.json             地方分點（排除外資、凱基-台北、總公司）買賣超金額排行，近 1／5／10／20 日
  data/analyst/analyst.json          FactSet 共識與外資報告（見 scripts/analyst_site.py）
  data/alert/alert.json              處置股、注意股（見 scripts/alert_site.py）
  data/alert/model.json              注意股規則推算：觸發價、後天名單、對帳（見 scripts/attention_model.py）
  data/treasury.json                 庫藏股買回計畫與進度（見 scripts/treasury_site.py）
  data/insider/insider.json          內部人事前申報、每月持股異動與設質解質（見 scripts/insider_site.py）
  data/insider/alerts.json           首頁「內部人新動作」：近 30 天申報轉讓＋最新月份異動（含配偶、未成年子女）
  data/insider/brokers.json          內部人分點比對：月報 × 分點進出、申報期間追蹤（見 scripts/insider_broker.py）
  data/mops/mops.json                重大訊息、股東會／法說會行事曆（見 scripts/mops_site.py）
  data/fin/index.json, s/<代號>.json  財報：月營收與季報（見 scripts/fin_site.py）
  data/market.json                   大盤：KPI、誰在推指數（多期間）、期貨籌碼、資金、技術位階、市場寬度、恐慌度（見 scripts/market_site.py）
  data/daytrade.json                 當沖與隔日沖：大盤當沖比重與損益、個股當沖、隔日沖分點買賣（見 scripts/daytrade_site.py）
  data/etf/crowd.json                ETF 擁擠度：個股被 ETF 合計持有比例、申贖帶動被動買賣、ETF 重疊度（見 scripts/etfcrowd_site.py）
  data/memo.json                     法說 memo：每晚排程寫的 data/conf/memo＋法說後超額（見 scripts/memo_site.py）
  data/capital.json                  現增／GDR：從重訊追蹤現金增資與海外存託憑證進度、稀釋、決議後股價（見 scripts/capital_site.py）
  data/rotation.json                 族群輪動：AI 供應鏈族群／產業鏈產業等權指數、成交值佔比、加權指數（見 scripts/rotation_site.py）
  data/liq.json                      全站共用成交值濾網：各代號近 5 日平均成交值（億，見 scripts/liq_site.py、nav.js TideLiq）
  data/margin/market.json, stocks.json, s/<代號>.json  融資融券、估計維持率（見 scripts/margin_site.py）
  data/fragility.json                籌碼脆弱分數：六項籌碼結構訊號 0～2 分加總、回測（見 scripts/fragility_site.py）
  data/cost.json                     持股成本：主動式 ETF、融資、不限用途借貸的估計成本與維持率（見 scripts/cost_site.py）
  data/chipdiff.json                 籌碼差：大盤量／外資／融資／不限用途／借券走勢，個股籌碼跟自己近一年比（見 scripts/chipdiff_site.py）
  data/heavy.json                    權值股槓桿：0050 成分股漲跌、融資、不限用途張數變化與維持率（見 scripts/heavy_site.py）
  data/kline/index.json, s/<代號>.json  K 線：2022 年起每日價量＋還原因子事件（見 scripts/kline_site.py）
  data/chips/chips.json, s/<代號>.json 三大法人、借券賣出、當沖、集保大戶（見 scripts/chips_site.py）
  data/trust/index.json, <日期>.json 投信每日全部買賣超與佔成交量比（見 scripts/trust_site.py）
  data/futures.json                  期貨選擇權籌碼：法人未平倉、P/C ratio、大額交易人（見 scripts/futures_site.py）
  data/gex.json                      選擇權 Gamma：三大法人推估各身分淨 gamma、翻轉點、各履約價分佈（見 scripts/gex_site.py）
  data/txo.json                      台指選擇權：各履約價未平倉、壓力支撐、最大痛點、三大法人選擇權部位（見 scripts/txo_site.py）
  data/settle.json                   結算日套利：股期十大特法 ÷ 近 5 日量、價差、自營商週期累積（見 scripts/settle_site.py）
  data/digest/index.json, points/<日期>.md, notes/  盤後摘要：重點、新聞與現象（見 scripts/digest_site.py）
  data/newhigh.json                  創新高：近 60 日創 52 週／2022 年以來新高的個股與族群（見 scripts/newhigh_site.py）
  data/supply_net.json               產業神經圖：每家最新法說 memo／簡報 × config/supply_net.json 主題與客戶關鍵字（見 scripts/supply_net.py）
  data/supply.json                   供應鏈圖：config/supply/*.json＋股價、法說 memo 自動擷取、外資報告（見 scripts/supply_site.py）
  data/us.json                       美股連動：大廠台灣供應鏈、美股大漲大跌後台股隔日反應、連動排名（見 scripts/us_site.py）
  data/commod.json                   原物料：能源、金屬、農產品、化工、運價、記憶體報價走勢與對應台股族群（見 scripts/commod_site.py）
  data/signal.json                   策略名單：弱勢股異常上漲每天收盤後的隔日放空候選與過去 20 日結果（見 scripts/signal_site.py）
  data/rebaltrack.json               ETF 調整進度：被動 ETF 換股每日買賣、完成度、累積利差（見 scripts/rebaltrack_site.py）
  data/closegap.json                 收盤利差：收盤競價價對 13:25 前最後一筆的利差、ETF 增減、隔天收斂與歷史統計（見 scripts/closegap_site.py）
  data/limitup.json                  漲停：近 20 日每天收漲停、觸及漲停的個股，連板與隔日表現（見 scripts/limitup_site.py）
  data/screen/screen.json, div.json   選股：技術面、營收財報、籌碼條件；除權息與填息（見 scripts/screen_site.py）
  data/slice/<代號>.json             個股小檔：重訊、內部人、分點、外資報告、CB、處置注意裡這檔的列（見 scripts/preload_site.py）
  每頁 <head> 插入預先抓資料的小程式（換頁加速，見 scripts/preload_site.py inject）
  data/stock/s/<代號>.json           個股綜合查詢：各頁資料裡跟這檔有關的動作（見 scripts/stock_site.py，要最後跑）
  每頁標題旁標示建置時間（＝網站上次更新時間，台北時間），見 stamp_built()

用法：python scripts/build_site.py [--days 120] [--out _site]
"""
import argparse
import csv
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
NUM_FIELDS = ("open", "high", "low", "close", "change", "volume", "value", "transactions")
SNAPSHOT_FIELDS = ("code", "name", "market", "open", "high", "low", "close", "change", "volume", "value")


def _num(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def read_rows(path):
    """讀一天的 CSV；沒有收盤價（當日無成交）的列略過。"""
    rows = []
    with open(path, newline="", encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            row = {"date": r["date"], "market": r["market"],
                   "code": r["code"].strip(), "name": r["name"].strip()}
            for k in NUM_FIELDS:
                row[k] = _num(r.get(k))
            if row["close"] is not None:
                rows.append(row)
    return rows


sys.path.insert(0, str(ROOT / "scripts"))
import etf_site  # noqa: E402
import health  # noqa: E402
import broker_site  # noqa: E402
import conc_site  # noqa: E402
import cb_site  # noqa: E402
import cb_broker_site  # noqa: E402
import industry_site  # noqa: E402
import flow_site  # noqa: E402
import rotation_site  # noqa: E402
import market_site  # noqa: E402
import daytrade_site  # noqa: E402
import etfcrowd_site  # noqa: E402
import capital_site  # noqa: E402
import memo_site  # noqa: E402
import rebalance_site  # noqa: E402
import review_site  # noqa: E402
import review713_site  # noqa: E402
import review929_site  # noqa: E402
import review918_site  # noqa: E402
import calendar_site  # noqa: E402
import events_site  # noqa: E402
import analyst_site  # noqa: E402
import alert_site  # noqa: E402
import attention_model  # noqa: E402
import treasury_site  # noqa: E402
import insider_site  # noqa: E402
import mops_site  # noqa: E402
import fin_site  # noqa: E402
import margin_site  # noqa: E402
import kline_site  # noqa: E402
import screen_site  # noqa: E402
import chips_site  # noqa: E402
import trust_site  # noqa: E402
import futures_site  # noqa: E402
import settle_site  # noqa: E402
import txo_site  # noqa: E402
import gex_site  # noqa: E402
import stock_site  # noqa: E402
import digest_site  # noqa: E402
import newhigh_site  # noqa: E402
import limitup_site  # noqa: E402
import closegap_site  # noqa: E402
import rebaltrack_site  # noqa: E402
import signal_site  # noqa: E402
import us_site  # noqa: E402
import supply_net  # noqa: E402
import supply_site  # noqa: E402
import commod_site  # noqa: E402
import cost_site  # noqa: E402
import heavy_site  # noqa: E402
import chipdiff_site  # noqa: E402
import fragility_site  # noqa: E402
import asof_site  # noqa: E402
import liq_site  # noqa: E402
import preload_site  # noqa: E402

TPE = timezone(timedelta(hours=8))
SUB_TEXT = "交易桌"
BRAND_SUB = f'<span class="brand-sub">{SUB_TEXT}</span>'


def stamp_built(out: Path, now: datetime) -> int:
    """在每頁副標下面加一行上次更新時間，回傳改了幾頁。"""
    t = now.astimezone(TPE)
    # 絕對定位掛在副標正下方，不佔寬度（導覽列在 1280px 已經很擠）
    tag = (f'<span class="brand-sub" style="position:relative">{SUB_TEXT}<span class="built-at"'
           f' title="網站上次更新 {t:%Y-%m-%d %H:%M}（台北）"'
           f' style="position:absolute;left:0;top:100%;font-size:11px;line-height:1.4;white-space:nowrap">'
           f'更新 {t.month}/{t.day} {t:%H:%M}</span></span>')
    n = 0
    for f in out.glob("*.html"):
        s = f.read_text(encoding="utf-8")
        if BRAND_SUB in s:
            f.write_text(s.replace(BRAND_SUB, tag, 1), encoding="utf-8")
            n += 1
    return n


def build(out: Path, days: int) -> list[str]:
    import fill_change  # 上櫃除權息日漲跌空白 → 用參考價補（各頁都讀 change）
    fill_change.fill(ROOT / "data", since=(datetime.now(TPE).date() - timedelta(days=60)).isoformat())
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "site", out)
    (out / ".nojekyll").touch()

    files = sorted((ROOT / "data").glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)[-days:]  # 只取年份資料夾（排除 data/etf）
    daily = out / "data" / "daily"
    daily.mkdir(parents=True)
    dates = []
    for f in files:
        rows = read_rows(f)
        if not rows:
            continue
        d = rows[0]["date"]
        payload = {"date": d, "columns": list(SNAPSHOT_FIELDS),
                   "rows": [[r[k] for k in SNAPSHOT_FIELDS] for r in rows]}
        (daily / f"{d}.json").write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        dates.append(d)
    (out / "data" / "days.json").write_text(json.dumps(dates), encoding="utf-8")
    liq_site.write(files, out / "data" / "liq.json")  # 全站共用的成交值濾網（nav.js TideLiq）
    if (ROOT / "data" / "etf" / "etf_list.csv").exists():
        etf_site.write_latest(ROOT / "data", out / "data" / "etf" / "latest.json")
    etf_site.write_aum(ROOT / "data", out / "data" / "etf" / "aum.json")
    asof_site.write(out / "data" / "asof.json")  # 各頁標題下的「資料日期」
    etf_site.write_tip(ROOT / "data", ROOT, out / "data" / "etf" / "tip.json")
    etf_site.write_active(ROOT / "data", out / "data" / "etf" / "active.json")
    etf_site.write_shift(ROOT / "data", out / "data" / "etf" / "shift.json")
    broker_site.write_site(ROOT / "data", out, days=20)
    broker_site.write_watch(ROOT / "data", ROOT, out, days=60)
    broker_site.write_local(ROOT / "data", out, days=20)
    conc_site.write(ROOT / "data", out / "data" / "broker" / "conc.json")
    cb_site.write_cb(ROOT / "data", out / "data" / "cb" / "cb.json")
    cb_broker_site.write_cb_broker(ROOT / "data", ROOT, out / "data" / "cb" / "broker.json")
    industry_site.write_industry(ROOT / "data", out / "data" / "industry" / "industry.json")
    flow_site.write_flow(ROOT / "data", out / "data" / "flow.json")
    rotation_site.write(ROOT / "data", out / "data" / "rotation.json")  # 族群輪動頁
    market_site.write(ROOT / "data", out / "data" / "market.json")  # 大盤頁
    daytrade_site.write(ROOT / "data", out / "data" / "daytrade.json")  # 當沖與隔日沖頁
    etfcrowd_site.write(ROOT / "data", out / "data" / "etf" / "crowd.json")  # ETF 擁擠度頁
    capital_site.write(ROOT / "data", out / "data" / "capital.json")  # 現增／GDR 頁
    memo_site.write(ROOT / "data", out / "data" / "memo.json")  # 法說 memo 頁
    rebalance_site.write_rebalance(ROOT, out / "data" / "etf" / "rebalance.json")
    review_site.write(ROOT, out / "data" / "review.json")  # 00919 定審自算
    w919 = ROOT / "data" / "review919"  # 00919 換股權重估計（一次性快照，見 data/review919）
    if w919.exists():
        (out / "data" / "review919").mkdir(parents=True, exist_ok=True)
        for f in w919.glob("*.json"):
            shutil.copy(f, out / "data" / "review919" / f.name)
    review713_site.write(ROOT, out / "data" / "review713.json")  # 00713 定審自算
    review929_site.write(ROOT, out / "data" / "review929.json")  # 00929 定審自算
    review918_site.write(ROOT, out / "data" / "review918.json")  # 00918 定審預估（Leo 計算表）
    calendar_site.write_calendar(ROOT / "data", ROOT, out / "data" / "calendar.json")
    events_site.write_events(ROOT / "data", ROOT, out / "data" / "events.json")
    analyst_site.write_analyst(ROOT / "data", out / "data" / "analyst" / "analyst.json")
    alert_site.write_alert(ROOT / "data", out / "data" / "alert" / "alert.json")
    attention_model.write_model(ROOT / "data", out / "data" / "alert" / "model.json")
    treasury_site.write_treasury(ROOT / "data", out / "data" / "treasury.json")
    insider_site.write_insider(ROOT / "data", out / "data" / "insider" / "insider.json")
    insider_site.write_brokers(ROOT / "data", out / "data" / "insider" / "brokers.json")
    mops_site.write_mops(ROOT / "data", out / "data" / "mops" / "mops.json")
    fin_site.write_fin(ROOT / "data", out / "data" / "fin")
    margin_site.write_margin(ROOT / "data", out / "data" / "margin")
    cost = cost_site.write_cost(ROOT / "data", out / "data" / "cost.json")
    heavy_site.write_heavy(ROOT / "data", out / "data" / "heavy.json", ROOT, cost)
    fragility_site.write_fragility(ROOT / "data", out / "data" / "fragility.json")
    prices = kline_site.load_prices(ROOT / "data")
    kline_site.write_kline(ROOT / "data", out / "data" / "kline", prices)
    chipdiff_site.write(ROOT / "data", out / "data" / "chipdiff.json", prices,
                        out / "data" / "broker" / "conc.json")  # 籌碼差頁（要在 conc 之後）
    futures_site.write_futures(ROOT / "data", out / "data" / "futures.json")
    txo_site.write_txo(ROOT / "data", out / "data" / "txo.json")
    gex_site.write_gex(ROOT / "data", out / "data" / "gex.json")  # 選擇權 Gamma 頁
    settle_site.write_settle(ROOT / "data", out / "data" / "settle.json")
    digest_site.write_digest(ROOT / "data", out / "data" / "digest")
    newhigh_site.write_newhigh(ROOT / "data", out / "data" / "newhigh.json", prices=prices)
    limitup_site.write_limitup(ROOT / "data", out / "data" / "limitup.json")
    closegap_site.write(ROOT / "data", out / "data" / "closegap.json", ROOT)  # 收盤利差頁
    rebaltrack_site.write(ROOT, out / "data" / "rebaltrack.json")  # ETF 調整進度
    signal_site.write_signal(ROOT / "data", out / "data" / "signal.json")  # 策略名單（弱勢股異常上漲）
    us_site.write_us(ROOT / "data", ROOT, out / "data" / "us.json", prices=prices,
                     today=datetime.now(TPE).date().isoformat())
    supply_site.write_supply(ROOT / "data", ROOT, out / "data" / "supply.json", prices=prices,
                             today=datetime.now(TPE).date())  # 產業供應鏈圖（config/supply/*.json）
    supply_net.write_net(ROOT / "data", ROOT, out / "data" / "supply_net.json", prices=prices)  # 法說 → 產業神經圖
    commod_site.write_commod(ROOT / "data", ROOT, out / "data" / "commod.json", prices=prices)
    chips = chips_site.write_chips(ROOT / "data", out / "data" / "chips")
    trust_site.write_trust(ROOT / "data", out / "data" / "trust")
    screen_site.write_screen(ROOT / "data", out / "data" / "screen", today=datetime.now(TPE).date(), prices=prices,
                             extra={"chips": chips} if chips else None)
    stock_site.write_stock(out, datetime.now(TPE).date())  # 讀上面各頁剛寫好的 JSON，要放最後
    for page in cb_site.SUBPAGES:  # CB詢圈子頁共用同一個 HTML，由檔名決定顯示哪一頁
        shutil.copy(out / "cb.html", out / page)
    stamp_built(out, datetime.now(timezone.utc))
    (out / "data" / "health.json").write_text(
        json.dumps(health.check(ROOT / "data", site_dir=out), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    preload_site.write_slices(out)  # 個股小檔：讀上面各頁寫好的 JSON
    preload_site.inject(out)        # 每頁 <head> 先抓資料（換頁加速）
    return dates


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=120, help="保留最近幾個交易日（預設 120）")
    ap.add_argument("--out", default="_site")
    a = ap.parse_args()
    ds = build(ROOT / a.out, a.days)
    print(f"built {len(ds)} days: {ds[0] if ds else '-'} ~ {ds[-1] if ds else '-'}")
