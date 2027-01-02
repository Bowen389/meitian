"""龙空龙 V9.4-Pro + 申万行业次高 · 每日盘后预选引擎（严格无未来函数）。

模块优先级（同日多信号排序）：
  1. A / A2 · 最高龙（卡位，含盘后可提前挂涨停-1分的结构预选）
  2. A · 最高龙（独高：并列胜出 / 连续，T 日成交额 >= max(6亿, 市场 P85)）
  3. A · 最高龙（并列，T 日成交额 >= max(6亿, 市场 P92)）
  4. B · 次高容量王 #1（H-1 梯队成交额第 1，>= max(6亿, P90)，情绪非高潮/分歧，纯量价）
  5. B2 · 申万行业次高（H-1 行业最高且行业内 >=2 涨停，>= max(6亿, P90)，情绪启动/发酵，实盘可结合主线判断）
  6. C · 去重首阴转强（T-1 为 3~5 板最高板，T 日断板未跌停，>= max(6亿, P95)，前日无 A 信号）
"""
from __future__ import annotations

import csv
import logging
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
import math
from pathlib import Path
import numpy as np

from opening_prices import board_limits, cents as tick

ROOT = Path(__file__).resolve().parent
MAIN = ("000", "001", "002", "003", "600", "601", "603", "605")
HISTORY_SPAN = 125

# 固定历史回测摘要（2025-01-01 至 2026-12-25，2 槽固定本金单利，含万十一费用 + 0.30% 滑点）
DRAGON_HISTORY = {
    "version": "V9.4-Pro+行业",
    "period": "2025-01-01 至 2026-12-25",
    "trades": 88,
    "mean_pct": 6.87,
    "win_pct": 80.68,
    "simple_2slot_pct": 280.8,
    "mdd_pct": 10.1,
    "sharpe": 4.19,
    "core_trades": 79,
    "core_mean_pct": 7.20,
    "core_win_pct": 82.28,
    "core_simple_2slot_pct": 266.5,
}


def load_sw_industries(path: Path | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Load Shenwan secondary industry code and Chinese name per mainboard stock."""
    p = path or (ROOT / "sw_industries.csv")
    code_to_sw: dict[str, str] = {}
    sw_to_name: dict[str, str] = {}
    if not p.is_file():
        return code_to_sw, sw_to_name
    with p.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            c = row["code"].strip()
            sw = row["sw_code"].strip()
            nm = row.get("sw_name", "").strip()
            if c and sw:
                code_to_sw[c] = sw
                if nm:
                    sw_to_name[sw] = nm
    return code_to_sw, sw_to_name


def _blocked_st(name: str) -> bool:
    u = str(name or "").upper().replace(" ", "")
    return "ST" in u or "退" in u


def _rolling_pct(arr: np.ndarray, window: int = 120, min_valid: int = 60) -> np.ndarray:
    out = np.full(len(arr), 0.5, dtype=np.float64)
    for t in range(len(arr)):
        v = arr[t]
        if np.isnan(v):
            continue
        w = arr[max(0, t - window + 1) : t + 1]
        w = w[~np.isnan(w)]
        if len(w) < min_valid:
            continue
        less = int(np.sum(w < v))
        eq = int(np.sum(w == v))
        out[t] = (less + 0.5 * (eq - 1)) / (len(w) - 1) if len(w) > 1 else 0.5
    return out


def _dec(x) -> Decimal:
    return Decimal(str(x))


def _fen(price: Decimal, mode=ROUND_HALF_UP) -> int:
    return int((price * 100).to_integral_value(rounding=mode))


def gap_price_band(code: str, close_price: float, kind: str) -> tuple[int, int] | None:
    """Compute exact inclusive next-day legal opening price band in integer cents (分).

    kind:
      - 'core': [+2.5%, +7.0%] (inclusive both ends), strictly inside (dn, up)
      - 'ext':  [+2.5%, +5.0%) (inclusive 2.5%, strictly < 5.0%), strictly inside (dn, up)
      - 'sy':   [+3.0%, +7.0%) (inclusive 3.0%, strictly < 7.0%), strictly inside (dn, up)
      - 'struct': pre-order limit = up - 1 fen; fills when dn < open < up - 1 fen -> [dn+1, up-2]
    """
    ref = _dec(close_price)
    if not ref.is_finite() or ref <= 0:
        return None
    dn, up = board_limits(code, ref)
    lo, hi = dn + 1, up - 1
    if kind == "core":
        lo = max(lo, _fen(ref * _dec("1.025"), ROUND_CEILING))
        hi = min(hi, _fen(ref * _dec("1.070"), ROUND_FLOOR))
    elif kind == "ext":
        lo = max(lo, _fen(ref * _dec("1.025"), ROUND_CEILING))
        hi = min(hi, _fen(ref * _dec("1.050"), ROUND_CEILING) - 1)
    elif kind == "sy":
        lo = max(lo, _fen(ref * _dec("1.030"), ROUND_CEILING))
        hi = min(hi, _fen(ref * _dec("1.070"), ROUND_CEILING) - 1)
    elif kind == "struct":
        lo = dn + 1
        hi = up - 2
    else:
        raise ValueError("未知龙空龙买点类型: " + kind)
    return (lo, hi) if lo <= hi else None


def _build_matrices(days: list[str], quotes_by_day: dict[str, dict[str, dict]]):
    """Build aligned (T, N) exact-cent numpy arrays from daily quote dicts."""
    codes_set = set()
    for d in days:
        for c in quotes_by_day.get(d, {}):
            if c.startswith(MAIN) and len(c) == 6 and c.isdigit():
                codes_set.add(c)
    codes = sorted(codes_set)
    code_to_j = {c: i for i, c in enumerate(codes)}
    T, N = len(days), len(codes)

    O = np.zeros((T, N), dtype=np.int32)
    H = np.zeros((T, N), dtype=np.int32)
    L = np.zeros((T, N), dtype=np.int32)
    C = np.zeros((T, N), dtype=np.int32)
    PC = np.zeros((T, N), dtype=np.int32)
    AMT = np.full((T, N), np.nan, dtype=np.float64)
    VOL = np.full((T, N), np.nan, dtype=np.float64)
    ST = np.zeros((T, N), dtype=bool)
    NAMES = [[""] * N for _ in range(T)]

    for t, d in enumerate(days):
        day_q = quotes_by_day.get(d, {})
        for c, q in day_q.items():
            j = code_to_j.get(c)
            if j is None:
                continue
            try:
                op, hi, lo, cl = q["open"], q["high"], q["low"], q["close"]
                pc, vol, amt = q["prev_close"], q["volume"], q["amount"]
            except KeyError:
                continue
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (op, hi, lo, cl, pc, vol, amt)):
                continue
            if cl <= 0 or op <= 0 or pc <= 0 or vol <= 0:
                continue
            O[t, j] = int(round(op * 100))
            H[t, j] = int(round(hi * 100))
            L[t, j] = int(round(lo * 100))
            C[t, j] = int(round(cl * 100))
            PC[t, j] = int(round(pc * 100))
            VOL[t, j] = float(vol)
            AMT[t, j] = float(amt)
            nm = str(q.get("name") or "").strip()
            NAMES[t][j] = nm
            if _blocked_st(nm):
                ST[t, j] = True

    return codes, O, H, L, C, PC, AMT, VOL, ST, NAMES


def _prev_valid_vol(VOL: np.ndarray) -> np.ndarray:
    T, N = VOL.shape
    prev = np.full((T, N), np.nan, dtype=np.float64)
    last = np.full(N, np.nan, dtype=np.float64)
    for t in range(T):
        prev[t] = last
        m = (~np.isnan(VOL[t])) & (VOL[t] > 0)
        last[m] = VOL[t, m]
    return prev


def _rolling_mean_20(AMT: np.ndarray) -> np.ndarray:
    T, N = AMT.shape
    out = np.full((T, N), np.nan, dtype=np.float64)
    for t in range(T):
        w = AMT[max(0, t - 19) : t + 1]
        cnt = np.sum(~np.isnan(w), axis=0)
        s = np.nansum(w, axis=0)
        out[t] = np.where(cnt > 0, s / np.maximum(cnt, 1), np.nan)
    return out


def scan_dragon(
    day: str,
    days: list[str],
    quotes_by_day: dict[str, dict[str, dict]],
    sw_path: Path | None = None,
) -> dict:
    """Run strictly causal V9.4-Pro + 申万行业次高 post-market screening for signal day T.

    Requires `days` sorted ascending with `days[-1] == day` (recommended >= 65 days, ideal 125 days).
    """
    if not days or days[-1] != day:
        raise ValueError("龙空龙日线窗口末尾日期与信号日不符")
    return _scan_window(days, _build_matrices(days, quotes_by_day), load_sw_industries(sw_path))


def _scan_window(days, matrices, industries, *, include_rs=True):
    day = days[-1]
    code_to_sw, sw_to_name = industries
    codes, O, H, L, C, PC, AMT, VOL, ST, NAMES = matrices
    T, N = C.shape
    if N == 0 or T < 2:
        raise ValueError("龙空龙有效主板日线不足")

    prev_vol = _prev_valid_vol(VOL)
    lim_up = (PC.astype(np.int64) * 110 + 50) // 100
    lim_dn = (PC.astype(np.int64) * 90 + 50) // 100
    valid_bar = (C > 0) & (PC > 0) & (~np.isnan(VOL)) & (VOL > 0)
    cum_cnt = np.cumsum(C > 0, axis=0)
    within_10 = valid_bar & (H <= lim_up) & (L >= lim_dn)

    # Use point-in-time ST name AND causal 60-day history (if window >= 60 days)
    min_hist = min(60, T)
    pool_valid = within_10 & (cum_cnt >= min_hist) & (~ST)

    is_zt = pool_valid & (C == lim_up)
    is_dt = pool_valid & (C == lim_dn)
    touch_zt = pool_valid & (H == lim_up)
    is_yizi = is_zt & (L == lim_up)

    boards = np.zeros((T, N), dtype=np.int16)
    yizi_cnt = np.zeros((T, N), dtype=np.int16)
    for t in range(T):
        if t == 0:
            boards[t] = is_zt[t].astype(np.int16)
            yizi_cnt[t] = is_yizi[t].astype(np.int16)
        else:
            boards[t] = np.where(is_zt[t], boards[t - 1] + 1, 0)
            yizi_cnt[t] = np.where(is_zt[t], yizi_cnt[t - 1] + is_yizi[t].astype(np.int16), 0)

    H_mkt = boards.max(axis=1)
    amt20 = _rolling_mean_20(AMT)

    # Cross-sectional AMT percentile (0..100) per day
    amt_pct = np.full((T, N), np.nan, dtype=np.float64)
    pct_lines: dict[int, dict[str, float]] = {}
    for t in range(T):
        m = pool_valid[t] & (~np.isnan(AMT[t]))
        if int(m.sum()) > 10:
            vals = AMT[t, m]
            order = np.argsort(vals)
            ranks = np.empty_like(order, dtype=np.float64)
            ranks[order] = np.arange(len(vals)) / (len(vals) - 1) * 100.0
            amt_pct[t, m] = ranks
            if t >= T - 2:
                pct_lines[t] = {
                    f"p{p}": float(np.percentile(vals, p))
                    for p in (85, 90, 92, 95)
                }

    # 8-indicator 120-day rolling sentiment score & phase
    zt_cnt = is_zt.sum(axis=1).astype(np.float64)
    dt_cnt = is_dt.sum(axis=1).astype(np.float64)
    touch_cnt = touch_zt.sum(axis=1).astype(np.float64)
    seal_rate = np.divide(zt_cnt, touch_cnt, out=np.full(T, np.nan), where=touch_cnt > 0)
    ret = np.where(pool_valid, C / np.maximum(PC, 1) - 1.0, np.nan)
    yzt_prem = np.full(T, np.nan)
    high_prem = np.full(T, np.nan)
    promo_rate = np.full(T, np.nan)
    high_crash = np.full(T, np.nan)
    for t in range(1, T):
        m1 = is_zt[t - 1] & pool_valid[t]
        if m1.any():
            yzt_prem[t] = float(np.nanmean(ret[t, m1]))
        m2 = (boards[t - 1] >= 2) & pool_valid[t]
        if m2.any():
            high_prem[t] = float(np.nanmean(ret[t, m2]))
            high_crash[t] = float(np.mean(ret[t, m2] <= -0.07))
        if zt_cnt[t - 1] > 0:
            promo_rate[t] = float(np.sum(boards[t] >= 2) / zt_cnt[t - 1])

    score = (
        15.0 * _rolling_pct(zt_cnt)
        + 10.0 * (1.0 - _rolling_pct(dt_cnt))
        + 15.0 * _rolling_pct(seal_rate)
        + 15.0 * _rolling_pct(yzt_prem)
        + 15.0 * _rolling_pct(high_prem)
        + 10.0 * _rolling_pct(promo_rate)
        + 10.0 * _rolling_pct(H_mkt.astype(np.float64))
        + 10.0 * (1.0 - _rolling_pct(high_crash))
    )
    phases = ["低迷"] * T
    for t in range(T):
        s = float(score[t])
        ps = float(score[t - 1]) if t > 0 else 50.0
        if s <= 20.0:
            phases[t] = "冰点"
        elif ps < 40.0 and (s - ps) >= 10.0:
            phases[t] = "启动"
        elif s >= 80.0:
            phases[t] = "高潮"
        elif ps >= 50.0 and (ps - s) >= 10.0:
            phases[t] = "分歧"
        elif s >= 40.0:
            phases[t] = "发酵"
        else:
            phases[t] = "低迷"

    sw_arr = np.array([code_to_sw.get(c, "") for c in codes])

    # Step 1: Stateless reconstruction of yesterday's raw signals (signal day t_prev = T-2 -> buy day T-1)
    raw_A_prev: set[int] = set()
    raw_ind_prev: set[int] = set()
    if T >= 3:
        tp, dp = T - 2, T - 1
        ht_p = int(H_mkt[tp])
        ht_p2 = int(H_mkt[tp - 1])
        prev_top_p = np.where((boards[tp - 1] == ht_p2) & pool_valid[tp - 1])[0] if ht_p2 >= 1 else np.array([], dtype=int)
        prev_top_p_set = set(prev_top_p.tolist())
        all_prev_valid_p = (len(prev_top_p) > 0) and all(bool(pool_valid[tp, idx]) for idx in prev_top_p)
        max_h10_p = int(H_mkt[max(0, tp - 10) : tp].max()) if tp > 0 else 0
        base_ok_p = pool_valid[tp] & (C[tp] >= 300) & (amt20[tp] >= 3e7)

        if 2 <= ht_p <= 5:
            top_p = np.where((boards[tp] == ht_p) & pool_valid[tp])[0]
            for j in top_p:
                if not base_ok_p[j]:
                    continue
                if len(top_p) > 1:
                    path_p = "并列"
                elif j in prev_top_p_set:
                    path_p = "并列胜出" if len(prev_top_p) > 1 else "连续"
                else:
                    path_p = "卡位" if all_prev_valid_p else "独高非卡位"
                if O[dp, j] <= 0 or C[tp, j] <= 0 or PC[tp, j] <= 0 or np.isnan(prev_vol[tp, j]) or prev_vol[tp, j] <= 0:
                    continue
                gap_p = O[dp, j] / C[tp, j] - 1.0
                amp_p = (H[tp, j] - L[tp, j]) / PC[tp, j]
                vr_p = VOL[tp, j] / prev_vol[tp, j]
                hit_a = False
                if O[dp, j] < lim_up[dp, j] and O[dp, j] > lim_dn[dp, j]:
                    if amp_p >= 0.07 - 1e-9 and vr_p >= 1.6 - 1e-9 and (0.025 - 1e-9 <= gap_p <= 0.07 + 1e-9):
                        hit_a = True
                    elif 0.025 - 1e-9 <= gap_p < 0.05 - 1e-9:
                        hit_a = True
                if (not hit_a) and path_p == "卡位":
                    if (boards[tp, j] >= ht_p2 - 1) and (int(yizi_cnt[tp, j]) in (1, 2)) and (max_h10_p - int(boards[tp, j]) <= 2):
                        if O[dp, j] < lim_up[dp, j] - 1 and O[dp, j] > lim_dn[dp, j]:
                            hit_a = True
                if hit_a:
                    raw_A_prev.add(int(j))

        if (3 <= ht_p <= 6) and (phases[tp] in ("启动", "发酵")):
            sub_bp = ht_p - 1
            if 2 <= sub_bp <= 5:
                sub_p = np.where(base_ok_p & (boards[tp] == sub_bp) & (amt_pct[tp] >= 90) & (AMT[tp] >= 6e8))[0]
                for j in sub_p:
                    hy = sw_arr[j]
                    if not hy:
                        continue
                    same_hy = (sw_arr == hy) & pool_valid[tp]
                    if int(is_zt[tp, same_hy].sum()) < 2 or int(boards[tp, j]) != int(boards[tp, same_hy].max()):
                        continue
                    if O[dp, j] <= lim_dn[dp, j] or O[dp, j] >= lim_up[dp, j]:
                        continue
                    if np.isnan(prev_vol[tp, j]) or prev_vol[tp, j] <= 0:
                        continue
                    gap_p = O[dp, j] / C[tp, j] - 1.0
                    amp_p = (H[tp, j] - L[tp, j]) / PC[tp, j]
                    vr_p = VOL[tp, j] / prev_vol[tp, j]
                    if (amp_p >= 0.07 - 1e-9 and vr_p >= 1.6 - 1e-9 and 0.025 - 1e-9 <= gap_p <= 0.07 + 1e-9) or (0.025 - 1e-9 <= gap_p < 0.05 - 1e-9):
                        raw_ind_prev.add(int(j))

    # Step 2: Screen today (t = T-1) for next session (T+1) open candidates!
    t = T - 1
    ht = int(H_mkt[t])
    ht_prev = int(H_mkt[t - 1]) if t > 0 else 0
    prev_top_idxs = np.where((boards[t - 1] == ht_prev) & pool_valid[t - 1])[0] if (t > 0 and ht_prev >= 1) else np.array([], dtype=int)
    prev_top_set = set(prev_top_idxs.tolist())
    all_prev_top_valid = (len(prev_top_idxs) > 0) and all(bool(pool_valid[t, idx]) for idx in prev_top_idxs)
    max_h10 = int(H_mkt[max(0, t - 10) : t].max()) if t > 0 else 0
    base_ok = pool_valid[t] & (C[t] >= 300) & (amt20[t] >= 3e7)

    candidates: list[dict] = []
    taken_today: set[int] = set()

    def make_cand(j: int, module: str, role: str, prio: float, kind: str,
                  exit_rule: str, action_note: str, has_struct: bool = False,
                  industry: str = "") -> dict | None:
        c = codes[j]
        close_v = round(int(C[t, j]) / 100.0, 2)
        band = gap_price_band(c, close_v, kind)
        if not band:
            return None
        struct_limit_fen = None
        struct_band = None
        if has_struct:
            _, up_next = board_limits(c, _dec(close_v))
            struct_limit_fen = up_next - 1
            struct_band = gap_price_band(c, close_v, "struct")
        amp_v = (H[t, j] - L[t, j]) / PC[t, j] if PC[t, j] > 0 else 0.0
        vr_v = VOL[t, j] / prev_vol[t, j] if (not np.isnan(prev_vol[t, j]) and prev_vol[t, j] > 0) else 0.0
        return {
            "code": c,
            "name": NAMES[t][j],
            "module": module,
            "role": role,
            "prio": prio,
            "boards": int(boards[t, j]) if kind != "sy" else int(boards[t - 1, j]),
            "close": close_v,
            "amount_yi": round(float(AMT[t, j]) / 1e8, 2),
            "amt_pct": round(float(amt_pct[t, j]), 1) if not np.isnan(amt_pct[t, j]) else 0.0,
            "amp_pct": round(float(amp_v) * 100.0, 2),
            "vol_ratio": round(float(vr_v), 2),
            "entry_kind": kind,
            "min_fen": band[0],
            "max_fen": band[1],
            "has_struct": has_struct,
            "struct_limit_fen": struct_limit_fen,
            "struct_min_fen": struct_band[0] if struct_band else None,
            "struct_max_fen": struct_band[1] if struct_band else None,
            "industry": industry,
            "action_note": action_note,
            "exit_rule": exit_rule,
        }

    # --- Pillar A & A2: Market Highest Board H (2..5) ---
    if 2 <= ht <= 5:
        top_idxs = np.where((boards[t] == ht) & pool_valid[t])[0]
        for j in top_idxs:
            if not base_ok[j] or np.isnan(prev_vol[t, j]) or prev_vol[t, j] <= 0:
                continue
            if len(top_idxs) > 1:
                path = "并列"
            elif j in prev_top_set:
                path = "并列胜出" if len(prev_top_idxs) > 1 else "连续"
            else:
                path = "卡位" if all_prev_top_valid else "独高非卡位"

            if path != "卡位":
                req_pct = 92.0 if path == "并列" else 85.0
                if np.isnan(amt_pct[t, j]) or amt_pct[t, j] < req_pct or AMT[t, j] < 6e8:
                    continue
                if int(j) in raw_A_prev:
                    continue

            amp_v = (H[t, j] - L[t, j]) / PC[t, j]
            vr_v = VOL[t, j] / prev_vol[t, j]
            is_core = (amp_v >= 0.07 - 1e-9) and (vr_v >= 1.6 - 1e-9)
            kind = "core" if is_core else "ext"

            has_struct = False
            if path == "卡位":
                if (int(boards[t, j]) >= ht_prev - 1) and (int(yizi_cnt[t, j]) in (1, 2)) and (max_h10 - int(boards[t, j]) <= 2):
                    has_struct = True

            if path == "卡位":
                prio = 0.0
                if has_struct:
                    module = "A+A2 · 最高龙（卡位·含结构预选）"
                    action_note = (
                        f"可盘后挂涨停−1分限价（开盘严格低于限价且非跌停即买）；"
                        f"若开盘落入{'核心 +2.5%~+7%' if is_core else '扩展 +2.5%~<+5%'}区间走卡位主线，否则走结构预选"
                    )
                    exit_rule = "主线区间且封板→断板次收；结构预选或未封→次收"
                else:
                    module = "A · 最高龙（卡位）"
                    action_note = "9:25 开盘落入核心区间（+2.5%~+7%）即买" if is_core else "9:25 开盘落入扩展区间（+2.5%~<+5%）即买"
                    exit_rule = "D日封板→断板次收；未封→次收"
            elif path == "并列":
                prio = 2.0
                module = "A · 最高龙（并列）"
                action_note = "9:25 开盘落入核心区间（+2.5%~+7%）即买" if is_core else "9:25 开盘落入扩展区间（+2.5%~<+5%）即买"
                exit_rule = "D日封板→次日开盘卖；未封→次收"
            else:
                prio = 1.0
                module = f"A · 最高龙（{path}）"
                action_note = "9:25 开盘落入核心区间（+2.5%~+7%）即买" if is_core else "9:25 开盘落入扩展区间（+2.5%~<+5%）即买"
                exit_rule = "次日收盘卖（跌停顺延）"

            item = make_cand(int(j), module, path, prio, kind, exit_rule, action_note, has_struct=has_struct)
            if item:
                candidates.append(item)
                taken_today.add(int(j))

    # --- Pillar B: Pure-Causal Capacity Sub-Dragon H-1 Top-1 ---
    if (3 <= ht <= 5) and (phases[t] in ("启动", "发酵", "低迷", "冰点")):
        sub_b = ht - 1
        cands_b = np.where(base_ok & (boards[t] == sub_b))[0]
        if len(cands_b) > 0:
            j = int(cands_b[np.argmax(AMT[t, cands_b])])
            if (j not in taken_today) and (j not in raw_A_prev) and (not np.isnan(amt_pct[t, j])) and (amt_pct[t, j] >= 90.0) and (AMT[t, j] >= 6e8):
                if not np.isnan(prev_vol[t, j]) and prev_vol[t, j] > 0:
                    amp_v = (H[t, j] - L[t, j]) / PC[t, j]
                    vr_v = VOL[t, j] / prev_vol[t, j]
                    is_core = (amp_v >= 0.07 - 1e-9) and (vr_v >= 1.6 - 1e-9)
                    kind = "core" if is_core else "ext"
                    action_note = "9:25 开盘落入核心区间（+2.5%~+7%）即买" if is_core else "9:25 开盘落入扩展区间（+2.5%~<+5%）即买"
                    item = make_cand(j, "B · 次高容量王 #1", "次高#1", 3.0, kind, "次日收盘卖（跌停顺延）", action_note)
                    if item:
                        candidates.append(item)
                        taken_today.add(j)

    # --- Pillar B2: Shenwan Industry Sub-Dragon (Live sector resonance enhancement) ---
    if (3 <= ht <= 6) and (phases[t] in ("启动", "发酵")):
        sub_b = ht - 1
        if 2 <= sub_b <= 5:
            sub_idxs = np.where(base_ok & (boards[t] == sub_b) & (amt_pct[t] >= 90.0) & (AMT[t] >= 6e8))[0]
            for j in sub_idxs:
                j = int(j)
                if j in taken_today or j in raw_A_prev or j in raw_ind_prev:
                    continue
                hy = sw_arr[j]
                if not hy:
                    continue
                same_hy = (sw_arr == hy) & pool_valid[t]
                hy_zt = int(is_zt[t, same_hy].sum())
                if hy_zt < 2 or int(boards[t, j]) != int(boards[t, same_hy].max()):
                    continue
                if np.isnan(prev_vol[t, j]) or prev_vol[t, j] <= 0:
                    continue
                amp_v = (H[t, j] - L[t, j]) / PC[t, j]
                vr_v = VOL[t, j] / prev_vol[t, j]
                is_core = (amp_v >= 0.07 - 1e-9) and (vr_v >= 1.6 - 1e-9)
                kind = "core" if is_core else "ext"
                hy_nm = sw_to_name.get(hy, hy)
                action_note = (
                    f"9:25 开盘落入{'核心区间（+2.5%~+7%）' if is_core else '扩展区间（+2.5%~<+5%）'}即买；"
                    f"建议确认【{hy_nm}（{hy_zt}只涨停）】为当日主线再放行"
                )
                item = make_cand(
                    j, f"B2 · 申万行业次高", f"行业次高·{hy_nm}", 3.5, kind,
                    "次日收盘卖（跌停顺延）", action_note, industry=f"{hy_nm}({hy})"
                )
                if item:
                    candidates.append(item)
                    taken_today.add(j)

    # --- Pillar C: Deduplicated Top-Dragon 首阴弱转强 ---
    if (3 <= ht_prev <= 5) and (t > 0):
        sy_cands = np.where((boards[t - 1] == ht_prev) & base_ok & (~is_zt[t]) & (~is_dt[t]))[0]
        for j in sy_cands:
            j = int(j)
            if j in taken_today or j in raw_A_prev:
                continue
            if np.isnan(amt_pct[t, j]) or amt_pct[t, j] < 95.0 or AMT[t, j] < 6e8:
                continue
            action_note = "9:25 开盘强高开落入弱转强区间（+3.0%~<+7.0%）即买"
            item = make_cand(j, "C · 首阴弱转强", "首阴龙", 4.0, "sy", "次日收盘卖（跌停顺延）", action_note)
            if item:
                candidates.append(item)
                taken_today.add(j)

    candidates.sort(key=lambda x: (x["prio"], -x["amount_yi"], x["code"]))
    for rank, item in enumerate(candidates, 1):
        item["rank"] = rank

    p_today = pct_lines.get(t, {})
    result = {
        "version": DRAGON_HISTORY["version"],
        "date": day,
        "window_days": T,
        "market_height": ht,
        "prev_height": ht_prev,
        "max_height_10d": max_h10,
        "sentiment_score": round(float(score[t]), 1),
        "sentiment_phase": phases[t],
        "zt_count": int(zt_cnt[t]),
        "dt_count": int(dt_cnt[t]),
        "total_amount_yi": round(float(np.nansum(AMT[t, pool_valid[t]])) / 1e8, 0),
        "amt_thresholds_yi": {k: round(v / 1e8, 2) for k, v in p_today.items()},
        "prev_raw_a": sorted(codes[j] for j in raw_A_prev),
        "candidates": candidates,
    }
    if include_rs:
        # Only replay prefixes in the current streak. Never use the next session after T.
        def previous_plan(idx):
            prefix = (codes, *(a[:idx+1] for a in matrices[1:]))
            return _scan_window(days[:idx+1], prefix, industries, include_rs=False)["candidates"]

        try:
            result["rs"] = _rs_watch(matrices, pool_valid, boards, H_mkt, amt_pct, amt20,
                                     lim_up, lim_dn, previous_plan)
        except Exception:
            logging.exception("R/S 附录待核验，保留龙空龙主线")
            result["rs"] = {"status": "pending", "candidates": []}
    return result


def _rs_watch(matrices, valid, boards, heights, pct, avg, upper, lower, previous_plan):
    """Return a separate watchlist. No next-day opening or intraday data is used."""
    codes, op, high, _, close, pc, amount, _, st, names = matrices
    t = len(close) - 1
    if t < 62 or not valid[t].any() or not np.isfinite(pct[t-1]).any():
        return {"status": "pending", "candidates": []}
    mask = (valid[t] & (close[t] >= 300) & (avg[t] >= 3e7)
            & (lower[t] < close[t]) & (close[t] < pc[t])
            & (boards[t-1] >= 3) & (amount[t-1] >= 6e8) & (pct[t-1] >= 90))
    qualified = np.flatnonzero(mask)
    hits = set()
    if len(qualified):
        start = t - int(boards[t-1, qualified].max())
        by_code = {codes[j]: j for j in qualified}
        for idx in range(start, t):
            for row in previous_plan(idx):
                j = by_code.get(row["code"])
                if j is None or idx < t - boards[t-1, j]:
                    continue
                if st[idx+1, j] or pc[idx+1, j] != close[idx, j]:
                    continue
                price = op[idx+1, j]
                if (row["min_fen"] <= price <= row["max_fen"]
                        or (row["has_struct"] and row["struct_min_fen"] <= price <= row["struct_max_fen"])):
                    hits.add(j)
    rows = []
    for j in sorted(qualified, key=lambda j: (-int(boards[t-1, j]), -amount[t-1, j], codes[j])):
        if j in hits:
            continue
        height = int(boards[t-1, j])
        top = height == int(heights[t-1])
        ref = int(close[t, j])
        lo, hi = (1000, 1025) if top else (1025, 1050)
        rows.append(dict(code=codes[j], name=names[t][j], group="R" if top else "S",
                         height=height, amount_yi=round(float(amount[t-1, j])/1e8, 2),
                         amount_pct=round(float(pct[t-1, j]), 1), close_fen=ref,
                         change_pct=round(100*(ref/int(pc[t, j])-1), 2),
                         touch=bool(high[t, j] == upper[t, j]),
                         min_fen=(ref*lo+999)//1000, max_fen=(ref*hi-1)//1000,
                         step_pct=3 if top else 1))
    return {"status": "ok", "candidates": rows}
