"""暫時：抓年報 PDF，擷取 營業比重／主要客戶供應商／上中下游 段落（只在工作分支用，不進 main）"""
import re, subprocess, sys, time, urllib.parse, urllib.request
from pathlib import Path
OUT = Path("tmp_annual/out"); OUT.mkdir(parents=True, exist_ok=True)
BASE = "https://doc.twse.com.tw/server-java/t57sb01"
H = {"User-Agent": "Mozilla/5.0", "Referer": "https://doc.twse.com.tw/"}

def post(data):
    req = urllib.request.Request(BASE, data=urllib.parse.urlencode(data).encode(), headers=H)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("big5", "ignore")

def listing(code):
    files = []
    for yr in (115, 114):
        h = post({"step": "1", "colorchip": "1", "co_id": code, "year": str(yr), "mtype": "F", "seamon": "", "dtype": "F04"})
        files += re.findall(r"readfile2\(\s*['\"]F['\"]\s*,\s*['\"]\w+['\"]\s*,\s*['\"]([^'\"]+\.pdf)['\"]", h, re.I)
        if not files:
            Path(OUT / f"{code}_list{yr}.html").write_text(h[:4000], encoding="utf-8")
        time.sleep(8)
    files = sorted(set(files), reverse=True)
    pick = [f for f in files if "F04" in f.upper()] or files
    return pick[0] if pick else None, files

def download(code, fn):
    h = post({"step": "9", "kind": "F", "co_id": code, "filename": fn})
    m = re.search(r"href=['\"]?(/pdf/[^'\" >]+)", h)
    if not m:
        (OUT / f"{code}_step9.html").write_text(h[:3000], encoding="utf-8"); return None
    req = urllib.request.Request("https://doc.twse.com.tw" + m.group(1), headers=H)
    with urllib.request.urlopen(req, timeout=180) as r:
        b = r.read()
    p = Path(f"/tmp/{fn}"); p.write_bytes(b); return p

KEYS = [
    ("客戶供應商", r"((百分之十|10%|10％).{0,30}(客戶|供應商|廠商)|(進|銷)貨.{0,10}(百分之十|10%|10％)|主要(進|銷)貨(客戶|廠商))"),
    ("營業比重", r"(主要(產品|商品).{0,20}(營業|營收)?比重|營業比重|營收比重|主要業務.{0,6}比重)"),
    ("產業鏈", r"(上、?中、?下游|上中下游)"),
    ("原料", r"主要原(物)?料.{0,6}(之)?供應"),
    ("主要產品用途", r"主要產品之重要用途|重要用途及產製過程"),
]
def excerpt(code, fn, pdf):
    txt = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
    pages = txt.split("\f")
    out = [f"# {code} {fn} pages={len(pages)}\n"]
    used = set()
    for name, pat in KEYS:
        hits = [i for i, pg in enumerate(pages) if re.search(pat, re.sub(r"\s+", "", pg))]
        # 跳過目錄頁（前 8 頁）
        hits = [i for i in hits if i > 8][:3 if name == "客戶供應商" else 2]
        for i in hits:
            for j in (i, i + 1):
                if j in used or j >= len(pages): continue
                used.add(j)
                pg = re.sub(r"[ \t]{3,}", "  ", pages[j]).strip()
                out.append(f"\n## [{name}] p.{j+1}\n{pg[:4500]}\n")
    s = "".join(out)
    (OUT / f"{code}.txt").write_text(s[:45000], encoding="utf-8")
    return len(s)

for code in sys.argv[1:]:
    try:
        fn, allf = listing(code)
        print(code, "files", allf[:6], flush=True)
        if not fn: continue
        pdf = download(code, fn)
        if not pdf: print(code, "no link", flush=True); continue
        print(code, fn, pdf.stat().st_size, excerpt(code, fn, pdf), flush=True)
    except Exception as e:
        print(code, "ERR", repr(e), flush=True)
    time.sleep(10)
