#!/usr/bin/env python3
"""把這次 commit 的資料推上去；別的排程同時改到同一份檔時，逐列合併、不整批丟掉。

各 workflow 的「Commit data」步驟原本是 `git pull --rebase && git push`：
兩個排程同時改到同一份檔（例如早盤 batch 跟隔夜美股都更新 data/us/daily.csv，
batch 跟重訊排程都更新 data/mops/news/）就會 CONFLICT，rebase 卡在一半，
後面的重試也全部失敗，那一輪抓到的新資料整批沒存（2026-12 發生 8 次）。

這支程式做一次「抓最新 → rebase → 有衝突就自動合併 → push」，失敗會把 rebase 還原乾淨，
外層迴圈可以直接再叫一次。

衝突的檔怎麼合併（以「別人已推上去的版本」為底，套上這次自己改的內容）：
  .csv  逐列三方合併：以表頭裡的 date/code/symbol… 等欄當鍵（三份裡都不重複才用，否則用整列）。
        別人新增／修改／刪除、而自己沒動的列 → 照別人的；兩邊都動同一列 → 用自己的（較晚抓的）。
        原本有排序就照原排序。
  .txt  逐行聯集（例如 days.txt、no_trading_days.txt）。
  其他  （.json 執行紀錄、.md 摘要、二進位）用自己的版本。

用法：python scripts/push_data.py [--branch main]
成功（含沒東西要推）回 0，失敗回 1。
"""
import argparse
import csv
import io
import os
import subprocess
import sys

# 表頭裡可以當「這列是誰」的欄位（不含數值欄）
KEY_COLS = ("date", "ex_date", "month", "week", "code", "symbol", "series", "key", "etf",
            "contract", "market", "stock_id", "broker", "branch", "enter_date", "serial", "kind", "slot")


def git(*args, check=True, text=True):
    p = subprocess.run(["git", *args], capture_output=True, text=text)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失敗：{(p.stderr or p.stdout).strip()[:500]}")
    return p


def stage(path, n):
    """rebase 時：1＝共同祖先，2＝別人已推上去的（upstream），3＝這次自己的 commit。"""
    p = subprocess.run(["git", "show", f":{n}:{path}"], capture_output=True)
    return p.stdout if p.returncode == 0 else None


def _decode(b):
    if b is None:
        return None
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _parse_csv(text):
    bom = text.startswith("\ufeff")
    if bom:
        text = text[1:]
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return bom, [], []
    return bom, rows[0], rows[1:]


def _pick_key(header, *tables):
    idx = [i for i, h in enumerate(header) if h.strip().lower() in KEY_COLS]
    if idx:
        ok = True
        for t in tables:
            ks = [tuple(r[i] if i < len(r) else "" for i in idx) for r in t]
            if len(ks) != len(set(ks)):
                ok = False
                break
        if ok:
            return lambda r: tuple(r[i] if i < len(r) else "" for i in idx)
    return lambda r: tuple(r)


def _order(rows, key):
    """原本的排序方式：照鍵或整列、正序或倒序；都不是就 None（保持原順序）。"""
    for f in (key, lambda r: tuple(r)):
        ks = [f(r) for r in rows]
        if ks == sorted(ks):
            return f, False
        if ks == sorted(ks, reverse=True):
            return f, True
    return None


def merge_rows(base, up, mine, key):
    """逐列三方合併；回傳列的清單。"""
    B = {key(r): r for r in base}
    U = {key(r): r for r in up}
    M = {key(r): r for r in mine}
    out = dict(M)
    for k, r in U.items():
        if k not in B:
            if k not in M:
                out[k] = r                     # 別人新增
        elif r != B[k] and M.get(k) == B[k]:
            out[k] = r                         # 別人改了、自己沒動
    for k, r in B.items():
        if k not in U and M.get(k) == r:
            out.pop(k, None)                   # 別人刪了、自己沒動
    rows = list(out.values())                  # 自己的順序在前，別人新增的接在後面
    order = _order(mine, key) if len(mine) > 1 else _order(up, key)
    if order:
        f, rev = order
        rows.sort(key=f, reverse=rev)
    return rows


def merge_csv(base, up, mine):
    bom, h_m, r_m = _parse_csv(mine)
    _, h_u, r_u = _parse_csv(up)
    _, h_b, r_b = _parse_csv(base) if base is not None else (False, h_m, [])
    if h_u != h_m or (base is not None and h_b != h_m):
        return None                            # 欄位改過：不硬併，用自己的
    key = _pick_key(h_m, r_b, r_u, r_m)
    rows = merge_rows(r_b, r_u, r_m, key)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n" if "\r\n" in mine else "\n")
    w.writerow(h_m)
    w.writerows(rows)
    return ("\ufeff" if bom else "") + buf.getvalue()


def merge_lines(base, up, mine):
    nl = "\r\n" if "\r\n" in mine else "\n"
    lines = lambda t: [x for x in t.splitlines() if x.strip()]  # noqa: E731
    b, u, m = set(lines(base or "")), lines(up), lines(mine)
    out = list(dict.fromkeys(m + [x for x in u if x not in b or x in m]))
    out = [x for x in out if not (x in b and x not in u)]   # 別人刪掉的行
    if m == sorted(m):
        out.sort()
    return nl.join(out) + nl


def resolve(path):
    base, up, mine = stage(path, 1), stage(path, 2), stage(path, 3)
    if mine is None:                           # 自己刪掉了
        git("rm", "-q", "--", path)
        return "用自己的（刪除）"
    tb, tu, tm = _decode(base), _decode(up), _decode(mine)
    merged, how = None, "用自己的版本"
    if tu is not None and tm is not None and (base is None or tb is not None):
        try:
            if path.lower().endswith(".csv"):
                merged, how = merge_csv(tb, tu, tm), "逐列合併"
            elif path.lower().endswith(".txt"):
                merged, how = merge_lines(tb, tu, tm), "逐行聯集"
        except Exception as e:  # noqa: BLE001  合併失敗就退回用自己的
            print(f"  {path} 逐列合併失敗（{e}），改用自己的版本")
            merged = None
    if merged is None:
        how = "用自己的版本" if how == "用自己的版本" else how + "失敗→用自己的版本"
        with open(path, "wb") as f:
            f.write(mine)
    else:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(merged)
    git("add", "--", path)
    return how


def conflicted():
    out = git("diff", "--name-only", "--diff-filter=U", "-z").stdout
    return [p for p in out.split("\0") if p]


def rebase_onto(branch):
    """rebase 到 origin/<branch>；衝突就自動合併後繼續。"""
    p = git("rebase", f"origin/{branch}", check=False)
    for _ in range(50):                        # 每個 commit 至多一輪
        if p.returncode == 0:
            return
        files = conflicted()
        if not files:
            raise RuntimeError(f"rebase 失敗但沒有衝突檔：{(p.stderr or p.stdout).strip()[:500]}")
        for f in files:
            print(f"  衝突 {f}：{resolve(f)}")
        p = subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"],
                           capture_output=True, text=True)
        if p.returncode != 0 and not conflicted() and "nothing to commit" in (p.stdout + p.stderr):
            p = git("rebase", "--skip", check=False)   # 合併後跟上游一模一樣
    raise RuntimeError("rebase 一直沒結束")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--branch", default=None, help="推到哪個分支（預設：目前分支）")
    a = ap.parse_args(argv)
    branch = a.branch or git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if branch == "HEAD":
        branch = os.environ.get("GITHUB_REF_NAME") or "main"
    try:
        git("fetch", "-q", "origin", branch)
        rebase_onto(branch)
        git("push", "-q", "origin", f"HEAD:{branch}")
        print(f"已推上 {branch}")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"推送失敗：{e}", file=sys.stderr)
        git("rebase", "--abort", check=False)  # 還原乾淨，外層可以再試
        return 1


if __name__ == "__main__":
    sys.exit(main())
