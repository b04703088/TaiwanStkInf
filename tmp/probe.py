import re, sys, html
sys.path.insert(0, ".")
import etf_common as C
for u in ["https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid=00419A.TW",
          "https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid=00981A.TW"]:
    try:
        t = C.http(u, as_json=False)
    except Exception as e:
        print("ERR", u, e); continue
    print("==", u, len(t))
    for k in ("資料日期", "日期", "持股"):
        for m in list(re.finditer(k, t))[:3]:
            print("  ctx", k, repr(re.sub(r"\s+", " ", t[max(0, m.start()-150):m.end()+250])))
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S)
    n = 0
    for tr in rows:
        tds = [re.sub(r"<[^>]+>", "", html.unescape(td)).strip() for td in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if len(tds) >= 3:
            n += 1
            if n <= 8 or n % 20 == 0: print("  row", tds[:6])
    print("  rows", n)
