"""V4.1 paper trading. Bar prices are fen, money is yuan."""
from collections import Counter, deque
from copy import deepcopy
from statistics import pstdev


START = "2026-12-29"
NAME = "龙回头 V4.1"


def route(mode, short, long, bias, z):
    if mode == "首次普跌" and z >= .75:
        if short >= 5 and .05 <= bias < .06:
            return "乖离补位"
        valid = bias >= .06
    else:
        valid = mode == "连续普跌" and z >= 2
    if valid and short >= 5:
        return "原版"
    if valid and short >= 4 and long >= 5:
        return "窗口补位"


def phase(prev, today):
    if today < .35:
        if prev < .35:
            return "连续普跌"
        if today >= .20:
            return "首次普跌"
    return "环境关闭"


class History:
    def __init__(self):
        self.count = Counter()
        self.rows = deque(maxlen=30)
        self.sealed = deque(maxlen=25)
        self.breadth = deque(maxlen=2)

    def push(self, quotes):
        self.count.update(quotes.keys())
        valid = {c for c, q in quotes.items() if self.count[c] >= 60
                 and q.allowed() and abs(q.close/q.ref-1) < .102}
        self.breadth.append(sum(quotes[c].close > quotes[c].ref for c in valid)/max(1,len(valid)))
        self.sealed.append({c for c in valid if quotes[c].close >= quotes[c].up})
        self.rows.append(quotes)
        self.valid = valid

    def screen(self):
        prev, today = self.breadth
        mode = phase(prev, today)
        picks = []
        if mode != "环境关闭":
            recent = list(self.sealed)[:-3]
            for c in self.valid:
                q = self.rows[-1][c]
                if q.close < 300 or q.amount < 1e8 or any(c not in r for r in self.rows):
                    continue
                short = sum(c in s for s in recent[-20:])
                if short < 4:
                    continue
                long = short + sum(c in s for s in recent[:-20])
                prices = [1.]
                for i in range(1,10):
                    bar = self.rows[-i][c]
                    prices.append(prices[-1]*bar.ref/bar.close)
                ma = sum(prices)/10
                bias = 1-1/ma
                z = (ma-1)/(pstdev(prices)+1e-10)
                tag = route(mode,short,long,bias,z)
                if tag:
                    picks.append(dict(code=c,name=q.name,source=tag,boards20=short,boards22=long,
                                      bias=bias,z=z,amount=q.amount,close_fen=q.close,
                                      min_fen=(9*q.close+5)//10+1,
                                      max_fen=min(20000,(11*q.close+5)//10-1)))
        picks.sort(key=lambda p:(p["source"]!="原版",-p["amount"],p["code"]))
        return dict(previous_breadth=prev,breadth=today,phase=mode,universe=len(self.valid),candidates=picks)


def brake_status(closed_rets):
    """Trailing-10 closed-trade self-brake (zero lookahead).

    When trailing 10 strictly closed paper trades have mean < 0%, real trading sleeps
    (virtual paper ledger continues running to detect recovery back to >= 0%).
    """
    window = list(closed_rets or [])[-10:]
    n = len(window)
    mean = (sum(float(r) for _, r in window) / n) if n else None
    sleeping = bool(n >= 10 and mean is not None and mean < 0.0)
    return dict(
        window=10,
        count=n,
        mean=(round(mean, 6) if mean is not None else None),
        allow=not sleeping,
        is_sleeping=sleeping,
        state=(
            "🔴 自刹车休眠（近10笔均值<0，实盘停手仅虚拟跟踪）"
            if sleeping
            else ("🟢 开启（建议 ≤10% 轻仓）" if n >= 10 else f"🟢 开启（近{n}/10笔积累中 · 建议 ≤10% 轻仓）")
        ),
    )


def advance(previous, day, quotes, screen):
    account = deepcopy(previous["account"]) if previous else dict(cash=200000.,positions={},closed_rets=[])
    account.setdefault("closed_rets", [])
    held = account["positions"]
    buys, exits = [], []
    for row in (previous or {}).get("opening_plan", []):
        if len(buys)>=2 or len(held)>=4:
            break
        c = row["code"]
        q = quotes.get(c)
        if c in held or not q or not q.allowed() or not q.down < q.open < q.up:
            continue
        lots = 20000//q.open
        value = lots*q.open
        cost = value*1.0003
        if not lots or cost>account["cash"]:
            continue
        account["cash"] -= cost
        held[c] = dict(name=q.name,buy=day,age=0,value=value,cost=cost,
                       shares=lots*100,source=row["source"],open_fen=q.open)
        buys.append(c)
    for c,p in list(held.items()):
        q = quotes.get(c)
        if p["buy"] != day:
            p["age"] += 1
        if not q:
            continue
        p["value"] *= q.close/(q.open if p["buy"]==day else q.ref)
        if p["age"]>=2 and q.close>q.down:
            proceeds = p["value"]*.9992
            account["cash"] += proceeds
            net = proceeds/p["cost"]-1
            exits.append(dict(code=c,name=p["name"],buy=p["buy"],close_fen=q.close,
                              pnl=proceeds-p["cost"],net=net))
            account["closed_rets"].append([day, round(net, 6)])
            del held[c]
    account["closed_rets"] = account["closed_rets"][-10:]
    account["equity"] = account["cash"]+sum(p["value"] for p in held.values())
    slots = min(2,4-len(held))
    plan = [p for p in screen["candidates"] if p["code"] not in held
            and p["min_fen"]<=p["max_fen"]] if slots else []
    return dict(date=day,account=account,capacity=slots,buys=buys,exits=exits,
                brake10=brake_status(account["closed_rets"]),opening_plan=plan,**screen)


def scan(cal, day, previous):
    import market
    from fore_feed import convert
    days, raw = market.load_window(day, cal, span=86)
    if len(days)!=86 or days[-1]!=day:
        raise ValueError("V4.1 日线窗口异常")
    if day!=START and (not previous or previous.get("date")!=days[-2] or not previous.get("account")):
        raise ValueError("V4.1 前日账本缺失")
    h = History()
    for d in days:
        h.push(convert(raw.pop(d)))
        if d in days[-2:] and len(h.valid)<2400:
            raise ValueError("V4.1 广度覆盖不足")
    return advance(previous,day,h.rows[-1],h.screen())


def section(v, table):
    lines = ["### 龙回头 V4.1 · 恐慌超跌",""]
    if v.get("error"):
        return lines+["日线或账本待核验，暂停生成预选。",""]
    if v.get("retry_pending"):
        lines += ["> 本次复核未完成，以下为同日上次成功结果。",""]
    acc = v["account"]
    brk = v.get("brake10") or brake_status(acc.get("closed_rets"))
    brk_mean = f' · 近{brk["count"]}笔均值 {brk["mean"]:+.2%}' if brk.get("mean") is not None else ""
    lines += [
        f'> 自刹车状态（近 10 笔闭环均值）：**{brk["state"]}**{brk_mean}',
        "",
        f'主板上涨广度 {v["previous_breadth"]:.2%} → {v["breadth"]:.2%}（{v["universe"]} 只） · **{v["phase"]}** · 次日最多新增 {v["capacity"]} 只。',
        "", "首次普跌看乖离 ≥6% 且 Z≥0.75，连续普跌看 Z≥2。原版优先，乖离和窗口补位只放宽一项。建议独立轻仓（≤10%），近 10 笔均值转负时实盘自动休眠。","",
    ]
    if v["opening_plan"]:
        lines += table(["顺位","代码 / 名称","来源","20 / 22日涨停","负乖离","Z","成交额（亿）","收盘","次日开盘范围（元）"],
            [[i,p["code"]+" "+p["name"],p["source"],f'{p["boards20"]} / {p["boards22"]}',
              f'{p["bias"]:.2%}',f'{p["z"]:.2f}',f'{p["amount"]/1e8:.2f}',f'{p["close_fen"]/100:.2f}',
              f'{p["min_fen"]/100:.2f}–{p["max_fen"]/100:.2f}'] for i,p in enumerate(v["opening_plan"],1)])
    else:
        lines += ["无可新增预选。",""]
    lines += ["按昨收估算，除权重算。开盘跳过涨跌停、停牌、风险股和已持仓股，按顺位递补。买入后第二个交易日收盘退出，跌停或停牌顺延。","",
              f'独立模拟权益 {acc["equity"]:,.2f} 元 · 今日买入 '+("、".join(v["buys"]) or "无")+" · 今日卖出 "+
              ("、".join(f'{p["code"]}（{p["net"]:+.2%}）' for p in v["exits"]) or "无"),""]
    for c,p in acc["positions"].items():
        lines += [f'- {c} {p["name"]} · {p["buy"]} 买入 · {p["source"]} · '+("次日收盘计划退出" if p["age"]>=1 else "持有"),""]
    return lines
