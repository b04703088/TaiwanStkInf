import sys
sys.path.insert(0, ".")
import etf_adapters as A, fetch_etf as F
print("discover:", F.discover_new())
for c in ["00419A", "00981A"]:
    d, rows, meta = A.moneydj(c)
    print(c, d, len(rows), sum(r["weight"] or 0 for r in rows), rows[:3], rows[-1])
