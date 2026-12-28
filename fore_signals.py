"""FORE C + N7. Point-in-time first boards and opening bands, prices in fen."""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, timedelta
from math import fsum
from statistics import median

from engine import MAIN, blocked_name


@dataclass(frozen=True, slots=True)
class Bar:
    name: str
    ref: int
    open: int
    high: int
    low: int
    close: int
    volume: int
    amount: float
    cap: int = 0
    floor: int = 0

    @property
    def up(self):
        return (11*self.ref + 5)//10

    @property
    def down(self):
        return self.floor or (9*self.ref + 5)//10

    def allowed(self):
        name = self.name.strip().upper().replace(" ", "")
        return bool(name and not blocked_name(name) and not name.startswith("S")
                    and self.cap in (0, self.up))

    def normal(self):
        return self.allowed() and self.high <= self.up and self.low >= self.down


def market_day(rows):
    n = len(rows)
    if not n:
        raise ValueError("主板正常样本为空")
    touched = sum(r.high == r.up for r in rows)
    sealed = sum(r.close == r.up for r in rows)
    failed = touched - sealed
    return dict(universe=n, touched=touched, sealed=sealed, failed=failed,
                rate=100*failed/touched if touched else None,
                breadth=100*sum(r.close > r.ref for r in rows)/n,
                down=100*sum(r.close <= r.down for r in rows)/n,
                change=100*fsum(r.close/r.ref-1 for r in rows)/n)


def environment(days):
    """Only ratios of index levels matter, so 25 daily returns suffice."""
    if len(days) != 25:
        raise ValueError("等权趋势需连续 25 个交易日")
    levels = []
    value = 1000.
    for s in days:
        value *= 1 + s["change"]/100
        levels.append(value)
    ma = fsum(levels[-20:])/20
    old = fsum(levels[:20])/20
    strong = levels[-1] > ma and ma > old
    today = days[-1]
    wide = today["breadth"] >= 55
    return dict(today, rate_prev=days[-2]["rate"], ma20=100*(levels[-1]/ma-1),
                slope20=100*(ma/old-1), strong=strong,
                quad=("Q1" if wide else "Q2") if strong else ("Q3" if wide else "Q4"))


def features(code, history, first_index):
    # History is ordered oldest to newest. T is the last observation.
    (_, today), (_, prior) = history[-1], history[-2]
    before = [r.close for i, r in history[:-1] if i >= first_index]
    factor, ref, hi, lo = 1., today.ref, today.high, today.low
    for _, r in reversed(history[-60:-1]):
        factor *= ref/r.close
        hi, lo = max(hi, r.high*factor), min(lo, r.low*factor)
        ref = r.ref
    return dict(code=code, name=today.name, price=today.close, amount=today.amount,
                position=100*(today.close-lo)/max(.001, hi-lo),
                vr5=5*today.volume/sum(r.volume for _, r in history[-6:-1]),
                prior_close=prior.close, median60=median(before), observations=len(before))


def routes(stock, env):
    rate, prev = env["rate"], env["rate_prev"]
    if (rate is None or rate >= 40 or stock["position"] >= 40
            or stock["amount"] < 100_000_000):
        return None
    repair = prev is not None and prev >= 40
    core = repair or stock["vr5"] >= 2.5 or (
        prev is not None and round(abs(rate-prev), 8) < 10)
    n7 = (stock["prior_close"] < stock["median60"] and env["down"] < 3
          and not env["strong"] and (env["breadth"] < 55 or stock["vr5"] >= 2))
    if core or n7:
        return dict(stock, C=core, C_more=repair, N7=n7)
    return None


def bands(row):
    """Split overlapping routes into disjoint executable ticks, inclusive at both ends."""
    p = row["price"]
    levels = []
    if row["C"]:
        levels.append((1, "C＋N7" if row["N7"] else "C", 95, 97))
        if row["C_more"]:
            levels.append((2, "C 扩展", 97, 98))
    if row["N7"]:
        levels.append((3, "N7", 93, 95 if row["C"] else 97))
    result = []
    for tier, source, start, end in levels:
        lo, hi = max((start*p+99)//100, (p*9+5)//10+1), min((end*p-1)//100, 19000)
        if lo <= hi:
            result.append(dict(tier=tier, source=source, min_fen=lo, max_fen=hi))
    return result


class History:
    """Each push consumes one complete session. No T+1 quotes enter the signal."""
    def __init__(self):
        self.stats = deque(maxlen=25)
        self.bars = defaultdict(lambda: deque(maxlen=61))
        self.first = {}
        self.normal = {}
        self.day = ""
        self.index = -1

    def push(self, day, quotes):
        if day <= self.day:
            raise ValueError("主板日线未按日期递增")
        self.index += 1
        self.day = day
        self.previous, self.normal = self.normal, {}
        for code, r in quotes.items():
            if len(code) != 6 or not code.startswith(MAIN):
                continue
            self.first.setdefault(code, day)
            series = self.bars[code]
            if len(series) >= 5 and r.normal():
                self.normal[code] = r
            series.append((self.index, r))
        self.stats.append(market_day(list(self.normal.values())) if self.index >= 5 else None)

    def screen(self, earlier=None):
        if self.index < 60:
            raise ValueError("缺少首板日之前的 60 个交易日")
        env = environment(list(self.stats))
        cutoff = (date.fromisoformat(self.day)-timedelta(days=250)).isoformat()
        candidates, short, boards = [], [], 0
        for code, r in sorted(self.normal.items()):
            prior = self.previous.get(code)
            if (r.close != r.up or r.open >= r.up or not prior or prior.close == prior.up):
                continue
            series = list(self.bars[code])
            if earlier and (self.first[code] > cutoff or len(series) < 61):
                # A cold start may only have a short window in memory.
                series = earlier(code, series, cutoff)
            elif self.first[code] > cutoff:
                continue
            if len(series) < 61:
                short.append(code)
                continue
            boards += 1
            item = routes(features(code, series, self.index-60), env)
            if item:
                candidates.append(item)
        candidates.sort(key=lambda s: (not s["C"], -s["amount"], s["code"]))
        return dict(date=self.day, market=env, first_boards=boards, insufficient=short,
                    candidates=candidates)
