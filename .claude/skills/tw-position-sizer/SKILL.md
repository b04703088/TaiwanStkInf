---
name: tw-position-sizer
description: 台股／台指期部位大小計算：依淨值與停損算股數（張＋零股）、口數，含 tick、漲跌停、手續費、證交稅、融資、流動性上限。Leo 問「這檔要買多少」「停損放這裡可以下幾張」「小台下幾口」時使用。
---

# 台股部位大小

美股版 position-sizer 的台股版。總覽見 `tw-trading-navigator`。

```bash
P=.claude/skills/tw-position-sizer/scripts/tw_position_sizer.py
python $P --equity 3000000 --code 2330 --entry 2310 --stop 2105           # 固定停損
python $P --from-nav --code 3017 --atr-mult 2 --fee-discount 0.28          # 2 倍 ATR 停損，淨值讀私人淨值檔
python $P --from-nav --code 2330 --stop 2105 --margin --board-lot           # 融資、只買整張
python $P --equity 3000000 --futures MTX --stop-points 300 --fut-margin 80000
```

## 規則

- 股數 = min(風險預算 ÷ 每股風險, 單檔上限 20% 淨值, 近 5 日均成交值 1%)；每股風險含來回手續費與證交稅
- 預設每筆風險 1% 淨值（`--risk-pct`），零股可買（`--board-lot` 只買整張）
- 停損價自動對齊 tick；警告：停損不到 0.5 倍 ATR（容易被洗）、超過 10%（跌停鎖死出不掉）、進場價離收盤 >10%
- 期貨每點：TX 200、MTX 50、TMF 10；`--fut-margin` 給每口保證金時，保證金占淨值上限 30%
- `--from-nav` 讀 `$TIDE_PRIVATE_DIR/daily_nav_2026.csv` 最新「合計淨值」，會印出是哪一天的；檔案太舊要提醒 Leo

呈現時先講建議股數／口數與實際風險金額，再講是被哪個上限卡住。
