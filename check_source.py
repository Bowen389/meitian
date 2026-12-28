"""Read-only integration check. Never overwrite a published plan during a code push."""
import sys

import daily
import market
import engine
import fore_feed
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


def check_fore(cal, saved):
    day = saved["date"]
    previous = None
    if day > engine.ANCHOR:
        prior = cal.previous_session(day).date().isoformat()
        previous = daily.read(daily.ROOT / "reports" / (prior+".json"))["fore"]
    latest = fore_feed.scan(cal, day, previous)
    expected = saved["fore"]

    def signature(item):
        env = item["market"]
        market_data = tuple(round(v, 7) if isinstance(v, float) else v for v in
                            [env[k] for k in ("universe", "touched", "sealed", "rate_prev",
                                              "down", "breadth", "ma20", "slope20", "quad")])
        plans = [(row["code"], row["price"], row["bands"]) for row in item["opening_plan"]]
        return market_data, item["first_boards"], plans, item["orders"], item["exits"], item["account"]

    print(day, "FORE C+N7", signature(latest)[:2], "plans", len(latest["opening_plan"]), flush=True)
    if signature(latest) != signature(expected):
        raise RuntimeError("首板环境、区间、委托或账户发生变动，请核验源数据")
    if day == engine.ANCHOR:
        # Positive fixture for the actual two-source split, not just an empty archive.
        evening = fore_feed.scan(cal, "2026-12-09")
        replay = fore_feed.scan(cal, "2026-12-10", evening)
        found = [(o["code"], o["source"], o["bid_fen"], o["size"], o["filled"])
                 for o in replay["orders"]]
        if found != [("000428", "C＋N7", 361, 2700, True)]:
            raise RuntimeError("历史双路重合样例不符")
        print("FORE C+N7", found, flush=True)


def main():
    cal = daily.calendar()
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
    check_fore(cal, saved)
    print("公开数据重扫与归档一致，未写入日报。")


if __name__=="__main__":
    main()
