#!/usr/bin/env python3
"""台股交易日誌＋事後檢討（美股版 trader-memory-core + signal-postmortem + 月績效檢討 的台股版）。

日誌是個人資料，存在 $TIDE_JOURNAL_DIR（預設 /mnt/project-files/trade-journal），不會進 public repo。

記錄交易論點（進場前寫，事後才有東西可以對）：
  python tw_journal.py add --code 3017 --entry 2830 --stop 2650 --target 3300 --shares 1000 \
      --setup 內部人買 --thesis "董監申報轉讓後反向大買，族群剛轉強"
  python tw_journal.py close --id 20261202-3017 --exit 3100 --reason 到目標
  python tw_journal.py list [--open]
  python tw_journal.py review                 # 持倉：現價、R 倍數、最大有利/不利（MFE/MAE）、同期大盤

從 Email 日報表匯入實際成交（Gmail 整理出的國泰證券逐筆成交、凱基已實現損益）：
  python tw_journal.py import                 # 讀 $TIDE_PRIVATE_DIR/work/sec.json、kgi.tsv
  python tw_journal.py stats [--month 2026-11]  # 勝率、賺賠比、期望值；當沖 vs 波段；賣掉之後 5 日還漲多少
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tw-trading-navigator" / "lib"))
import twdata  # noqa: E402


# ---------------------------------------------------------------- 儲存

def jpath(name: str) -> Path:
    d = twdata.journal_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def load(name: str) -> list[dict]:
    p = jpath(name)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def save(name: str, rows: list[dict]):
    jpath(name).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- 價格

_PRICE_CACHE: dict = {}


def price_frame(start: str) -> pd.DataFrame:
    """長表 date, code, name, high, low, close（原始價；持有期短，除權息影響另行提醒）。"""
    key = start
    if key not in _PRICE_CACHE:
        frames = []
        for f in twdata.price_files(start):
            try:
                frames.append(pd.read_csv(f, dtype={"code": str}, usecols=["date", "code", "name", "high", "low", "close"]))
            except (ValueError, pd.errors.EmptyDataError):
                continue
        df = pd.concat(frames, ignore_index=True)
        df["date"] = pd.to_datetime(df["date"])
        for c in ("high", "low", "close"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        _PRICE_CACHE[key] = df
    return _PRICE_CACHE[key]


def name_to_code(df: pd.DataFrame) -> dict:
    last = df.sort_values("date").drop_duplicates("name", keep="last")
    return dict(zip(last["name"], last["code"]))


def path_stats(df: pd.DataFrame, code: str, d0: str, d1: str | None, entry: float, stop: float | None, long: bool) -> dict:
    s = df[(df["code"] == code) & (df["date"] >= pd.Timestamp(d0))]
    if d1:
        s = s[s["date"] <= pd.Timestamp(d1)]
    if s.empty:
        return {}
    risk = abs(entry - stop) if stop else None
    hi, lo, last = s["high"].max(), s["low"].min(), s["close"].iloc[-1]
    mfe = (hi - entry) if long else (entry - lo)
    mae = (lo - entry) if long else (entry - hi)
    out = {"last": float(last), "last_date": s["date"].iloc[-1].strftime("%Y-%m-%d"), "days": int(len(s)),
           "mfe_pct": mfe / entry, "mae_pct": mae / entry}
    if risk:
        out["mfe_r"], out["mae_r"] = mfe / risk, mae / risk
    tx = twdata.taiex()
    t = tx[(tx.index >= pd.Timestamp(d0)) & (tx.index <= pd.Timestamp(out["last_date"]))]
    if len(t) > 1:
        out["taiex_ret"] = float(t.iloc[-1] / t.iloc[0] - 1)
    return out


def fwd_return(df: pd.DataFrame, code: str, d: str, n: int) -> float | None:
    s = df[(df["code"] == code) & (df["date"] >= pd.Timestamp(d))].sort_values("date")
    if len(s) <= n:
        return None
    return float(s["close"].iloc[n] / s["close"].iloc[0] - 1)


# ---------------------------------------------------------------- 交易論點

def cmd_add(a):
    rows = load("theses.json")
    d = a.date or date.today().isoformat()
    tid = f"{d.replace('-', '')}-{a.code}"
    n = sum(1 for r in rows if r["id"].startswith(tid))
    if n:
        tid += f"-{n + 1}"
    row = {"id": tid, "code": a.code, "side": a.side, "entry_date": d, "entry": a.entry, "stop": a.stop,
           "target": a.target, "shares": a.shares, "setup": a.setup, "thesis": a.thesis,
           "invalidation": a.invalidation, "status": "OPEN", "history": [{"at": d, "event": "open"}]}
    rows.append(row)
    save("theses.json", rows)
    print(f"已記錄 {tid}（存在 {jpath('theses.json')}）")


def cmd_close(a):
    rows = load("theses.json")
    for r in rows:
        if r["id"] == a.id:
            d = a.date or date.today().isoformat()
            r.update(status="CLOSED", exit=a.exit, exit_date=d, exit_reason=a.reason)
            r["history"].append({"at": d, "event": "close", "reason": a.reason})
            long = r["side"] == "long"
            if r.get("stop"):
                r["r_multiple"] = round(((a.exit - r["entry"]) if long else (r["entry"] - a.exit)) / abs(r["entry"] - r["stop"]), 2)
            save("theses.json", rows)
            print(f"{a.id} 已結案，R = {r.get('r_multiple')}")
            return
    raise SystemExit(f"找不到 {a.id}")


def classify(r: dict, ps: dict) -> str:
    """事後分類（對照原版 signal-postmortem 的結果分類，改成交易者看得懂的說法）。"""
    rm = r.get("r_multiple")
    if rm is None:
        return "沒設停損，無法用 R 檢討"
    tags = []
    if ps.get("mae_r", 0) <= -1.05 and rm > -1:
        tags.append("盤中曾跌破停損卻沒出")
    base = _classify(r, ps, rm)
    return "；".join([base] + tags)


def _classify(r: dict, ps: dict, rm: float) -> str:
    if abs(rm) < 0.1:
        return "打平出場"
    if rm <= -1.3:
        return "停損沒守（虧超過 1.3R）"
    if rm < 0:
        return "照計畫停損" if rm >= -1.1 else "小幅超過停損"
    if ps.get("mfe_r", 0) >= 2 and rm < 1:
        return "抱不住：曾有 2R 以上浮盈，出場不到 1R"
    if r.get("target") and ((r["exit"] >= r["target"]) if r["side"] == "long" else (r["exit"] <= r["target"])):
        return "照計畫到目標"
    return "獲利出場"


def cmd_list(a):
    rows = load("theses.json")
    if a.open:
        rows = [r for r in rows if r["status"] == "OPEN"]
    if not rows:
        print("（日誌是空的，先用 add 記一筆）")
        return
    print("| id | 狀態 | 方向 | 設定 | 進場 | 停損 | 目標 | 出場 | R |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['id']} | {r['status']} | {r['side']} | {r.get('setup') or ''} | {r['entry']} | {r.get('stop') or ''} | "
              f"{r.get('target') or ''} | {r.get('exit') or ''} | {r.get('r_multiple', '')} |")


def cmd_review(a):
    rows = load("theses.json")
    if not rows:
        print("（日誌是空的）")
        return
    df = price_frame(min(r["entry_date"] for r in rows))
    print("| id | 狀態 | 現價/出場 | R | 最大有利 | 最大不利 | 持有天數 | 同期加權 | 檢討 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        long = r["side"] == "long"
        ps = path_stats(df, r["code"], r["entry_date"], r.get("exit_date"), r["entry"], r.get("stop"), long)
        if r["status"] == "OPEN" and ps:
            px = ps["last"]
            rm = ((px - r["entry"]) if long else (r["entry"] - px)) / abs(r["entry"] - r["stop"]) if r.get("stop") else None
            verdict = "持有中" + ("；⚠️ 已跌破停損" if rm is not None and rm <= -1 else "")
        else:
            px, rm = r.get("exit"), r.get("r_multiple")
            verdict = classify(r, ps)
        f = lambda v, fmt: (fmt.format(v) if v is not None and not (isinstance(v, float) and math.isnan(v)) else "")
        print(f"| {r['id']} | {r['status']} | {f(px, '{:g}')} | {f(rm, '{:+.2f}')} | {f(ps.get('mfe_r'), '{:+.1f}R')} "
              f"| {f(ps.get('mae_r'), '{:+.1f}R')} | {ps.get('days', '')} | {f(ps.get('taiex_ret'), '{:+.1%}')} | {verdict} |")


# ---------------------------------------------------------------- 匯入實際成交

def import_cathay(path: Path, n2c: dict) -> list[dict]:
    """國泰證券日對帳單逐筆 → FIFO 配對成回合交易。typ 第一字：現／集（集保現股）／資（融資）／券（融券）／沖（當沖）。
    沒有買進紀錄就賣出的現股／融資＝年前持股，不算損益、另外列出。"""
    fills = json.loads(path.read_text(encoding="utf-8"))
    fills.sort(key=lambda x: x["date"])
    book: dict = defaultdict(deque)  # (name, kind) -> deque[[shares, cost_per_share, date, side]]
    trades, pre_year = [], []
    for f in fills:
        typ, sh = f["typ"], int(f["sh"])
        kind = {"沖": "當沖", "資": "融資", "券": "融券", "現": "現股", "集": "現股"}.get(typ[0], typ[0])
        buy = typ.endswith("買")
        cash = f["amt"] + f["fee"] if buy else f["amt"] - f["fee"] - f["tax"]
        per = cash / sh
        key = (f["name"], "當沖" if kind == "當沖" else ("融資現股" if kind in ("現股", "融資") else "融券"))
        q = book[key]
        side = 1 if buy else -1
        while sh and q and q[0][3] != side:
            lot = q[0]
            m = min(sh, lot[0])
            open_side = lot[3]
            pnl = (per - lot[1]) * m if open_side == 1 else (lot[1] - per) * m
            trades.append({"source": "國泰證券", "name": f["name"], "code": n2c.get(f["name"]), "kind": lot[4],
                           "side": "long" if open_side == 1 else "short", "entry_date": lot[2], "exit_date": f["date"],
                           "shares": m, "entry": round(lot[1], 4), "exit": round(per, 4), "pnl": round(pnl)})
            lot[0] -= m
            sh -= m
            if lot[0] == 0:
                q.popleft()
        if sh:
            if key[1] == "融資現股" and not buy:
                pre_year.append({"name": f["name"], "date": f["date"], "shares": sh, "amount": round(per * sh)})
            else:
                q.append([sh, per, f["date"], side, kind])
    open_left = [{"name": k[0], "book": k[1], "shares": sum(x[0] for x in v)} for k, v in book.items() if v]
    open_left += [{"name": x["name"], "book": f"年前持股賣出 {x['date']}", "shares": x["shares"]} for x in pre_year]
    return trades, open_left


def import_kgi(path: Path) -> list[dict]:
    """凱基 e財庫：每行 交割日|台股|成交日 代號 名稱|已實現損益（只有損益，沒有進出價）。"""
    out = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        p = ln.split("|")
        if len(p) < 4 or p[1] != "台股":
            continue
        parts = p[2].split()
        if len(parts) < 3:
            continue
        try:
            pnl = float(p[3].replace(",", "").replace("+", ""))
        except ValueError:
            continue
        out.append({"source": "凱基", "exit_date": parts[0].replace("/", "-"), "code": parts[1], "name": " ".join(parts[2:]),
                    "kind": "權證" if not twdata.is_stock(parts[1]) and len(parts[1]) == 6 else "現股", "pnl": pnl})
    return out


def cmd_import(a):
    pdir = twdata.private_dir() / "work"
    sec, kgi = pdir / "sec.json", pdir / "kgi.tsv"
    df = price_frame("2025-12-01")
    n2c = name_to_code(df)
    trades, open_left = ([], [])
    if sec.exists():
        trades, open_left = import_cathay(sec, n2c)
    if kgi.exists():
        trades += import_kgi(kgi)
    save("imported_trades.json", trades)
    print(f"匯入 {len(trades)} 筆回合交易 → {jpath('imported_trades.json')}")
    if open_left:
        print("國泰證券尚未配對（年前持股或仍持有）：" + "、".join(f"{o['name']} {o['shares']} 股（{o['book']}）" for o in open_left))


def summarize(rows: list[dict]) -> dict:
    p = [r["pnl"] for r in rows]
    w = [x for x in p if x > 0]
    l = [x for x in p if x <= 0]
    return {"n": len(p), "pnl": sum(p), "win": len(w) / len(p) if p else 0,
            "avg_win": sum(w) / len(w) if w else 0, "avg_loss": sum(l) / len(l) if l else 0,
            "payoff": (sum(w) / len(w)) / abs(sum(l) / len(l)) if w and l and sum(l) else float("nan"),
            "max_loss": min(p) if p else 0}


def cmd_stats(a):
    rows = load("imported_trades.json")
    if not rows:
        raise SystemExit("先跑 import")
    if a.month:
        rows = [r for r in rows if r["exit_date"].startswith(a.month)]
    title = a.month or "全部"
    print(f"# 交易檢討（{title}，實際成交，Email 日報表匯入）\n")
    print("| 分類 | 筆數 | 損益 | 勝率 | 平均賺 | 平均賠 | 賺賠比 | 單筆最大虧 |")
    print("|---|---|---|---|---|---|---|---|")
    groups = defaultdict(list)
    for r in rows:
        groups[(r["source"], r.get("kind", ""))].append(r)
    for (src, kind), g in sorted(groups.items()) + [(("合計", ""), rows)]:
        s = summarize(g)
        print(f"| {src} {kind} | {s['n']} | {s['pnl']:+,.0f} | {s['win']:.0%} | {s['avg_win']:+,.0f} | {s['avg_loss']:+,.0f} | "
              f"{s['payoff']:.2f} | {s['max_loss']:+,.0f} |")

    worst = sorted(rows, key=lambda r: r["pnl"])[:5]
    print("\n## 虧最多的 5 筆")
    for r in worst:
        print(f"- {r['exit_date']} {r.get('code') or ''} {r['name']}（{r['source']} {r.get('kind', '')}）{r['pnl']:+,.0f}")

    # 賣掉之後還漲多少（只算有進出價、非當沖的多單）
    df = price_frame("2025-12-01")
    after = []
    for r in rows:
        if r.get("code") and r.get("kind") != "當沖" and r.get("side") == "long":
            f5 = fwd_return(df, r["code"], r["exit_date"], 5)
            if f5 is not None:
                after.append((r, f5))
    if after:
        avg = sum(x[1] for x in after) / len(after)
        up = sum(1 for x in after if x[1] > 0.05)
        print(f"\n## 波段多單出場後 5 個交易日\n- {len(after)} 筆，出場後 5 日平均 {avg:+.1%}；其中 {up} 筆出場後又漲超過 5%（賣太早的候選）")
        for r, f5 in sorted(after, key=lambda x: -x[1])[:5]:
            print(f"  - {r['exit_date']} {r['code']} {r['name']} 出場後 5 日 {f5:+.1%}")

    by_month = defaultdict(float)
    for r in rows:
        by_month[r["exit_date"][:7]] += r["pnl"]
    print("\n## 每月已實現損益")
    print(" / ".join(f"{m} {v:+,.0f}" for m, v in sorted(by_month.items())))
    print("\n> 期貨損益不在這裡（看 tw-drawdown-breaker 的淨值）；凱基只有已實現損益，沒有進出價。")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("--code", required=True)
    p.add_argument("--side", choices=["long", "short"], default="long")
    p.add_argument("--entry", type=float, required=True)
    p.add_argument("--stop", type=float)
    p.add_argument("--target", type=float)
    p.add_argument("--shares", type=int)
    p.add_argument("--setup", help="進場理由類型，例如 內部人買／庫藏股分點／出關／突破／CB詢圈")
    p.add_argument("--thesis", help="一句話論點")
    p.add_argument("--invalidation", help="什麼情況代表看錯")
    p.add_argument("--date")
    p.set_defaults(fn=cmd_add)
    p = sub.add_parser("close")
    p.add_argument("--id", required=True)
    p.add_argument("--exit", type=float, required=True)
    p.add_argument("--reason")
    p.add_argument("--date")
    p.set_defaults(fn=cmd_close)
    p = sub.add_parser("list")
    p.add_argument("--open", action="store_true")
    p.set_defaults(fn=cmd_list)
    sub.add_parser("review").set_defaults(fn=cmd_review)
    sub.add_parser("import").set_defaults(fn=cmd_import)
    p = sub.add_parser("stats")
    p.add_argument("--month")
    p.set_defaults(fn=cmd_stats)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
