#!/usr/bin/env python3
"""股利分派情形（董事會決議／股東會確認的每股現金、股票股利，依股利所屬期間）。給 00919 定審自算用（scripts/review_site.py）。

資料來源（公開、免登入）
  上市 https://openapi.twse.com.tw/v1/opendata/t187ap45_L     上市公司股利分派情形（今年與去年度決議，一次全部）
  上櫃 https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap45_O   上櫃公司股利分派情形（櫃買 openapi 常被導回首頁，抓不到就略過）
  開放資料只放最近的決議，所以每次抓都併進同一個檔，舊的保留。

輸出 data/dividend/
  declared.csv  code, name, market, year, period, start, end, board, status, cash_earn, cash_legal, cash_capres, stock, seen
                year      股利年度（西元）
                period    年度／上半年／下半年／第1季…第4季
                start/end 股利所屬期間
                board     董事會（擬議）股利分派日
                cash_*    每股：盈餘分配之現金股利、法定盈餘公積發放之現金、資本公積發放之現金（元）
                stock     每股配股（盈餘＋公積轉增資，元；面額 10 元時 1 元＝每千股配 100 股）
                seen      最後一次在開放資料看到的日期
  freq.csv      code, name, market, freq, level, seen   普通股盈餘分派頻率（每年／每半會計年度／每季）＋年度現金股利決議層級
                來源：公開資訊觀測站 t05sb12「普通股股利分派頻率暨普通股年度現金股息及紅利決議層級彙總表」
                （mopsov.twse.com.tw/mops/web/ajax_t05sb12，上市、上櫃各一次）。給定審判斷「近四季」該取幾次股利。
  sources.json  最後執行時間、筆數、錯誤

用法：python fetch_dividend.py
"""
import csv
import json
import re
import urllib.request
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import etf_common as C

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "dividend"
COLS = ["code", "name", "market", "year", "period", "start", "end", "board", "status", "cash_earn", "cash_legal",
        "cash_capres", "stock", "seen"]
SRC = [("上市", "https://openapi.twse.com.tw/v1/opendata/t187ap45_L"),
       ("上櫃", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap45_O")]
TZ = timezone(timedelta(hours=8))


def roc(s):
    s = (s or "").strip()
    if len(s) == 7 and s.isdigit():
        return f"{int(s[:3]) + 1911}-{s[3:5]}-{s[5:]}"
    return ""


def num(v):
    try:
        return f"{float(str(v).replace(',', '')):g}"
    except (TypeError, ValueError):
        return ""


def g(r, *keys):
    for k in r:
        if any(x in k for x in keys):
            return r[k]
    return ""


def parse(rows, market, today):
    out = []
    for r in rows:
        code = (g(r, "公司代號") or "").strip()
        if not code:
            continue
        rng = g(r, "股利所屬期間")
        a, _, b = rng.partition("~")
        stock = sum(float(num(g(r, k)) or 0) for k in ("盈餘轉增資配股", "法定盈餘公積轉增資配股", "資本公積轉增資配股"))
        yr = g(r, "股利年度").strip()
        out.append({"code": code, "name": g(r, "公司名稱").strip(), "market": market,
                    "year": str(int(yr) + 1911) if yr.isdigit() else yr, "period": g(r, "股利所屬年(季)度").strip(),
                    "start": roc(a), "end": roc(b), "board": roc(g(r, "董事會（擬議）股利分派日", "董事會")),
                    "status": g(r, "決議（擬議）進度").replace("<br>", "").strip(),
                    "cash_earn": num(g(r, "盈餘分配之現金股利")), "cash_legal": num(g(r, "法定盈餘公積發放之現金")),
                    "cash_capres": num(g(r, "資本公積發放之現金")), "stock": f"{stock:g}", "seen": today})
    return out


FREQ_URL = "https://mopsov.twse.com.tw/mops/web/ajax_t05sb12"
FREQ_COLS = ["code", "name", "market", "freq", "level", "seen"]
FREQ_WORDS = ("每年", "每半會計年度", "每季")


def fetch_freq(typek):
    """t05sb12 → [(code, name, 頻率, 決議層級)]"""
    form = "encodeURIComponent=1&step=1&firstin=1&off=1&FILITER=1&TYPEK=" + typek + "&DIV_TIME=1&DIV_TIME=2&DIV_TIME=3"
    req = urllib.request.Request(FREQ_URL, data=form.encode(), headers={
        "Referer": "https://mopsov.twse.com.tw/mops/web/t05sb12", "User-Agent": "Mozilla/5.0",
        "Content-Type": "application/x-www-form-urlencoded"})
    t = urllib.request.urlopen(req, timeout=120).read().decode("utf-8", "replace")
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
        td = [re.sub(r"<[^>]+>|&nbsp;", "", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(td) >= 3 and re.fullmatch(r"\d{4,6}[A-Z]?", td[0]) and td[2] in FREQ_WORDS:
            out.append((td[0], td[1], td[2], td[3] if len(td) > 3 else ""))
    return out


def update_freq(today):
    path = OUT / "freq.csv"
    old = {}
    if path.exists():
        with path.open(encoding="utf-8") as fp:
            old = {r["code"]: r for r in csv.DictReader(fp)}
    stat, errs = {}, []
    for typek, market in (("sii", "上市"), ("otc", "上櫃")):
        try:
            rows = fetch_freq(typek)
            if len(rows) < 100:
                raise C.AdapterError(f"只有 {len(rows)} 筆")
            stat[market] = len(rows)
            for code, name, freq, level in rows:
                old[code] = {"code": code, "name": name, "market": market, "freq": freq, "level": level, "seen": today}
        except Exception as e:  # noqa: BLE001
            errs.append(f"分派頻率 {market}: {e}"[:300])
            print("分派頻率", market, e, file=sys.stderr)
    with path.open("w", encoding="utf-8", newline="") as fp:
        w = csv.DictWriter(fp, FREQ_COLS)
        w.writeheader()
        w.writerows(sorted(old.values(), key=lambda r: r["code"]))
    print("分派頻率", stat, "合計", len(old), "錯誤", errs)
    return stat, errs


def key(r):
    return (r["code"], r["year"], r["period"], r["start"], r["end"], r["board"])


def main():
    today = datetime.now(TZ).date().isoformat()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "declared.csv"
    old = {}
    if path.exists():
        with path.open(encoding="utf-8") as fp:
            old = {key(r): r for r in csv.DictReader(fp)}
    stat, errs = {}, []
    for market, url in SRC:
        try:
            d = C.http(url, retries=2)
            if not isinstance(d, list):
                raise C.AdapterError(f"不是清單：{str(d)[:80]}")
            rows = parse(d, market, today)
            stat[market] = len(rows)
            for r in rows:
                k = key(r)
                if k in old:  # 同一期別重新決議（例如股東會確認）：用新的
                    pass
                old[k] = r
        except Exception as e:  # noqa: BLE001
            errs.append(f"{market}: {e}"[:300])
            print("股利分派", market, e, file=sys.stderr)
    fs, fe = update_freq(today)
    errs += fe
    rows = sorted(old.values(), key=lambda r: (r["code"], r["end"], r["board"]))
    with path.open("w", encoding="utf-8", newline="") as fp:
        w = csv.DictWriter(fp, COLS)
        w.writeheader()
        w.writerows(rows)
    (OUT / "sources.json").write_text(json.dumps({"updated": datetime.now(TZ).isoformat(timespec="seconds"),
                                                  "rows": len(rows), "fetched": stat, "freq": fs, "errors": errs},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    print("股利分派", stat, "合計", len(rows), "錯誤", errs)


if __name__ == "__main__":
    main()
