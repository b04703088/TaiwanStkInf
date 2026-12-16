# 潮汐：撈台股歷史逐筆成交（tick）

在自己電腦跑，把個股／ETF 的歷史逐筆成交存成 Parquet，給本機回測（例如開高走低隔天盤中進出點）用。

## 來源比較

| 來源 (`source`) | 費用 | 起始日 | 怎麼抓 | 速度 |
|---|---|---|---|---|
| `finmind`（預設） | FinMind **Sponsor** 999/月（Backer 也能用，但次數少） | 2018-12-07 | 一次一檔一天 | 6,000 次/時 → 約 6,000 檔‧日/時 |
| `finmind_day` | FinMind **Sponsor Pro** 3,330/月 | 2018-12-07 | 一次整天全市場一個檔 | 全市場 8 年約 2,000 次，幾小時抓完 |
| `shioaji` | 免費（要永豐證券戶＋API 金鑰） | 2020-03-02 | 一次一檔一天 | 每天流量 500MB（近 30 天有 API 下單才放寬），盤中不能查 |

證交所／櫃買沒有免費的歷史逐筆（證交所的逐筆是付費光碟／資料檔）。

### Sponsor 大概要抓多久
- 單一檔 8 年：約 1,950 次 ≈ 20 分鐘
- 近5日均成交值 ≥1 億的約 480 檔 × 一年 245 天 ≈ 11.8 萬次 ≈ 20 小時
- 全市場 1,800 檔 × 一年 ≈ 44 萬次 ≈ 76 小時（要全市場多年就該考慮 Sponsor Pro 一個月）
- **最省的做法：只抓訊號那幾天**（見下方「只抓訊號股」），例如回測出 2.7 萬筆訊號 → 約 4.7 小時

## 安裝（Windows，一次）
1. 裝 Python 3（安裝時勾 Add python.exe to PATH）。
2. 把 `local/tick` 資料夾下載到電腦（GitHub → Code → Download ZIP）。
3. 雙擊 `start.bat`。第一次會產生 `config.json` 並用記事本打開，填好後存檔，再雙擊一次。

`config.json`（只存在你電腦，已列在 .gitignore，不會上傳）：
```json
{
  "source": "finmind",
  "finmind_token": "到 FinMind 會員中心複製 token",
  "finmind_per_hour": 5800,
  "stocks": "2330,2317",
  "stocks_file": "",
  "events_file": "",
  "events_shift": 1,
  "start": "2025-01-01",
  "end": ""
}
```
- `end` 留空＝抓到最近一個交易日。
- 不想把 token 寫在檔案裡，可以設環境變數 `FINMIND_TOKEN`。
- `finmind_per_hour` 留一點餘裕，跟其他程式共用 token 時調低。

## 指定股票
- `stocks`：逗號分隔。
- `stocks`: `"ALL"` → **全部上市櫃股票＋ETF**（每天先問 FinMind 當天有成交的清單，含之後下市的股票；不含權證、ETN、興櫃）。從最新的日子往回抓，每天抓完會併成一個 `data/ticks_day/<日>.parquet`。
- `stocks_file`：一行一檔代號的文字檔（參考 `stocks_example.txt`）。

## 只抓訊號股（推薦）
把回測出來的訊號存成 csv（欄位 `stock_id,date`，參考 `events_example.csv`），`events_file` 填檔名：
- `events_shift: 1` → 抓訊號日的**下一個交易日**（例如 T 日訊號、T+1 開盤空，就要看 T+1 的 tick）。
- `events_shift: 0` → 抓訊號日當天。

命令列也可以：
```
python fetch_ticks.py --events signals.csv --shift 1
python fetch_ticks.py --stocks 3105 --start 2024-01-01 --end 2024-12-31
python fetch_ticks.py --stocks-file 我的清單.txt --dry-run     ← 只算要打幾次、要多久
```

## 續傳、限速
- 每抓完一檔一天就存檔並記到 `data/done.csv`（沒成交的日子也記），中斷（關視窗、Ctrl+C、當機）後再執行就從斷點接著抓。
- 依 `finmind_per_hour` 自動排速；FinMind 回「額度用完」(402) 會自己等 10 分鐘再繼續。
- 只抓交易日（第一次會跟 FinMind 拿交易日曆，存在 `data/trading_days.txt`）。

## 存放格式
```
data/ticks/20250304/2330.parquet     一檔一天
data/ticks_day/20250304.parquet      Sponsor Pro 整天全市場
```
欄位：`ts`（台灣時間，到微秒）、`stock_id`、`price`、`volume`（應為張，第一次跑可以拿一天對照看盤軟體確認）、`tick_type`（1 外盤、2 內盤、0 無法判斷）。
Shioaji 另有 `bid_price/bid_volume/ask_price/ask_volume`（成交當下的最佳一檔）。

讀取：
```python
from load_ticks import load_ticks, to_kbar
df = load_ticks("2330", "2025-03-04")          # 一天
df = load_ticks("2330", "2025-03-01", "2025-03-31")
k1 = to_kbar(df, "1min")                      # 1 分 K，含外盤量 buy_vol、內盤量 sell_vol
```

## 注意
- FinMind 的逐筆有已知缺漏日（如 2018-12-22、2019-02-20～22），他們的「What's New」頁有列；缺的日子會記成 0 筆。
- 13:30 收盤那筆是集合競價；盤後零股／定價交易（14:30）FinMind 也可能有，回測時注意過濾時間。
- 用 Shioaji：`pip install shioaji`，config 填 `shioaji_api_key`、`shioaji_secret_key`，`source` 改 `shioaji`。平日 08:30–13:45 程式會自動暫停（永豐規定盤中大量查歷史會被停權）。
