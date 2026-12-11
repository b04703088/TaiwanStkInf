---
name: tw-trade-journal
description: 台股交易日誌與事後檢討：記錄進場論點／停損／目標，追蹤 R 倍數、最大有利／不利；從 Email 日報表匯入實際成交（國泰證券逐筆、凱基已實現損益）算勝率、賺賠比、當沖 vs 波段、賣掉後還漲多少。Leo 說「記一筆」「檢討這個月」「我哪裡虧最多」時使用。
---

# 交易日誌＋事後檢討

美股版 trader-memory-core、signal-postmortem、monthly-performance-review 的台股版。總覽見 `tw-trading-navigator`。

```bash
J=.claude/skills/tw-trade-journal/scripts/tw_journal.py
python $J add --code 3017 --entry 2830 --stop 2650 --target 3300 --shares 1000 --setup 內部人買 \
    --thesis "董監大買＋族群轉強" --invalidation "跌破季線或族群轉弱"
python $J close --id 20261202-3017 --exit 3100 --reason 到目標
python $J list --open
python $J review            # 持倉／已結案：R、MFE/MAE、同期加權、檢討分類
python $J import            # 從 $TIDE_PRIVATE_DIR/work/ 匯入實際成交
python $J stats --month 2026-11
```

## 資料位置（個人資料，不進 repo）

- 日誌：`$TIDE_JOURNAL_DIR`（預設 `/mnt/project-files/trade-journal`）的 `theses.json`、`imported_trades.json`、`gate_log.json`
- 匯入來源：`$TIDE_PRIVATE_DIR/work/sec.json`（國泰證券日對帳單逐筆）、`kgi.tsv`（凱基已實現損益）。這兩個檔是從 Gmail 日報表整理出來的；要更新先重跑那份整理（見專案記憶 email-nav-report）

## 檢討分類（review）

停損沒守（虧超過 1.3R）、照計畫停損、打平出場、抱不住（曾有 2R 浮盈出場不到 1R）、照計畫到目標、獲利出場；另標「盤中曾跌破停損卻沒出」。

## 統計（stats）

依來源＋類型（國泰當沖／融資／現股、凱基）分：筆數、損益、勝率、平均賺／賠、賺賠比、單筆最大虧；虧最多 5 筆；波段多單出場後 5 日報酬（賣太早的候選）；每月已實現損益。期貨損益不在這裡，看 `tw-drawdown-breaker`。

## 月檢討建議流程

1. `import` → `stats --month YYYY-MM`
2. `review` 看有記論點的交易
3. 找出一條「下個月要改的規則」（例如：融資單筆虧損上限、某類型停做），請 Leo 確認後寫進 `tw-pre-trade-gate` 或這份 SKILL.md
