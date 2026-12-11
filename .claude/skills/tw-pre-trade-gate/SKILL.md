---
name: tw-pre-trade-gate
description: 台股下單前檢核：盤勢方針、回撤斷路器、論點與停損、單筆風險、流動性、處置／注意股、除權息／減資／分割、法說會，給出 可以下單／要確認／不要下。Leo 說「我想買 XXXX」「幫我檢查這筆」時使用。
---

# 下單前檢核

美股版 pre-trade-discipline-gate 的台股版。總覽見 `tw-trading-navigator`。

```bash
python .claude/skills/tw-market-regime/scripts/tw_regime.py --json /tmp/regime.json --no-backtest   # 當天先跑一次
python .claude/skills/tw-pre-trade-gate/scripts/tw_pre_trade.py --code 3017 --entry 2830 --stop 2650 \
    --shares 1000 --setup 內部人買 --thesis "董監大買＋族群轉強" --regime-json /tmp/regime.json
```

## 檢查項目

| 項目 | NO_GO（不要下） | REVIEW_REQUIRED（要確認） |
|---|---|---|
| 計畫 | 沒寫論點或沒停損 | |
| 盤勢 | 新多單遇到現金優先 | 新多單遇到只減不加 |
| 斷路器 | 暫停新倉 | 警戒、淨值檔超過 3 天沒更新、前一天虧 ≥2%（報復性交易） |
| 風險 | 超過上限 2 倍 | 超過上限、沒給股數（會給建議股數）、停損 <0.5 ATR |
| 流動性 | | 近 5 日均成交值 <1 億、部位 > 均成交值 1% |
| 處置／注意 | | 處置中或已公告、近 10 天注意股、接近處置 |
| 事件 | | 未來 5 個交易日除權息／減資／分割、法說會 |

資料都來自 repo：`data/alert/`、`data/adjust/events.csv`、`data/conf/index.csv`、`data/calendar/holidays.csv`。
每次結果記到 `$TIDE_JOURNAL_DIR/gate_log.json`（`--no-log` 不記）。

呈現：先講結論，再列 NO_GO 和 REVIEW_REQUIRED 的原因。這是紀律工具，不替 Leo 做決定；他要例外下單時，請他把理由寫進 `tw-trade-journal add --thesis`。
