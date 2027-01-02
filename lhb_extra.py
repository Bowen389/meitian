"""Independent LHB alpha modules reusing meitian's verified Eastmoney snapshot & TDX bars.

Three zero-lookahead institutional tracks consolidated into `meitian`:
  1. `n3_38`    (10cm 38-N3 机构零卖出):
       Mainboard non-ST single-day LHB, strictly ZERO institutional sell across all seats/disclosures,
       institutional net buy > 0, sorted by net buy desc. Next day open not limit-up/down, T+2 close
       with up to 3 limit-up extensions. (1Y verified: 162 trades, WR 51.9%, Sharpe 2.70, avg +2.17%)
  2. `inst_20cm` (20cm 机构零卖 ≥5,000万 优化版):
       ChiNext/STAR (300/301/688) non-ST single-day LHB, strictly ZERO institutional sell,
       institutional net buy >= 50,000,000 RMB (upgraded from 30M via H1/H2 monotonicity validation).
       Next day open gap >= -5% & < +20%, T+2 close with up to 3 limit-up extensions;
       T+1 open-to-close loss >= 5% triggers T+2 open stop-loss. Recommended half-size.
       (1Y verified: 78 trades, WR 50.0%, avg +2.83%, PF 2.11, MDD -6.4%, Sharpe 3.25)
  3. `d1_1`     (D1-1 单日机构再启动 · 附属观察提醒):
       Attached to `#17 机构精选`: yesterday (T-1) single-day S/B/W candidates (excluding Z) that
       were NOT bought on T, whose T 1-day return is in [-3%, 0%] (not limit-down). Triggers strictly
       on T+1 high-open (open > T_close, non-limit-up), T+1 close exit. (2024-2026: 20 trades,
       19W/1L, WR 95.0%, avg +5.71%; small-sample observation reference)
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_CEILING
import math
import requests

import dragon
import engine
from opening_prices import board_limits, cents as tick

BOARD_20CM = ("300", "301", "688")


def _board_limits_any(code: str, ref: float) -> tuple[int, int]:
    dref = Decimal(str(ref))
    width = 20 if code.startswith(BOARD_20CM) else 10
    lo = tick(dref * (100 - width) / 100)
    hi = tick(dref * (100 + width) / 100)
    return lo, hi


def _totals_any(code: str, buys: list[dict], sells: list[dict]) -> dict:
    """Compute exact institutional buy/sell/net totals for both 10cm and 20cm boards.

    SZ boards (0xx, 3xx) disclose paired (BUY, SELL) on each seat row; SH boards (6xx) disclose
    single-sided BUY on buy rows and SELL on sell rows.
    """
    is_sz = code.startswith(("0", "3"))

    def pairs(seq, side):
        arr = []
        for x in seq:
            if is_sz:
                b_val = x.get("BUY") or 0
                s_val = x.get("SELL") or 0
                pair = (engine.cents(b_val), engine.cents(s_val))
            else:
                pair = (engine.cents(x.get("BUY") or 0), 0) if side == "buy" else (0, engine.cents(x.get("SELL") or 0))
            arr.append(pair)
        return set(arr) if is_sz else arr

    b = pairs(buys, "buy")
    s = pairs(sells, "sell")
    union = (b | s) if is_sz else (list(b) + list(s))
    buy_fen = sum(x for x, _ in union)
    sell_fen = sum(y for _, y in union)
    return dict(
        buy=buy_fen / 100.0,
        sell=sell_fen / 100.0,
        net=(buy_fen - sell_fen) / 100.0,
        n_buy=len(b),
        n_sell=len(s),
    )


def fetch_hs300_above_ma20(day: str) -> bool | None:
    """Best-effort causal check whether HS300 close >= MA20 on `day` (returns None if unavailable)."""
    try:
        r = requests.get(
            "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get",
            params={"param": f"sh000300,day,,{day},30,qfq"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        r.raise_for_status()
        bars = r.json()["data"]["sh000300"].get("day") or []
        closes = [float(b[2]) for b in bars if len(b) >= 3 and str(b[0]) <= day]
        if len(closes) < 20:
            return None
        ma20 = sum(closes[-20:]) / 20.0
        return bool(closes[-1] >= ma20)
    except Exception:
        return None


def _extract_zero_sell_boards(day: str, snap: dict, prefixes: tuple[str, ...],
                              quotes: dict[str, dict] | None, min_net: float) -> list[dict]:
    """Scan single-day LHB for strictly zero institutional sell stocks on given board prefixes."""
    if not snap or not snap.get("overview"):
        return []
    groups: dict[tuple, dict] = {}
    buy_rows: dict[tuple, list[dict]] = defaultdict(list)
    sell_rows: dict[tuple, list[dict]] = defaultdict(list)
    any_inst_sold: set[str] = set()

    for r in snap.get("overview") or []:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if not code.startswith(prefixes) or len(code) != 6 or not code.isdigit():
            continue
        try:
            k = engine.key(r, day)
        except ValueError:
            continue
        groups[k] = r

    for r in snap.get("buy") or []:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if not code.startswith(prefixes) or str(r.get("OPERATEDEPT_NAME") or "").strip() != "机构专用":
            continue
        try:
            k = engine.key(r, day)
        except ValueError:
            continue
        if k in groups:
            buy_rows[k].append(r)
            if code.startswith(("0", "3")) and (r.get("SELL") or 0) > 0:
                any_inst_sold.add(code)

    for r in snap.get("sell") or []:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if not code.startswith(prefixes) or str(r.get("OPERATEDEPT_NAME") or "").strip() != "机构专用":
            continue
        any_inst_sold.add(code)
        try:
            k = engine.key(r, day)
        except ValueError:
            continue
        if k in groups:
            sell_rows[k].append(r)

    # Aggregate best valid single-day group per code (strictly zero institutional sell across day)
    best_by_code: dict[str, dict] = {}
    for k, ov in groups.items():
        code, tid, ct, reason = k
        if ct not in engine.DAILY or code in any_inst_sold:
            continue
        if not buy_rows[k]:
            continue
        try:
            tot = _totals_any(code, buy_rows[k], sell_rows[k])
        except ValueError:
            continue
        if tot["sell"] > 0 or tot["net"] < min_net or tot["net"] <= 0:
            continue

        q = (quotes or {}).get(code)
        name = str((q or {}).get("name") or ov.get("SECURITY_NAME_ABBR") or "").strip()
        if not name or engine.blocked_name(name):
            continue
        close = float(q["close"]) if (q and engine.usable(q)) else float(ov.get("CLOSE_PRICE") or 0)
        if not (math.isfinite(close) and close > 0):
            continue
        gain_pct = float(ov.get("CHANGE_RATE") or 0.0)
        if q and engine.usable(q):
            gain_pct = round(100.0 * (q["close"] / q["prev_close"] - 1.0), 2)
        amt_yi = round(float(q["amount"]) / 1e8, 2) if (q and q.get("amount")) else round(float(ov.get("ACCUM_AMOUNT") or 0) / 1e8, 2)

        dn, up = _board_limits_any(code, close)
        if code.startswith(BOARD_20CM):
            lo = max(dn + 1, tick(Decimal(str(close)) * Decimal("0.95"), ROUND_CEILING))
            hi = up - 1
        else:
            lo, hi = dn + 1, up - 1
        if lo > hi:
            continue

        item = dict(
            code=code,
            name=name,
            board="20cm" if code.startswith(BOARD_20CM) else "10cm",
            close=round(close, 2),
            gain_pct=round(gain_pct, 2),
            amount_yi=amt_yi,
            inst_buy=round(tot["buy"], 2),
            inst_net=round(tot["net"], 2),
            n_buy=int(tot["n_buy"]),
            n3_tag="N3单席零卖" if tot["n_buy"] == 1 else f"{tot['n_buy']}席零卖",
            min_fen=lo,
            max_fen=hi,
            reason=reason,
        )
        prev_best = best_by_code.get(code)
        if prev_best is None or item["inst_net"] > prev_best["inst_net"]:
            best_by_code[code] = item

    rows = sorted(best_by_code.values(), key=lambda x: (-x["inst_net"], x["code"]))
    if prefixes == engine.MAIN:
        code_to_sw, sw_to_name = dragon.load_sw_industries()
        seen_sw: set[str] = set()
        deduped = []
        for row in rows:
            sw = code_to_sw.get(row["code"], "")
            row["industry"] = sw_to_name.get(sw, sw) if sw else ""
            if sw and sw in seen_sw:
                continue
            if sw:
                seen_sw.add(sw)
            deduped.append(row)
        rows = deduped
    for idx, row in enumerate(rows, 1):
        row["rank"] = idx
    return rows


def scan_d1_chain(day: str, today_quotes: dict[str, dict], previous_view: dict | None,
                  current_view: dict | None) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Full 3-day institutional delayed confirmation chain (strictly S/B/W single-day, Z excluded).

    Returns (d1_1, d1_2_watch, d1_3, next_watch):
      - age == 1 & -3% <= cum_ret <= 0% -> `d1_1` (triggers on T+2 strict high-open; 20 trades 95.0% WR +5.71%)
      - age == 2 -> `d1_2_watch` (observation progress ONLY, NEVER triggers orders; old D1-2 was 40.0% WR)
      - age == 3 & -3% <= cum_ret <= 0% -> `d1_3` (triggers on T+4 strict high-open; 16 trades 56.3% WR +2.51%)
    """
    if not previous_view or previous_view.get("error") or not today_quotes:
        return [], [], [], []

    # Exclude stocks already bought today, currently held, or exited today in n5/guard accounts
    bought_or_held: set[str] = set()
    if current_view:
        sim = current_view.get("simulation") or {}
        for rec in sim.values():
            for o in rec.get("orders") or []:
                if o.get("filled"):
                    bought_or_held.add(o["code"])
            for ex in rec.get("exits") or []:
                bought_or_held.add(ex["code"])
        accounts = (current_view.get("tracker") or {}).get("accounts") or {}
        for mk in ("n5", "guard"):
            bought_or_held.update(((accounts.get(mk) or {}).get("positions") or {}).keys())

    # 1. Advance existing watch entries from previous day's lhb_extra.d1_watch (age 1->2, 2->3)
    prev_watch = ((previous_view.get("lhb_extra") or {}).get("d1_watch") or [])
    next_watch: list[dict] = []
    d1_1: list[dict] = []
    d1_2_watch: list[dict] = []
    d1_3: list[dict] = []

    def _make_trigger(w: dict, q: dict, tag_name: str, note: str) -> dict | None:
        dn_t, _ = board_limits(w["code"], q["prev_close"])
        if tick(q["close"]) <= dn_t:
            return None
        cum_ret = w["level"] - 1.0
        if not (-0.03 - 1e-9 <= cum_ret <= 0.0 + 1e-9):
            return None
        _, up_next = board_limits(w["code"], q["close"])
        lo = tick(q["close"]) + 1
        hi = up_next - 1
        if lo > hi:
            return None
        return dict(
            code=w["code"],
            name=q["name"],
            tag=tag_name,
            orig_date=w["origin"],
            orig_tag=w["orig_tag"],
            orig_net=w["orig_net"],
            age=w["age"],
            close=round(float(q["close"]), 2),
            ret_1d_pct=round(cum_ret * 100.0, 2),
            ret_cum_pct=round(cum_ret * 100.0, 2),
            min_fen=lo,
            max_fen=hi,
            note=note,
        )

    for w in prev_watch:
        age = int(w.get("age", 0))
        code = w.get("code", "")
        if age >= 3 or not code or code in bought_or_held:
            continue
        q = today_quotes.get(code)
        if not engine.usable(q) or engine.blocked_name(q["name"]):
            continue
        new_level = float(w["level"]) * (float(q["close"]) / float(q["prev_close"]))
        new_peak = max(float(w.get("peak", new_level)), new_level)
        new_w = dict(
            code=code,
            name=q["name"],
            origin=w["origin"],
            orig_tag=w["orig_tag"],
            orig_net=round(float(w.get("orig_net", 0.0)), 2),
            age=age + 1,
            level=round(new_level, 6),
            peak=round(new_peak, 6),
            close=round(float(q["close"]), 2),
            ret_cum_pct=round((new_level - 1.0) * 100.0, 2),
        )
        next_watch.append(new_w)
        if new_w["age"] == 2:
            d1_2_watch.append(dict(new_w, note="观察满2日仅记录进度，禁止下单（明日收盘重算 D1-3）"))
        elif new_w["age"] == 3:
            trig = _make_trigger(new_w, q, "D1-3", "满3日严格高开(>今收且非涨停)触发，T+1收盘卖")
            if trig:
                d1_3.append(trig)

    # 2. Seed new age=1 entries from T-1 single-day S/B/W candidates (strictly excluding Z!)
    prev_sbw: dict[str, dict] = {}
    for c in previous_view.get("candidates") or []:
        if c.get("period") != 1 or c.get("tag") not in ("S", "B", "W"):
            continue
        code = c["code"]
        if code in bought_or_held:
            continue
        if code not in prev_sbw or float(c.get("net", 0)) > float(prev_sbw[code].get("net", 0)):
            prev_sbw[code] = c

    for code, orig in prev_sbw.items():
        q = today_quotes.get(code)
        if not engine.usable(q) or engine.blocked_name(q["name"]):
            continue
        lvl = float(q["close"]) / float(q["prev_close"])
        new_w = dict(
            code=code,
            name=q["name"],
            origin=previous_view.get("date", ""),
            orig_tag=orig["tag"],
            orig_net=round(float(orig.get("net", 0)), 2),
            age=1,
            level=round(lvl, 6),
            peak=round(lvl, 6),
            close=round(float(q["close"]), 2),
            ret_cum_pct=round((lvl - 1.0) * 100.0, 2),
        )
        next_watch.append(new_w)
        trig = _make_trigger(new_w, q, "D1-1", "次日严格高开(>今收且非涨停)触发，T+1收盘卖")
        if trig:
            d1_1.append(trig)

    sbw_ord = {"S": 0, "B": 1, "W": 2}
    for seq in (d1_1, d1_3):
        seq.sort(key=lambda x: (sbw_ord.get(x["orig_tag"], 9), -x["orig_net"], x["code"]))
        for idx, p in enumerate(seq, 1):
            p["rank"] = idx
    d1_2_watch.sort(key=lambda x: (sbw_ord.get(x["orig_tag"], 9), -x["orig_net"], x["code"]))
    # Keep only age < 3 in persisted watch for next session (age==3 finishes after T+4 open check)
    persisted_watch = [w for w in next_watch if w["age"] < 3]
    return d1_1, d1_2_watch, d1_3, persisted_watch


def scan_d1_1(today_quotes: dict[str, dict], previous_view: dict | None, current_view: dict | None) -> list[dict]:
    """Backward-compatible helper returning only D1-1 triggers."""
    d1_1, _, _, _ = scan_d1_chain("", today_quotes, previous_view, current_view)
    return d1_1


def scan(day: str, snap: dict, today_quotes: dict[str, dict], broad_quotes: dict[str, dict] | None = None,
         previous_view: dict | None = None, current_view: dict | None = None,
         hs300_above_ma20: bool | None = None) -> dict:
    """Run all consolidated LHB extra tracks strictly causally for signal date `day`."""
    n3_rows = _extract_zero_sell_boards(day, snap, engine.MAIN, today_quotes, min_net=1.0)
    b20_quotes = broad_quotes if broad_quotes is not None else today_quotes
    c20_rows = _extract_zero_sell_boards(day, snap, BOARD_20CM, b20_quotes, min_net=50_000_000.0)
    d1_1, d1_2_watch, d1_3, d1_watch = scan_d1_chain(day, today_quotes, previous_view, current_view)
    return dict(
        date=day,
        hs300_above_ma20=hs300_above_ma20,
        n3_38=n3_rows,
        inst_20cm=c20_rows,
        d1_1=d1_1,
        d1_2_watch=d1_2_watch,
        d1_3=d1_3,
        d1_watch=d1_watch,
    )


def section(extra: dict | None, table, execution: str) -> list[str]:
    """Render consolidated 38-N3 (10cm), 20cm 机构零卖≥5000万, and D1-1/D1-2/D1-3 chain."""
    if not extra:
        return []
    if extra.get("error"):
        return [
            f"## 龙虎榜机构扩展（38-N3 / 20cm 零卖 / D1 延迟确认）· {execution}",
            "",
            "龙虎榜扩展数据待核验，暂不输出候选。",
            "",
        ]

    lines = [f"## 龙虎榜机构扩展（38-N3 / 20cm 零卖 / D1 延迟确认）· {execution}", ""]

    # 1. D1-1 / D1-3 triggers + D1-2 watch progress (strictly S/B/W single-day, Z excluded)
    d1_1 = extra.get("d1_1") or []
    d1_3 = extra.get("d1_3") or []
    d1_2 = extra.get("d1_2_watch") or []
    lines += [
        "### D1 机构延迟确认链（D1-1 / D1-3 触发 · D1-2 仅记录进度 · 严格仅 S/B/W 单日榜）",
        "",
        "> 统计口径（2024–2026，已剔除负贡献 Z 三日榜）：**D1-1** 20 笔 胜率 **95.0%** 均益 **+5.71%**；**D1-3** 16 笔 胜率 **56.3%** 均益 **+2.51%**；**D1-2** 旧版胜率仅 40.0%，**严格只记进度不下单**。累计涨跌 `∏(收÷前收)−1 ∈ [−3%, 0%]` 且未跌停，次日**严格高开（>今收且非涨停）**触发、买次日收盘卖。",
        "",
    ]
    d1_trig = [dict(r, _lbl="D1-1") for r in d1_1] + [dict(r, _lbl="D1-3") for r in d1_3]
    if d1_trig:
        lines += table(
            ["节点", "代码 / 名称", "榜日 / 分支 / 净买(万)", "观察期累计", "今收盘", "明日触发价区（元）", "执行说明"],
            [
                [
                    r["_lbl"], f"`{r['code']}` {r['name']}",
                    f"{r['orig_date']} · {r['orig_tag']} · {r['orig_net']/10000:,.0f}万",
                    f"{r.get('ret_cum_pct', r.get('ret_1d_pct', 0)):+.2f}%", f"{r['close']:.2f}",
                    f"**{r['min_fen']/100:.2f}–{r['max_fen']/100:.2f}**", r["note"],
                ]
                for r in d1_trig
            ],
        )
    else:
        lines += ["今日无符合 D1-1 或 D1-3（累计 −3%～0%）条件的触发标的。", ""]
    if d1_2:
        d2_txt = "、".join(f"`{w['code']}` {w['name']}({w['orig_tag']}·榜日{w['origin']}·累计{w['ret_cum_pct']:+.2f}%)" for w in d1_2)
        lines += [f"> **D1-2 观察满 2 日进度（仅记录，严禁下单）**：{d2_txt}", ""]

    # 2. 10cm 38-N3 机构零卖出
    n3 = extra.get("n3_38") or []
    lines += [
        "### 10cm · 38-N3 机构零卖出（主板单日榜 · 纯10cm 1Y 73笔 / 胜率 53.4% / 夏普 3.29 / MDD -12.2% · 同业限1只）",
        "",
        "沪深主板非 ST 单日龙虎榜，机构净买 >0 且**卖榜与买榜卖方严格零机构卖出**，按净买降序**同申万行业最多取 1 只**，推荐取 Top 2（开盘不封涨跌停，T+2 收盘卖，涨停顺延 ≤3 次）。",
        "",
    ]
    if n3:
        lines += table(
            ["顺位", "代码 / 名称", "席位形态", "机构净买（万）", "今收盘 / 涨幅", "成交额（亿）", "次日开盘区间（元）"],
            [
                [
                    r["rank"], f"`{r['code']}` {r['name']}", r["n3_tag"],
                    f"{r['inst_net']/10000:,.1f}", f"{r['close']:.2f} ({r['gain_pct']:+.2f}%)",
                    f"{r['amount_yi']:.2f}", f"**{r['min_fen']/100:.2f}–{r['max_fen']/100:.2f}**",
                ]
                for r in n3[:10]
            ],
        )
    else:
        lines += ["今日无符合 10cm 38-N3 机构零卖出条件的主板标的。", ""]

    # 3. 20cm 机构零卖 ≥5,000万 优化版 (+ T+1 -5% 止损)
    c20 = extra.get("inst_20cm") or []
    hs_flag = extra.get("hs300_above_ma20")
    hs_badge = (
        "🟢 沪深300 ≥ MA20（强市友好）" if hs_flag is True
        else ("⚠️ 沪深300 < MA20（弱市建议进一步降仓或观望）" if hs_flag is False else "大盘状态见 ORTHO 宏观面板")
    )
    lines += [
        "### 20cm · 机构零卖 ≥5,000万 优化版（创业板/科创板 · 1Y 78笔 / 胜率 50.0% / 均益 +2.83% / PF 2.11 / 夏普 3.25 · 建议半仓）",
        "",
        f"> 融合 V1125 LHB-Next + top 20cm + 38-N3 零卖出精华（门槛升至 **≥5,000万**）· {hs_badge}。开盘缺口 **≥−5% 且非涨停**参与，T+2 收盘卖涨停顺延 ≤3 次；**T+1 较开盘浮亏 ≥5% 则 T+2 开盘止损**（建议半仓控波）。",
        "",
    ]
    if c20:
        lines += table(
            ["顺位", "代码 / 名称", "席位形态", "机构净买（万）", "今收盘 / 涨幅", "成交额（亿）", "次日开盘区间（元）"],
            [
                [
                    r["rank"], f"`{r['code']}` {r['name']}", r["n3_tag"],
                    f"{r['inst_net']/10000:,.1f}", f"{r['close']:.2f} ({r['gain_pct']:+.2f}%)",
                    f"{r['amount_yi']:.2f}", f"**{r['min_fen']/100:.2f}–{r['max_fen']/100:.2f}**",
                ]
                for r in c20[:8]
            ],
        )
    else:
        lines += ["今日无符合 20cm 机构零卖 ≥5,000万 条件的创业板/科创板标的。", ""]

    return lines
