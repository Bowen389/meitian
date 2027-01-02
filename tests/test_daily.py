import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import daily
import dragon
import engine
import fore_account
import market
from opening_prices import price_band
import report

D = engine.ANCHOR
N = "2026-12-28"
N2 = "2026-12-29"
CODE = "002467"


def bars(op=7.30,ref=7.45,low=7.20):
    return dict(name="测试股票",open=op,close=op,prev_close=ref,low=low,volume=1000)


def sample(net=30000000, period=1, name="测试股票", sold=True):
    common = dict(SECURITY_CODE=CODE,TRADE_DATE=D,TRADE_ID="10",
                  CHANGE_TYPE="137001001" if period==1 else "137016",EXPLANATION="样例")
    over = dict(**common,SECURITY_NAME_ABBR=name,CHANGE_RATE=10.04,CLOSE_PRICE=7.45,
                TURNOVERRATE=5,ACCUM_AMOUNT=3e9,BUY_SEAT_NEW="3",SELL_SEAT_NEW="3" if sold else "1")
    sale = 1e6 if sold else 0
    seat = dict(**common,BUY=net+sale,SELL=sale,NET=net,OPERATEDEPT_NAME="机构专用")
    other = dict(**common,BUY=1,SELL=2,NET=-1,OPERATEDEPT_NAME="营业部")
    return dict(overview=[over],buy=[seat],sell=[seat.copy() if sold else other])


def screen(snap=None):
    f = dict(name="测试股票", close=7.45, age=60, amount=2889469206.62,
             volume=400923993, hit=True, prev_hit=True, prev_close=6.77, ret5=.33)
    return engine.scan(D,snap or sample(),{CODE:f})


def build(data=None, state=None):
    raw = engine.attach(data or screen(),state or engine.initial_state())
    return report.prepare(raw,N)


class Calendar:
    days = [D,N,N2,"2026-12-30"]
    def date_to_session(self,d,direction):
        return dt.datetime.fromisoformat(max(x for x in self.days if x<=d))
    def next_session(self,d):
        return dt.datetime.fromisoformat(self.days[self.days.index(d)+1])
    def previous_session(self,d):
        return dt.datetime.fromisoformat(self.days[self.days.index(d)-1])


class Signals(unittest.TestCase):
    def test_threshold_and_same_seat_not_counted_twice(self):
        self.assertFalse(screen(sample(20_000_000))["candidates"])
        row, = screen()["candidates"]
        self.assertEqual(row["net"],30_000_000)
        self.assertEqual(row["tag"],"B")

    def test_trading_day_name_used(self):
        self.assertTrue(screen(sample(name="ST后改名"))["candidates"])

    def test_four_branches(self):
        self.assertEqual([r["tag"] for r in screen(sample(sold=False))["candidates"]],["S","B"])
        row, = screen(sample(period=3,sold=False))["candidates"]
        self.assertEqual((row["tag"],row["models"]),("Z",["interval"]))
        snap = sample(sold=False)
        snap["overview"][0]["CHANGE_RATE"] = 2.1
        f = dict(name="测试股票",close=7.45,age=6,amount=7501,volume=1000,
                 hit=False,prev_hit=False,prev_close=7.30,ret5=.1)
        r, = engine.scan(D,snap,{CODE:f})["candidates"]
        self.assertEqual(r["tag"],"W")

    def test_missing_side_quarantined(self):
        snap = sample()
        self.assertEqual(market.validate(D,snap),[])
        snap["sell"][0]["TRADE_ID"]="11"
        self.assertEqual(market.validate(D,snap)[0]["code"],CODE)
        snap["sell"].clear()
        with self.assertRaises(RuntimeError):
            market.validate(D,snap)

    def test_tick_sizes_and_vwap(self):
        r = dict(code=CODE,close=10,amount=9710.1,volume=1000)
        self.assertEqual(price_band("B",r),(972,999))
        self.assertEqual(price_band("B",r,8),(777,799))
        self.assertEqual(price_band("W",r),(970,999))
        self.assertEqual(price_band("S",r),(1000,1099))
        self.assertEqual(price_band("Z",r),(1000,1099))
        self.assertIsNone(price_band("B",dict(r,amount=10000)))

    def test_only_three_versions_and_shared_signal(self):
        view = build()
        self.assertEqual(list(view["strategies"]),["n5","guard","interval"])
        self.assertEqual(list(view["tracker"]["accounts"]),list(view["strategies"]))
        row, = view["opening_plan"]
        self.assertEqual(row["models"],list(view["strategies"]))
        md = report.render(view)
        self.assertIn("精选版、均衡版、高频版",md)
        self.assertIn("**7.23–7.44**",md)
        self.assertIn("+8.09%",md)
        self.assertIn("+4.54%",md)
        self.assertIn("| 高频版（148笔） | — | 正常筛选 |",md)

    def test_split_gate_and_zero(self):
        state = engine.initial_state()
        state["sample"] = [[D,.02]]*5+[[D,-.01]]*5
        r, = build(state=state)["opening_plan"]
        self.assertEqual(r["models"],["guard","interval"])
        self.assertEqual(r["resting"],["n5"])
        state["sample"] = [[D,0]]*10
        view = build(state=state)
        self.assertFalse(view["opening_plan"])
        self.assertEqual(len(view["watch_only"]),1)
        self.assertIn("仅跟踪",report.render(view))
        self.assertTrue(build(screen(sample(period=3,sold=False)),state)["opening_plan"])
        self.assertTrue(engine.enabled("n5","S",view["gates"]))

    def test_future_sample_fails_closed(self):
        state = engine.initial_state()
        state["sample"].append([N,1])
        with self.assertRaises(ValueError):
            build(state=state)


class Paper(unittest.TestCase):
    def test_no_refill_unfilled_reservation(self):
        acct = engine.initial_state()["accounts"]["guard"]
        codes = ["600001","600002","600003"]
        rows = [dict(code=c,close=10,name="样例",tag="S") for c in codes]
        q = {c:bars(10,10,10 if i==0 else 9.99) for i,c in enumerate(codes)}
        rec = engine.settle_model(acct,rows,N,q)
        self.assertEqual([x["filled"] for x in rec["orders"]],[False,True])
        self.assertEqual(list(acct["positions"]),[codes[1]])

    def test_monitor_runs_while_paused(self):
        state = engine.initial_state()
        state["sample"] = [[D,0]]*10
        view = build(state=state)
        state,rec = engine.advance(view,N,{CODE:bars()})
        self.assertIn(CODE,state["monitor"]["positions"])
        self.assertFalse(any(x["orders"] for x in rec.values()))
        prev = engine.attach(dict(date=N,candidates=[]),state,rec)
        state,_ = engine.advance(prev,N2,{CODE:bars(7.65,7.30)})
        self.assertTrue(engine.gate(state,10)["allow"])

    def test_no_same_day_exit_and_adjustment(self):
        view = build()
        state, rec = engine.advance(view,N,{CODE:bars()})
        self.assertFalse(rec["guard"]["exits"])
        self.assertEqual((state,rec),engine.advance(view,N,{CODE:bars()}))
        size = rec["guard"]["orders"][0]["size"]
        prev = engine.attach(dict(date=N,candidates=[]), state, rec)
        action = dict(SECURITY_CODE=CODE,EX_DIVIDEND_DATE=N2,NOTICE_DATE=N,PRETAX_BONUS_RMB=1.3)
        _,rec = engine.advance(prev,N2,{CODE:bars(7.25,7.17)},{CODE:action})
        self.assertAlmostEqual(rec["guard"]["exits"][0]["adjustment"],size*.104)


class Continuity(unittest.TestCase):
    def test_calendar_bounds(self):
        local = dt.datetime(2026,12,28,17,9,tzinfo=daily.TZ)
        self.assertEqual(daily.effective_day(Calendar(),local),D)
        self.assertEqual(daily.effective_day(Calendar(),local.replace(minute=10)),N)
        self.assertEqual(daily.effective_day(Calendar(),local.replace(day=27)),D)

    def test_backfill_then_rerun(self):
        def data(day,cal,snap):
            q = bars() if day==N else bars(7.50,7.30)
            return dict(date=day,candidates=[],issues=[]), {CODE:q}
        def fore(cal, day, previous):
            snap = daily.read(daily.ROOT / "reports" / (D+".json"))["fore"]
            return fore_account.attach(dict(snap, date=day), previous, {})
        def rebound(cal, day, previous):
            return daily.rebound41.advance(previous, day, {}, dict(
                candidates=[], previous_breadth=.38, breadth=.40,
                phase="环境关闭", universe=3000))
        with patch.object(daily.rebound41,"scan",side_effect=rebound), \
             tempfile.TemporaryDirectory() as tmp, patch.object(daily.fore_feed,"scan",side_effect=fore), \
             patch.object(market,"verified_snapshot",return_value={}), \
             patch.object(market,"scan_market",side_effect=data):
            root = Path(tmp)
            daily.publish(root,dict(build(), fore=fore(None,D,None)))
            first = daily.update(root,Calendar(),N2)
            self.assertTrue(daily.read(root/"reports"/(N+".json"))["recovered"])
            self.assertEqual(first["simulation"]["guard"]["exits"][0]["entry"],N)
            self.assertEqual(first["rebound41"]["account"]["equity"], 200000)
            self.assertEqual(first,daily.update(root,Calendar(),N2))
            daily.check(root,Calendar())

    def test_failed_session_is_not_an_empty_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daily.publish(root,build())
            daily.unresolved(root,D)
            self.assertIn("本次复核未完成",(root/"README.md").read_text())
            daily.unresolved(root,N)
            latest = daily.read(root/"reports"/"latest.json")
            self.assertIn("error",latest)
            self.assertNotIn("7.23–7.44",(root/"README.md").read_text())
            self.assertTrue(daily.read(root/"reports"/(D+".json"))["opening_plan"])

    def test_archived_zero_signal(self):
        seed = json.loads((daily.ROOT/"reports"/(D+".json")).read_text())
        self.assertEqual(seed["opening_plan"],[])
        self.assertEqual(list(seed["strategies"]),list(engine.MODELS))
        self.assertNotIn("FB_DUAL",report.render(seed))
        self.assertIn("dragon", seed)
        self.assertIn("龙空龙 V9.4-Pro+行业", report.render(seed))


class DragonV10(unittest.TestCase):
    def test_gap_price_bands(self):
        # Reference close 10.00 -> limits 9.00..11.00 (900..1100 fen)
        self.assertEqual(dragon.gap_price_band("000001", 10.0, "core"), (1025, 1070))
        self.assertEqual(dragon.gap_price_band("000001", 10.0, "ext"), (1025, 1049))
        self.assertEqual(dragon.gap_price_band("000001", 10.0, "sy"), (1030, 1069))
        self.assertEqual(dragon.gap_price_band("000001", 10.0, "sy_hi"), (1020, 1069))
        self.assertEqual(dragon.gap_price_band("000001", 10.0, "struct"), (901, 1098))

    def test_scan_and_render_dragon(self):
        # Synthetic 65-day market with 30 liquid stocks + 1 Kawei A+A2, 1 B sub-dragon, 1 B2 SW industry, 1 C Shouyin
        days = [f"2026-01-{i:02d}" for i in range(1, 32)] + [f"2026-02-{i:02d}" for i in range(1, 29)] + [f"2026-03-{i:02d}" for i in range(1, 7)]
        q_by_d = {}
        # 25 background stocks (code 600101..600125)
        bg_codes = [f"6001{i:02d}" for i in range(1, 26)]
        # Special codes:
        # 600001 (prev 4-board leader, breaks on last day without DT -> C Shouyin)
        # 600002 (new 4-board Kawei with 1 yizi -> A+A2)
        # 600003 (3-board highest turnover in H-1 -> B #1)
        # 600004 (3-board same SW industry X5001 as 600005 ZT -> B2 SW)
        # 600005 (1-board ZT in X5001)
        all_codes = bg_codes + ["600001", "600002", "600003", "600004", "600005"]
        T = len(days)
        for ti, d_s in enumerate(days):
            day_q = {}
            for idx, c in enumerate(all_codes):
                pc = 10.0
                op = hi = lo = cl = 10.0
                vol = 1_000_000.0
                amt = (idx + 1) * 2e7  # 0.2亿..6.0亿
                if c == "600001":
                    # 4 boards ending at T-2 (ti = T-5..T-2), then breaks flat on T-1 with huge turnover (P95)
                    if T - 5 <= ti <= T - 2:
                        op = lo = 10.2; hi = cl = 11.0; amt = 1.5e9; vol = 1.4e8
                    elif ti == T - 1:
                        op = 10.5; hi = 10.8; lo = 10.1; cl = 10.2; amt = 2.0e9; vol = 1.9e8
                elif c == "600002":
                    # 4-board Kawei ending at T-1 (ti = T-4..T-1), with 1 yizi at T-3
                    if ti == T - 3:
                        op = hi = lo = cl = 11.0; amt = 3e8; vol = 2.7e7
                    elif ti in (T - 4, T - 2, T - 1):
                        op = 10.3; lo = 10.1; hi = cl = 11.0; amt = 8e8; vol = 7.5e7
                elif c == "600003":
                    # 3-board H-1 capacity king #1 ending at T-1
                    if T - 3 <= ti <= T - 1:
                        op = 10.2; lo = 10.0; hi = cl = 11.0; amt = 1.8e9; vol = 1.7e8
                elif c == "600004":
                    # 3-board H-1 SW industry leader (X5001)
                    if T - 3 <= ti <= T - 1:
                        op = 10.2; lo = 10.0; hi = cl = 11.0; amt = 1.2e9; vol = 1.1e8
                elif c == "600005":
                    # 1-board ZT on T-1 in same SW industry X5001
                    if ti == T - 1:
                        op = 10.1; lo = 10.0; hi = cl = 11.0; amt = 4e8; vol = 3.7e7
                day_q[c] = dict(name=f"样本{c[-2:]}", open=op, high=hi, low=lo, close=cl,
                                prev_close=pc, volume=vol, amount=amt)
            q_by_d[d_s] = day_q

        with tempfile.TemporaryDirectory() as tmp:
            sw_p = Path(tmp) / "sw.csv"
            sw_p.write_text("code,sw_code,sw_name\n600004,X5001,测试银行\n600005,X5001,测试银行\n", encoding="utf-8")
            res = dragon.scan_dragon(days[-1], days, q_by_d, sw_path=sw_p, vol_threshold_yi=0.0)
        by_code = {c["code"]: c for c in res["candidates"]}
        self.assertEqual(res["market_height"], 4)
        self.assertIn("600002", by_code)
        self.assertTrue(by_code["600002"]["has_struct"])
        self.assertEqual(by_code["600002"]["struct_limit_fen"], 1209)
        self.assertIn("600003", by_code)
        self.assertEqual(by_code["600003"]["module"], "B · 次高容量王 #1")
        self.assertIn("600001", by_code)
        self.assertEqual(by_code["600001"]["module"], "C · 首阴弱转强")
        self.assertEqual(by_code["600001"]["boards"], 4)

        view = build()
        view["dragon"] = res
        md = report.render(view)
        self.assertIn("龙空龙 V10-Alpha+行业", md)
        self.assertIn("盘后可挂 **12.09**", md)
        self.assertIn("B · 次高容量王 #1", md)
        self.assertIn("C · 首阴弱转强", md)
        self.assertFalse(res["vol_half_size"])
