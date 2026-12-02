---
name: tw-drawdown-breaker
description: 帳戶回撤斷路器：讀 Leo 的每日淨值（Email 日報表整理，三帳戶加總），判斷今天正常／警戒（風險減半）／暫停新倉，並回看今年每次觸發後的損益。Leo 問「我現在該不該停手」「回撤多少了」時使用。
---

# 回撤斷路器

美股版 drawdown-circuit-breaker 的台股版。總覽見 `tw-trading-navigator`。

```bash
python .claude/skills/tw-drawdown-breaker/scripts/tw_drawdown.py
python .claude/skills/tw-drawdown-breaker/scripts/tw_drawdown.py --history
python .claude/skills/tw-drawdown-breaker/scripts/tw_drawdown.py --daily 4 --weekly 10 --monthly 15 --peak 30 --peak-caution 20
```

## 資料

`$TIDE_PRIVATE_DIR/daily_nav_2026.csv`（預設 `/mnt/project-files/nav-private`），由 Gmail 券商日報表整理（國泰期貨權益數＋國泰證券＋凱基 e財庫）。**個人資料，絕不 commit 進 repo、不放網站。**
報酬 = 當日損益 ÷（前一日淨值＋當日入金），出入金不算損益；串成績效指數再算距高點回撤。

## 門檻（原版預設，可調）

| 規則 | 預設 | 結果 |
|---|---|---|
| 單日虧損 | 2% | 暫停到下一個交易日 |
| 本週虧損 | 5% | 暫停到下週一 |
| 本月虧損 | 8% | 暫停到下個月 |
| 距高點回撤 | 10% 警戒／15% 暫停 | 回到警戒線內才解除 |
| 連續虧損天數 | 3 警戒／5 暫停 | |

帳戶含期貨時日報酬波動大，預設門檻可能幾乎天天觸發（報告最後會印出今年日報酬標準差）；用 `--history` 看觸發後的實際損益，跟 Leo 一起定出適合自己的門檻，再把參數寫回這份 SKILL.md。

淨值檔超過 3 天沒更新時要先提醒 Leo 更新 Email 日報表整理（見專案記憶 email-nav-report）。
