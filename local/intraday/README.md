# 潮汐盤中行情偵測（本機版）

在自己電腦上跑，預設用 **FinMind 即時快照**（上市＋上櫃），偵測：

| 類型 | 條件（預設，可在 config.json 改） |
|---|---|
| 急拉／急殺 | 5 分鐘內從低點漲（從高點跌）≥ 2.5% |
| 爆量 | 5 分鐘量 ≥ 平常同樣時間的 4 倍且 ≥ 300 張；或今日累積量剛超過近5日均量 1.5 倍 |
| 鎖漲停／漲停打開／再鎖回 | 附委買張數 |
| 跌停打開 | 附委賣價量 |
| 族群急拉／族群急殺 | 同一產業鏈族群 10 分鐘內 ≥ 3 檔急拉（急殺）；族群用潮汐的 AI 供應鏈族群＋產業價值鏈 |
| ETF溢價／ETF折價 | 盤中市價對預估淨值，新跨過 ±1%（只看近5日均成交值 ≥ 0.1 億的 ETF） |
| 自選股 | watchlist.txt 裡的股票不套成交值濾網，門檻打 6 折，標 ★ |
| 同步大單 | twap_list.txt 名單裡 ≥3 檔在前後 1 秒內一起出 ETF 方向的大單（納入外盤、剔除內盤；≥100 張且 ≥ 近5日均量 0.5%） |
| TWAP規律單 | 名單裡單一檔最近 10 分鐘同一個張數（≥5 張）出現 ≥6 次，間隔幾乎固定（15～65 秒） |
| 投信開始TWAP | 名單裡同一邊（納入／剔除）≥3 檔在 10 分鐘內都出現規律單；之後檔數翻倍再報一次 |

只掃近5日均成交值 ≥ 1 億的股票（約 400～500 檔）。

## 資料來源

| | FinMind Sponsor Pro | FinMind Sponsor | 證交所 MIS（不用 token） |
|---|---|---|---|
| 更新頻率 | 每秒 | 每 10 秒 | 約 5 秒 |
| 程式怎麼問 | 自選＋TWAP 名單（最多 50 檔）每秒、其他每 5 秒一輪 | 全部每 10 秒 | 每 2 秒問 80 檔輪流 |
| 每小時請求 | 約 1.1 萬次（上限 2 萬） | 約 3,600 次（上限 6,000） | 太快會被封鎖 |
| TWAP 偵測 | 抓得準 | 會漏（10 秒內有別的成交就看不到 TWAP 張數） | 會漏 |

- FinMind 是**快照**（每秒一筆最新價量），不是逐筆。TWAP 單那一秒通常只有它一筆，所以「最後一筆張數」就是 TWAP 張數；同一秒剛好有別人成交會漏掉那一筆，程式容許中間漏一筆。
- FinMind token：`config.json` 的 `finmind_token`，或環境變數 `FINMIND_TOKEN`；兩個都空白會自動讀 `桌面\tide\settings.json`（每日資料總控那份），所以已經裝好每日資料的話不用另外設。
- 每次開程式會先檢查 token（FinMind 用量／上限、方案、即時快照拿不拿得到），檢查不過就這次改用 MIS，畫面會寫原因。每小時請求上限會自動設成 FinMind 上限的 9 成。
- 想先確認 token 能不能用：雙擊 `check.bat`（＝`python monitor.py --check`），會印出方案和 2330 的原始欄位，不會開始監控。
- 程式會自己判斷是 Pro 還是 Sponsor，Sponsor 自動改 10 秒一次。
- FinMind 找不到 token、或連續被拒（token／方案問題）會自動改用 MIS；`python monitor.py --source=mis` 可以強制用 MIS。
- ETF 預估淨值 FinMind 沒有，還是問證交所 MIS（30 秒一次）。
- FinMind 公告：2027-02-01 起每次最多 50 檔（程式本來就 50 檔一批），而且會員資料（姓名、電話、地址）要在 2027-01-31 前填好，不然會被拒。

## TWAP 名單 twap_list.txt

第一次開會自動產生，預設是 00919 2026/12 定審（潮汐自算預測 8 進 8 出＋12/10 起在賣的鈊象）。**官方名單出來後照官方改**，一行一檔：

```
3260 add  # 威剛（納入）
2379 del  # 瑞昱（剔除）
```

名單上的股票每秒報價會另存 `logs\tape_YYYYMMDD.csv`（時間、價、累積量、這一秒成交量、最後一筆張數、內外盤、買賣一價），之後可以拿來回測、調門檻。

門檻都在 config.json：`twap_min_hits`（幾次）、`twap_gap_range`（間隔秒數）、`twap_regular_ratio`、`twap_basket_min`、`big_min_lots`、`big_pct_avg_vol`、`sync_sec`、`sync_min`。用模擬資料（36 檔、4.4 小時、每 29 秒一筆、1 成漏抓）測：TWAP 開始後約 2.5 分鐘報「投信開始TWAP」，平常日 0 次；單檔「TWAP規律單」平常日 36 檔約誤報 0～2 檔（所以要看「投信開始TWAP」）。

程式剛開時已經鎖漲停、或 ETF 已經超過折溢價門檻的，不逐檔警示，只在畫面列一次摘要；之後新發生的才警示。

另外會產生 `logs\etf.html`：全部 ETF 的市價、預估淨值、折溢價，依 |折溢價| 排序，每 15 秒更新，可用近5日均成交值（不限／≥1億／≥5億／≥20億）篩選。ETF 跨過 ±1% 會警示（`etf_premium_pct` 可改）。

## 安裝（Windows，只要做一次）

1. 到 https://www.python.org/downloads/ 下載安裝 Python 3（安裝時勾 **Add python.exe to PATH**）。
2. 下載這個資料夾：https://github.com/b04703088/TaiwanStkInf/tree/main/local/intraday
   最簡單：GitHub 網頁按 Code → Download ZIP，解壓後把 `local/intraday` 資料夾放到桌面。
   不用 pip 安裝任何套件。

## 每天使用

舊版升級：下載新的 `monitor.py`、`twap.py` 蓋掉舊的就好，`config.json` 會自動補上新設定（你改過的值不動）。


- 雙擊 `start.bat`（或在資料夾裡開命令提示字元打 `python monitor.py`）。
  08:59 前開著會自動等開盤，13:35 自動結束。
- 用瀏覽器打開 `logs\alerts.html`，每 10 秒自動更新，最新警示在最上面。
- 每天的警示會存在 `logs\YYYYMMDD.csv`（可以拿來回測哪種警示後續有沒有賺）。
- 第一次開會產生 `config.json`（門檻）和 `watchlist.txt`（自選，一行一檔代號）。

## 手機推播（選用，Telegram）

1. Telegram 搜尋 **@BotFather** → 傳 `/newbot` → 照指示取名，會拿到一串 token。
2. 對你剛建的 bot 傳任一訊息，然後用瀏覽器開
   `https://api.telegram.org/bot<token>/getUpdates`，找 `"chat":{"id":` 後面的數字。
3. 把 token 和數字填進 `config.json` 的 `telegram_token`、`telegram_chat_id`，重開程式。
   哪些類型要推播在 `telegram_types` 設定；自選股的警示一律推播。

## 注意

- 用 MIS 時請求太頻繁會被暫時封鎖。程式預設每 2 秒一次；遇到失敗會自動等 1～5 分鐘再試。不要把 `request_gap_sec` 調太低。
- 開盤前 5 分鐘量本來就大，「N 分鐘爆量」不報（`vol_skip_open_min`）；「今日累積量超過均量」照報。
- Telegram 推播在背景送，不會卡住每秒報價；同步大單／TWAP 三種一律推播。
