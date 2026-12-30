"""00918 定審預估頁資料 data/review918.json＋排程對答案

預測本身來自 Leo 的計算表（scripts/review918_xlsx.py → data/review918/pred_<審核資料日>.json）。
這支程式：
  write()   把每期預測、持股提前對答案、官方對答案整理給 site/review918.html
  --log     排程（平日晚上）：
            1. 持股對答案：00918 在官方公告前一個交易日就開始換股（2025/12、2026/07 都是），
               持股出現審核前沒有的股票＝新增、股數比審核前少 10% 以上（扣掉申贖的等比例變化）＝剔除中→ hold_<審核資料日>.json
            2. 官方名單（data/etf/tip/results.csv）出來 → check_<審核資料日>.json
            兩者有新結果就印出來（batch log／盤後摘要）

用法：python scripts/review918_site.py [--log]
"""
import argparse
import csv
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ETF = "00918"
KEY = "高填息30"
TZ = timezone(timedelta(hours=8))
LOG = Path("data") / "review918"


def _d(s):
    return date.fromisoformat(s)


def holdings(root, after=None):
    """最新一份 00918 持股（日期 > after 才回傳）：{code: (name, shares)}, 日期"""
    fs = sorted((Path(root) / "data" / "etf" / ETF).glob("*.csv"))
    if not fs:
        return {}, None
    d = datetime.strptime(fs[-1].stem, "%Y%m%d").date()
    if after and d <= after:
        return {}, None
    with fs[-1].open(encoding="utf-8") as fp:
        return {r["code"]: (r["name"], float(r["shares"] or 0)) for r in csv.DictReader(fp)}, d


def official(root, base):
    """審核資料日之後 40 天內公告的官方新增／剔除"""
    adds, dels, ann = set(), set(), None
    p = Path(root) / "data" / "etf" / "tip" / "results.csv"
    if not p.exists():
        return None
    with p.open(encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if KEY not in r["index"] or not r["announce_date"]:
                continue
            a = _d(r["announce_date"])
            if not (base < a <= base + timedelta(days=40)):
                continue
            ann = r["announce_date"]
            (adds if r["action"] == "add" else dels if r["action"] == "del" else set()).add(r["code"])
    return (adds, dels, ann) if ann else None


def compare(pa, pd, adds, dels):
    pa, pd = set(pa), set(pd)
    return {"actual_add": sorted(adds), "actual_del": sorted(dels),
            "hit_add": sorted(pa & adds), "hit_del": sorted(pd & dels),
            "miss_add": sorted(adds - pa), "wrong_add": sorted(pa - adds),
            "miss_del": sorted(dels - pd), "wrong_del": sorted(pd - dels)}


def hold_check(pr, cur):
    before = {c: float(v) for c, v in pr["before"].items()}
    new = sorted(c for c in cur if c not in before and cur[c][1] > 0)
    # 申贖會讓全部股票等比例增減 → 跟中位數比，少 10% 以上才算在賣
    rat = sorted(cur[c][1] / s for c, s in before.items() if s and c in cur)
    med = rat[len(rat) // 2] if rat else 1
    cut = sorted(c for c, s in before.items() if s and (cur.get(c, ("", 0))[1] / s) < med * 0.9)
    gone = sorted(c for c in before if c not in cur or cur[c][1] <= 0)
    return {"new": new, "selling": cut, "gone": gone, "flow": round(med - 1, 4),
            "chg": {c: round((cur.get(c, ("", 0))[1] - before.get(c, 0)) / 1000) for c in set(new) | set(cut)}}


def names(pr, cur=None):
    nm = {c: v["name"] for c, v in pr["rows"].items()}
    for c, v in (cur or {}).items():
        nm.setdefault(c, v[0])
    return nm


def fmt(cs, nm):
    return "、".join(f"{c}{nm.get(c, '')}" for c in cs) or "無"


def log(root):
    root = Path(root)
    today = datetime.now(TZ).date()
    for p in sorted((root / LOG).glob("pred_*.json")):
        pr = json.loads(p.read_text(encoding="utf-8"))
        base = _d(pr["base"])
        # 1. 持股提前對答案（官方公告後 10 天內持續更新）
        hp = root / LOG / p.name.replace("pred_", "hold_")
        old = json.loads(hp.read_text(encoding="utf-8")) if hp.exists() else None
        cur, hd = holdings(root, after=_d(old["day"]) if old else base)
        if hd and hd <= _d(pr["announce"]) + timedelta(days=10):
            h = hold_check(pr, cur)
            if h["new"] or old:  # 有新股票進來才算開始換股
                nm = names(pr, cur)
                c = compare(pr["add"], pr["del"], set(h["new"]), set(h["selling"]) | set(h["gone"]))
                out = {"day": hd.isoformat(), "checked": today.isoformat(), **h, "cmp": c}
                hp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"00918 {pr['base']} 持股對答案（{hd} 持股）：新買進 {len(h['new'])} 檔，預測新增中 "
                      f"{len(c['hit_add'])}/{len(pr['add'])}（持股多出未預測：{fmt(c['miss_add'], nm)}；"
                      f"預測但還沒買：{fmt(c['wrong_add'], nm)}）；減碼≥10% {len(h['selling'])} 檔，預測剔除中 "
                      f"{len(c['hit_del'])}/{len(pr['del'])}（減碼但未預測：{fmt(c['miss_del'], nm)}；"
                      f"預測但沒動：{fmt(c['wrong_del'], nm)}）")
        # 2. 官方對答案
        ck = root / LOG / p.name.replace("pred_", "check_")
        if ck.exists():
            continue
        act = official(root, base)
        if not act:
            continue
        c = compare(pr["add"], pr["del"], act[0], act[1])
        ck.write_text(json.dumps({"checked": today.isoformat(), "announce": act[2], **c}, ensure_ascii=False, indent=1),
                      encoding="utf-8")
        nm = names(pr)
        print(f"00918 {pr['base']} 官方對答案：新增中 {len(c['hit_add'])}/{len(act[0])}（漏 {fmt(c['miss_add'], nm)}；"
              f"多 {fmt(c['wrong_add'], nm)}）、剔除中 {len(c['hit_del'])}/{len(act[1])}（漏 {fmt(c['miss_del'], nm)}；"
              f"多 {fmt(c['wrong_del'], nm)}）")


def build(root):
    root = Path(root)
    items = []
    for p in sorted((root / LOG).glob("pred_*.json"), reverse=True):
        pr = json.loads(p.read_text(encoding="utf-8"))
        pr.pop("before", None)
        for k in ("hold", "check"):
            q = root / LOG / p.name.replace("pred_", f"{k}_")
            if q.exists():
                pr[k] = json.loads(q.read_text(encoding="utf-8"))
        items.append(pr)
    return {"made": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "items": items}


def write(root, out_path):
    try:
        j = build(root)
    except Exception as e:  # noqa: BLE001  資料不齊時不要讓整個網站建置失敗
        print("review918_site:", repr(e), file=sys.stderr)
        return
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", action="store_true")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    if a.log:
        log(root)
    else:
        j = build(root)
        print(len(j["items"]), [i["base"] for i in j["items"]])


if __name__ == "__main__":
    main()
