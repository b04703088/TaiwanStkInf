# 00919 定審換股 tick 分析

看 00919 換股期間 ETF 在盤中哪個時段成交（收盤集合競價？盤中？）以及對價格的影響。

1. 先確定電腦上已用 local/tick 抓好 tick（`桌面\tick\data\ticks` 或 `ticks_day`）。
2. 這個資料夾放 `analyze.py`、`stock_days.csv`，執行 `python analyze.py`（找不到就 `--root 路徑`）。
3. 結果：`summary.txt`、`out_stock_days.csv`。

stock_days.csv 由雲端用 data/etf/00919 每日持股差算出（2024-06 起 5 次定審，加上 2026-12 這次已提前賣的 6 檔）。
