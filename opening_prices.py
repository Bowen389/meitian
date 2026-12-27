"""Convert each strategy's opening predicate to an inclusive range of legal ticks."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

def dec(x):
    return Decimal(str(x))

def cents(price, mode=ROUND_HALF_UP):
    return int((dec(price) * 100).to_integral_value(rounding=mode))

def board_limits(code, ref):
    width = 10
    return (cents(dec(ref)*(100-width)/100), cents(dec(ref)*(100+width)/100))

def price_band(route, row, ref=None):
    """Return (low, high) as integer cents; ref may change on an ex-right date."""
    close = dec(row["close"])
    ref = close if ref is None else dec(ref)
    if not ref.is_finite() or ref <= 0 or not close.is_finite() or close <= 0:
        raise ValueError("无有效收盘价")
    down, up = board_limits(row["code"], ref)
    lo, hi = down + 1, up - 1
    if route in ("S", "Z"):
        lo = max(lo, cents(ref, ROUND_CEILING))
    elif route in ("B", "W"):
        lo = max(lo, cents(ref * dec(".97"), ROUND_CEILING))
        hi = min(hi, cents(ref, ROUND_CEILING)-1)
        if route == "B":
            # Never round the VWAP to 2 places before testing the lower bound.
            lo = max(lo, cents(ref * dec(row["amount"]) / (close * dec(row["volume"])), ROUND_CEILING))
    else:
        raise ValueError("未知分支 " + route)
    return (lo, hi) if lo <= hi else None
