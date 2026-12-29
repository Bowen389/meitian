import unittest
from fore_signals import Bar
from rebound41 import advance, phase, route


class ReboundTests(unittest.TestCase):
    def test_phase(self):
        self.assertEqual(phase(.35,.20),"首次普跌")
        self.assertEqual(phase(.35,.19),"环境关闭")
        self.assertEqual(phase(.34,.19),"连续普跌")
        self.assertEqual(phase(.34,.35),"环境关闭")

    def test_no_double_relaxation(self):
        self.assertEqual(route("首次普跌",5,5,.06,.75),"原版")
        self.assertEqual(route("首次普跌",5,5,.05,.75),"乖离补位")
        self.assertEqual(route("首次普跌",4,5,.06,.75),"窗口补位")
        self.assertIsNone(route("首次普跌",4,5,.05,.75))
        self.assertIsNone(route("连续普跌",5,5,.12,1.99))
        self.assertEqual(route("连续普跌",4,5,.01,2),"窗口补位")

    def test_replay(self):
        empty = dict(candidates=[])
        plan = [dict(code=c,source="原版",min_fen=901,max_fen=1099) for c in "abcd"]
        prior = advance(None,0,{},dict(candidates=plan))
        def bar(price):
            return Bar("样本",1000,price,price,price,price,10000,100000000)
        quotes = {c:bar(1000) for c in "abcd"}
        quotes["a"] = bar(1100)
        first = advance(prior,1,quotes,empty)
        self.assertEqual(first["buys"],["b","c"])
        self.assertEqual(first,advance(prior,1,quotes,empty))
        second = advance(first,2,quotes,empty)
        self.assertFalse(second["exits"])
        third = advance(second,3,{"b":bar(900)},empty)
        self.assertFalse(third["exits"])
        self.assertEqual(len(advance(third,4,quotes,empty)["exits"]),2)
