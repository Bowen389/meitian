"""Unit tests for APEX-consolidated meitian upgrades:
  - 龙空龙 V10-Alpha (A6 strong-regime 6-board solo, D live turnover dragon, C2 ultra-high shouyin, vol_half_size)
  - lhb_extra: 10cm 38-N3 zero-sell, 20cm >=30M zero-sell, D1-1 single-day re-ignition watch
  - rebound41: trailing-10 closed-trade self-brake (brake10)
"""
from __future__ import annotations

import unittest

import dragon
import etf_e6
import lhb_extra
import numpy as np
import pandas as pd
import rebound41
import report
import w2s_combob
from fore_signals import Bar


class TestDragonV10Alpha(unittest.TestCase):
    def test_pillar_d_live_dragon_and_c2_ultra_high_shouyin(self):
        # 65 trading days, 25 background stocks + 1 locked 7-board yizi leader + 1 4-board live dragon
        # + 1 prev 7-board leader breaking flat on T -> C2 ultra-high shouyin!
        days = (
            [f"2026-01-{i:02d}" for i in range(1, 32)]
            + [f"2026-02-{i:02d}" for i in range(1, 29)]
            + [f"2026-03-{i:02d}" for i in range(1, 16)]
        )
        T = len(days)
        bg = [f"6001{i:02d}" for i in range(1, 26)]
        all_codes = bg + ["600010", "600011", "600012"]
        q_by_d = {}
        for ti, d in enumerate(days):
            day_q = {}
            for idx, c in enumerate(all_codes):
                pc = 10.0
                # Gentle upward drift on last 25 days so breadth20 >= 0.45
                cl = 10.0 + (0.05 if ti >= T - 20 else 0.0)
                op = hi = lo = cl
                vol = 1_000_000.0
                amt = (idx + 1) * 2e7
                if c == "600010":
                    # 7 consecutive yizi boards ending on T-1 -> H_mkt=7, locked yizi
                    if T - 7 <= ti <= T - 1:
                        op = hi = lo = cl = 11.0; amt = 2e8; vol = 1.8e7
                elif c == "600011":
                    # 4-board live turnover dragon ending on T-1 -> H_live=4 < H_mkt=7 -> Pillar D!
                    if T - 4 <= ti <= T - 1:
                        op = 10.3; lo = 10.1; hi = cl = 11.0; amt = 1.8e9; vol = 1.6e8
                elif c == "600012":
                    # 6-board leader ending at T-2, breaks non-DT on T-1 with huge turnover -> C2!
                    if T - 7 <= ti <= T - 2:
                        op = 10.2; lo = 10.1; hi = cl = 11.0; amt = 1.5e9; vol = 1.4e8
                    elif ti == T - 1:
                        op = 10.5; hi = 10.8; lo = 10.1; cl = 10.2; amt = 2.0e9; vol = 1.9e8
                day_q[c] = dict(
                    name=f"样本{c[-2:]}", open=op, high=hi, low=lo, close=cl,
                    prev_close=pc, volume=vol, amount=amt,
                )
            q_by_d[d] = day_q

        res = dragon.scan_dragon(days[-1], days, q_by_d, vol_threshold_yi=0.0)
        self.assertEqual(res["version"], "V10-Alpha+行业")
        self.assertEqual(res["market_height"], 7)
        self.assertEqual(res["live_height"], 4)
        by_code = {c["code"]: c for c in res["candidates"]}
        self.assertIn("600011", by_code)
        self.assertEqual(by_code["600011"]["module"], "D · 活口换手总龙")
        self.assertIn("600012", by_code)
        self.assertEqual(by_code["600012"]["module"], "C2 · 超高标首阴")
        self.assertEqual(by_code["600012"]["entry_kind"], "sy_hi")

        # Verify <7,000亿 shrink-volume guardrail keeps crown D (600011) and suppresses pro-cyclical C2 (600012)!
        res_shrink = dragon.scan_dragon(days[-1], days, q_by_d, vol_threshold_yi=7000.0)
        self.assertTrue(res_shrink["vol_half_size"])
        self.assertEqual([c["code"] for c in res_shrink["candidates"]], ["600011"])
        self.assertEqual([c["code"] for c in res_shrink["vol_suppressed"]], ["600012"])

    def test_strong_regime_a6_solo_and_exit_switch(self):
        # 75 days: last 10 days have H_mkt >= 5 (so h5_days20 >= 8) and breadth20 >= 0.45 -> strong_regime=True!
        # Today (T-1): solo 6-board leader 600020 -> triggers A6 · 强市6板独龙 with 强市续持 exit!
        days = (
            [f"2026-01-{i:02d}" for i in range(1, 32)]
            + [f"2026-02-{i:02d}" for i in range(1, 29)]
            + [f"2026-03-{i:02d}" for i in range(1, 16)]
        )
        T = len(days)
        bg = [f"6001{i:02d}" for i in range(1, 26)]
        all_codes = bg + ["600019", "600020"]
        q_by_d = {}
        for ti, d in enumerate(days):
            day_q = {}
            for idx, c in enumerate(all_codes):
                pc = 10.0
                cl = 10.0 + (0.2 if ti >= T - 10 else 0.0)
                op = hi = lo = cl
                vol = 1_000_000.0
                amt = (idx + 1) * 2e7
                if c == "600019":
                    # 10-day streak of 5+ boards earlier in window (ti = T-16..T-3) -> ensures h5_days20 >= 8
                    if T - 16 <= ti <= T - 3:
                        op = 10.3; lo = 10.1; hi = cl = 11.0; amt = 9e8; vol = 8e7
                elif c == "600020":
                    # Solo 6-board dragon ending at T-1 (ti = T-6..T-1)
                    if T - 6 <= ti <= T - 1:
                        op = 10.3; lo = 10.1; hi = cl = 11.0; amt = 1.8e9; vol = 1.6e8
                day_q[c] = dict(
                    name=f"样本{c[-2:]}", open=op, high=hi, low=lo, close=cl,
                    prev_close=pc, volume=vol, amount=amt,
                )
            q_by_d[d] = day_q

        res = dragon.scan_dragon(days[-1], days, q_by_d, vol_threshold_yi=0.0)
        self.assertTrue(res["strong_regime"])
        self.assertEqual(res["market_height"], 6)
        by_code = {c["code"]: c for c in res["candidates"]}
        self.assertIn("600020", by_code)
        self.assertIn("A6 · 强市6板独龙", by_code["600020"]["module"])
        self.assertIn("强市续持", by_code["600020"]["exit_rule"])


class TestLhbExtra(unittest.TestCase):
    def _mk_snap(self, day="2026-12-31"):
        def row(code, name, close, chg, amt, buy, sell, side_sell_inst=False):
            cm = dict(
                SECURITY_CODE=code, TRADE_DATE=day, TRADE_ID="10",
                CHANGE_TYPE="137001001", EXPLANATION="单日涨跌幅",
            )
            ov = dict(**cm, SECURITY_NAME_ABBR=name, CLOSE_PRICE=close, CHANGE_RATE=chg, ACCUM_AMOUNT=amt)
            b = dict(**cm, OPERATEDEPT_NAME="机构专用", BUY=buy, SELL=0, NET=buy)
            s = dict(**cm, OPERATEDEPT_NAME=("机构专用" if side_sell_inst else "营业部"), BUY=0, SELL=sell, NET=-sell)
            return ov, b, s

        # 1) 10cm clean zero-sell -> enters n3_38
        ov1, b1, s1 = row("600519", "测试主板甲", 20.0, 10.0, 8e8, 45_000_000, 10_000_000, False)
        # 2) 10cm with inst sell -> excluded from n3_38
        ov2, b2, s2 = row("000001", "有卖主板乙", 10.0, 10.0, 5e8, 60_000_000, 5_000_000, True)
        # 3) 20cm >=50M zero-sell -> enters inst_20cm
        ov3, b3, s3 = row("300750", "测试创业丙", 50.0, 20.0, 1.5e9, 55_000_000, 8_000_000, False)
        # 4) 20cm 40M (<50M threshold) zero-sell -> excluded from inst_20cm!
        ov4, b4, s4 = row("688001", "中额科创丁", 30.0, 15.0, 4e8, 40_000_000, 3_000_000, False)
        return dict(overview=[ov1, ov2, ov3, ov4], buy=[b1, b2, b3, b4], sell=[s1, s2, s3, s4])

    def test_n3_20cm_and_d1_1(self):
        day = "2026-12-31"
        snap = self._mk_snap(day)
        today_q = {
            "600519": dict(name="测试主板甲", open=19.0, high=20.0, low=18.8, close=20.0, prev_close=18.18, volume=4e7, amount=8e8),
            "000001": dict(name="有卖主板乙", open=9.5, high=10.0, low=9.5, close=10.0, prev_close=9.09, volume=5e7, amount=5e8),
            # Yesterday's S candidate dropped -1.5% today -> triggers D1-1!
            "002467": dict(name="再启动甲", open=10.0, high=10.1, low=9.8, close=9.85, prev_close=10.0, volume=1e7, amount=1e8),
            # Yesterday's S candidate dropped -4.5% today -> outside [-3%, 0%] -> excluded!
            "002468": dict(name="跌太多乙", open=10.0, high=10.0, low=9.5, close=9.55, prev_close=10.0, volume=1e7, amount=1e8),
            # Yesterday's Z candidate -> excluded (Z is 3-day, not D1-1)!
            "002469": dict(name="三日榜丙", open=10.0, high=10.0, low=9.8, close=9.90, prev_close=10.0, volume=1e7, amount=1e8),
        }
        broad_q = dict(today_q)
        broad_q["300750"] = dict(name="测试创业丙", open=45.0, high=50.0, low=44.0, close=50.0, prev_close=41.67, volume=3e7, amount=1.5e9)
        broad_q["688001"] = dict(name="小额科创丁", open=28.0, high=30.0, low=27.5, close=30.0, prev_close=26.09, volume=1.3e7, amount=4e8)

        prev_view = dict(
            date="2026-12-30",
            candidates=[
                dict(code="002467", name="再启动甲", tag="S", period=1, net=35_000_000),
                dict(code="002468", name="跌太多乙", tag="B", period=1, net=40_000_000),
                dict(code="002469", name="三日榜丙", tag="Z", period=3, net=50_000_000),
            ],
        )
        res = lhb_extra.scan(day, snap, today_q, broad_q, prev_view, current_view=None, hs300_above_ma20=True)
        self.assertEqual([x["code"] for x in res["n3_38"]], ["600519"])
        self.assertEqual(res["n3_38"][0]["n3_tag"], "N3单席零卖")
        self.assertEqual([x["code"] for x in res["inst_20cm"]], ["300750"])
        self.assertEqual((res["inst_20cm"][0]["min_fen"], res["inst_20cm"][0]["max_fen"]), (4750, 5999))
        self.assertEqual([x["code"] for x in res["d1_1"]], ["002467"])
        self.assertEqual((res["d1_1"][0]["min_fen"], res["d1_1"][0]["max_fen"]), (986, 1083))
        # Verify 3-day D1-1 -> D1-2 (watch only, no order!) -> D1-3 trigger chain (Z excluded)
        prev_d1 = dict(date="2026-12-31", candidates=[], lhb_extra=res)
        q_d2 = {"002467": dict(name="二六三", open=9.80, high=9.90, low=9.70, close=9.80, prev_close=9.85, volume=1e6, amount=1e7)}
        res_d2 = lhb_extra.scan("2027-01-04", {"overview": [], "buy": [], "sell": []}, q_d2, None, prev_d1, None, True)
        self.assertEqual(res_d2["d1_1"], [])
        self.assertEqual(res_d2["d1_3"], [])
        self.assertEqual([x["code"] for x in res_d2["d1_2_watch"]], ["002467"])

        prev_d2 = dict(date="2027-01-04", candidates=[], lhb_extra=res_d2)
        q_d3 = {"002467": dict(name="二六三", open=9.78, high=9.85, low=9.70, close=9.75, prev_close=9.80, volume=1e6, amount=1e7)}
        res_d3 = lhb_extra.scan("2027-01-05", {"overview": [], "buy": [], "sell": []}, q_d3, None, prev_d2, None, True)
        self.assertEqual([x["code"] for x in res_d3["d1_3"]], ["002467"])
        self.assertEqual(res_d3["d1_watch"], [])  # Age 3 finishes after T+4 open check

        md = "\n".join(lhb_extra.section(res, report.table, "2027-01-04"))
        self.assertIn("D1 机构延迟确认链", md)
        self.assertIn("38-N3 机构零卖出", md)
        self.assertIn("20cm · 机构零卖 ≥5,000万", md)
        self.assertIn("300750", md)


class TestRebound41Brake10(unittest.TestCase):
    def test_trailing_10_self_brake(self):
        # 10 negative trades -> SLEEP
        neg = [[f"2026-12-{i:02d}", -0.01] for i in range(1, 11)]
        st_sleep = rebound41.brake_status(neg)
        self.assertTrue(st_sleep["is_sleeping"])
        self.assertFalse(st_sleep["allow"])

        # 10 positive trades -> OPEN
        pos = [[f"2026-12-{i:02d}", 0.02] for i in range(1, 11)]
        st_open = rebound41.brake_status(pos)
        self.assertFalse(st_open["is_sleeping"])
        self.assertTrue(st_open["allow"])

        # Advance persists closed_rets and updates brake10
        prior = dict(
            date="2026-12-28",
            account=dict(cash=200000.0, positions={}, closed_rets=neg),
            opening_plan=[dict(code="600001", source="原版", min_fen=901, max_fen=1099)],
        )
        bar = lambda p: Bar("样本", 1000, p, p, p, p, 10000, 100000000)
        d1 = rebound41.advance(prior, "2026-12-29", {"600001": bar(1000)}, dict(candidates=[]))
        self.assertTrue(d1["brake10"]["is_sleeping"])
        self.assertEqual(d1["buys"], ["600001"])  # Virtual tracking continues while sleeping!


class TestEtfE6DualCore(unittest.TestCase):
    def test_plan_trend_shield_and_dual_merge(self):
        n = 130
        t = np.arange(n, dtype=float)
        data = {}
        for c in etf_e6.CODES:
            # Default: gentle downtrend so slow trend shield sets scale=0 -> routes to 511360!
            data[c] = 1.0 * np.exp(-0.0012 * t)
        # Strong uptrends in 1 winner per risk bucket + bond
        data["515880"] = 1.0 * np.exp(0.0030 * t)  # A_GROWTH winner (通信)
        data["512890"] = 1.0 * np.exp(0.0018 * t)  # A_VALUE winner (红利低波)
        data["513520"] = 1.0 * np.exp(0.0022 * t)  # GLOBAL winner (日经)
        data["159985"] = 1.0 * np.exp(0.0020 * t)  # COMMOD CTA winner (豆粕期货!)
        # Make 511260 flat-up above MA60 with small noise so vol60 is finite & low
        rng = np.random.default_rng(7)
        for k in ("515880", "512890", "513520", "159985"):
            data[k] = data[k] * (1.0 + rng.normal(0.0, 0.008, size=n))
        data["511260"] = 1.0 * np.exp(0.0003 * t) * (1.0 + rng.normal(0.0, 0.0015, size=n))
        data["511360"] = 1.0 * np.exp(0.00008 * t)
        df = pd.DataFrame(data)

        res = etf_e6.plan(df, held=set())
        tgt = res["target"]
        self.assertAlmostEqual(sum(tgt.values()), 1.0, places=4)
        self.assertEqual({b["code"] for b in res["buckets"]}, {"515880", "512890", "513520", "159985", "511260"})
        # Low-vol bond gets highest RP weight among the 5
        self.assertGreater(tgt["511260"], tgt["515880"])

        # Now crash ALL risk assets below MA60 & MA120 -> risk buckets scale=0 & cash shield absorbs!
        df_bear = df.copy()
        for k in ("515880", "512890", "513520", "159985"):
            df_bear.iloc[-1, df_bear.columns.get_loc(k)] = 0.5
        res_bear = etf_e6.plan(df_bear, held=set())
        for b in res_bear["buckets"]:
            if b["bucket"] != "BOND":
                self.assertEqual(b["scale"], 0.0)
                self.assertNotIn(b["code"], res_bear["target"])
        self.assertGreater(res_bear["cash_shield"], 0.05)
        self.assertIn(etf_e6.CASH, res_bear["target"])

        # Test paper ledger advance
        row = {k: [1.0, 1.0, 1.02, 1e8, etf_e6.UNIVERSE[k][0]] for k in etf_e6.CODES}
        cash, shares, fills = etf_e6.advance({"cash": 100000.0, "shares": {}, "pending": tgt}, row)
        self.assertTrue(len(shares) >= 4)
        self.assertTrue(len(fills) >= 4)
        self.assertGreaterEqual(cash, 0.0)

        # Test dual-core merge (50% V4 + 50% E6-A) sums overlapping 511260 cleanly
        v4_snap = {
            "due": True,
            "branch": "国内",
            "target": {"515880": 0.30, "511260": 0.70},
            "names": {"515880": "通信ETF", "511260": "十年国债"},
            "equity": 100000.0,
            "shares": {},
        }
        e6_snap = {
            "due": True,
            "target": {"515880": 0.10, "159985": 0.10, "511260": 0.60, "511360": 0.20},
            "names": {"515880": "通信", "159985": "豆粕ETF", "511260": "十年国债", "511360": "短融ETF"},
            "buckets": res["buckets"],
            "cash_shield": 0.20,
            "equity": 100000.0,
            "shares": {},
            "cash": 100000.0,
            "fills": [],
        }
        dual = etf_e6.merge_dual(v4_snap, e6_snap)
        self.assertTrue(dual["ok"] and dual["dual_active"])
        self.assertAlmostEqual(dual["merged"]["511260"], 0.65, places=3)  # 0.5*0.70 + 0.5*0.60
        self.assertAlmostEqual(dual["merged"]["515880"], 0.20, places=3)  # 0.5*0.30 + 0.5*0.10
        self.assertAlmostEqual(dual["merged"]["159985"], 0.05, places=3)  # 0.5*0.10
        self.assertAlmostEqual(dual["merged"]["511360"], 0.10, places=3)  # 0.5*0.20

        md = "\n".join(etf_e6.section(e6_snap, v4_snap, report.table, "2027-01-05"))
        self.assertIn("APEX-ETF 双核融合", md)
        self.assertIn("豆粕ETF", md)
        self.assertIn("65.0%", md)


class TestW2SComboB(unittest.TestCase):
    def test_scan_t3_t1_t8_and_section(self):
        # Build 25 trading days with 3 targeted synthetic stocks + 20 panic limit-down stocks on last day
        days = [f"2026-11-{i:02d}" for i in range(1, 26)]
        frames = []
        for idx, d in enumerate(days):
            rows = []
            # 1) 000001: T3 连板基因 (2 ZT in last 5 days, today breaks non-ZT with amt 15亿)
            pc = 10.0
            o, h, l, c, vol, amt = 10.0, 10.1, 9.9, 10.0, 1e7, 1e8
            if idx in (22, 23):  # two limit-ups
                o, h, l, c, vol, amt = 10.5, 11.0, 10.4, 11.0, 5e7, 1.2e9
            elif idx == 24:  # breaks ZT, +2%, 15亿
                o, h, l, c, vol, amt = 10.8, 11.0, 10.1, 10.2, 6e7, 1.5e9
            rows.append(dict(date=d, code="000001", name="连板反包", open=o, high=h, low=l, close=c, prev_close=pc, volume=vol, amount=amt))

            # 2) 600002: T1 3连板爆量 (3 ZT ending today, today vol 2.5x prev, amt 12亿)
            o, h, l, c, vol, amt = 10.0, 10.1, 9.9, 10.0, 1e7, 1e8
            if idx in (22, 23):
                o, h, l, c, vol, amt = 10.6, 11.0, 10.5, 11.0, 4e7, 5e8
            elif idx == 24:
                o, h, l, c, vol, amt = 10.4, 11.0, 10.2, 11.0, 1e8, 1.2e9
            rows.append(dict(date=d, code="600002", name="三板爆量", open=o, high=h, low=l, close=c, prev_close=pc, volume=vol, amount=amt))

            # 3) 300003 (20cm): T8 恐慌高位大阴 (5d avg amt >=10亿, today -9% <= -7% on 20cm)
            o, h, l, c, vol, amt = 20.0, 20.2, 19.8, 20.0, 5e7, 1.2e9
            if idx == 24:
                o, h, l, c, vol, amt = 19.8, 19.9, 18.0, 18.2, 6e7, 1.4e9
            rows.append(dict(date=d, code="300003", name="趋势大阴", open=o, high=h, low=l, close=c, prev_close=20.0, volume=vol, amount=amt))

            # 4) 20 background stocks hitting limit-down on last day so mkt_dt == 20 (triggers panic_mkt!)
            for b in range(20):
                bc = f"6010{b:02d}"
                if idx == 24:
                    rows.append(dict(date=d, code=bc, name=f"跌停{b}", open=9.5, high=9.5, low=9.0, close=9.0, prev_close=10.0, volume=1e7, amount=1e8))
                else:
                    rows.append(dict(date=d, code=bc, name=f"跌停{b}", open=10.0, high=10.1, low=9.9, close=10.0, prev_close=10.0, volume=1e7, amount=1e8))
            frames.append(pd.DataFrame(rows))

        res = w2s_combob.scan_frames(days[-1], frames, sh_close=3400.0, sh_ma20=3350.0, sh_above_ma20=True)
        self.assertTrue(res["panic_mkt"])
        self.assertEqual(res["mkt_dt"], 20)
        modes = {(r["code"], r["mode"]) for r in res["watchlist"]}
        self.assertIn(("000001", "T3_反包转强"), modes)
        self.assertIn(("600002", "T1_高标爆量"), modes)
        self.assertIn(("300003", "T8_恐慌修复"), modes)

        md = "\n".join(w2s_combob.section(res, report.table, "2026-11-26"))
        self.assertIn("Combo B 弱转强", md)
        self.assertIn("000001", md)
        self.assertIn("300003", md)


if __name__ == "__main__":
    unittest.main()
