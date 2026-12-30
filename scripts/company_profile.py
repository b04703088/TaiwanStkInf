"""config/company/<代號>.json（逐家讀年報＋法說整理的業務與供應鏈）→ 檢查格式並輸出 config/company/tags.csv

tags.csv：code,name,tag,basis,src，一列一個族群標籤，給產業神經圖／相近同業等程式合併用。
用法：python scripts/company_profile.py
"""
import csv
import json
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "config" / "company"
REQ = ["code", "name", "updated", "business", "chain", "revenue_mix", "customers", "suppliers", "tags", "sources"]


def load():
    out = []
    for p in sorted(DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        miss = [k for k in REQ if k not in d]
        if miss:
            raise ValueError(f"{p.name} 缺欄位 {miss}")
        if d["code"] != p.stem:
            raise ValueError(f"{p.name} code 不符")
        for t in d["tags"]:
            if t.get("basis") not in ("原文", "推論") or not t.get("src"):
                raise ValueError(f"{p.name} 標籤 {t} 需要 basis（原文/推論）與 src")
        for k in ("revenue_mix", "customers", "suppliers"):
            for r in d[k]:
                if not r.get("src"):
                    raise ValueError(f"{p.name} {k} 有一列沒有出處")
        out.append(d)
    return out


def main():
    rows = load()
    with open(DIR / "tags.csv", "w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(["code", "name", "tag", "basis", "src"])
        for d in rows:
            for t in d["tags"]:
                w.writerow([d["code"], d["name"], t["tag"], t["basis"], t["src"]])
    print(f"{len(rows)} 檔, {sum(len(d['tags']) for d in rows)} 個標籤")


if __name__ == "__main__":
    main()
