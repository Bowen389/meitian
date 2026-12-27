"""The front page, dated Markdown and JSON all share the same eligibility decisions."""
from engine import MODELS, ROUTES, MAX_ORDERS, MAX_HOLDINGS
from opening_prices import price_band

# Historical comparisons are fixed at the introduction of the three variants.
HISTORY = {
    "n5":       (66,  5.23, 66.67, 31.60, 3.45, 2.56),
    "guard":    (70,  4.70, 64.29, 30.08, 2.93, 2.40),
    "interval": (148, 2.55, 58.78, 33.19, 5.16, 2.01),
}
RULES = {
    "S": ("单日榜，满足席位条件，涨幅 ≥5%，排除首板，5 日涨幅 <40%", "平开或高开"),
    "B": ("单日榜，连续至少两日收盘涨停，允许卖榜有机构", "−3% 至 <0%，不低于成交均价"),
    "W": ("单日榜，满足席位条件，涨幅 <5%，收盘低于均价且未收涨跌停", "−3% 至 <0%"),
    "Z": ("仅高频版，无单日榜，三日累计净买，形态与席位同 S", "平开或高开"),
}


def label(keys):
    return "、".join(MODELS[k][0] for k in keys)


def eligible_rows(view):
    accounts = view["tracker"]["accounts"]
    result = []
    for rank, r in enumerate(view["candidates"], 1):
        active, paused = [], []
        if r["resting"]:
            paused.append(label(r["resting"])+"暂停该分支")
        band = price_band(r["tag"], r)
        if not band:
            paused.append("无有效报价")
        for key in r["active"]:
            positions = accounts[key]["positions"]
            if r["code"] in positions:
                paused.append(label([key])+"同股在仓")
            elif len(positions) >= MAX_HOLDINGS:
                paused.append(label([key])+"满仓")
            elif band:
                active.append(key)
        lo, hi = band or (None, None)
        result.append(dict(rank=rank, code=r["code"], name=r["name"], tag=r["tag"],
                           source=ROUTES[r["tag"]], period=r["period"], net=r["net"],
                           close=r["close"], vwap=r["vwap"], min_fen=lo, max_fen=hi,
                           models=active, resting=r["resting"], notes=paused))
    return result


def prepare(view, next_session):
    rows = eligible_rows(view)
    plan = [r for r in rows if r["models"]]
    watch = [r for r in rows if not r["models"]]
    status = {}
    for key, (name, tags, window) in MODELS.items():
        gate = view["gates"][str(window)]
        if key == "interval":
            state = "正常筛选" if gate["allow"] else "只筛 S、Z"
            value = None
        else:
            state = "正常运行" if gate["allow"] else "B、W 暂停，仅 S"
            value = gate["mean"]
        codes = list(dict.fromkeys(r["code"] for r in plan if key in r["models"]))
        held = len(view["tracker"]["accounts"][key]["positions"])
        status[key] = dict(name=name, tags=tags, state=state, mean=value,
                           bw_window=window, bw_active=gate["allow"], codes=codes,
                           held=held, capacity=max(0,min(MAX_ORDERS,MAX_HOLDINGS-held)))
    view.update(next_session=next_session, strategies=status, opening_plan=plan, watch_only=watch)
    return view


def cell(x):
    return (str(x).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")
            .replace("|","&#124;").replace("\n"," "))


def table(head, rows):
    return ["| "+" | ".join(cell(x) for x in r)+" |" for r in (head, ["---"]*len(head), *rows)]+[""]


def amount_range(r):
    if r["min_fen"] is None:
        return "无有效报价"
    return f'{r["min_fen"]/100:.2f}–{r["max_fen"]/100:.2f}'


def candidate_table(rows, active=True):
    output = []
    for r in rows:
        rule = RULES[r["tag"]][1]
        if r["tag"] == "B":
            rule += f'（{r["vwap"]:.4f} 元）'
        output.append([r["rank"], f'`{r["code"]}` {r["name"]}',
                       label(r["models"]) if active else "、".join(r["notes"]),
                       r["tag"]+" · "+r["source"], f'{r["net"]/10000:,.2f}',
                       f'{r["close"]:.2f}', "**"+amount_range(r)+"**",rule,
                       "T+2 收盘" if active else "仅记录"])
    return table(["顺位","代码 / 名称","来源版本" if active else "限制原因","分支",
                  "榜期净买（万元）","T 收盘","次日开盘区间（元）" if active else "复盘区间（元）",
                  "开盘条件","退出"], output)


def render(view, home=False):
    day, execution = view["date"], view["next_session"]
    plan, watch = view["opening_plan"], view["watch_only"]
    names = {r["code"]:r["name"] for r in plan}
    count = len(names)
    prefix = "reports/" if home else ""
    rules = "RULES.md" if home else "../RULES.md"
    lines = [f"# 机构净买日报 · {day}", "",
             f"> **{execution} 开盘**　｜　"+(f"共 **{count} 只**条件预选" if count else "**三版均无可参与预选**")
             +"　｜　"+("部分数据待核验" if view["issues"] or view.get("retry_pending") else "已核验"), ""]
    if view.get("retry_pending"):
        lines += ["> 本次复核未完成。以下为同一信号日上一次成功扫描的结果，等待补扫。",""]
    data = []
    params = []
    for key, s in view["strategies"].items():
        k, mean, win, total, dd, sharpe = HISTORY[key]
        window = "跟随均衡" if key=="interval" else f'近 {s["bw_window"]} 笔'
        picks = "、".join(names[c] for c in s["codes"]) or "无"
        value = "—" if s["mean"] is None else f'{s["mean"]:+.2%}'
        data.append([f'{s["name"]}（{k}笔）',value,s["state"],picks])
        params.append([s["name"],"、".join(s["tags"]),window,
                       f'{s["held"]}/{MAX_HOLDINGS}',s["capacity"],f'{mean:+.2f}%',f'{win:.2f}%',
                       f'{total:+.2f}%',f'−{dd:.2f}%',f'{sharpe:.2f}'])
    lines += table(["策略","近期均值","运行状态","次日预选"],data)
    lines += table(["版本","分支","低开开关","持仓","可新增上限","回测均笔","胜率","账户收益","最大回撤","夏普"],params)
    lines += ["近期均值只取截至当日已平仓的 B、W 模拟交易。均值 ≤0 暂停低开分支，转正恢复。高频版没有独立窗口，S、Z 继续筛选。", "",
              "笔数与回测指标固定为 2024-01-02 至 2026-12-25 含费结果。三版独立模拟，每版 20 万元，每笔最多 2 万元，每天最多 2 单、同时最多 5 仓。",""]
    if view["issues"]:
        issues = "、".join(r["code"]+" "+r.get("name","")+"（"+r["why"]+"）" for r in view["issues"])
        lines += ["> 只统计已核验范围。已隔离 "+cell(issues)+"。",""]
    if view.get("recovered"):
        lines += ["> 此日由历史数据补算，未在当日实时发布。",""]
    if view.get("estimated_actions"):
        lines += ["> 以下除权按参考前收差额估算　"+"、".join(view["estimated_actions"]),""]
    lines += [f"## {execution} 次日预选", ""]
    if plan:
        lines += candidate_table(plan)
        for row in plan:
            if row["notes"]:
                lines += [f'- {row["code"]} {row["tag"]} 分支　'+"、".join(row["notes"])]
        lines += ["", "开盘区间两端均包含，仅按开盘价确认，盘中进入不补触发。已剔除开盘涨跌停价。除权须重算，停牌或风险标记变化跳过。","",
                  "同股多版合并展示，不同开盘条件分行。按顺位筛选符合开盘条件的股票。模拟按开盘价挂单，日低严格低于挂价才记成交，未成交仍占名额。T+2 收盘退出，跌停或停牌顺延。",""]
    else:
        lines += ["已核验范围内没有符合条件的股票，三版均不新增模拟委托。",""]
    if watch:
        lines += ["### 仅跟踪 · 不参与",""]+candidate_table(watch,False)
    lines += ["## 分支参数","",
              "沪深主板非 ST，同一榜期机构净买严格超过 2,000 万元，其他有效榜期无净卖。S、W、Z 按合格买额排序，B 按净额排序。",""]
    lines += table(["顺位 / 来源","盘后条件","开盘条件"],[[tag+" · "+ROUTES[tag],*rule] for tag,rule in RULES.items()])
    lines += ["席位条件要求卖榜无机构，深市须有单席买入超 2,000 万元且同席零卖，沪市在同一披露内累计。Z 是三日累计，不能确认单日净买。",""]
    held = []
    for key, account in view["tracker"]["accounts"].items():
        for code, pos in account["positions"].items():
            held.append([label([key]),code,pos["name"],pos["tag"],pos["entry"],pos["size"],"下一可卖日收盘"])
    if held:
        lines += ["## 模拟持仓",""]+table(["版本","代码","名称","分支","买入日","股数","退出"],held)
    lines += ["<details><summary>近期低开分支的模拟平仓记录</summary>",""]
    lines += table(["平仓日","单笔净收益"],[[d,f"{ret:+.2%}"] for d,ret in reversed(view["tracker"]["sample"])])
    lines += ["</details>","",f"[交易规则]({rules}) · [当日 JSON]({prefix}{day}.json) · [历史日报]({prefix or './'})",""]
    return "\n".join(lines)
