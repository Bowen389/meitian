"""Load the full main board independently of institutional disclosures."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from engine import MAIN
from fore_signals import Bar, History
import fore_account
import market


def convert(rows):
    result = {}
    for code, q in rows.items():
        if not (code.startswith(MAIN) and len(code) == 6 and code.isdigit()):
            continue
        if q["volume"] <= 0 or q["amount"] <= 0 or q["open"] <= 0:
            continue
        ref, op, hi, lo, cl = (round(q[k]*100) for k in
                               ("prev_close", "open", "high", "low", "close"))
        if min(ref, lo) <= 0 or lo > min(op, cl) or hi < max(op, cl):
            raise ValueError("主板日线价格异常 " + code)
        result[code] = Bar(q["name"], ref, op, hi, lo, cl, int(q["volume"]), q["amount"])
    if len(result) < 2500:
        raise ValueError("全主板日线样本不足")
    return result


def session(cal, day, offset):
    return cal.session_offset(day, offset).date().isoformat()


def scan(cal, day, previous=None):
    # Warm up a complete 60-session median plus a buffer for trading suspensions.
    start = session(cal, day, -70)
    dates = [d.date().isoformat() for d in cal.sessions_in_range(start, day)]
    if len(dates) != 71 or dates[-1] != day:
        raise ValueError("首板交易日窗口异常")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(market.package, dates))
    history = History()
    for d in dates:
        quotes = convert(market.bars(d))
        history.push(d, quotes)

    @lru_cache(maxsize=12)
    def older(d):
        return convert(market.bars(d))

    def earlier(code, series, cutoff):
        # Prove that a valid print existed at least 250 calendar days ago.
        # New or suspended names without such evidence stay out of the plan.
        witness = cal.date_to_session(cutoff, direction="previous").date().isoformat()
        if not any(code in older(session(cal, witness, -n)) for n in range(6)):
            return []
        # Extend the price path only for names missing >10 sessions. These
        # older bars contribute to position/volume, never to the raw median.
        for n in range(1, 121):
            if len(series) >= 61:
                break
            old = older(session(cal, start, -n)).get(code)
            if old:
                series.insert(0, (-n, old))
        return series

    result = history.screen(earlier)
    if (previous and previous["date"] != dates[-2]) or result["market"]["universe"] < 2400:
        raise ValueError("首板账本或正常主板覆盖异常")
    return fore_account.attach(result, previous, quotes)
