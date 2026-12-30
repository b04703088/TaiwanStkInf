"""年報（證交所電子書 F04 股東會年報）→ 印出整理個股業務與供應鏈要用的幾段（給 annual-excerpt.yml 用）

只印到 Actions log，不存檔（repo 公開，不放年報全文）。
段落：營業比重、目前商品項目、10% 以上銷貨客戶、10% 以上進貨供應商、主要原料供應。
用法：python scripts/annual_excerpt.py 2330 2454 ...
需要 pdftotext（poppler-utils）。查太快證交所會回「查詢過量」，每次查詢間隔 8 秒。
"""
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://doc.twse.com.tw/server-java/t57sb01"
H = {"User-Agent": "Mozilla/5.0", "Referer": "https://doc.twse.com.tw/"}
GAP = 8
KEYS = [  # (名稱, 標題 regex（比對去空白的行）, 往下印幾行, 最多幾處)
    ("營業比重", r"(營業|營收|銷售|營業收入)比重|主要(產品|商品).{0,12}比(重|例)", 24, 2),
    ("商品項目", r"目前之?(主要)?(商品|產品)(\(服務\)|（服務）)?項目|主要產品(及|與)?(其)?用途|主要產品之重要用途", 18, 1),
    ("銷貨客戶", r"(銷貨|銷售).{0,14}(百分之十|10%|10％)|主要銷(貨|售)客戶", 22, 2),
    ("進貨供應商", r"進貨.{0,14}(百分之十|10%|10％)|主要(供應商|進貨廠商|進貨供應商)", 20, 2),
    ("主要原料", r"主要原(物)?料.{0,6}供應", 9, 1),
]


def _open(req, timeout):
    for i in range(4):  # runner DNS 偶爾失敗
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except OSError:
            if i == 3:
                raise
            time.sleep(20 * (i + 1))


def post(data):
    req = urllib.request.Request(BASE, data=urllib.parse.urlencode(data).encode(), headers=H)
    return _open(req, 60).decode("big5", "ignore")


def latest(code):
    files = []
    for yr in (115, 114):
        h = post({"step": "1", "colorchip": "1", "co_id": code, "year": str(yr), "mtype": "F", "seamon": "", "dtype": "F04"})
        if "查詢過量" in h:
            time.sleep(30)
            h = post({"step": "1", "colorchip": "1", "co_id": code, "year": str(yr), "mtype": "F", "seamon": "", "dtype": "F04"})
        files += re.findall(r"readfile2\(\s*['\"]F['\"]\s*,\s*['\"]\w+['\"]\s*,\s*['\"]([^'\"]+\.pdf)['\"]", h, re.I)
        time.sleep(GAP)
        if any("F04" in f.upper() for f in files):
            break
    f04 = sorted({f for f in files if "F04" in f.upper()}, reverse=True)
    return f04[0] if f04 else None


def download(code, fn):
    h = post({"step": "9", "kind": "F", "co_id": code, "filename": fn})
    m = re.search(r"href=['\"]?(/pdf/[^'\" >]+)", h)
    if not m:
        return None
    req = urllib.request.Request("https://doc.twse.com.tw" + m.group(1), headers=H)
    p = Path("/tmp") / fn
    p.write_bytes(_open(req, 180))
    return p


def excerpt(pdf):
    txt = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
    lines = []
    for pi, pg in enumerate(txt.split("\f")):
        for ln in pg.split("\n"):
            lines.append((pi + 1, ln))
    out = []
    for name, pat, n, most in KEYS:
        used, k = -1, 0
        for i, (pg, ln) in enumerate(lines):
            if pg <= 8 or i <= used:
                continue
            if re.search(pat, re.sub(r"\s+", "", ln)):
                blk = [re.sub(r"\s{2,}", "  ", l).strip() for _, l in lines[i:i + n]]
                blk = [b for b in blk if b and not re.fullmatch(r"-?\s*\d+\s*-?", b)]
                out.append(f"[{name}] p.{pg}\n" + "\n".join(blk))
                used, k = i + n, k + 1
                if k >= most:
                    break
    return "\n".join(out)


def main(codes):
    for code in codes:
        print(f"\n===== {code}", flush=True)
        try:
            fn = latest(code)
            if not fn:
                print("沒有 F04 年報", flush=True)
                continue
            pdf = download(code, fn)
            time.sleep(GAP)
            if not pdf:
                print(f"{fn} 下載連結取不到", flush=True)
                continue
            print(fn, flush=True)
            print(excerpt(pdf), flush=True)
        except Exception as e:  # 單檔失敗不影響其他檔
            print("ERR", repr(e), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
