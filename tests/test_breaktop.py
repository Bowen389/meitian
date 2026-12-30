import unittest
from dataclasses import replace

from fore_signals import Bar
import breaktop as bt
import report


def bar(ref=1000, op=1000, hi=1020, lo=980, close=1000, amount=1e8):
    return Bar("样本", ref, op, hi, lo, close, 1000000, amount)


def start():
    return dict(ages={}, streaks={}, opening_plan=[],
                account=dict(cash=200000., positions={}))


def sample(n=6):
    prev = start()
    yesterday = {str(i): bar() for i in range(20)}
    for i in range(2):
        today = yesterday.copy()
        q = yesterday["0"].close
        up = q*11//10
        today["0"] = bar(q, up, up, up, up)
        prev = bt.screen(today, yesterday, prev, set(today))
        yesterday = today
    today = {str(i): bar(close=1010 if i<n else 990) for i in range(20)}
    today["0"] = bar(1210, 1300, 1331, 1200, 1280)
    return today, yesterday, prev


class BreakTopTests(unittest.TestCase):
    def test_gate_and_chain(self):
        for n, active in [(5, False), (6, True), (10, True), (11, False)]:
            q, old, prev = sample(n)
            screen = bt.screen(q, old, prev, set(q))
            self.assertEqual(screen["breadth"], n/20)
            self.assertEqual(bool(screen["candidates"]), active)
        q, old, prev = sample()
        for op, high, tag in [(1331,1331,"涨停开后炸板"), (1300,1331,"盘中触板回落"),
                              (1290,1300,"全天未触板")]:
            q["0"] = replace(q["0"], open=op, high=high)
            r, = bt.screen(q, old, prev, set(q))["candidates"]
            self.assertEqual((r["height"], r["min_fen"], r["max_fen"], r["kind"]),
                             (2, high+1, 1407, tag))
        q["0"] = replace(q["0"], ref=1211)
        self.assertFalse(bt.screen(q,old,prev,set(q))["candidates"])
        q["0"] = replace(q["0"], ref=1210, name="*ST风险")
        self.assertFalse(bt.screen(q,old,prev,set(q))["candidates"])

    def test_order_and_exit(self):
        q, old, prev = sample()
        signal = bt.screen(q, old, prev, set(q))
        seed = bt.advance(start(), "2026-12-24", q, signal)
        row, = seed["opening_plan"]
        seed["opening_plan"] = [dict(row, code=c) for c in "abcdefg"]
        good = bar(1280, 1332, 1400, 1332, 1350)
        quotes = dict(a=replace(good,open=1331), b=replace(good,open=1408),
                      c=replace(good,ref=1281), d=replace(good,name="ST风险"),
                      e=good, f=replace(good,open=1407), g=good)
        empty = dict(candidates=[])
        buy = bt.advance(seed,"2026-12-25",quotes,empty)
        self.assertEqual(buy,bt.advance(seed,"2026-12-25",quotes,empty))
        self.assertEqual(buy["buys"],["e","f"])
        self.assertEqual(buy["account"]["positions"]["e"]["shares"],1500)
        self.assertFalse(buy["exits"])
        late = bt.advance(buy,"2026-12-28",{"e":bar(1350,1215,1215,1215,1215)},empty)
        self.assertFalse(late["exits"])
        end = bt.advance(late,"2026-12-29",{"e":bar(1215,1230,1230,1230,1230)},empty)
        self.assertEqual(end["exits"][0]["code"],"e")
        self.assertAlmostEqual(end["exits"][0]["pnl"],1500*(12.30*.9992-13.32*1.0003))

    def test_daily_continuation(self):
        with self.assertRaises(ValueError):
            from sessions import calendar
            bt.scan(calendar(),"2026-12-30",None)
        seed = bt.scan(None,bt.START,None)
        self.assertEqual((seed["universe"],seed["rising"]),(3047,1715))
        self.assertEqual(seed["opening_plan"],[])
        self.assertEqual(seed["phase"],"环境关闭")
        q, old, prev = sample()
        signal = bt.screen(q, old, prev, set(q))
        state = bt.advance(start(), "2026-12-24", q, signal)
        view = dict(date=state["date"],next_session="2026-12-25",strategies={},issues=[],
                    opening_plan=[],watch_only=[],institution_error=True,breaktop=state,
                    swing=dict(error="待核验"))
        md = report.render(view)
        self.assertIn("13.32–14.07",md)
        self.assertLess(md.index("## 波段 V8"),md.index("## "+bt.NAME))
        self.assertLess(md.index("## "+bt.NAME),md.index("[交易规则]"))
        self.assertIn("共 **1 只**",md)

    def test_after_seed_and_repeated_scan(self):
        from unittest.mock import patch
        from sessions import calendar
        seed = bt.scan(None, bt.START, None)
        # Simulate 40% breadth with one newly broken two-board chain.
        codes = [f"60{i:04d}" for i in range(2500)]
        code = "600665"
        prior = {c:bar() for c in codes}
        prior[code] = bar(1000,1100,1100,1100,1100)
        today = {c:bar(close=1010 if i<1000 else 990) for i,c in enumerate(codes)}
        today[code] = bar(1100,1120,1150,1100,1130)
        # Fill out the artificial universe with mature codes.
        seed["ages"].update({c:60 for c in codes})
        with patch("market.bars",side_effect=lambda d:prior if d==bt.START else today), \
             patch("fore_feed.convert",side_effect=lambda q:q):
            out = bt.scan(calendar(), "2026-12-30", seed)
            self.assertEqual(out, bt.scan(calendar(), "2026-12-30", seed))
        self.assertEqual(out["phase"],"环境开启")
        self.assertEqual([p["code"] for p in out["opening_plan"]],[code])
        self.assertEqual(out["opening_plan"][0]["min_fen"],1151)
