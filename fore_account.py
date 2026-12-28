"""Independent paper account. The auction queue is frozen before testing daily lows."""
from copy import deepcopy
from fore_signals import bands

NAME = "FORE C＋N7"
CASH = 30_000.
BUDGET = 10_000.
SLOTS = 3
DAILY = 2


def fees(value, sell=False):
    return max(5., value*.0003) + value*(.00051 if sell else .00001)


def size(price_fen, budget):
    qty = int(budget/price_fen + 1e-9)*100
    value = price_fen*qty/100
    if qty > 0 and value + fees(value) > budget + 1e-8:
        qty -= 100
    return qty


def initial():
    return dict(cash=CASH, positions={}, equity=CASH)


def prepare(scan):
    account = scan["account"]
    held = account["positions"]
    limit = min(DAILY, SLOTS-len(held))
    plan, watch = [], []
    for item in scan["candidates"]:
        reason, tiers = "", bands(item)
        if item["code"] in held:
            reason = "同股在仓"
        elif limit <= 0:
            reason = "已满仓"
        elif not tiers:
            reason = "无有效报价"
        else:
            budget = min(BUDGET, account["cash"])
            ceiling = int(budget)
            while ceiling > 0 and not size(ceiling, budget):
                ceiling -= 1
            tiers = [dict(t, max_fen=min(t["max_fen"], ceiling)) for t in tiers
                     if t["min_fen"] <= ceiling]
            if not tiers:
                reason = "不足一手"
        row = dict(item, bands=tiers, notes=reason)
        (watch if reason else plan).append(row)
    env = scan["market"]
    if env["rate"] is None:
        state = "无触板样本"
    elif env["rate"] >= 40:
        state = "炸板率 ≥40%，暂停"
    elif env["strong"] or env["down"] >= 3:
        state = "只筛 C"
    else:
        state = "C 优先，N7 补位"
    if env["rate"] is None or env["rate"] >= 40:
        limit = 0
    scan.update(opening_plan=plan, watch_only=watch, state=state, capacity=limit)
    return scan


def auction(plan, account, quotes):
    """Opening price, reference price, risk status and limits only. No late replacement."""
    eligible = []
    for row in plan:
        code = row["code"]
        q = quotes.get(code)
        if (not q or not q.allowed() or q.ref != row["price"]
                or not q.down < q.open < q.up or q.open > 19000):
            continue
        for b in row["bands"]:
            if b["min_fen"] <= q.open <= b["max_fen"]:
                gap = round(100*(q.open/q.ref-1), 9)
                order_by = gap if b["tier"] == 3 else -row["amount"]
                eligible.append((b["tier"], order_by, code, b["source"], gap))
                break
    reserve, held, orders = account["cash"], set(account["positions"]), []
    for tier, _, code, source, gap in sorted(eligible):
        if len(held) >= SLOTS or len(orders) >= DAILY:
            break
        if code in held:
            continue
        q = quotes[code]
        qty = size(q.open, min(reserve, BUDGET))
        if qty <= 0:
            continue
        value = q.open*qty/100
        cost = value + fees(value)
        reserve -= cost
        held.add(code)
        orders.append(dict(code=code, name=q.name, source=source, tier=tier, gap=gap,
                           bid_fen=q.open, size=qty, reserved=cost))
    return orders


def settle(previous, day, quotes):
    account = deepcopy(previous["account"])
    book = account["positions"]
    exits = []
    orders = auction(previous["opening_plan"], account, quotes)
    for order in orders:
        code = order["code"]
        q = quotes[code]
        order["filled"] = q.low < order["bid_fen"]
        if order["filled"]:
            account["cash"] -= order["reserved"]
            book[code] = dict(name=q.name, entry=day, source=order["source"],
                              size=order["size"], cost=order["reserved"],
                              mark_fen=q.close, factor=1., delay=0)
    for code, pos in list(book.items()):
        if pos["entry"] == day:
            continue
        q = quotes.get(code)
        if not q:
            pos["delay"] += 1
            continue
        if pos["mark_fen"] != q.ref:
            pos["factor"] *= pos["mark_fen"]/q.ref
        pos["mark_fen"] = q.close
        if q.close <= q.down:
            pos["delay"] += 1
            continue
        value = q.close*pos["size"]/100*pos["factor"]
        net = value - fees(value, True)
        account["cash"] += net
        exits.append(dict(pos, code=code, exit=day, sell_fen=q.close,
                          profit=net-pos["cost"], net=net/pos["cost"]-1))
        del book[code]
    account["equity"] = account["cash"] + sum(
        p["mark_fen"]*p["size"]/100*p["factor"] for p in book.values())
    if account["cash"] < -1e-6 or len(book) > SLOTS:
        raise ValueError("首板账户资金或持仓超限")
    return account, orders, exits


def attach(scan, previous, quotes):
    if previous is None:
        account, orders, exits = initial(), [], []
    else:
        if previous["date"] >= scan["date"]:
            raise ValueError("首板账本日期倒序")
        account, orders, exits = settle(previous, scan["date"], quotes)
    return prepare(dict(scan, account=account, orders=orders, exits=exits))
