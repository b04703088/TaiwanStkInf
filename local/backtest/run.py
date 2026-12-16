#!/usr/bin/env python3
"""命令列跑回測：python run.py strategies/股性黑K.txt [--start 2023-01-01] [--direction 空] ..."""
import argparse
import sys
import time
from pathlib import Path

import data as D
import engine


def fmt(k, v):
    if isinstance(v, float) and k not in ("盈虧比", "夏普(年化)"):
        return f"{v * 100:.2f}%"
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("strategy")
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default="2099-12-31")
    ap.add_argument("--direction", default="空", choices=["多", "空"])
    ap.add_argument("--entry", default="T+1開盤", choices=["T+1開盤", "T收盤"])
    ap.add_argument("--hold", type=int, default=0)
    ap.add_argument("--exit-at", default="收盤", choices=["收盤", "開盤"])
    ap.add_argument("--cost", type=float, default=0.3, help="來回成本 %%")
    ap.add_argument("--universe", default="普通股（4碼、非0開頭）")
    ap.add_argument("--csv", help="逐筆明細存檔")
    a = ap.parse_args()
    if not D.has_cache():
        sys.exit("還沒有資料，先跑 python sync.py")
    t0 = time.time()
    d = D.Data(a.universe)
    s = engine.Settings(start=a.start, end=a.end, direction=a.direction, entry=a.entry,
                        hold=a.hold, exit_at=a.exit_at, cost_pct=a.cost)
    r = engine.run(Path(a.strategy).read_text(encoding="utf-8"), d, s)
    print(f"== {a.strategy}（{time.time() - t0:.1f} 秒）")
    for w in r.warnings:
        print("注意：", w)
    print(f"{'':10}{'策略':>12}{'對照組':>12}")
    for k in r.stats:
        print(f"{k:10}{fmt(k, r.stats[k]):>12}{fmt(k, r.base_stats.get(k, '')):>12}")
    if len(r.yearly):
        print(r.yearly.to_string(float_format=lambda x: f"{x:.4f}"))
    print(f"\n最新 {r.today_date:%Y-%m-%d} 候選 {len(r.today)} 檔" +
          (f"（明天開盤還要確認：{'、'.join(r.pending_terms)}）" if r.pending_terms else ""))
    print(r.today.head(20).to_string(index=False))
    if a.csv:
        r.trades.to_csv(a.csv, index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
