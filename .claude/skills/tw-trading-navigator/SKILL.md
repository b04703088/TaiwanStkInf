---
name: tw-trading-navigator
description: 台股交易流程總覽（tradermonty/claude-trading-skills 的台股版）。Leo 問「今天能不能進場」「該持股幾成」「這筆下多少」「幫我檢討交易」、或要跑每日盤勢／下單前／月檢討流程時，先讀這份決定要用哪個 tw-* Skill。
---

# 台股交易流程（總覽）

改寫自 [tradermonty/claude-trading-skills](https://github.com/tradermonty/claude-trading-skills)（MIT，commit 59c40f0，2026-12-01；授權見 `LICENSE-upstream.md`）。
原版資料源是 FMP／FINVIZ／Alpaca（美股），這裡全部改讀潮汐 repo `data/` 的台股資料，不需要任何付費 API。

**目的不是叫 AI 幫你買賣，是把「看盤勢 → 定部位 → 下單前檢查 → 記錄 → 檢討」變成固定流程。輸出是方針，不是訊號。**

## 流程

| 流程 | 什麼時候 | 依序用 |
|---|---|---|
| 每日盤勢（15 分鐘） | 開盤前或收盤後 | `tw-market-regime` → `tw-drawdown-breaker` |
| 下單前 | 每一筆新倉前 | `tw-position-sizer` → `tw-pre-trade-gate` → `tw-trade-journal add` |
| 每週／每月檢討 | 週末、月初 | `tw-trade-journal import` → `stats` → `review`；`tw-drawdown-breaker --history` |

規則：`tw-market-regime` 給出 REDUCE_ONLY（只減不加）或 CASH_PRIORITY（現金優先）時，當天不跑選股、不開新多單，除非 Leo 自己決定例外並寫進日誌。

## 原版對照

| 原版（美股） | 台股版 | 改了什麼 |
|---|---|---|
| market-breadth-analyzer | tw-market-regime | 寬度＝上市櫃普通股站上 200 日線比例（還原價），加 52 週新高低、漲跌家數、與加權指數背離 |
| uptrend-analyzer | tw-market-regime | 上升趨勢定義沿用（>MA20、>MA200、MA50>MA200、距 52 週低 +30%、20 日上漲），族群改用細分族群 `config/rotation_groups.csv` |
| exposure-coach | tw-market-regime | 加台股疊加項：外資 5 日買賣超、融資 20 日增減、台指 VIX、加權指數 200 日線；附回測 |
| position-sizer | tw-position-sizer | 張／零股、tick、漲跌停、手續費折扣、證交稅、融資自備 4 成、台指期／小台／微台 |
| drawdown-circuit-breaker | tw-drawdown-breaker | 直接讀 Email 日報表整理出的每日淨值（扣出入金） |
| pre-trade-discipline-gate | tw-pre-trade-gate | 加處置／注意股、除權息／減資／分割、法說會、流動性檢查 |
| trader-memory-core + signal-postmortem + 月績效檢討 | tw-trade-journal | 可匯入國泰證券逐筆成交、凱基已實現損益 |

先跳過（美股專屬或要付費 API／券商帳戶）：Alpaca 下單、股利監控（kanchi）、CANSLIM／FINVIZ 選股、COT、FMP 財報類。VCP 選股可以之後用 repo 股價做台股版。

## 共用設定

- 共用程式：`lib/twdata.py`（讀股價、還原、近 5 日均成交值、細分族群、私人資料路徑）
- 全市場排名／統計一律套「近 5 日均成交值」濾網，預設 ≥ 1 億（Leo 規則）
- 族群一律用產業鏈／細分族群，不用官方產業分類
- **個人資料不進 repo**（repo 是 public）：
  - `TIDE_PRIVATE_DIR`（預設 `/mnt/project-files/nav-private`）：`daily_nav_2026.csv` 每日淨值、`work/sec.json` 國泰證券成交、`work/kgi.tsv` 凱基已實現損益
  - `TIDE_JOURNAL_DIR`（預設 `/mnt/project-files/trade-journal`）：交易論點、下單前檢核紀錄、匯入的回合交易
- 需要 `pandas`、`numpy`；在 repo 根目錄執行
