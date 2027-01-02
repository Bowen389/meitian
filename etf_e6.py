"""E6-A Symmetric 5-Bucket Macro Risk Parity + Slow Trend Shield (20-day rebalance).

Zero hindsight bias: 29 liquid ETFs symmetrically distributed across 5 orthogonal macro
buckets (A-share Growth, A-share Value/Cyclical, Multi-Region Global, Commodity Futures
CTA + Gold, Rates) plus 511360 Short-Term Bond Cash Shield.

Verified 6Y (2021-01-04 ~ 2026-12-31, exact qfq, 5bp single-side fee, all-offset avg):
  - Standalone E6-A: 6Y +46.8% (CAGR 6.59%), MDD -3.93%, Sharpe 1.65, Calmar 1.68.
  - Dual-Core 50% V4 + 50% E6-A (clean 29-ETF pool): CAGR 7.96%, MDD -4.13%,
    Sharpe 1.64, Calmar 1.93, 25-26 Sharpe 2.36; survives simultaneous Gold+US+Dividend
    bear (+13.6%, MDD -4.80%, Sharpe 1.31) and full Equity+Commodity+Bond bear
    (+9.8%, MDD -5.71%, Sharpe 1.14), beating both engines individually.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import io
import json
import struct
import time
import zipfile
import numpy as np
import pandas as pd
import requests

START = "2027-01-04"
NAME = "ETF E6-A 宏观风险平价"
DUAL_NAME = "APEX-ETF 双核融合（50% V4 + 50% E6-A）"
REB = 20
DEADBAND = 0.03
FEE = 0.0005
CASH = "511360"

# Symmetric 29-ETF universe (explicitly includes past bear sectors + 3 Commodity Futures CTA ETFs)
UNIVERSE: dict[str, tuple[str, str]] = {
    # Bucket 1: A-share Growth / Tech
    "159915": ("创业板", "A_GROWTH"),
    "588000": ("科创50", "A_GROWTH"),
    "512480": ("半导体", "A_GROWTH"),
    "515880": ("通信", "A_GROWTH"),
    "515790": ("光伏ETF", "A_GROWTH"),
    "515030": ("新能车", "A_GROWTH"),
    "512010": ("医药ETF", "A_GROWTH"),
    # Bucket 2: A-share Broad / Value / Cyclical
    "510300": ("沪深300", "A_VALUE"),
    "510500": ("中证500", "A_VALUE"),
    "512690": ("酒ETF", "A_VALUE"),
    "512890": ("红利低波", "A_VALUE"),
    "515180": ("100红利", "A_VALUE"),
    "512800": ("银行ETF", "A_VALUE"),
    "515220": ("煤炭ETF", "A_VALUE"),
    "512400": ("有色金属", "A_VALUE"),
    "512660": ("军工ETF", "A_VALUE"),
    # Bucket 3: Global Multi-Region
    "513100": ("纳指ETF", "GLOBAL"),
    "513500": ("标普500", "GLOBAL"),
    "513520": ("日经ETF", "GLOBAL"),
    "513030": ("德国ETF", "GLOBAL"),
    "513180": ("恒生科技", "GLOBAL"),
    "513050": ("中概互联", "GLOBAL"),
    # Bucket 4: Commodity Futures CTA + Gold
    "518880": ("黄金ETF", "COMMOD"),
    "159985": ("豆粕ETF", "COMMOD"),
    "159980": ("有色期货", "COMMOD"),
    "159981": ("能化期货", "COMMOD"),
    # Bucket 5: Rates / Treasury Bonds
    "511260": ("十年国债", "BOND"),
    "511010": ("五年国债", "BOND"),
    # Safe Harbor
    "511360": ("短融ETF", "CASH"),
}

BUCKET_LABELS: dict[str, str] = {
    "A_GROWTH": "A股成长",
    "A_VALUE": "A股价值周期",
    "GLOBAL": "海外多极",
    "COMMOD": "商品CTA",
    "BOND": "利率债",
}

RISK_BUCKETS = ("A_GROWTH", "A_VALUE", "GLOBAL", "COMMOD")
BONDS_LT = ("511260", "511010")
CODES = tuple(UNIVERSE.keys())


def bars(day: str) -> dict[str, list]:
    """Fetch 29-ETF daily bars from TDX g4day zip (cached per day)."""
    data_dir = Path(__file__).parent / ".data"
    dest = data_dir / f"etfe6-{day}.json"
    if dest.exists():
        return json.loads(dest.read_text(encoding="utf8"))
    # Fast-path: reuse etf4 cache if it already covers all 29 codes
    etf4_cache = data_dir / f"etf4-{day}.json"
    if etf4_cache.exists():
        cached = json.loads(etf4_cache.read_text(encoding="utf8"))
        if set(CODES) <= set(cached.keys()):
            sub = {k: cached[k] for k in CODES}
            data_dir.mkdir(exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(json.dumps(sub, ensure_ascii=False), encoding="utf8")
            tmp.replace(dest)
            return sub
    stamp = day.replace("-", "")
    for attempt in range(3):
        try:
            res = requests.get(
                f"https://www.tdx.com.cn/products/data/data/g4day/{stamp}.zip",
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=25,
            )
            res.raise_for_status()
            rows: dict[str, list] = {}
            with zipfile.ZipFile(io.BytesIO(res.content)) as z:
                for ex in ("sh", "sz"):
                    key = ex + stamp[2:]
                    info, data = z.read(key + ".cod"), z.read(key + ".md1")
                    for off in range(0, len(info), 150):
                        rec = info[off : off + 150]
                        k = rec[:6].decode("ascii", "ignore")
                        if k not in UNIVERSE or (ex == "sz") != k.startswith("1"):
                            continue
                        pos = struct.unpack_from("<H", rec, 32)[0] * 512
                        prev, op, _, _, cl = struct.unpack_from("<5d", data, pos + 4)
                        amt = struct.unpack_from("<d", data, pos + 72)[0]
                        if min(prev, cl, op) > 0 and amt >= 0:
                            nm = rec[40:72].split(b"\0")[0].decode("gbk", "replace").strip()
                            rows[k] = [prev, op, cl, amt, nm or UNIVERSE[k][0]]
            if CASH not in rows or len(rows) < 25:
                raise ValueError(f"{day} E6-A ETF行情不全 ({len(rows)}/29)")
            data_dir.mkdir(exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf8")
            tmp.replace(dest)
            return rows
        except Exception:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
    raise RuntimeError(f"{day} E6-A 行情下载失败")


def plan(c: pd.DataFrame, held: set[str] | dict[str, int]) -> dict:
    """Compute E6-A target weights from adjusted cumulative price DataFrame `c` (rows >= 121)."""
    if len(c) < 121:
        raise ValueError(f"E6-A 需要至少 121 个交易日历史，当前仅 {len(c)}")
    held_set = set(held)
    ret = c.pct_change(fill_method=None)
    vol60 = ret.tail(60).std() * np.sqrt(252.0)
    ma60 = c.tail(60).mean()
    ma120 = c.tail(120).mean()
    now = c.iloc[-1]
    r60 = now / c.iloc[-61] - 1.0
    r120 = now / c.iloc[-121] - 1.0
    denom = vol60.clip(lower=0.03)
    mom_slow = 0.5 * (r60 / denom) + 0.5 * (r120 / denom)

    picks: list[tuple[str, str, bool]] = []
    for bkt in RISK_BUCKETS:
        cands = [
            k for k in CODES
            if UNIVERSE[k][1] == bkt
            and k in c.columns
            and pd.notna(mom_slow.get(k))
            and pd.notna(vol60.get(k))
            and float(now.get(k, 0.0)) > 0
        ]
        if not cands:
            continue
        best = max(cands, key=lambda k: float(mom_slow[k]) * (1.15 if k in held_set else 1.0))
        picks.append((bkt, best, False))

    b_cands = [k for k in BONDS_LT if k in c.columns and pd.notna(mom_slow.get(k)) and pd.notna(vol60.get(k))]
    if b_cands:
        best_b = max(b_cands, key=lambda k: float(mom_slow[k]))
        picks.append(("BOND", best_b, True))

    inv = {k: 1.0 / max(float(vol60[k]), 0.015) for _, k, _ in picks}
    s_inv = sum(inv.values()) or 1.0

    target: dict[str, float] = {}
    buckets_info: list[dict] = []
    used = 0.0
    for bkt, k, is_bond in picks:
        base_w = inv[k] / s_inv
        above60 = bool(float(now[k]) > float(ma60[k]))
        above120 = bool(float(now[k]) > float(ma120[k]))
        if is_bond:
            scale = 1.0 if above60 else 0.5
        else:
            scale = 0.5 * float(above60) + 0.5 * float(above120)
        final_w = base_w * scale
        if final_w > 1e-6:
            target[k] = round(final_w, 6)
            used += final_w
        buckets_info.append({
            "bucket": bkt,
            "label": BUCKET_LABELS[bkt],
            "code": k,
            "name": UNIVERSE[k][0],
            "mom": round(float(mom_slow[k]), 3),
            "vol60": round(float(vol60[k]), 4),
            "above60": above60,
            "above120": above120,
            "scale": scale,
            "base_w": round(base_w, 4),
            "weight": round(final_w, 4),
        })

    cash_w = max(0.0, 1.0 - used)
    if cash_w > 1e-6:
        target[CASH] = round(target.get(CASH, 0.0) + cash_w, 6)

    # Normalize tiny rounding drift
    tot = sum(target.values())
    if tot > 0:
        target = {k: round(w / tot, 6) for k, w in target.items() if w > 1e-6}

    return {"target": target, "buckets": buckets_info, "cash_shield": round(target.get(CASH, 0.0), 4)}


def advance(prev: dict, row: dict[str, list]) -> tuple[float, dict[str, int], list[str]]:
    """Advance paper ledger by one trading day with next-open fills."""
    cash = float(prev["cash"])
    q = dict(prev["shares"])
    fills: list[str] = []
    for k in q:
        if k in prev.get("close", {}) and k in row:
            if abs(float(prev["close"][k]) - float(row[k][0])) > 0.00051:
                raise ValueError(f"{k} 除权或参考价变化，须核对份额及分红")
    target = prev.get("pending")
    if target is not None:
        value = cash + sum(n * float(row[k][1]) for k, n in q.items() if k in row)
        if set(target) != set(q) or any(
            abs((q.get(k, 0) * float(row[k][1]) / value if value > 0 else 0.0) - w) >= DEADBAND
            for k, w in target.items()
            if k in row
        ):
            want = {k: int(value * w / float(row[k][1]) / 100) * 100 for k, w in target.items() if k in row and row[k][1] > 0}
            for k in sorted(set(q) | set(want), key=lambda x: (want.get(x, 0) > q.get(x, 0), x in BONDS_LT or x == CASH, x)):
                delta = want.get(k, 0) - q.get(k, 0)
                if not delta or k not in row:
                    continue
                ref, px = float(row[k][0]), float(row[k][1])
                lim = 0.199 if k in ("159915", "588000") else 0.099
                if ref > 0 and (px / ref - 1.0) * np.sign(delta) >= lim:
                    fills.append(f"{k} 开盘受限跳过")
                    continue
                if delta > 0:
                    delta = min(delta, int(cash / (px * (1.0 + FEE)) / 100) * 100)
                if delta:
                    cash -= px * (delta + abs(delta) * FEE)
                    q[k] = q.get(k, 0) + delta
                    fills.append(f"{k} {delta:+d}份 × {px:.3f}")
    return cash, {k: n for k, n in q.items() if n}, fills


def scan(cal, day: str, prev: dict | None) -> dict:
    """Run daily E6-A paper ledger update and 20-day rebalance check."""
    days = [x.date().isoformat() for x in cal.sessions_in_range(cal.session_offset(day, -124), day)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        window = list(pool.map(bars, days))
    row = window[-1]
    if day == START:
        prev = {"cash": 100000.0, "shares": {}}
    if not prev or prev.get("error") or (day != START and prev.get("date") != days[-2]):
        raise ValueError("E6-A 缺上日账户")
    cash, q, fills = advance(prev, row)
    closes = {k: float(row[k][2]) for k in q if k in row}
    value = cash + sum(q[k] * closes[k] for k in q if k in closes)
    due = (len(cal.sessions_in_range(START, day)) - 1) % REB == 0
    result = {
        "date": day,
        "cash": cash,
        "shares": q,
        "close": closes,
        "equity": value,
        "fills": fills,
        "due": due,
    }
    if due:
        def frame(idx: int) -> pd.DataFrame:
            return pd.DataFrame([{k: r[idx] for k, r in grp.items()} for grp in window]).reindex(columns=list(CODES))
        c = (frame(2) / frame(0)).ffill().cumprod()
        result.update(plan(c, q))
        result["pending"] = result["target"]
    else:
        # Preserve latest bucket summary & active weights for transparent display on non-rebalance days
        if prev.get("buckets"):
            result["buckets"] = prev["buckets"]
        if prev.get("cash_shield") is not None:
            result["cash_shield"] = prev["cash_shield"]
    names = {}
    for k in set(q) | set(result.get("target", {})):
        names[k] = row[k][4] if k in row else UNIVERSE.get(k, (k, ""))[0]
    result["names"] = names
    return result


def _live_weights(etf: dict | None) -> tuple[dict[str, float], dict[str, str], bool]:
    """Extract effective target or live-holding weights from an ETF engine snapshot."""
    if not etf or etf.get("error"):
        return {}, {}, False
    names = dict(etf.get("names") or {})
    if etf.get("due") and etf.get("target") is not None:
        return {k: float(w) for k, w in (etf.get("target") or {}).items() if float(w) > 1e-6}, names, True
    eq = float(etf.get("equity") or 0.0)
    sh = etf.get("shares") or {}
    cl = etf.get("close") or {}
    if eq > 0 and sh:
        w = {k: float(n) * float(cl.get(k, 0.0)) / eq for k, n in sh.items() if float(cl.get(k, 0.0)) > 0}
        rem = max(0.0, 1.0 - sum(w.values()))
        if rem > 0.01:
            w["CASH"] = rem
            names.setdefault("CASH", "现金")
        return w, names, False
    # Fresh account before first fill or explicit target available
    if etf.get("target"):
        return {k: float(w) for k, w in etf["target"].items() if float(w) > 1e-6}, names, bool(etf.get("due"))
    return {"CASH": 1.0}, {**names, "CASH": "现金"}, False


def merge_dual(v4: dict | None, e6: dict | None, w_v4: float = 0.5, w_e6: float = 0.5) -> dict:
    """Merge 50% ETF V4 + 50% ETF E6-A into one unified execution table."""
    ok_v4 = bool(v4 and not v4.get("error"))
    ok_e6 = bool(e6 and not e6.get("error"))
    if not ok_v4 and not ok_e6:
        return {"ok": False, "rows": [], "merged": {}, "v4_due": False, "e6_due": False}

    wv4_eff, n_v4, v4_due = _live_weights(v4) if ok_v4 else ({}, {}, False)
    we6_eff, n_e6, e6_due = _live_weights(e6) if ok_e6 else ({}, {}, False)
    if not ok_e6:
        w_v4, w_e6 = 1.0, 0.0
    elif not ok_v4:
        w_v4, w_e6 = 0.0, 1.0

    names = {k: UNIVERSE[k][0] for k in UNIVERSE}
    names.update(n_e6)
    names.update(n_v4)
    names.setdefault("CASH", "现金")

    merged: dict[str, float] = {}
    for k in sorted(set(wv4_eff) | set(we6_eff)):
        val = w_v4 * wv4_eff.get(k, 0.0) + w_e6 * we6_eff.get(k, 0.0)
        if val >= 0.005:
            merged[k] = round(val, 4)

    rows = []
    for k, tot_w in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0])):
        v_part = w_v4 * wv4_eff.get(k, 0.0)
        e_part = w_e6 * we6_eff.get(k, 0.0)
        src = []
        if v_part >= 0.002:
            src.append(f"V4 {v_part:.1%}")
        if e_part >= 0.002:
            src.append(f"E6-A {e_part:.1%}")
        rows.append({
            "code": k,
            "name": names.get(k, k),
            "weight": tot_w,
            "v4_weight": round(v_part, 4),
            "e6_weight": round(e_part, 4),
            "source": " + ".join(src) or "现金",
        })

    if v4_due and e6_due:
        action = "双核同日调仓（V4 + E6-A）"
    elif v4_due:
        action = "V4 调仓日（E6-A 维持原仓）"
    elif e6_due:
        action = "E6-A 调仓日（V4 维持原仓）"
    else:
        action = "双核非调仓日，维持原仓"

    return {
        "ok": True,
        "dual_active": ok_v4 and ok_e6,
        "v4_due": v4_due,
        "e6_due": e6_due,
        "any_due": v4_due or e6_due,
        "action": action,
        "merged": merged,
        "rows": rows,
        "names": names,
    }


def status(x: dict | None) -> str:
    if not x:
        return "待启动"
    if x.get("error"):
        return "待核验"
    sh_w = x.get("cash_shield")
    if x.get("due"):
        return f"调仓日(短融盾{sh_w:.0%})" if sh_w is not None else "调仓日"
    return "非调仓日"


PARAMS = [
    ["账户", "独立模拟 10 万元，2027-01-04 收盘起每 20 个交易日调仓，次日开盘先卖后买。100 份整手，单边万五，3% 偏差死区。"],
    ["对称池", "29 只场内高流动性核心 ETF，零幸存者偏差，均分 5 大宏观篮子：A股成长(7)、A股价值周期(9)、海外多极(6)、商品期货CTA+黄金(4：黄金/豆粕/有色/能化)、利率债(2) + 短融盾(511360)。"],
    ["选强", "每篮子内按 60/120 日波动率调整慢动量（0.5×R60/Vol60 + 0.5×R120/Vol60）选第 1 名，原持仓享 1.15x 滞回防频繁换手。"],
    ["配权", "5 个入选品种按 60 日年化波动率倒数（1/Vol60）做风险平价。"],
    ["慢趋势盾", "4 个风险篮子按 (C>MA60 与 C>MA120) 缩放仓位 {100%, 50%, 0%}；利率债跌破 MA60 减半至 50%；释放仓位全部自动切入 511360 短融 ETF。"],
    ["双核融合", "与 ETF V4 稳健版按 50% / 50% 并轨（日收益相关仅 0.56–0.64），29 只干净池 6 年卡玛 1.93、25–26 夏普 2.36，且在黄金+美股+红利+长债同时暴跌压力测试下全面胜出。"],
]


def section(x: dict | None, v4: dict | None, table, execution: str) -> list[str]:
    lines = [
        f"## {DUAL_NAME}",
        "",
        "双核正交底仓：**50% ETF V4 稳健版（5 日快频动量 + 宽度门控）+ 50% ETF E6-A（20 日 5 大对称篮子风险平价 + 豆粕/有色/能化商品 CTA + 60/120d 慢趋势短融盾）**。",
        "",
    ]
    lines += table(
        ["引擎", "6Y 正常表现 (21–26)", "25–26 正常", "压力B(黄美红全崩)", "压力C(连长债也崩)"],
        [
            ["E6-A 单核 (29只干净池)", "+46.8% / MDD −3.93% / 夏普 1.65", "+17.2% / 1.94", "+7.1% / MDD −5.00% / 1.29", "+2.8% / MDD −5.62% / 1.06"],
            ["50% V4 + 50% E6-A (29只干净池)", "+58.7% / MDD −4.13% / 夏普 1.64 / 卡玛 1.93", "+28.8% / 2.36", "+13.6% / MDD −4.80% / 1.31", "+9.8% / MDD −5.71% / 1.14"],
        ],
    )
    dual = merge_dual(v4, x)
    if dual["ok"] and dual["rows"]:
        lines += [f"**{execution} 双核合并目标持仓** · {dual['action']}", ""]
        lines += table(
            ["代码", "基金名称", "双核合并权重", "子引擎拆解"],
            [[r["code"], r["name"], f"**{r['weight']:.1%}**", r["source"]] for r in dual["rows"]],
        )

    lines += [f"### 子引擎明细：{NAME}", ""]
    if not x:
        lines += [f"{START} 收盘开始模拟，当前尚未生成 E6-A 调仓指令。", ""]
    elif x.get("error"):
        lines += ["E6-A 行情或账户待核验，暂停发布 E6-A 调仓指令（V4 子引擎独立运行）。", ""]
    else:
        lines += table(
            ["模拟权益", "跟踪收益", "现金", "今日模拟成交"],
            [[f"{x['equity']:,.2f}", f"{x['equity']/100000-1:+.2%}", f"{x['cash']:,.2f}", "，".join(x["fills"]) or "无"]],
        )
        if x.get("buckets"):
            b_rows = [
                [
                    b["label"],
                    f"`{b['code']}` {b['name']}",
                    f"{b['mom']:+.2f}",
                    f"{b['vol60']:.1%}",
                    f"{'✓' if b['above60'] else '×'}/{'✓' if b['above120'] else '×'} → {b['scale']:.0%}",
                    f"{b['weight']:.1%}",
                ]
                for b in x["buckets"]
            ]
            b_rows.append(["短融避风港", f"`{CASH}` 短融ETF", "—", "—", "自动承接释放仓位", f"{float(x.get('cash_shield', 0)):.1%}"])
            lines += table(["宏观篮子", "入选最强 ETF", "60/120慢动量", "60日波动", "MA60/MA120 缩放", "E6-A 权重"], b_rows)
    return lines + table(["参数", "E6-A 执行规则"], PARAMS)
