import unittest
from unittest.mock import patch

import dragon
import report


class DragonWatch(unittest.TestCase):
    def setUp(self):
        self.days = [str(i) for i in range(70)]
        self.quotes = {}
        for i, d in enumerate(self.days):
            bars = self.quotes[d] = {}
            for n in range(1, 31):
                code = f"6{n:05d}"
                prev = self.quotes[str(i-1)][code]["close"] if i else 10
                up = (round(prev*100)*110+50)//100/100
                amount = 1e8
                op = high = low = close = prev
                if n <= 2 and 64+n <= i < 69:
                    op = high = low = close = up
                    amount = (12-n)*1e8
                if n <= 2 and i == 69:
                    low = close = 14 if n == 1 else 13.01
                    high = up if n == 1 else prev
                bars[code] = dict(name=code, open=op, high=high, low=low, close=close,
                                  prev_close=prev, volume=1e7, amount=amount)
        self.last = self.quotes[self.days[-1]]

    def scan(self):
        return dragon.scan_dragon(self.days[-1], self.days, self.quotes)

    def test_groups_ticks_and_appendix(self):
        result = self.scan()
        rows = result["rs"]["candidates"]
        self.assertEqual([(r["group"], r["min_fen"], r["max_fen"], r["touch"]) for r in rows],
                         [("R", 1400, 1434, True), ("S", 1334, 1366, False)])
        text = "\n".join(report.render_dragon({"dragon": result}, "次日"))
        self.assertLess(text.index("五大来源"), text.index("龙空龙附录"))
        for label in ["14.00–14.34", "13.34–13.66", "触板回落", "× 1.03", "× 1.01"]:
            self.assertIn(label, text)

    def test_prior_main_trigger_only(self):
        self.last["600001"]["open"] = 15.10
        self.assertEqual([r["code"] for r in self.scan()["rs"]["candidates"]], ["600002"])

    def test_exclusions_and_pending(self):
        self.last["600001"].update(close=13.18, low=13.18)
        for change in ({"name":"*ST样例"}, {"close":13.31}, {"volume":0}):
            with self.subTest(change=change):
                with patch.dict(self.last["600002"], change):
                    rs = self.scan()["rs"]
                    self.assertEqual(rs, {"status": "ok", "candidates": []})
                    self.assertIn("本次无符合", "".join(report.render_rs(rs, "次日")))
        self.days = self.days[-30:]
        self.assertEqual(self.scan()["rs"]["status"], "pending")

    def test_watch_failure_does_not_change_main(self):
        normal = self.scan()
        with self.assertLogs(level="ERROR"), patch.object(dragon, "_rs_watch", side_effect=ValueError):
            failed = self.scan()
        normal.pop("rs")
        rs = failed.pop("rs")
        self.assertEqual(failed, normal)
        text = "".join(report.render_rs(rs, "次日"))
        self.assertIn("待核验", text)
        self.assertNotIn("本次无符合", text)

    def test_retry_only_appends_to_matching_snapshot(self):
        import daily
        day = self.days[-1]
        saved = self.scan()
        expected = saved.pop("rs")
        view = dict(dragon=saved, retry_pending=True)
        with patch.object(daily.market, "load_window", return_value=(self.days, self.quotes)) as load:
            daily.retry_rs(None, day, view)
            daily.retry_rs(None, day, view)
            load.assert_called_once()
            self.assertEqual(view["dragon"], dict(saved, rs=expected))
            self.assertTrue(view["retry_pending"])
            self.assertNotIn("rs", saved)
            view["dragon"] = dict(saved, market_height=99)
            with self.assertLogs(level="WARNING"):
                daily.retry_rs(None, day, view)
            self.assertEqual(view["dragon"]["rs"]["status"], "pending")
            self.assertEqual(view["dragon"]["market_height"], 99)
