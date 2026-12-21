import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import crosscheck  # noqa: E402
import closegap_site  # noqa: E402


def write(path, cols, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fp:
        w = csv.writer(fp)
        w.writerow(cols)
        w.writerows(rows)


PX = ["date", "market", "code", "name", "open", "high", "low", "close", "change", "volume", "value", "transactions"]
CH = ["date", "market", "code", "name", "f_net", "fd_net", "t_net", "d_net", "inst_net", "sbl_sell", "sbl_ret", "sbl_bal",
      "dt_vol", "dt_buy", "dt_sell"]
MG = ["date", "market", "code", "name", "fin_buy", "fin_sell", "fin_cash", "fin_prev", "fin_bal", "fin_limit",
      "sht_buy", "sht_sell", "sht_cash", "sht_prev", "sht_bal", "sht_limit", "offset", "note"]
DAYS = ["20261216", "20261217", "20261218"]


class CrossTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.d = self.root / "data"
        for d in DAYS:
            iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
            write(self.d / "2026" / f"{d}.csv", PX, [[iso, "TWSE", "2330", "台積電", 100, 101, 99, 100, 1, 5_000_000, 500_000_000, 1]])
            write(self.d / "chips" / "2026" / f"{d}.csv", CH,
                  [[iso, "TWSE", "2330", "台積電", 1000, 0, 2000, 3000, 6000, "", "", "", "", "", ""]])
            write(self.d / "margin" / "2026" / f"{d}.csv", MG,
                  [[iso, "TWSE", "2330", "台積電", 10, 5, 1, 100, 104, "", 0, 2, 0, 10, 12, "", "", ""]])

    def tearDown(self):
        self.tmp.cleanup()

    def lv(self, site=None):
        return {i["id"]: (i["level"], i["msg"]) for i in crosscheck.check(self.d, site, self.root)}

    def test_raw_ok(self):
        lv = self.lv()
        self.assertEqual(lv["x-inst-sum"][0], "ok")
        self.assertEqual(lv["x-margin-eq"][0], "ok")

    def test_raw_errors(self):
        write(self.d / "chips" / "2026" / "20261218.csv", CH,
              [["2026-12-18", "TWSE", "2330", "台積電", 9_000_000, 0, 2000, 3000, 6000, "", "", "", "", "", ""]])
        write(self.d / "margin" / "2026" / "20261218.csv", MG,
              [["2026-12-18", "TWSE", "2330", "台積電", 10, 5, 1, 100, 999, "", 0, 2, 0, 10, 12, "", "", ""]])
        lv = self.lv()
        self.assertEqual(lv["x-inst-sum"][0], "error")
        self.assertEqual(lv["x-inst-vol"][0], "warn")      # 外資 9,000 張 > 成交 5,000 張
        self.assertEqual(lv["x-margin-eq"][0], "error")

    def test_closegap_etf_one_day_only(self):
        # A 每天都有持股；B 漏了 12/17，12/18 才又公布（跨兩天的增減不能算在 12/18）
        write(self.d / "etf" / "etf_list.csv", ["etf", "name", "issuer", "issuer_name", "kind"],
              [["A", "甲", "x", "X", "passive"], ["B", "乙", "x", "X", "passive"]])
        hc = ["date", "etf", "code", "name", "shares", "weight"]
        for d, sh in zip(DAYS, (1000, 3000, 6000)):
            write(self.d / "etf" / "A" / f"{d}.csv", hc, [[d, "A", "2330", "台積電", sh, 50]])
        write(self.d / "etf" / "B" / "20261216.csv", hc, [["", "B", "2330", "台積電", 0, 50]])
        write(self.d / "etf" / "B" / "20261218.csv", hc, [["", "B", "2330", "台積電", 50000, 50]])
        flows, days = closegap_site.etf_flows(self.d, self.root, 3, DAYS)
        self.assertEqual(flows[("20261218", "2330")], 3000)   # 只有 A 的 3000，B 的 50000 是兩天份
        self.assertIn("20261218", days)
        exp = crosscheck.etf_one_day_flows(crosscheck.Ctx(self.d, None, self.root), DAYS)
        self.assertEqual(exp[("20261218", "2330")], 3000)

    def test_site_closegap_mismatch(self):
        write(self.d / "etf" / "etf_list.csv", ["etf", "name", "issuer", "issuer_name", "kind"], [["A", "甲", "x", "X", "passive"]])
        hc = ["date", "etf", "code", "name", "shares", "weight"]
        for d, sh in zip(DAYS, (1000, 3000, 6000)):
            write(self.d / "etf" / "A" / f"{d}.csv", hc, [[d, "A", "2330", "台積電", sh, 50]])
        site = self.root / "_site"
        (site / "data").mkdir(parents=True)
        cols = ["code", "name", "pre", "pre_t", "close", "gap", "auc", "auc_pct", "delay", "etf"]
        (site / "data" / "closegap.json").write_text(json.dumps({"days": ["20261218"], "cols": cols, "rows": {
            "20261218": [["2330", "台積電", 99, "13:24", 100, 1.0, 1, 1, 0, 5]]}}), encoding="utf-8")
        lv = self.lv(site)
        self.assertEqual(lv["x-site-closegap"][0], "error")   # 網頁 +5 張，一天期只有 +3 張
        self.assertIn("+3", lv["x-site-closegap"][1])


if __name__ == "__main__":
    unittest.main()
