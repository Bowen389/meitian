"""Read-only integration check. Never overwrite a published plan during a code push."""
import sys

import daily
import market
import engine
from opening_prices import price_band


def conditions(view):
    return sorted((r["code"],r["tag"],r["period"],round(r["net"],2),price_band(r["tag"],r))
                  for r in view["candidates"])


def check(cal, day, expected):
    raw = market.verified_snapshot(day)
    fresh, quotes = market.scan_market(day,cal,raw)
    if not quotes:
        raise RuntimeError("日线缺失")
    actual = conditions(fresh)
    print(day, "source rows",fresh["source_counts"],"quotes",len(quotes),"conditions",len(actual),
          "isolated",sorted(x["code"] for x in fresh["issues"]),flush=True)
    if actual != expected:
        print("重新获取的信号与原归档不同，请核对迟报或更正。原归档未改写。",flush=True)
        raise RuntimeError("候选、榜期净买或开盘区间有变动")
    return fresh


def main():
    from exchange_calendars import get_calendar
    cal = get_calendar("XSHG")
    saved = daily.read(daily.ROOT / "reports" / "latest.json")
    if not saved or saved.get("error"):
        sys.exit("缺少可核对的最新归档")
    day = saved["date"]
    fresh = check(cal,day,conditions(saved))
    if day == engine.ANCHOR:
        # An empty list alone cannot validate the opening-price calculation.
        if {r["code"] for r in fresh["rejected"]} != {r["code"] for r in saved["rejected"]}:
            raise RuntimeError("初始日过线但未入选的股票有变动")
        check(cal,"2026-12-17",[("002467","B",1,63752749.85,(723,744))])
    print("公开数据重扫与归档一致，未写入日报。")


if __name__=="__main__":
    main()
