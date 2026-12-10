# 潮汐本機資料：一份設定、一個每日排程

把三個本機工具綁在一起，**token 只填一次、排程只設一次**：

| 項目 | 工具 | Sponsor Pro | Sponsor |
|---|---|---|---|
| 分點 | `broker/fetch_broker.py` | 整天下載，從 `start` 補完整歷史 | 逐檔，只補最近 14 天 |
| 逐筆 | `tick/fetch_ticks.py`（全部股票） | 整天下載，從 `tick_start` 補完整歷史 | 逐檔，只補最近 14 天 |
| 回測資料 | `backtest/sync.py` | 從潮汐 repo 同步日K、法人、借券、當沖 | 同左 |

每次跑會先問 FinMind 一次判斷會員等級，降回 Sponsor 不用改任何設定。

## 安裝（PowerShell，一次）
```powershell
iwr https://raw.githubusercontent.com/b04703088/TaiwanStkInf/main/local/daily/setup.ps1 -OutFile $env:TEMP\tide_setup.ps1
powershell -ExecutionPolicy Bypass -File $env:TEMP\tide_setup.ps1
```
會做的事：
1. 把 `broker`、`tick`、`backtest` 下載（或更新）到桌面同名資料夾，總控放在 `桌面\tide`。你的 config、資料、策略檔不會被覆蓋。
2. 裝 Python 套件。
3. 問一次 FinMind token（舊的 broker／tick config 有就直接沿用），存在 `桌面\tide\settings.json`。
4. 建 Windows 排程「潮汐每日資料」每天 19:00 跑（當時關機就開機後補跑；上一次還沒跑完不會重複開）。
5. 馬上在背景開始第一次下載。

換時間：`powershell -ExecutionPolicy Bypass -File $env:TEMP\tide_setup.ps1 -Hour 20:30`
更新程式：重跑同一行安裝指令。

## 平常
- `桌面\tide\看紀錄.bat`：打開今天的紀錄（`logs\<日期>.log`）。
- `桌面\tide\立即更新.bat`：不等排程，現在跑一次（有視窗）。
- 改 `settings.json`：
  - `start` / `tick_start`：從哪天開始補（趁 Pro 想抓更早就改早）。
  - `jobs`：不要哪一項就改 `false`（逐筆檔很大，硬碟不夠可以先關）。
  - `sponsor_recent_days`：降回 Sponsor 後每天往回補幾天。

## 硬碟
- 分點：一天約 10～40 MB（明細＋合計）。
- 逐筆全市場：一天可能上百 MB，三年可能幾十 GB。第一次跑完看一下 `tick\data\ticks_day` 的大小。

## 跟 FinMind 比對回測資料
- 每天排程最後會抽 3 天（最新 1 天＋隨機 2 天）把回測資料（潮汐 repo 爬的證交所／櫃買）跟 FinMind 對：日K、三大法人、借券、當沖，另外檢查分點買進合計是否等於成交股數。
- 完整比對：雙擊 `tide\完整比對.bat`（全部日子，約 1,000 天 × 4 次 FinMind）。
- 結果在 `tide\check\`：`_summary.csv` 每個欄位的不一致比例、`_diff.csv` 每一筆差異、`_missing.csv` 一邊有一邊沒有的股票、`_broker.csv` 分點完整度。
