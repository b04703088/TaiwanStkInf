"""台股版交易 Skill（.claude/skills/tw-*）的純函式測試；不讀個人資料。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

SK = Path(__file__).resolve().parents[1] / ".claude" / "skills"
for p in ("tw-trading-navigator/lib", "tw-position-sizer/scripts", "tw-drawdown-breaker/scripts",
          "tw-trade-journal/scripts", "tw-market-regime/scripts"):
    sys.path.insert(0, str(SK / p))

import tw_drawdown as DD  # noqa: E402
import tw_journal as J  # noqa: E402
import tw_position_sizer as PS  # noqa: E402
import tw_regime as R  # noqa: E402


class TestSizer(unittest.TestCase):
    def test_tick(self):
        self.assertEqual(PS.tick_size(9.99), 0.01)
        self.assertEqual(PS.tick_size(10), 0.05)
        self.assertEqual(PS.tick_size(99.9), 0.1)
        self.assertEqual(PS.tick_size(499), 0.5)
        self.assertEqual(PS.tick_size(999), 1.0)
        self.assertEqual(PS.tick_size(2310), 5.0)
        self.assertEqual(PS.tick_size(60, etf=True), 0.05)
        self.assertEqual(PS.round_tick(2107), 2105.0)
        self.assertEqual(PS.limit_prices(100), (110.0, 90.0))
        self.assertEqual(PS.limit_prices(2310), (2540.0, 2080.0))

    def test_size_by_risk(self):
        r = PS.size_stock(1_000_000, 100, 95, risk_pct=1, max_pos_pct=100)
        # 每股風險 5 + 成本（約 0.14+0.14+0.29）
        self.assertEqual(r["binding_cap"], "風險預算")
        self.assertTrue(1700 < r["shares"] < 2000)
        self.assertLessEqual(r["risk_ntd"], 10_000)
        self.assertEqual(r["targets"]["2R"], 110.0)

    def test_caps_and_board_lot(self):
        r = PS.size_stock(1_000_000, 100, 99, risk_pct=1, max_pos_pct=20, odd_lot=False)
        self.assertEqual(r["binding_cap"], "單檔上限")
        self.assertEqual(r["shares"], 2000)
        r = PS.size_stock(1_000_000, 100, 90, liq_yi=0.05, max_liq_pct=1)
        self.assertEqual(r["binding_cap"], "流動性（近5日均成交值）")
        self.assertEqual(r["shares"], 500)

    def test_short_and_futures(self):
        r = PS.size_stock(1_000_000, 100, 105)
        self.assertEqual(r["direction"], "放空")
        self.assertEqual(r["targets"]["1R"], 95.0)
        f = PS.size_futures(1_000_000, "MTX", 100, risk_pct=1)
        self.assertEqual(f["lots"], 2)
        f = PS.size_futures(1_000_000, "TX", 100, risk_pct=1)
        self.assertEqual(f["lots"], 0)


class TestDrawdown(unittest.TestCase):
    def nav(self, pnls, flows=None):
        flows = flows or [0] * len(pnls)
        nav, rows = 1_000_000, []
        for i, (p, f) in enumerate(zip(pnls, flows)):
            nav += p + f
            rows.append({"date": pd.Timestamp("2026-03-02") + pd.offsets.BDay(i), "nav": nav, "pnl": p, "flow": f})
        return pd.DataFrame(rows)

    def test_daily_halt(self):
        d = DD.evaluate(self.nav([0, 1000, -30000]), DD.DEFAULTS)
        self.assertEqual(d["status"].iloc[-1], "HALTED")
        self.assertIn("單日", d["reason"].iloc[-1])

    def test_flows_not_counted(self):
        d = DD.evaluate(self.nav([0, 0, 0], flows=[0, -500_000, 0]), DD.DEFAULTS)
        self.assertEqual(d["status"].iloc[-1], "NORMAL")
        self.assertAlmostEqual(d["dd_peak"].iloc[-1], 0)

    def test_streak_caution(self):
        d = DD.evaluate(self.nav([-1000, -1000, -1000]), DD.DEFAULTS)
        self.assertEqual(d["status"].iloc[-1], "CAUTION")


class TestJournal(unittest.TestCase):
    def test_fifo_cathay(self):
        fills = [
            {"date": "2026-01-02", "name": "甲", "typ": "沖買", "sh": 2000, "px": 10, "amt": 20000, "fee": 10, "tax": 0},
            {"date": "2026-01-02", "name": "甲", "typ": "沖賣", "sh": 2000, "px": 11, "amt": 22000, "fee": 10, "tax": 33},
            {"date": "2026-01-05", "name": "乙", "typ": "資買", "sh": 1000, "px": 50, "amt": 50000, "fee": 20, "tax": 0},
            {"date": "2026-01-09", "name": "乙", "typ": "資賣", "sh": 1000, "px": 45, "amt": 45000, "fee": 20, "tax": 135},
            {"date": "2026-01-09", "name": "丙", "typ": "集賣", "sh": 1000, "px": 5, "amt": 5000, "fee": 1, "tax": 15},
        ]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sec.json"
            p.write_text(json.dumps(fills, ensure_ascii=False), encoding="utf-8")
            trades, left = J.import_cathay(p, {"甲": "1111", "乙": "2222"})
        self.assertEqual(len(trades), 2)
        self.assertEqual(trades[0]["pnl"], 22000 - 10 - 33 - 20010)
        self.assertEqual(trades[0]["kind"], "當沖")
        self.assertEqual(trades[1]["kind"], "融資")
        self.assertLess(trades[1]["pnl"], 0)
        self.assertTrue(any("年前持股" in x["book"] for x in left))

    def test_classify(self):
        r = {"side": "long", "entry": 100, "stop": 90, "exit": 104, "target": 130, "r_multiple": 0.4}
        self.assertIn("抱不住", J.classify(r, {"mfe_r": 2.5, "mae_r": -0.2}))
        r.update(exit=80, r_multiple=-2.0)
        self.assertIn("停損沒守", J.classify(r, {"mfe_r": 0.1, "mae_r": -2.0}))


class TestRegime(unittest.TestCase):
    def test_ceiling_and_rec(self):
        self.assertEqual(R.exposure_ceiling(80), 90)
        self.assertEqual(R.exposure_ceiling(50), 50)
        self.assertEqual(R.recommendation(25, None), "CASH_PRIORITY")
        self.assertEqual(R.recommendation(45, None), "REDUCE_ONLY")
        self.assertEqual(R.recommendation(60, None), "NEW_ENTRY_ALLOWED")


if __name__ == "__main__":
    unittest.main()
