import unittest
import pullback as pb
import report


class PullbackTest(unittest.TestCase):
    def setUp(self):
        self.state = pb.scan(None,pb.START,None)
        self.assertEqual(self.state['orders'],[])
        self.state['orders'] = [dict(code='600000',name='模拟',close=1000,trig=1030,ceiling=1040,hold=2)]

    def step(self,day,o=1000,h=1050,c=1040):
        self.state = pb.advance(self.state,dict(date=day,rows=[]),{
            '600000':dict(pc=1000,o=o,h=h,c=c,bad=False)})
        return self.state['account']['positions']

    def test_skip_gap(self):
        self.assertFalse(self.step('2026-12-30',o=1041))

    def test_no_touch(self):
        self.assertFalse(self.step('2026-12-30',h=1029,c=1020))

    def test_hold_and_delay(self):
        self.assertEqual(self.step('2026-12-30')[0]['price'],1030)
        self.assertEqual(self.step('2026-12-31')[0]['left'],1)
        self.assertEqual(self.step('2027-01-04',c=900)[0]['left'],0)
        self.assertFalse(self.step('2027-01-05'))
        self.assertEqual(len(self.state['sold']),1)

    def test_tables(self):
        state=pb.scan(None,pb.START,None)
        text=' '.join(pb.section(state,report.table,'2026-12-30'))
        self.assertIn('+55.77%',text)
        self.assertIn('无新增委托',text)
        self.assertIn('跳过',text)
