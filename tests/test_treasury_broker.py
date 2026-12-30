import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_treasury_broker as F  # noqa: E402
import treasury_broker as T  # noqa: E402


def prog(code, board, start, end, bought, done="Y"):
    return {"market": "sii", "code": code, "name": code, "board_date": board, "start": start, "end": end,
            "done": done, "bought_shares": str(bought) if bought != "" else "", "plan_shares": "1000000"}


def rows(code, board, win, d1, d2, items):
    out = []
    for i, (bid, name, buy, sell) in enumerate(items, 1):
        out.append({"market": "sii", "code": code, "board_date": board, "win": win, "d1": d1, "d2": d2,
                    "rank": str(i), "bid": bid, "broker": name, "buy": str(buy), "sell": str(sell), "net": str(buy - sell)})
    return out


def day(code, board, bid, n, b, s, bn=1000, sn=0):
    return {"market": "sii", "code": code, "board_date": board, "bid": bid, "days": str(n), "buy_days": str(b),
            "sell_days": str(s), "buy_net": str(bn), "sell_net": str(sn)}


class MatchTest(unittest.TestCase):
    def test_daily_consistency(self):
        # 兩個分點買超都夠，但 A 買賣日交錯（一般客戶），B 天天買（公司派）
        p = [prog("1111", "2026-05-01", "2026-05-04", "2026-07-03", 1000000)]
        b = rows("1111", "2026-05-01", "in", "2026-05-04", "2026-07-03", [("A", "交錯", 1500, 300), ("B", "天天買", 1000, 20)])
        d = [day("1111", "2026-05-01", "A", 40, 20, 18, 3000, 1800), day("1111", "2026-05-01", "B", 40, 37, 2, 1010, 10)]
        m = T.build(p, b, d)[0]["1111|2026-05-01"]
        self.assertEqual([x[1] for x in m["m"]], ["天天買"])
        self.assertEqual((m["conf"], m["m"][0][5:]), ("中", [40, 37, 2]))  # 沒有逐日資料最高「中」

    def test_small_sell_days_ok(self):
        # 兆豐-北高雄（可成 2026-08）：29 天裡 10 天淨賣超，但賣超合計只有 84 張，仍算一面倒
        p = [prog("2474", "2026-08-07", "2026-08-10", "2026-10-06", 10000000)]
        b = rows("2474", "2026-08-07", "in", "2026-08-10", "2026-10-06", [("700I", "兆豐-北高雄", 9959, 84)])
        m = T.build(p, b, [day("2474", "2026-08-07", "700I", 29, 19, 10, 9959, 84)])[0]["2474|2026-08-07"]
        self.assertEqual(m["conf"], "中")

    def test_over_bought_still_counts(self):
        # 買超 1,400 張 > 實際買回 1,000 張也算「高」（同分點還有其他買盤）
        p = [prog("1111", "2026-05-01", "2026-05-04", "2026-07-03", 1000000)]
        b = rows("1111", "2026-05-01", "in", "2026-05-04", "2026-07-03", [("B", "公司派", 1450, 50)])
        m = T.build(p, b, [day("1111", "2026-05-01", "B", 40, 36, 3)])[0]["1111|2026-05-01"]
        self.assertEqual((m["conf"], m["cov"]), ("中", 1.4))

    def test_two_branches(self):
        # 可成 2026-08：實際買回 32,145 張（富邦網站實測的區間買超）
        p = [prog("2474", "2026-08-07", "2026-08-10", "2026-10-06", 32145000)]
        b = rows("2474", "2026-08-07", "in", "2026-08-10", "2026-10-06",
                 [("9800", "元大證券", 26477, 4815), ("700I", "兆豐-北高雄", 9960, 84),
                  ("9268", "凱基-台北", 8006, 5725), ("1470", "台灣摩根士丹利", 6565, 4482)])
        brk, co = T.build(p, b)
        m = brk["2474|2026-08-07"]
        self.assertEqual([x[1] for x in m["m"]], ["元大證券", "兆豐-北高雄"])
        self.assertEqual(m["conf"], "中")  # 還沒有每日資料，最高只到「中」
        self.assertAlmostEqual(m["cov"], 31538 / 32145, places=3)
        self.assertEqual([a[1] for a in co["2474"]], ["元大證券", "兆豐-北高雄"])

    def test_stops_when_enough(self):
        # 力成：群益金鼎-新竹 9,977 張 ≈ 10,000，已經夠了，大和國泰不納入
        p = [prog("6239", "2026-08-07", "2026-08-10", "2026-09-30", 10000000)]
        b = rows("6239", "2026-08-07", "in", "2026-08-10", "2026-09-30",
                 [("9186", "群益金鼎-新竹", 10234, 257), ("8890", "大和國泰", 4608, 754), ("9200", "凱基", 7473, 4867)])
        m = T.build(p, b)[0]["6239|2026-08-07"]
        self.assertEqual([x[1] for x in m["m"]], ["群益金鼎-新竹"])

    def test_pre_window_excludes_regular_buyer(self):
        p = [prog("1111", "2026-05-01", "2026-05-04", "2026-07-03", 1000000)]
        b = rows("1111", "2026-05-01", "in", "2026-05-04", "2026-07-03", [("A", "常客", 1000, 10)]) + \
            rows("1111", "2026-05-01", "pre", "2026-03-05", "2026-05-03", [("A", "常客", 900, 10)])
        self.assertEqual(T.build(p, b)[0], {})

    def test_pre_window_kept_when_back_to_back(self):
        # 連續買回：前 60 天落在上一次買回期間，公司派分點本來就在買，不能排除
        p = [prog("1111", "2026-05-01", "2026-05-04", "2026-07-03", 1000000),
             prog("1111", "2026-02-20", "2026-02-23", "2026-04-22", 900000)]
        b = rows("1111", "2026-05-01", "in", "2026-05-04", "2026-07-03", [("A", "公司派", 1000, 10)]) + \
            rows("1111", "2026-05-01", "pre", "2026-03-05", "2026-05-03", [("A", "公司派", 900, 10)])
        brk, co = T.build(p, b, [day("1111", "2026-05-01", "A", 40, 38, 1)])
        self.assertEqual(brk["1111|2026-05-01"]["conf"], "中")

    def test_live_uses_known_branches(self):
        p = [prog("2474", "2026-08-07", "2026-08-10", "2026-10-06", 10000000),
             prog("2474", "2026-10-15", "2026-10-16", "2026-12-15", "", done="N")]
        b = rows("2474", "2026-08-07", "in", "2026-08-10", "2026-10-06", [("700I", "兆豐-北高雄", 10000, 10)]) + \
            rows("2474", "2026-10-15", "in", "2026-10-16", "2026-10-19",
                 [("X", "某分點", 500, 50), ("700I", "兆豐-北高雄", 300, 0), ("Y", "疑似", 200, 0)])
        d = [day("2474", "2026-10-15", b_, 2, 2, 0) for b_ in ("X", "700I", "Y")]
        live = T.build(p, b, d)[0]["2474|2026-10-15"]["live"]
        self.assertEqual(live[0], ["700I", "兆豐-北高雄", 300, 300, 0, 2, 2, 0, 1])
        self.assertEqual([x[1] for x in live[1:]], ["某分點", "疑似"])


TDS = [f"2026-11-{d:02d}" for d in (6, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20, 23, 24, 25, 26, 27, 30)]


def dly(bid, items, px=None):
    """items = {日期序號: (買, 賣)}；均價預設 1600"""
    return [{"market": "otc", "code": "8299", "board_date": "2026-11-06", "bid": bid, "date": TDS[i],
             "buy": str(b), "sell": str(s), "px": str((px or {}).get(i, 1600))} for i, (b, s) in items.items()]


def p8299(bought=2000000, avg="1647.82", plan="2000000"):
    return {"market": "otc", "code": "8299", "name": "群聯", "board_date": "2026-11-06", "start": "2026-11-06",
            "end": "2026-11-30", "done": "Y", "bought_shares": str(bought), "plan_shares": plan, "avg_price": avg}


class SegmentTest(unittest.TestCase):
    def setUp(self):
        self.b = rows("8299", "2026-11-06", "in", "2026-11-06", "2026-11-30",
                      [("8880", "國泰證券", 4500, 70), ("1260", "宏遠證券", 1400, 30), ("538B", "第一金-新竹", 1200, 700)])
        for r in self.b:
            r["market"] = "otc"
        # 宏遠 11/10～11/12 買 1,366 張（均價 1,700），第一金-新竹 11/12～11/25 每天買、之後賣（均價 1,532）
        self.d = (dly("1260", {2: (654, 3), 3: (336, 20), 4: (403, 4)}, {2: 1700, 3: 1700, 4: 1700})
                  + dly("538B", {4: (30, 0), 5: (148, 16), 6: (116, 18), 8: (126, 6), 9: (68, 12),
                                 10: (127, 62), 11: (58, 15), 13: (103, 12), 14: (10, 400), 15: (0, 200)},
                        {i: 1532 for i in range(4, 16)})
                  # 國泰：11/25 一天 2,429 張，超過單日上限 667 張
                  + dly("8880", {13: (2442, 13), 14: (1703, 23), 2: (300, 10)}))
        self.firm = {"1260": "1260", "538B": "5380", "8880": "8880"}

    def test_relay_two_brokers(self):
        brk, co = T.build([p8299()], self.b, [], self.d, self.firm, TDS)
        m = brk["8299|2026-11-06"]
        self.assertEqual([(x[0], x[8], x[9]) for x in m["m"]],
                         [("1260", "2026-11-10", "2026-11-12"), ("538B", "2026-11-12", "2026-11-25")])
        self.assertEqual(m["conf"], "高")
        self.assertLess(abs(m["px"] - 1647.82) / 1647.82, 0.015)
        self.assertNotIn("8880", [a[0] for a in co["8299"]])  # 單日超過上限，不會被選

    def test_daily_cap(self):
        self.assertEqual(T.daily_cap({"plan_shares": "2000000"}), 2000 / 3)
        self.assertEqual(T.daily_cap({"plan_shares": "300000"}), 200)  # 20 萬股以內不受 1/3 限制

    def test_price_mismatch_downgrades(self):
        brk, _ = T.build([p8299(avg="1300")], self.b, [], self.d, self.firm, TDS)
        self.assertNotIn("8299|2026-11-06", brk)  # 張數對、均價差太多（> 6%）就不列

    def test_same_firm_not_paired(self):
        firm = dict(self.firm, **{"538B": "1260"})  # 假設兩個分點同一家券商：法規最多 2 家，同家不算接力
        brk, _ = T.build([p8299()], self.b, [], self.d, firm, TDS)
        self.assertNotEqual(sorted(x[0] for x in brk.get("8299|2026-11-06", {}).get("m", [])), ["1260", "538B"])


class DailyTest(unittest.TestCase):
    def test_parse_and_summarize(self):
        page = ("<table><tr><td class='t3n0'>2026/10/06</td><td>469</td><td>30</td><td>499</td><td>439</td></tr>"
                "<tr><td>2026/10/05</td><td>1,729</td><td>64</td><td>1,793</td><td>1,665</td></tr>"
                "<tr><td>2026/10/02</td><td>3</td><td>73</td><td>76</td><td>-70</td></tr>"
                "<tr><td>2026/10/01</td><td>0</td><td>0</td><td>0</td><td>0</td></tr></table>")
        d = F.parse_daily(page)
        self.assertEqual(d[1], ("2026-10-05", 1729, 64))
        self.assertEqual(F.summarize(d), {"days": 3, "buy_days": 2, "sell_days": 1, "buy_net": 2104, "sell_net": 70,
                                          "buy": 2201, "sell": 167, "net": 2034})

    def test_day_jobs(self):
        p = [prog("2474", "2026-08-07", "2026-08-10", "2026-10-06", 10000000)]
        b = rows("2474", "2026-08-07", "in", "2026-08-10", "2026-10-06", [("A", "a", 5000, 10), ("B", "b", 500, 10)])
        j = F.day_jobs(p, b, {})
        self.assertEqual([r["bid"] for _, r in j], ["A"])  # B 買超不到實際張數 10%
        self.assertEqual(F.day_jobs(p, b, {("sii", "2474", "2026-08-07", "A"): "2026-10-06"}), [])


class JobsTest(unittest.TestCase):
    def test_jobs(self):
        p = [prog("2474", "2026-08-07", "2026-08-10", "2026-10-06", 10000000),
             prog("1111", "2026-08-01", "2026-08-03", "2026-10-02", 0),
             prog("2222", "2026-10-15", "2026-10-16", "2026-12-15", "", done="N")]
        have = {("sii", "2474", "2026-08-07", "in"): "2026-10-06"}
        j = [(x[0]["code"], x[1], x[2], x[3]) for x in F.jobs(p, have, "2026-10-19")]
        self.assertEqual(j, [("2222", "in", "2026-10-16", "2026-10-19"), ("2222", "pre", "2026-08-17", "2026-10-15"),
                             ("2474", "pre", "2026-06-11", "2026-08-09")])


if __name__ == "__main__":
    unittest.main()
