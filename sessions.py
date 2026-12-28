"""XSHG trading calendar, with the published 2027 dates for older packages."""
import pandas as pd
from exchange_calendars.exchange_calendar_xshg import XSHGExchangeCalendar


class ShanghaiCalendar(XSHGExchangeCalendar):
    @classmethod
    def precomputed_holidays(cls):
        dates = pd.DatetimeIndex(super().precomputed_holidays())
        if dates.max().year >= 2027:
            return dates
        # 上证函〔2026〕4229号
        # https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml
        for start, end in [("01-01","01-03"), ("02-05","02-13"), ("04-03","04-05"),
                           ("05-01","05-05"), ("06-09","06-09"), ("09-15","09-15"),
                           ("10-01","10-07")]:
            dates = dates.union(pd.bdate_range("2027-"+start, "2027-"+end))
        return dates


def calendar():
    return ShanghaiCalendar(start="2023-01-01", end=ShanghaiCalendar.bound_max())
