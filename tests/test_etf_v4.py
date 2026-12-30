import unittest
from unittest.mock import patch
from sessions import calendar
import etf_v4 as e

class ETFTest(unittest.TestCase):
    def test_window_and_retry(self):
        cal=calendar()
        def mock(day):
            i=cal.sessions_distance('2026-08-03',day)
            return {k:[1,1,1.0001+((j+i)%21)*.00001,1e8+j,k]
                    for j,k in enumerate([*e.POOL,e.INDEX])}
        with patch.object(e,'bars',side_effect=mock):
            a=e.scan(cal,e.START,None)
            self.assertTrue(a['due'])
            self.assertEqual(a['branch'],'国内')
            self.assertAlmostEqual(sum(a['target'].values()),1)
            for i in range(1,6):
                day=cal.session_offset(e.START,i).date().isoformat()
                b=e.scan(cal,day,a)
                self.assertEqual(b,e.scan(cal,day,a))
                self.assertEqual(b['due'],i==5)
                self.assertGreaterEqual(b['cash'],0)
                self.assertTrue(b['shares'])
                a=b

    def test_archived_open(self):
        weights={'512690':.0825448753,'515030':.0569510346,'511010':.8605040901}
        row={k:[v,v] for k,v in zip(weights,[2.699,1.71,121.128])}
        cash,q,_=e.advance(dict(shares={},cash=100000,pending=weights),row)
        self.assertEqual(q,{'512690':3000,'515030':3300,'511010':700})
        self.assertGreaterEqual(cash,0)
