"""The front page, dated Markdown and JSON all share the same eligibility decisions."""
from dragon import DRAGON_HISTORY, submode_badge as dragon_submode_badge
from engine import MODELS, ROUTES, MAX_ORDERS, MAX_HOLDINGS
from opening_prices import price_band
import fore_account
import fore_report
import lhb_extra
import rebound41
import swing
import breaktop
import pullback
import etf_v4
import etf_e6
import w2s_combob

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
    if "fore" in view and not view["fore"].get("error"):
        fore_account.prepare(view["fore"])
    if view.get("institution_error"):
        view.update(next_session=next_session, opening_plan=[], watch_only=[], strategies={})
        return view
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


def dragon_price_range(r):
    band = f'**{r["min_fen"]/100:.2f}–{r["max_fen"]/100:.2f}**'
    if r.get("has_struct") and r.get("struct_limit_fen") is not None:
        return f'盘后可挂 **{r["struct_limit_fen"]/100:.2f}**（主线 {band}）'
    return band


def render_dragon(view, execution):
    dr = view.get("dragon")
    if not dr:
        return []
    cands = dr.get("candidates") or []
    h = DRAGON_HISTORY
    ver = dr.get("version") or h["version"]
    thr = dr.get("amt_thresholds_yi") or {}
    thr_txt = " / ".join(f"{k.upper()} {thr[k]:.1f}亿" for k in ("p85", "p90", "p92", "p95") if k in thr)
    live_h = dr.get("live_height")
    live_txt = f' / 换手活口 **{live_h} 板**' if live_h is not None else ""
    strong = bool(dr.get("strong_regime"))
    b20 = dr.get("breadth20")
    h5d = dr.get("h5_days20")
    regime_txt = (
        f'🟢 强市续持开启（近20日H≥5={h5d}天 · >MA20={b20:.1%}）'
        if strong and b20 is not None
        else (f'常规快进快出（近20日H≥5={h5d}天 · >MA20={b20:.1%}）' if b20 is not None else "常规快进快出")
    )
    amt_yi = float(dr.get("total_amount_yi") or 0)
    vol_half = bool(dr.get("vol_half_size", amt_yi < 7000.0))
    vol_txt = (
        f"⚠️ 主板成交 **{amt_yi:,.0f} 亿 < 7,000 亿（缩量护栏：顺周期子模式停手，仅留皇冠子模式半仓）**"
        if vol_half
        else f"主板成交 {amt_yi:,.0f} 亿（≥7,000亿正常）"
    )
    lines = [
        f"## 龙空龙 {ver} · {execution} 次日预选",
        "",
        (
            f'> 市场高度 **{dr["market_height"]} 板**{live_txt}（昨 {dr["prev_height"]} 板 / 近 10 日最高 {dr["max_height_10d"]} 板）'
            f'　｜　情绪 **{dr["sentiment_phase"]}（{dr["sentiment_score"]:.1f} 分）**'
            f'　｜　涨停 {dr["zt_count"]} / 跌停 {dr["dt_count"]}'
            f'　｜　{vol_txt}'
        ),
        "",
        f"> 强市开关：**{regime_txt}**",
        "",
        (
            f'固定本金单利基准（{h["period"]}，2 槽不滚仓，含万十一费用 + 0.30% 滑点）：'
            f'2 槽单利 **{h["simple_2slot_pct"]:+.1f}%**，2 槽复利 **{h["compound_2slot_x"]:.2f}x**，'
            f'夏普 **{h["sharpe"]:.2f}**，2026 最大回撤 **−{h["mdd_2026_pct"]:.1f}%**（复利 −{h["mdd_2026_comp_pct"]:.1f}%），'
            f'2022–2024 熊震荡期 **{h["bear_22_24_pct"]:+.1f}%**。'
        ),
        "",
    ]
    if thr_txt:
        lines += [f"当日全市场成交额分位线：{thr_txt}（非卡位需同时 ≥ 6.0 亿）。", ""]
    if cands:
        rows = []
        for r in cands:
            vtag = f" [{r['v94_tag']}]" if r.get("v94_tag") else ""
            src_txt = r["module"] + (f'（{r["industry"]}）' if r.get("industry") else "") + vtag
            sm_badge = dragon_submode_badge(r["module"])
            info_txt = f'{r["boards"]}板 · {r["amount_yi"]:.2f}亿（P{r["amt_pct"]:.1f}）'
            rows.append([
                r["rank"],
                f'`{r["code"]}` {r["name"]}',
                src_txt,
                sm_badge or "—",
                info_txt,
                f'{r["close"]:.2f}',
                dragon_price_range(r),
                r["action_note"],
                r["exit_rule"],
            ])
        lines += table(
            ["顺位", "代码 / 名称", "来源子模式", "子模式历史胜率 / 均笔", "板数 / 昨额（分位）", "T 收盘", "次日参与价区（元）", "第二天怎么参与", "退出规则"],
            rows,
        )
        lines += [
            "操作说明：除 `A+A2（含结构预选）` 可于盘后提前挂限价单（限价 = 涨停价 − 0.01 元，开盘严格低于限价且非跌停成交）外，其余模块均须在 **09:24:45–09:25 核对竞价开盘价**，仅开盘价落入目标区间时参与，盘中进入不补买。同日多信号按顺位执行，2 槽单利每票固定 50% 本金（保守可用 3 槽 33%）；主板日成交额 < 7,000 亿严格执行缩量半仓护栏。",
            "",
        ]
    else:
        reason = (
            f'当日市场最高板为 {dr["market_height"]} 板，策略按 V10-Alpha 纪律空仓等待；同时无符合条件的活口/次高或首阴候选。'
            if dr["market_height"] > (6 if strong else 5)
            else f"当日收盘后无满足 龙空龙 {ver} 条件的次日候选，次日空仓观望。"
        )
        lines += [reason, ""]

    suppressed = dr.get("vol_suppressed") or []
    if suppressed:
        sup_s = "、".join(f"`{r['code']}` {r['name']}({r['module']})" for r in suppressed)
        lines += [f"> **缩量护栏已拦截（主板 < 7,000 亿停做顺周期子模式）**：{sup_s}", ""]

    lines += [
        f"<details><summary>龙空龙 {ver} 七大来源模块参数</summary>",
        "",
    ]
    lines += table(
        ["顺位 / 来源", "T 日盘后条件", "次日参与方式", "退出规则"],
        [
            ["1 · A/A6 最高龙（卡位）", "2～5 板（强市放开 6 板）新晋唯一最高，旧高均有效断板；免成交额/去重", "核心 +2.5%~+7.0% / 扩展 +2.5%~<+5.0% 竞价买", "D日封板→断板次收；未封→次收"],
            ["1 · A2 结构预选", "2～5 板卡位，板数 ≥ 昨H−1、本轮 1～2 一字板、距近 10 日最高 ≤ 2 板", "盘后提前挂限价 = 涨停价 − 0.01 元（严格低于限价且非跌停）", "未落入主线区间则次收（强市封板→断板日收）"],
            ["2 · A/A6 最高龙（独高）", "2～5 板或强市 6 板唯一最高（严禁并列），昨额 ≥ max(6亿, P85)，连日去重", "核心 +2.5%~+7.0% / 扩展 +2.5%~<+5.0% 竞价买", "强市封板→断板日收；否则次收"],
            ["3 · A 最高龙（并列）", "仅 2～5 板多人并列最高，昨额 ≥ max(6亿, P92)，连日去重", "核心 +2.5%~+7.0% / 扩展 +2.5%~<+5.0% 竞价买", "强市封板→断板日收；否则封板次开/未封次收"],
            ["4 · D 活口换手总龙", "顶板全一字锁死(H_live<H_mkt)，3～6 板非一字换手最高，≥ max(6亿, P90)，非高潮/分歧", "核心 +2.5%~+7.0% / 扩展 +2.5%~<+5.0% 竞价买", "强市封板→断板日收；否则次收"],
            ["5 · B 次高容量王 #1", "3≤H≤5，H−1 梯队成交额第 1 且 ≥ max(6亿, P90)，情绪非高潮/分歧", "核心 +2.5%~+7.0% / 扩展 +2.5%~<+5.0% 竞价买", "强市封板→断板日收；否则次收"],
            ["6 · B2 申万行业次高", "3≤H≤6，H−1 申万行业最高且同业 ≥2 涨停，≥ max(6亿, P90)，情绪启动/发酵", "核心/扩展竞价买；实盘建议人工确认属当日主线再放行", "强市封板→断板日收；否则次收"],
            ["7 · C/C2 全高度首阴", "昨为 3～5 板(P95/+3~7%)或 6～12 板超高标(P90/+2~7%)最高板，今断板未跌停", "次日竞价强高开落入弱转强区间买入", "强市封板→断板日收；否则次收"],
        ],
    )
    lines += ["</details>", ""]
    return lines


def render(view, home=False):
    day, execution = view["date"], view["next_session"]
    plan, watch = view["opening_plan"], view["watch_only"]
    names = {r["code"]:r["name"] for r in plan}
    fore = view.get("fore")
    codes = set(names) | {r["code"] for r in (fore or {}).get("opening_plan", [])}
    dr = view.get("dragon")
    if dr:
        codes.update(r["code"] for r in dr["candidates"])
    partial = view.get("institution_error") or (fore or {}).get("error") or view.get("dragon_error")
    pending = partial or view["issues"] or view.get("retry_pending") or (fore or {}).get("retry_pending")
    rb = view.get("rebound41")
    if rb:
        codes.update(r["code"] for r in rb.get("opening_plan", []))
        pending = pending or rb.get("error") or rb.get("retry_pending")
    prefix = "reports/" if home else ""
    rules = "RULES.md" if home else "../RULES.md"
    title = "机构净买、首板低开与龙空龙日报" if fore else "机构净买与龙空龙日报"
    if rb:
        title = "机构净买、首板低开、龙空龙与龙回头 V4.1 日报"
    sw = view.get("swing")
    order = (sw or {}).get("account",{}).get("order")
    if sw:
        title = title.removesuffix(" 日报")+"、动态回调波段日报"
        pending = pending or sw.get("error")
        if order: codes.add(order["code"])
    bt = view.get("breaktop")
    if bt:
        title = title.removesuffix("日报").rstrip()+"、断板高开过顶 V1 日报"
        codes.update(r["code"] for r in bt.get("opening_plan", []))
        pending = pending or bt.get("error") or bt.get("retry_pending")
    pb = view.get("pullback")
    if pb:
        title = title.removesuffix("日报").rstrip()+"、反包 V4 扩展版日报"
        codes.update(r["code"] for r in pb.get("orders", []))
        pending = pending or pb.get("error")
    extra = view.get("lhb_extra")
    if extra and not extra.get("error"):
        codes.update(r["code"] for r in extra.get("n3_38") or [])
        codes.update(r["code"] for r in extra.get("inst_20cm") or [])
        codes.update(r["code"] for r in extra.get("d1_1") or [])
        codes.update(r["code"] for r in extra.get("d1_3") or [])
    etf = view.get("etf_v4")
    e6 = view.get("etf_e6")
    show_etf = day >= "2026-12-29"
    show_e6 = bool(e6) or day >= etf_e6.START
    if show_etf:
        etf_lbl = "ETF 双核(V4+E6-A)" if show_e6 else "ETF 轮动 V4 稳健版"
        title = title.removesuffix("日报").rstrip()+f"、{etf_lbl}日报"
        pending = pending or (etf or {}).get("error") or (e6 or {}).get("error")
    count = f"已核验范围共 **{len(codes)} 只**条件预选" if codes else "**已核验范围无预选**"
    lines = [f"# {title} · {day}", "",
             f"> **{execution} {'交易计划' if pb else '开盘'}**　｜　{count}　｜　"+("部分数据待核验" if pending else "已核验"), ""]
    if view.get("retry_pending"):
        lines += ["> 本次复核未完成。保留同日上一次成功扫描的结果，等待补扫。",""]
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
    if view.get("institution_error"):
        data.append(["机构净买三版", "—", "待核验", "待核验"])
    if fore:
        status, info = fore_report.summary(fore)
        data.append(status)
        if info:
            params.append(info)
    if dr:
        picks = "、".join(dict.fromkeys(r["name"] for r in dr["candidates"])) or "无"
        ver_lbl = dr.get("version") or DRAGON_HISTORY["version"]
        st_lbl = dr["sentiment_phase"] + (" · 强市续持" if dr.get("strong_regime") else "") + (" · 缩量半仓" if dr.get("vol_half_size") else "")
        data.append([f"龙空龙 {ver_lbl}", "—", st_lbl, picks])
    elif view.get("dragon_error"):
        data.append([f"龙空龙 {DRAGON_HISTORY['version']}", "—", "待核验", "待核验"])
    w2s = view.get("w2s_combob")
    if w2s:
        if w2s.get("error"):
            data.append([w2s_combob.NAME, "—", "待核验", "待核验"])
        else:
            w2s_st = ("🟢多头满槽" if w2s.get("sh_above_ma20") else "⚠️熊市半仓") + f" · 池{w2s.get('total_count',0)}只"
            w2s_top = "、".join(r["name"] for r in (w2s.get("top_watch") or [])[:4]) or "无"
            data.append([w2s_combob.NAME, "—", w2s_st, w2s_top])
    if extra and not extra.get("error"):
        n3_picks = "、".join(r["name"] for r in (extra.get("n3_38") or [])[:3]) or "无"
        c20_picks = "、".join(r["name"] for r in (extra.get("inst_20cm") or [])[:3]) or "无"
        d1_picks = "、".join(
            [f"D1-1:{r['name']}" for r in (extra.get("d1_1") or [])[:2]]
            + [f"D1-3:{r['name']}" for r in (extra.get("d1_3") or [])[:2]]
        ) or "无"
        d2_cnt = len(extra.get("d1_2_watch") or [])
        data.append(["10cm 38-N3 机构零卖", "—", "单日零卖出", n3_picks])
        data.append(["20cm 机构零卖≥5000万", "—", "半仓+5%止损", c20_picks])
        data.append(["D1 机构延迟确认(1/3日)", "—", f"仅S/B/W · D1-2观察{d2_cnt}只", d1_picks])
    if rb:
        if rb.get("error"):
            data.append([rebound41.NAME,"—","待核验","待核验"])
        else:
            names41 = "、".join(p["name"] for p in rb["opening_plan"]) or "无"
            brk = rb.get("brake10") or rebound41.brake_status(rb["account"].get("closed_rets"))
            brk_val = f'{brk["mean"]:+.2%}' if brk.get("mean") is not None else "—"
            status = "待复核" if rb.get("retry_pending") else (f'🔴自刹车休眠/{rb["phase"]}' if brk.get("is_sleeping") else rb["phase"])
            data.append([rebound41.NAME+"（近10笔自刹车）",brk_val,status,names41])
            params.append([rebound41.NAME,"原版优先，两类补位","广度 "+format(rb["breadth"],".2%"),
                           str(len(rb["account"]["positions"]))+"/4",rb["capacity"],
                           "+2.87%","58.40%","+63.63%","−4.35%","2.44"])
    if sw:
        data.append([swing.NAME+"（103笔）","—",swing.status(sw),order["name"] if order else ("待核验" if sw.get("error") else "无")])
        if not sw.get("error"):
            params.append([swing.NAME,"近 5 组","宽度 "+format(sw["width"],".2%"),str(len(sw["account"]["positions"]))+"/5",int(bool(order)),"+3.21%","61.17%","+63.31%","−5.40%","1.71"])
    if bt:
        if bt.get("error"):
            data.append([breaktop.NAME, "—", "待核验", "待核验"])
        else:
            bt_st = "待复核" if bt.get("retry_pending") else bt["phase"]
            bt_picks = "、".join(r["name"] for r in bt["opening_plan"]) or "无"
            data.append([breaktop.NAME + "（19笔）", "—", bt_st, bt_picks])
            params.append([breaktop.NAME, "二板及以上断板", "广度 " + format(bt["breadth"], ".2%"),
                           len(bt["account"]["positions"]), bt["capacity"],
                           "+6.80%", "84.21%", "+11.47%", "−0.63%", "1.70"])
    if pb:
        if pb.get("error"):
            data.append([pullback.NAME,"—","待核验","待核验"])
        else:
            picks = "、".join(r["name"] for r in pb["orders"]) or "无"
            held = len(pb["account"]["positions"])
            data.append([pullback.NAME+"（116笔）","—","盘中突破",picks])
            params.append([pullback.NAME,"三日均额 ≥30%","广度 "+format(pb["breadth"],".2%"),
                           f"{held}/5",min(2,5-held),"+2.49%","67.24%","+55.77%","−2.56%","2.86"])
    if show_etf:
        data.append([etf_v4.NAME,"—",etf_v4.status(etf), "、".join((etf or {}).get("target",{})) or "见文末"])
        params.append([etf_v4.NAME,"五日轮动","五起点均值",len(etf["shares"]) if etf and not etf.get("error") else "—","—","—","—","+85.72%","−6.03%","1.66"])
    if show_e6:
        e6_picks = "、".join((e6 or {}).get("target", {})) or "见文末"
        data.append([etf_e6.NAME, "—", etf_e6.status(e6), e6_picks])
        params.append([etf_e6.NAME, "20日五篮子RP+CTA", "29只对称池", len(e6["shares"]) if e6 and not e6.get("error") else "—", "—", "—", "—", "+46.80%", "−3.93%", "1.65"])
    lines += table(["策略","近期均值","运行状态","次日预选"],data)
    gate_name = "开关 / 环境" if rb or bt else "低开开关"
    lines += table(["版本","分支",gate_name,"持仓","可新增上限","回测均笔","胜率","账户收益","最大回撤","夏普"],params)
    lines += ["近期均值只取截至当日已平仓的 B、W 模拟交易。均值 ≤0 暂停低开分支，转正恢复。高频版没有独立窗口，S、Z 继续筛选。", "",
              "机构三版、FORE 和龙回头 V4.1 采用 2024-01-02 至 2026-12-25 含费结果。机构三版各 20 万元，每笔最多 2 万元，最多 5 仓。",""]
    if fore:
        lines += ["FORE C＋N7 独立模拟，3 万元起步，每笔含费最多 1 万元，最多 3 仓。"
                  "机构三版和 FORE 每日各最多 2 单，回测收益不能相加。", ""]
    if rb:
        lines += ["龙回头 V4.1 独立模拟，20 万元起步，每笔最多 2 万元，最多 4 仓。历史指标含费、未计滑点。",""]
    if view["issues"]:
        issues = "、".join(r["code"]+" "+r.get("name","")+"（"+r["why"]+"）" for r in view["issues"])
        lines += ["> 机构净买只统计已核验范围。已隔离 "+cell(issues)+"。",""]
    if view.get("recovered"):
        lines += ["> 此日由历史数据补算，未在当日实时发布。",""]
    if view.get("estimated_actions"):
        lines += ["> 以下除权按参考前收差额估算　"+"、".join(view["estimated_actions"]),""]
    lines += [f"## {execution} 次日预选", ""]
    if rb:
        lines += rebound41.section(rb, table)
    if fore:
        lines += fore_report.section(fore, table, cell)
        lines += ["### 机构净买 · 精选、均衡、高频", ""]
    if view.get("institution_error"):
        lines += ["龙虎榜、日线或前一交易日账本待核验，暂不发布三版开盘区间。", ""]
    elif plan:
        lines += candidate_table(plan)
        for row in plan:
            if row["notes"]:
                lines += [f'- {row["code"]} {row["tag"]} 分支　'+"、".join(row["notes"])]
        lines += ["", "开盘区间两端均包含，仅按开盘价确认，盘中进入不补触发。已剔除开盘涨跌停价。除权须重算，停牌或风险标记变化跳过。","",
                  "同股多版合并展示，不同开盘条件分行。按顺位筛选符合开盘条件的股票。模拟按开盘价挂单，日低严格低于挂价才记成交，未成交仍占名额。T+2 收盘退出，跌停或停牌顺延。",""]
    else:
        lines += ["机构净买三版在已核验范围内均无预选。",""]
    if watch:
        lines += ["### 仅跟踪 · 不参与",""]+candidate_table(watch,False)
    lines += render_dragon(view, execution)
    if view.get("dragon_error"):
        lines += [f"## 龙空龙 {DRAGON_HISTORY['version']}", "", "日线待核验，暂不发布龙空龙候选。", ""]
    lines += w2s_combob.section(view.get("w2s_combob"), table, execution)
    lines += lhb_extra.section(extra, table, execution)
    links = f"[交易规则]({rules}) · [当日 JSON]({prefix}{day}.json) · [历史日报]({prefix or './'})"
    etf_sections = (etf_v4.section(etf, table, execution) if show_etf else []) + (etf_e6.section(e6, etf, table, execution) if show_e6 else [])
    tail = swing.section(sw, table) + breaktop.section(bt, table) + pullback.section(pb, table, execution) + etf_sections + [links, ""]
    if view.get("institution_error"):
        return "\n".join(lines + tail)
    lines += ["## 机构净买分支参数","",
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
    lines += ["</details>", ""] + tail
    return "\n".join(lines)
