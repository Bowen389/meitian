"""断板高开过顶 V1 环境版. Prices in fen, cash in yuan. Paper trades only."""
from copy import deepcopy
import json
from pathlib import Path

START = "2026-12-29"
NAME = "断板高开过顶 V1 环境版"
BUDGET = 20000
MAX_BUYS = 2


def eligible(q):
    return bool(q.name and "ST" not in q.name.upper() and "退" not in q.name)


def normal(q):
    return eligible(q) and q.high <= q.up and q.low >= q.down


def screen(quotes, yesterday, previous, mature):
    # The seed holds codes with >=60 bars at START. Only count younger/new
    # listings thereafter. Suspensions neither increment nor reset the count.
    ages = previous["ages"].copy()
    streaks, picks = {}, []
    rising = universe = 0
    for code, q in quotes.items():
        age = 60 if code in mature else ages.get(code, 0)
        if age < 60:
            ages[code] = age + 1
        if age < 59 or not normal(q):
            continue
        universe += 1
        rising += int(q.close > q.ref)
        old = yesterday.get(code)
        if age < 60 or not old or q.ref != old.close or not normal(old):
            continue
        # Require an unbroken chain back to a valid non-limit close.
        height = previous["streaks"].get(code, 0)
        if old.close == old.up and not height:
            continue
        if q.close == q.up:
            streaks[code] = height + 1
        elif height >= 2:
            kind = ("涨停开后炸板" if q.open == q.up else
                    "盘中触板回落" if q.high == q.up else "全天未触板")
            picks.append(dict(code=code, name=q.name, height=height, kind=kind,
                              amount=q.amount, close_fen=q.close, high_fen=q.high,
                              min_fen=q.high + 1, max_fen=(11*q.close+5)//10 - 1))
    if not universe:
        raise ValueError("V1 主板样本为空")
    active = 30*universe <= 100*rising < 55*universe
    picks.sort(key=lambda r: (-r["amount"], r["code"]))
    return dict(rising=rising, universe=universe, breadth=rising/universe,
                phase="环境开启" if active else "环境关闭",
                candidates=picks if active else [], ages=ages, streaks=streaks)


def advance(previous, day, quotes, signal):
    account = deepcopy(previous["account"])
    held = account["positions"]
    buys, exits = [], []
    # Check the actual opening print before using a slot. No intraday fallback.
    for row in previous["opening_plan"]:
        if len(buys) >= MAX_BUYS:
            break
        code = row["code"]
        q = quotes.get(code)
        if (code in held or not q or not eligible(q) or q.ref != row["close_fen"]
                or not row["high_fen"] < q.open < q.up):
            continue
        lots = BUDGET // q.open
        cost = lots * q.open * 1.0003
        if not lots or cost > account["cash"]:
            continue
        account["cash"] -= cost
        held[code] = dict(name=q.name, buy=day, shares=lots*100, open_fen=q.open,
                          cost=cost, value=lots*q.open)
        buys.append(code)
    for code, pos in list(held.items()):
        q = quotes.get(code)
        if not q:
            continue
        bought = pos["buy"] == day
        pos["value"] *= q.close / (q.open if bought else q.ref)
        if not bought and q.close > q.down:
            fee = .0013 if day < "2023-08-28" else .0008
            proceeds = pos["value"] * (1-fee)
            account["cash"] += proceeds
            exits.append(dict(code=code, name=pos["name"], buy=pos["buy"],
                              close_fen=q.close, pnl=proceeds-pos["cost"],
                              net=proceeds/pos["cost"]-1))
            del held[code]
    account["equity"] = account["cash"] + sum(p["value"] for p in held.values())
    # Preserve the full price signal separately from whole-lot affordability.
    plan = []
    for r in signal["candidates"]:
        ceiling = min(r["max_fen"], BUDGET)
        if r["code"] not in held and r["min_fen"] <= ceiling:
            plan.append(dict(r, max_fen=ceiling))
    return dict(date=day, account=account, buys=buys, exits=exits,
                opening_plan=plan, capacity=min(MAX_BUYS, len(plan)), **signal)


def scan(cal, day, previous):
    import market
    from fore_feed import convert
    seed = json.loads(Path(__file__).with_name("breaktop_seed.json").read_text(encoding="utf8"))
    if day == START:
        return seed["state"]
    prior = cal.previous_session(day).date().isoformat()
    if not previous or previous.get("date") != prior or not previous.get("account"):
        raise ValueError("断板 V1 前日账本缺失")
    quotes = convert(market.bars(day))
    signal = screen(quotes, convert(market.bars(prior)), previous, set(seed["mature"]))
    if signal["universe"] < 2400:
        raise ValueError("断板 V1 主板覆盖不足")
    return advance(previous, day, quotes, signal)


def section(v, table):
    if not v:
        return []
    lines = ["## " + NAME, ""]
    if v.get("error"):
        return lines + ["行情或前日账本待核验，暂不发布预选。", ""]
    if v.get("retry_pending"):
        lines += ["> 本次复核未完成，以下保留同日上次成功结果。", ""]
    lines += [f'**{v["phase"]}**　｜　主板上涨 {v["rising"]} / {v["universe"]}（{v["breadth"]:.2%}）'
              '　｜　广度 ≥30% 且 <55% 时开启。', ""]
    if v["opening_plan"]:
        lines += table(["顺位", "代码 / 名称", "断板前连板", "断板形态", "成交额（亿）",
                        "断板收盘", "断板最高", "次日开盘区间（元）"],
                       [[i, r["code"]+" "+r["name"], r["height"], r["kind"],
                         f'{r["amount"]/1e8:.2f}', f'{r["close_fen"]/100:.2f}',
                         f'{r["high_fen"]/100:.2f}',
                         f'**{r["min_fen"]/100:.2f}–{r["max_fen"]/100:.2f}**']
                        for i, r in enumerate(v["opening_plan"], 1)])
    else:
        lines += ["次日无新增预选。", ""]
    lines += ["至少二连板后首次断板，次日开盘严格超过断板日最高价且低于涨停价。"
              "区间含两端，按断板日成交额降序，最多两笔。停牌、风险股、参考前收变化或不足一手跳过，盘中不补触发。", "",
              "按开盘价模拟，确认后不保证同价成交。每笔最多 2 万元，买入后下一交易日收盘卖出，停牌或收盘跌停顺延。", ""]
    a = v["account"]
    sells = "、".join(f'{p["code"]}（{p["net"]:+.2%}）' for p in v["exits"])
    lines += [f'独立模拟权益 **{a["equity"]:,.2f} 元** · 今日买入 '+("、".join(v["buys"]) or "无")
              +" · 今日卖出 "+(sells or "无"), ""]
    for c, p in a["positions"].items():
        lines += [f'- {c} {p["name"]} · {p["buy"]} 买入 {p["shares"]} 股 · 下一可卖日收盘退出', ""]
    return lines + ["历史模拟 2023-01-03 至 2026-12-29，含费未计滑点。全部 22 笔信号均值 +5.27%，胜率 77.27%。"
                    "20 万元独立账户按整手和每日上限成交 19 笔，累计 +11.47%。样本较少，参数经历史筛选。", ""]
