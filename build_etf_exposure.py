#!/usr/bin/env python3
"""ETF 曝險分類：純台股／含海外個股／債券商品，給盤中偵測 App 的 ETF 價差分頁用。

判斷順序（2026-12-14 Leo：「幫我分純台股 還是有海外個股曝險」）：
  1. 有每日持股（data/etf/<代號>/）：海外成分（代號不是台股格式如 "AAPL US"，或名稱不是中文如日股 8306）權重 >= 1% 就是含海外，
     並記下海外權重。名稱看不出來的主動式（如 00986A 台新龍頭成長、00990A 元大AI新經濟）靠這步。
  2. 沒有持股：官方基金類型（data/etf/aum 的 category）＋名稱字樣。
     債券、期貨商品、名稱有 債／原油／黃金… → 債券商品；國外股票、名稱有 美／日本／全球… → 含海外；其他 → 台股。

輸出 data/etf/exposure.csv：etf, name, category, region, foreign_pct, src
用法：python build_etf_exposure.py
"""
import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ETF_DIR = ROOT / "data" / "etf"
OUT = ETF_DIR / "exposure.csv"

TW_CODE = re.compile(r"^\d{4}[0-9A-Z]{0,2}$")
CJK = re.compile(r"[\u4e00-\u9fff]")
FOREIGN_MIN_PCT = 1.0
# 跟 fetch_etf.FOREIGN_WORDS 同一份字樣，另外補幾個（不 import，避免拉進整支爬蟲）
FOREIGN_WORDS = ("美", "日本", "日經", "東證", "中國", "滬深", "上証", "上證", "深証", "恒生", "香港", "標普", "S&P",
                 "納斯達克", "NASDAQ", "費城", "全球", "國際", "亞洲", "亞太", "印度", "越南", "韓", "歐", "德國", "英國",
                 "新興", "MAG7", "FANG", "ARK", "中概", "陸股", "A股", "道瓊")
NON_STOCK_WORDS = ("債", "原油", "黃金", "白銀", "黃豆", "商品", "VIX", "美元", "日圓", "非投", "投等", "入息", "收益債", "布蘭特")


def name_region(code, name, category=""):
    """沒持股時用官方類型＋名稱判斷。"""
    if category in ("債券", "期貨商品") or code[-1:] in ("B", "D", "U") or any(w in name for w in NON_STOCK_WORDS):
        return "債券商品"
    if category == "國外股票" or any(w in name for w in FOREIGN_WORDS):
        return "含海外"
    return "台股"


def foreign_pct(code):
    """最新一天持股的海外權重（%），沒有持股回 None。"""
    files = sorted((ETF_DIR / code).glob("[0-9]*.csv"))
    if not files:
        return None
    with files[-1].open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None
    w = 0.0
    for r in rows:
        # 日股代號也是 4 碼數字（00421A 的 8306 三菱日聯），所以還要看名稱是不是中文
        if not TW_CODE.match((r.get("code") or "").strip()) or not CJK.search(r.get("name") or ""):
            try:
                w += float(r.get("weight") or 0)
            except ValueError:
                pass
    return round(w, 1)


def build():
    files = sorted((ETF_DIR / "aum").glob("[0-9]*.csv"))
    if not files:
        raise SystemExit("找不到 data/etf/aum")
    with files[-1].open(encoding="utf-8") as f:
        etfs = list(csv.DictReader(f))
    out = []
    for r in etfs:
        code, name, cat = r["etf"], r["name"], r.get("category", "")
        base = name_region(code, name, cat)
        pct = foreign_pct(code) if base != "債券商品" else None
        if pct is not None:
            region, src = ("含海外" if pct >= FOREIGN_MIN_PCT else "台股"), "持股"
        else:
            region, src = base, "類型名稱"
        out.append({"etf": code, "name": name, "category": cat, "region": region,
                    "foreign_pct": "" if pct is None else pct, "src": src})
    out.sort(key=lambda x: x["etf"])
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["etf", "name", "category", "region", "foreign_pct", "src"])
        w.writeheader()
        w.writerows(out)
    return out


if __name__ == "__main__":
    rows = build()
    cnt = {}
    for r in rows:
        cnt[r["region"]] = cnt.get(r["region"], 0) + 1
    print(f"{OUT.relative_to(ROOT)}：{len(rows)} 檔", cnt)
