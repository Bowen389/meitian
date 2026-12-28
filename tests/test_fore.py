import unittest
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

import daily
import fore_account as account
import fore_feed
import fore_signals as signal
from fore_signals import Bar
import report
from sessions import calendar


D = "2026-12-25"
NEXT = "2026-12-28"
ENV = dict(rate=30, rate_prev=22, strong=False, down=2, breadth=54)
STOCK = dict(code="000428", name="华天酒店", price=375, position=35.34, vr5=3.0969,
             amount=281763715, prior_close=341, median60=357.5)


def candidate(code, c=True, n=True, extra=False, amount=1e8, price=1000):
    r = dict(STOCK, code=code, C=c, N7=n, C_more=extra, amount=amount, price=price)
    return dict(r, bands=signal.bands(r))


def bar(op=960, low=950, close=960, ref=1000):
    return Bar("样例", ref, op, max(op, close), low, close, 2000, 3e8)


def archive():
    return daily.read(daily.ROOT/"reports"/(D+".json"))


def prior(rows):
    return dict(date=D, account=account.initial(), opening_plan=rows)


class Evening(unittest.TestCase):
    def test_boundaries_and_independent_gates(self):
        choose = signal.routes
        for values in (dict(rate=40), dict(rate=None)):
            self.assertIsNone(choose(STOCK, dict(ENV, **values)))
        for values in (dict(position=40), dict(amount=99_999_999)):
            self.assertIsNone(choose(dict(STOCK, **values), ENV))
        self.assertTrue(choose(dict(STOCK, amount=1e8), ENV)["C"])
        weak = dict(STOCK, vr5=1.99)
        self.assertTrue(choose(weak, ENV)["N7"])
        self.assertFalse(choose(weak, dict(ENV, breadth=55))["N7"])
        self.assertTrue(choose(dict(weak, vr5=2), dict(ENV, breadth=55))["N7"])
        for changes in (dict(strong=True), dict(down=3)):
            res = choose(STOCK, dict(ENV, **changes))
            self.assertTrue(res["C"])
            self.assertFalse(res["N7"])
        self.assertFalse(choose(dict(STOCK, prior_close=357.5), ENV)["N7"])
        self.assertFalse(choose(weak, dict(ENV, rate_prev=20))["C"])
        self.assertTrue(choose(dict(weak, vr5=2.5), dict(ENV, rate_prev=20))["C"])
        self.assertTrue(choose(weak, dict(ENV, rate_prev=40))["C_more"])

    def test_environment_and_exclusions(self):
        a = bar(998)
        rows = [replace(a, high=1100, close=1100), replace(a, high=1100),
                replace(a, close=1000), replace(a, low=900, close=900)]
        stats = signal.market_day(rows)
        self.assertEqual([stats[k] for k in ("rate","breadth","down")], [50,25,25])
        for name in ("*ST样例", "S佳通", "退市样例", "C新股", "N新股"):
            self.assertFalse(replace(a, name=name).normal())
        for change, breadth, want in [(1,55,"Q1"),(1,54,"Q2"),(-1,55,"Q3"),(-1,54,"Q4")]:
            env = signal.environment([dict(stats, change=change, breadth=breadth)]*25)
            self.assertEqual(env["quad"], want)

    def test_median_and_rights_adjustment(self):
        # One missing session in the calendar median. The earlier high is halved.
        old = replace(bar(1000,900,1000), high=1400)
        hist = [(i,old) for i in range(61) if i!=30]
        hist.append((61,bar(510,500,550,500)))
        row = signal.features("000001", hist, 1)
        self.assertEqual(row["observations"],59)
        self.assertEqual(row["median60"],1000)
        self.assertEqual(row["position"],40)
        self.assertEqual(row["vr5"],1)

    def test_cold_scan_rejects_incomplete_universe(self):
        with self.assertRaises(ValueError):
            fore_feed.convert({})

    def test_closed_gate_and_no_institution_dependency(self):
        s = archive()
        self.assertEqual(len(s["strategies"]),3)
        group = s["fore"]
        self.assertEqual(group["account"],account.initial())
        self.assertEqual(group["market"]["failed"],18)
        self.assertEqual(group["opening_plan"],[])
        self.assertIn("43.90%",report.render(s))


class Opening(unittest.TestCase):
    def test_ticks_split_before_and_after_repair(self):
        r = candidate("000428",price=375)
        self.assertEqual([(b["source"],b["min_fen"],b["max_fen"]) for b in r["bands"]],
                         [("C＋N7",357,363),("N7",349,356)])
        for c,n,extra in [(True,False,False),(True,True,True),(False,True,False)]:
            for p in range(100,1500,11):
                row = candidate("600001",c,n,extra,price=p)
                for op in range(92*p//100, 99*p//100+1):
                    qualified = (c and 95*p <= op*100 < (98 if extra else 97)*p
                                 or n and 93*p <= op*100 < 97*p)
                    matches = sum(t["min_fen"]<=op<=t["max_fen"] for t in row["bands"])
                    self.assertEqual(matches, int(qualified))

    def test_priority_and_opening_only(self):
        codes = [f"60000{i}" for i in range(1,6)]
        plan = [candidate(c, extra=True, amount=1e8*(i+1)) for i,c in enumerate(codes)]
        prices = [930,949,970,960,955]
        quotes = {c:bar(op,op-1,op) for c,op in zip(codes,prices)}
        orders = account.auction(plan,account.initial(),quotes)
        self.assertEqual([o["code"] for o in orders],codes[3:][::-1])
        # C extension wins over N7 even with a deeper opening gap.
        orders = account.auction(plan[:3],account.initial(),quotes)
        self.assertEqual([o["tier"] for o in orders],[2,3])
        self.assertEqual(orders[-1]["code"],codes[0])
        altered = {c:replace(q,low=900,high=1100,close=1100,volume=1)
                   for c,q in quotes.items()}
        self.assertEqual(orders,account.auction(plan[:3],account.initial(),altered))
        self.assertFalse(account.auction(plan,account.initial(),
                        {c:replace(q,ref=999) for c,q in quotes.items()}))

    def test_unfilled_reservation_and_no_refill(self):
        plan = [candidate(c) for c in ("600001","600002","600003")]
        quotes = {r["code"]:bar() for r in plan}
        quotes["600001"] = bar(low=960)
        old = prior(plan)
        acct, orders, exits = account.settle(old,NEXT,quotes)
        self.assertEqual([o["filled"] for o in orders],[False,True])
        self.assertEqual(list(acct["positions"]),["600002"])
        self.assertEqual(len(exits),0)
        self.assertEqual(old["account"],account.initial())

    def test_dedup_real_price_and_postponed_exit(self):
        old = prior([candidate("000428",price=375)])
        buy = {"000428":bar(361,355,366,375)}
        acct, orders, exits = account.settle(old,NEXT,buy)
        self.assertEqual(len(orders),1)
        self.assertEqual((orders[0]["source"],orders[0]["size"]),("C＋N7",2700))
        self.assertAlmostEqual(orders[0]["reserved"],9752.09747)
        self.assertFalse(exits)
        for d,quotes in [("2026-12-29",{}),("2026-12-30",{"000428":bar(361,329,329,366)})]:
            acct, _, exits = account.settle(dict(account=acct,opening_plan=[]),d,quotes)
            self.assertFalse(exits)
        acct, _, exits = account.settle(dict(account=acct,opening_plan=[]),"2026-12-31",
                                        {"000428":bar(330,320,333,329)})
        self.assertEqual(exits[0]["delay"],2)
        self.assertAlmostEqual(acct["cash"],30000+exits[0]["profit"])

    def test_budget_and_position_limits(self):
        plan = [candidate(c) for c in ("600001","600002","600003")]
        quotes = {r["code"]:bar() for r in plan}
        acct = dict(account.initial(),positions={"600001":{}, "600004":{}})
        orders = account.auction(plan,acct,quotes)
        self.assertEqual([o["code"] for o in orders],["600002"])
        self.assertEqual(account.size(9995,10000),0)
        self.assertEqual(account.size(9994,10000),100)
        self.assertEqual(account.auction(plan, dict(acct,cash=959),quotes),[])


class Integration(unittest.TestCase):
    def test_2027_boundaries(self):
        cal = calendar()
        for d, expected in [("2026-12-31","2027-01-04"),("2027-02-04","2027-02-15"),
                            ("2027-09-30","2027-10-08")]:
            self.assertEqual(daily.next_day(cal,d),expected)

    def test_isolation_and_same_day_retry(self):
        saved = archive()
        foreground = deepcopy(saved["fore"])
        foreground["market"].update(ENV)
        foreground["candidates"] = [candidate("000428",price=375)]
        with patch.object(daily.market,"load_window",return_value=([],{})), \
             patch.object(daily.dragon,"scan_dragon",return_value=saved["dragon"]), \
             patch.object(daily,"scan_day",side_effect=RuntimeError), \
             patch.object(fore_feed,"scan",return_value=foreground), self.assertLogs(level="ERROR"):
            view = daily.combined(calendar(),D,None,None)
            self.assertTrue(view["institution_error"])
            report_text = report.render(view)
            self.assertEqual(view["dragon"], saved["dragon"])
            self.assertIn("龙空龙 V9.4-Pro+行业", report_text)
            self.assertIn("3.49–3.56", report_text)
            self.assertIn("3.57–3.63", report_text)
            self.assertNotIn("三版在已核验范围内均无预选",report_text)
        with patch.object(daily,"scan_day",side_effect=lambda *a:deepcopy(saved)), \
             patch.object(fore_feed,"scan",side_effect=RuntimeError), self.assertLogs(level="ERROR"):
            partial = daily.combined(calendar(),D,None,None)
            self.assertIn("待核验",report.render(partial))
            self.assertFalse(daily.complete(partial))
            retry = daily.combined(calendar(),D,None,saved)
            self.assertTrue(retry["fore"]["retry_pending"])
            self.assertTrue(daily.complete(retry))
            self.assertEqual(retry["fore"]["account"],saved["fore"]["account"])
