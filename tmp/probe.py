import re, sys, urllib.request, ssl
sys.path.insert(0, ".")
import etf_common as C
U = "https://www.schroders.com/zh-tw/tw/individual/funds-and-strategies/ai-technology-taiwan-equity-active-etf"
for u in [U, U + "/", "https://www.schroders.com/zh-tw/tw/individual/"]:
    try:
        t = C.http(u, as_json=False)
        print("==", u, len(t))
        for m in sorted(set(re.findall(r'(?:https?:)?//[^"\'\s<>]+|/[a-zA-Z0-9_\-/\.]*(?:api|pcf|PCF|holding|Holding|etf|ETF|json|xlsx|csv)[^"\'\s<>]*', t)))[:200]:
            if any(k in m.lower() for k in ("api", "pcf", "holding", "etf", "json", "xls", "csv", "portfolio", "fund")):
                print("  ", m)
        for k in ("pcf", "申購買回", "持股", "投資組合", "isin", "TW000"):
            for m in re.finditer(k, t, re.I):
                print("  ctx", k, repr(t[max(0, m.start()-150):m.end()+150])); break
    except Exception as e:
        print("ERR", u, e)
