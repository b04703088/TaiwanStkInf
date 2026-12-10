# 潮汐：券商分點歷史（FinMind）

在自己電腦跑，把每天「每檔 × 每個分點 × 每個價位」的買賣存成 Parquet，給本機回測用。
資料：FinMind `TaiwanStockTradingDailyReport`（上市＋上櫃，含 ETF；FinMind 每天 18:00 更新）。

## 兩種抓法

| 會員 | 怎麼抓 | 回補 2023-01 起約 480 天 | 每天更新 |
|---|---|---|---|
| **Sponsor Pro**（3,330/月） | 整天全市場一個檔（`storage_objects`） | 480 次，幾十分鐘～1 小時（看網速） | 1 次 |
| **Sponsor**（999/月） | 一檔一天一次 | 約 100 萬次 ≈ 170 小時 | 約 2,000 次 ≈ 20 分鐘 |

`mode: "auto"`（預設）會先試整天下載，被拒（已降回 Sponsor）就自動改逐檔，不用改設定。
建議：開一個月 Pro 把歷史抓完，降回 Sponsor 後每天跑一次更新。

## 安裝（Windows PowerShell）
```powershell
$d = "$([Environment]::GetFolderPath('Desktop'))\broker"; mkdir $d -Force | Out-Null; cd $d
$b = "https://raw.githubusercontent.com/b04703088/TaiwanStkInf/main/local/broker"
"fetch_broker.py","load_broker.py","start.bat","update_quiet.bat","README.md" | % { iwr "$b/$_" -OutFile $_ }
.\start.bat
```
第一次會產生 `config.json` 並用記事本打開，把 token 貼進 `finmind_token`，存檔後再執行 `.\start.bat`。

`config.json`（只在你電腦，不會上傳）：
```json
{
  "finmind_token": "FinMind 會員中心的 API token",
  "mode": "auto",
  "finmind_per_hour": 5800,
  "start": "2023-01-01",
  "end": "",
  "keep_detail": true
}
```
- `start` 想抓更早（例如 2021-01-01）就改這裡，趁 Pro 還在時一起抓。
- `end` 留空＝抓到最新（18:30 前只抓到昨天）。
- `keep_detail: false` → 只存每分點合計（省空間，但沒有分價明細）。

## 續傳、每天更新
- 每抓完一天就存檔並記到 `data/done.csv`。中斷（關視窗、Ctrl+C）後再跑 `start.bat` 會接著抓。
- 新的日子先抓，再往回補歷史。
- 每天更新：同一個 `start.bat` 再跑一次就好（只抓缺的日子）。想自動跑可以用「工作排程器」每天 19:00 執行 `update_quiet.bat`（不跳視窗，記錄寫到 `data/update.log`）。
- FinMind 事後修正過的日子可強制重抓：`python fetch_broker.py --redo 2022-04-20,2023-01-11`
- 只看要抓幾天：`python fetch_broker.py --dry-run`

## 存放
```
data/detail/20250304.parquet   分價明細：stock_id, broker_id, broker, price, buy, sell（股）
data/agg/20250304.parquet      每檔×每分點合計：buy, sell, net（股）, buy_amt, sell_amt（元）, buy_avg, sell_avg
```
空間：明細一天約 10～30 MB、合計約 3～8 MB（實際以你第一次跑的為準），三年合計約 10 GB 上下。

## 讀取
```python
from load_broker import load_agg, load_detail, net_table
a = load_agg("2025-01-01", "2025-03-31", stock_id="3105")      # 某檔每天每分點
b = load_agg("2025-01-01", "2025-03-31", broker_id="9B18")      # 某分點每天做了哪些股票
t = net_table("2025-01-01", "2025-06-30", "3105", top=15)       # 日期 × 分點 買賣超（張）
```

## 注意
- FinMind 有已知缺漏／修正日（What's New 頁）：例如 2023-01-11 上櫃缺、2022-10～11 上櫃補過、2022-04-20 證交所更新過。沒有檔的日子會顯示失敗，下次再跑會重試。
- 單位是「股」，張 = ÷1000。

## 分點排行畫面
雙擊 `分點排行.bat` → 瀏覽器開 http://localhost:8502
- 左上：輸入代號、選迄日和期間（1/5/10/20/60/120/240 日或自訂）、買超／賣超 → 分點排行（買進/賣出張數、淨買賣超、買進/賣出均價、換手量市佔＝淨買超÷全部淨買超、金額、累計持有＝資料起始日起的累計淨買賣超）。
- 點一列分點 → 右上顯示該分點各價位買賣（標開高低收平），右下 K 線＋該分點每日買賣超與累計。
- 下方選股價 → 在該價位買進、賣出的分點。
- 每檔第一次查會把歷史整理到 `data/by_stock/<代號>.parquet`，之後只補新日子。
- 舊檔查詢慢的話先跑一次 `python fetch_broker.py --reindex`（把舊檔改成小區塊，查單檔只讀需要的部分）。
