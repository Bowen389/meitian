"""Sections used by the front page and both Markdown archives."""
from fore_account import NAME, SLOTS


def pct(value):
    return "—" if value is None else f"{value:.2f}%"


def summary(group):
    if group.get("error"):
        return [NAME, "—", "待核验", "待核验"], None
    names = "、".join(r["name"] for r in group["opening_plan"]) or "无"
    m = group["market"]
    held = len(group["account"]["positions"])
    status = "复核中" if group.get("retry_pending") else group["state"]
    return ([NAME+"（78笔）", "—", status, names],
            [NAME, "C、N7", "炸板率 "+pct(m["rate"]), f"{held}/{SLOTS}", group["capacity"],
             "+3.24%", "73.08%", "+77.58%", "−4.77%", "2.14"])


def section(group, table, cell):
    lines = ["### "+NAME+" · 首板低开", ""]
    if group.get("error"):
        return lines+["全主板日线或前一交易日账本待核验，暂不发布开盘区间。", ""]
    if group.get("retry_pending"):
        lines += ["> 首板本次复核未完成，保留同日上次扫描。", ""]
    m = group["market"]
    lines += table(["环境", "正常主板", "触板 / 封住", "炸板率", "昨日炸板率", "上涨广度",
                    "跌停占比", "等权偏离 MA20", "MA20 五日变化", "首板数"],
                   [[m["quad"], m["universe"], f'{m["touched"]} / {m["sealed"]}',
                     pct(m["rate"]), pct(m["rate_prev"]), pct(m["breadth"]), pct(m["down"]),
                     f'{m["ma20"]:+.2f}%', f'{m["slope20"]:+.2f}%', group["first_boards"]]])
    if group["insufficient"]:
        lines += ["上市时长或历史日线不足，未纳入首板池的代码为 "+
                  cell("、".join(group["insufficient"]))+"。", ""]
    if group["opening_plan"]:
        rows = []
        for r in group["opening_plan"]:
            quotes = "　".join(f'{t["source"]} **{t["min_fen"]/100:.2f}–{t["max_fen"]/100:.2f}**'
                              for t in r["bands"])
            rows.append([f'`{r["code"]}` {r["name"]}', f'{r["price"]/100:.2f}', quotes,
                         f'{r["amount"]/1e8:.2f}', pct(r["position"]), f'{r["vr5"]:.2f}'])
        lines += table(["代码 / 名称", "T 收盘", "来源及次日开盘区间（元）", "成交额（亿）",
                        "60 日位置", "5 日量比"], rows)
        lines += ["上表为观察池，区间含两端。开盘时按下表顺序选，同股只占一个名额。"
                  "参考前收变化、停牌、风险标记或开盘涨跌停跳过。盘中进入不补触发。", ""]
    elif m["rate"] is not None and m["rate"] >= 40:
        lines += [f'**无预选。** {m["touched"]} 只触板中 {m["failed"]} 只未封住，'
                  f'炸板率 {pct(m["rate"])}，达到 40% 暂停线，C 和 N7 均关闭。', ""]
    elif m["rate"] is None:
        lines += ["**无预选。** 当日无触板样本，无法计算炸板率。", ""]
    else:
        lines += ["当日没有同时通过环境、个股与账户限制的首板预选。", ""]
    if group["watch_only"]:
        lines += table(["仅跟踪", "原因"], [[r["code"]+" "+r["name"], r["notes"]]
                                          for r in group["watch_only"]])
    lines += ["两路都要求首板日成交额 ≥1 亿元、60 日位置低于 40%、当日炸板率低于 40%。", ""]
    lines += table(["优先级", "附加条件", "开盘涨幅", "同档排序"], [
        ["1 · C 核心", "炸板率变动绝对值 <10 个百分点，或量比 ≥2.5，或昨日炸板率 ≥40%",
         "[−5%, −3%)", "成交额降序"],
        ["2 · C 扩展", "昨日炸板率 ≥40%", "[−3%, −2%)", "成交额降序"],
        ["3 · N7 补位", "T−1 收盘低于前 60 日中位数，跌停占比 <3%，仅 Q4 或量比 ≥2 的 Q3",
         "[−7%, −3%)", "低开更深优先"]])
    account = group["account"]
    lines += [f'独立模拟权益 **{account["equity"]:,.2f} 元**，现金 {account["cash"]:,.2f} 元。'
              "开盘确认后按开盘价挂单，日低严格跌穿才记成交，未成交不补排。T+2 收盘退出，停牌或跌停顺延。", ""]
    if group["orders"]:
        lines += table(["当日模拟委托", "来源", "开盘限价", "股数", "状态"],
                       [[o["code"]+" "+o["name"], o["source"], f'{o["bid_fen"]/100:.2f}',
                         o["size"], "已成交" if o["filled"] else "未成交"] for o in group["orders"]])
    if group["exits"]:
        lines += table(["当日平仓", "买入日", "卖出价", "净收益率", "盈亏（元）"],
                       [[p["code"]+" "+p["name"], p["entry"], f'{p["sell_fen"]/100:.2f}',
                         f'{p["net"]:+.2%}', f'{p["profit"]:+,.2f}'] for p in group["exits"]])
    if account["positions"]:
        lines += table(["收盘持仓", "来源", "买入日", "股数", "顺延交易日"],
                       [[code+" "+p["name"], p["source"], p["entry"], p["size"], p["delay"]]
                        for code, p in account["positions"].items()])
    return lines
