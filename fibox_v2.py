"""
FIBOX$SMC | FO PHYSICS | V2 ANTI-FAKEOUT
Strict multi-timeframe rule engine (H1 -> M30 -> M5 -> M1) implementing:
- H1 Map: Confirmed swings (>=2 closed bars L/R), HH-HL / LH-LL / Range filter,
  Quality BOS H1 (close > swing, body >= 50%, top-25% close, >= 0.10*ATR penetration, displacement),
  Fibonacci V2 Retracement Formula: Bullish R = H - R*(H - L) for 0.382 / 0.500 / 0.618 / 0.786,
  External Liquidity (SSL / BSL) and H1 FVG.
- M30 Context: Ensures M30 does not clearly contradict H1 setup.
- Two strictly separated BUY models (never mixed):
  1) CONTINUATION: H1 HH-HL + quality BOS H1 + retest (BOS/FVG/Fibo) + M5 HL/micro-BOS + M1 timing.
  2) REVERSAL: External SSL sweep + Reclaim (1-3 M5 bars) + M5 Bullish MSS/CHoCH + Displacement/FVG + Retest + M1 timing.
- 8 Mandatory Decision Gates (1 failed gate = NO TRADE, min reward >= 1.5R after spread/slippage).
- Separate Continuation vs Reversal backtest stats + H1 False Breakout Rate.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# Single fixed target 1:2.0 R:R (no partial TP)
FIBO_TP_R = 2.0


# ---------------------------------------------------------------------------
# Causal Helpers
# ---------------------------------------------------------------------------

def _find_causal_index(candles: List[Dict[str, Any]], ref_time: int) -> Optional[int]:
    """Latest closed bar index whose close_time <= ref_time."""
    lo, hi = 0, len(candles) - 1
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if candles[mid]["close_time"] <= ref_time:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _find_swings_lr(
    candles: List[Dict[str, Any]], up_to_idx: int, left: int = 2, right: int = 2, lookback: int = 90
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Strictly causal pivot detector (default 2 closed bars left & right per V2 page 5)."""
    lows: List[Tuple[int, float]] = []
    highs: List[Tuple[int, float]] = []
    end = min(up_to_idx - right, len(candles) - 1 - right)
    start = max(left, up_to_idx - lookback)
    for i in range(start, end + 1):
        lo = candles[i]["low"]
        hi = candles[i]["high"]
        if all(lo <= candles[j]["low"] for j in range(i - left, i + right + 1) if j != i):
            lows.append((i, lo))
        if all(hi >= candles[j]["high"] for j in range(i - left, i + right + 1) if j != i):
            highs.append((i, hi))
    return lows, highs


def _find_bullish_fvgs(
    candles: List[Dict[str, Any]],
    atr_arr: List[Optional[float]],
    up_to_idx: int,
    lookback: int = 45,
    min_gap_atr: float = 0.12,
    min_disp_body_ratio: float = 0.45,
) -> List[Dict[str, Any]]:
    """V2 Bullish FVG: high[k-2] < low[k], clear gap + displacement, uninvalidated by close < bottom."""
    fvgs: List[Dict[str, Any]] = []
    start = max(2, up_to_idx - lookback)
    for k in range(start, up_to_idx + 1):
        c0, c1, c2 = candles[k - 2], candles[k - 1], candles[k]
        atr_k = atr_arr[k] or (c1["close"] * 0.002)
        gap_bot = c0["high"]
        gap_top = c2["low"]
        gap_size = gap_top - gap_bot
        c1_rng = max(c1["high"] - c1["low"], 1e-9)
        c1_body = c1["close"] - c1["open"]
        if gap_size >= min_gap_atr * atr_k and c1_body > 0 and (c1_body / c1_rng) >= min_disp_body_ratio:
            invalid = False
            touched = False
            for m in range(k + 1, up_to_idx + 1):
                if candles[m]["close"] < gap_bot:
                    invalid = True
                    break
                if candles[m]["low"] <= gap_top:
                    touched = True
            if not invalid:
                fvgs.append({
                    "index": k - 1,
                    "time": c1["time"],
                    "bottom": gap_bot,
                    "top": gap_top,
                    "mid": (gap_bot + gap_top) / 2.0,
                    "size": gap_size,
                    "fresh": not touched,
                })
    return fvgs


# ---------------------------------------------------------------------------
# 1. H1 Map & Structure Analysis (Pages 3, 4, 5)
# ---------------------------------------------------------------------------

def analyze_h1_map(
    h1_candles: List[Dict[str, Any]],
    h1_ind: Dict[str, Any],
    h1_idx: int,
    current_price: float,
) -> Dict[str, Any]:
    atr_h1 = h1_ind["atr14"][h1_idx] or (current_price * 0.003)
    swing_lows, swing_highs = _find_swings_lr(h1_candles, h1_idx, left=2, right=2, lookback=90)
    h1_fvgs = _find_bullish_fvgs(h1_candles, h1_ind["atr14"], h1_idx, lookback=35, min_gap_atr=0.12)

    # Check Quality Bullish BOS H1 (Page 5 exact filters):
    # - Confirmed swing high (>=2 bars L/R)
    # - Close > swing_high
    # - Body >= 50% of H-L range
    # - Close in top 25% of candle ((close - low)/(high - low) >= 0.75)
    # - Penetration >= 0.10 * ATR(14) H1
    # - Not invalidated by a subsequent closed H1 candle closing back below BOS level
    quality_bos: Optional[Dict[str, Any]] = None
    bos_total_count = 0
    bos_false_count = 0

    for sh_i, sh_p in swing_highs[-10:]:
        # Find first H1 bar after sh_i+2 that closes above sh_p with V2 quality filters
        for b in range(sh_i + 3, min(h1_idx + 1, sh_i + 30)):
            bar = h1_candles[b]
            atr_b = h1_ind["atr14"][b] or atr_h1
            rng = max(bar["high"] - bar["low"], 1e-9)
            body = bar["close"] - bar["open"]
            body_ratio = body / rng
            close_pos = (bar["close"] - bar["low"]) / rng
            pen = bar["close"] - sh_p

            if (
                bar["close"] > sh_p
                and body > 0
                and body_ratio >= 0.50
                and close_pos >= 0.75
                and pen >= 0.10 * atr_b
            ):
                bos_total_count += 1
                # Check if invalidated before reaching +1R (False Breakout definition, Page 10)
                risk_ref = max(atr_b * 1.2, bar["close"] - bar["low"])
                reached_1r = False
                closed_back_in = False
                for m in range(b + 1, h1_idx + 1):
                    if h1_candles[m]["high"] >= bar["close"] + risk_ref:
                        reached_1r = True
                    if h1_candles[m]["close"] < sh_p - 0.05 * atr_b:
                        if not reached_1r:
                            closed_back_in = True
                        break
                if closed_back_in:
                    bos_false_count += 1
                else:
                    # Still valid (latest quality BOS H1 within last 24 H1 bars)
                    if h1_idx - b <= 24:
                        # Check current price hasn't closed back below sh_p on last closed H1
                        if h1_candles[h1_idx]["close"] >= sh_p - 0.15 * atr_h1:
                            quality_bos = {
                                "bar_idx": b,
                                "time": bar["time"],
                                "level": sh_p,
                                "close": bar["close"],
                                "body_ratio": round(body_ratio * 100, 1),
                                "close_pos": round(close_pos * 100, 1),
                                "pen_atr": round(pen / max(atr_b, 1e-9), 2),
                                "bars_ago": h1_idx - b,
                            }
                break

    # Determine H1 Condition: BULLISH (HH-HL) vs BEARISH (LH-LL) vs RANGE (Page 3)
    hh_hl = False
    lh_ll = False
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        sh1, sh2 = swing_highs[-2][1], swing_highs[-1][1]
        sl1, sl2 = swing_lows[-2][1], swing_lows[-1][1]
        hh_hl = (sh2 > sh1 and sl2 > sl1)
        lh_ll = (sh2 < sh1 and sl2 < sl1)

    e50 = h1_ind["ema50"][h1_idx]
    e20 = h1_ind["ema20"][h1_idx]

    # Range check: overlapping swings or narrow range middle
    win_start = max(0, h1_idx - 32)
    h1_range_low = min(h1_candles[j]["low"] for j in range(win_start, h1_idx + 1))
    h1_range_high = max(h1_candles[j]["high"] for j in range(win_start, h1_idx + 1))
    h1_span = max(h1_range_high - h1_range_low, atr_h1)
    pos_in_h1_range = (current_price - h1_range_low) / h1_span  # 0=bottom edge, 1=top edge
    near_lower_edge = pos_in_h1_range <= 0.30
    in_middle_range = 0.32 <= pos_in_h1_range <= 0.68

    if hh_hl or (quality_bos is not None and (e50 is None or h1_candles[h1_idx]["close"] >= e50 - 0.5 * atr_h1)):
        h1_condition = "BULLISH"
    elif lh_ll or (e20 and e50 and e20 < e50 and h1_candles[h1_idx]["close"] < e50):
        h1_condition = "BEARISH"
    else:
        h1_condition = "RANGE"

    # Fibonacci V2 Bullish Retracement Levels (Page 4 exact formula):
    # Bullish impuls HL (L) -> HH (H): Harga level R = H - R * (H - L)
    # Select relevant bullish impulse: latest swing low followed by highest high after it
    if swing_lows:
        # Prefer swing low prior to latest peak
        imp_low_idx, imp_low = swing_lows[-1]
        for sl_i, sl_p in reversed(swing_lows[-4:]):
            # Look for a clear upward impulse >= 1.5*ATR from sl_i
            hi_after = max(h1_candles[j]["high"] for j in range(sl_i, h1_idx + 1))
            if (hi_after - sl_p) >= 1.5 * atr_h1:
                imp_low_idx, imp_low = sl_i, sl_p
                break
        imp_high = max(h1_candles[j]["high"] for j in range(imp_low_idx, h1_idx + 1))
    else:
        imp_low = h1_range_low
        imp_high = h1_range_high

    if imp_high - imp_low < atr_h1:
        imp_low, imp_high = h1_range_low, h1_range_high

    imp_span = max(imp_high - imp_low, atr_h1)
    fibo = {
        "hl": imp_low,
        "hh": imp_high,
        "r382": imp_high - 0.382 * imp_span,
        "r500": imp_high - 0.500 * imp_span,
        "r618": imp_high - 0.618 * imp_span,
        "r786": imp_high - 0.786 * imp_span,
        "depth": max(0.0, (imp_high - current_price) / imp_span),
    }

    # External Sell-Side Liquidity (SSL): confirmed H1 swing lows / equal lows
    ssl_levels = sorted({p for _, p in swing_lows[-8:]})
    # External Buy-Side Liquidity (BSL): confirmed H1 swing highs strictly above current price
    bsl_above = [p for _, p in swing_highs if p > current_price + 0.25 * atr_h1]
    next_bsl = min(bsl_above) if bsl_above else max(imp_high, h1_range_high)
    far_bsl = max(bsl_above) if bsl_above else (next_bsl + 1.5 * atr_h1)

    fb_rate = round((bos_false_count / bos_total_count) * 100.0, 1) if bos_total_count > 0 else None

    return {
        "condition": h1_condition,
        "hh_hl": hh_hl,
        "lh_ll": lh_ll,
        "quality_bos": quality_bos,
        "fibo": fibo,
        "h1_fvgs": h1_fvgs[-3:],
        "ssl_levels": ssl_levels,
        "next_bsl": next_bsl,
        "far_bsl": far_bsl,
        "range_low": h1_range_low,
        "range_high": h1_range_high,
        "pos_in_range": pos_in_h1_range,
        "near_lower_edge": near_lower_edge,
        "in_middle_range": in_middle_range,
        "atr_h1": atr_h1,
        "bos_total": bos_total_count,
        "bos_false": bos_false_count,
        "false_breakout_rate": fb_rate,
    }


# ---------------------------------------------------------------------------
# 2. M30 Context Filter (Page 3 & 8 — Context Only, Not Independent Proof)
# ---------------------------------------------------------------------------

def check_m30_context(
    m30_candles: List[Dict[str, Any]],
    m30_ind: Dict[str, Any],
    m30_idx: Optional[int],
    h1_map: Dict[str, Any],
) -> Tuple[bool, str, Optional[float]]:
    """Returns (context_ok, detail_text, m30_bsl_above)."""
    if m30_idx is None or m30_idx < 10:
        return (True, "M30 data warming up", None)

    c = m30_candles[m30_idx]
    prev = m30_candles[m30_idx - 1]
    atr30 = m30_ind["atr14"][m30_idx] or (c["close"] * 0.002)
    lows30, highs30 = _find_swings_lr(m30_candles, m30_idx, left=2, right=2, lookback=50)
    bsl30_list = [p for _, p in highs30 if p > c["close"] + 0.25 * atr30]
    m30_bsl = min(bsl30_list) if bsl30_list else None

    # Check if M30 just printed a strong bearish displacement breaking below a recent swing low or H1 BOS
    rng = max(c["high"] - c["low"], 1e-9)
    bear_disp = (c["open"] - c["close"]) / rng >= 0.60 and (c["open"] - c["close"]) >= 0.85 * atr30
    recent_low30 = lows30[-1][1] if lows30 else prev["low"]
    bos_lvl = h1_map["quality_bos"]["level"] if h1_map["quality_bos"] else None

    if bos_lvl is not None and c["close"] < bos_lvl - 0.15 * atr30:
        return (False, f"M30 close menembus turun di bawah BOS H1 ({bos_lvl:,.2f})", m30_bsl)
    if bear_disp and c["close"] < recent_low30:
        return (False, f"M30 cetak bearish displacement breakdown di bawah {recent_low30:,.2f}", m30_bsl)

    return (True, "M30 konteks mendukung (tidak ada breakdown bearish melawan setup)", m30_bsl)


# ---------------------------------------------------------------------------
# 3. M5 Trigger Engine — Separated CONTINUATION vs REVERSAL (Pages 6, 7, 8)
# ---------------------------------------------------------------------------

def evaluate_m5_continuation(
    m5_candles: List[Dict[str, Any]],
    m5_ind: Dict[str, Any],
    m5_idx: int,
    h1_map: Dict[str, Any],
) -> Dict[str, Any]:
    """Model A: Continuation BUY trigger on M5 after H1 BOS + retest."""
    c = m5_candles[m5_idx]
    price = c["close"]
    atr5 = m5_ind["atr14"][m5_idx] or (price * 0.0012)
    atr_h1 = h1_map["atr_h1"]
    fibo = h1_map["fibo"]
    bos = h1_map["quality_bos"]
    m5_fvgs = _find_bullish_fvgs(m5_candles, m5_ind["atr14"], m5_idx, lookback=30, min_gap_atr=0.12)

    # Candidate retest zones: H1 BOS level, H1 FVG, Fibo V2 0.382/0.500/0.618/0.786
    zones: List[Tuple[str, float, float]] = []
    if bos:
        zones.append(("BOS H1", bos["level"] - 0.25 * atr_h1, bos["level"] + 0.30 * atr_h1))
    for f in h1_map["h1_fvgs"]:
        zones.append(("FVG H1", f["bottom"], f["top"]))
    zones.append(("Fibo R0.382–0.500", fibo["r500"], fibo["r382"]))
    zones.append(("Fibo R0.500–0.618", fibo["r618"], fibo["r500"]))
    zones.append(("Fibo R0.618–0.786", fibo["r786"], fibo["r618"]))

    # Check if price in last 6 M5 candles retested any valid zone (not chased!)
    recent_low6 = min(m5_candles[j]["low"] for j in range(max(0, m5_idx - 5), m5_idx + 1))
    retest_zone_name = None
    retest_bot = None
    retest_top = None
    for zname, zbot, ztop in zones:
        if recent_low6 <= ztop + 0.25 * atr5 and price >= zbot - 0.20 * atr5 and (price - ztop) <= 1.8 * atr5:
            retest_zone_name = zname
            retest_bot, retest_top = zbot, ztop
            break

    # Chasing guard: if price is > 2.2*ATR5 above HH or far above all zones without pullback
    chased = (price > fibo["hh"] + 0.5 * atr5) and (retest_zone_name is None)
    retest_ok = (retest_zone_name is not None) and (not chased)

    # M5 micro structure: Higher Low formed & current M5 bar closes bullish above micro high (last 3 bars)
    m5_lows, m5_highs = _find_swings_lr(m5_candles, m5_idx, left=2, right=2, lookback=30)
    micro_hl = m5_lows[-1][1] if m5_lows else recent_low6
    prev_micro_high = max(m5_candles[j]["high"] for j in range(max(0, m5_idx - 3), m5_idx))
    c_rng = max(c["high"] - c["low"], 1e-9)
    c_bull_close = (c["close"] > c["open"]) and ((c["close"] - c["low"]) / c_rng >= 0.58)
    m5_breaks_micro = c["close"] > prev_micro_high or (
        m5_highs and c["close"] > m5_highs[-1][1] and m5_idx - m5_highs[-1][0] <= 12
    )
    # Ensure M5 hasn't broken invalidation below retest zone
    invalidated = (bos is not None and c["close"] < bos["level"] - 0.35 * atr_h1) or (
        c["close"] < fibo["hl"]
    )
    m5_trigger_ok = retest_ok and (not invalidated) and c_bull_close and m5_breaks_micro

    invalidation_low = min(micro_hl, recent_low6)
    return {
        "model": "CONTINUATION",
        "location_ok": retest_ok or (0.30 <= fibo["depth"] <= 0.82),
        "location_name": retest_zone_name or f"Fibo depth {fibo['depth']*100:.0f}%",
        "retest_ok": retest_ok,
        "retest_bot": retest_bot,
        "retest_top": retest_top,
        "m5_trigger_ok": m5_trigger_ok,
        "invalidated": invalidated,
        "invalidation_low": invalidation_low,
        "m5_fvgs": m5_fvgs[-2:],
        "detail": (
            f"M5 tahan retest {retest_zone_name} + close break mikro bullish"
            if m5_trigger_ok
            else (
                "M5 breakdown invalidasi BOS/HL"
                if invalidated
                else (
                    f"Retest {retest_zone_name} terdeteksi — tunggu M5 close break high mikro"
                    if retest_ok
                    else "Belum ada retest bersih ke BOS H1 / FVG / Fibo V2"
                )
            )
        ),
    }


def evaluate_m5_reversal(
    m5_candles: List[Dict[str, Any]],
    m5_ind: Dict[str, Any],
    m5_idx: int,
    h1_map: Dict[str, Any],
    m30_candles: List[Dict[str, Any]],
    m30_idx: Optional[int],
) -> Dict[str, Any]:
    """
    Model B: Reversal BUY after External Liquidity Sweep (Page 6 & 8):
    1. External SSL (H1/M30 swing low or equal lows) marked beforehand.
    2. Sweep below SSL -> Reclaim (close back > SSL within 1-3 M5 candles!).
    3. M5 Bullish MSS/CHoCH (close > internal M5 swing high) + displacement + Bullish FVG.
    4. Retest to M5 FVG/MSS level and hold (never breaking sweep extreme low!).
    """
    c = m5_candles[m5_idx]
    price = c["close"]
    atr5 = m5_ind["atr14"][m5_idx] or (price * 0.0012)

    # Collect external SSL candidates from H1 + M30 confirmed swing lows
    ssl_candidates: List[float] = list(h1_map["ssl_levels"])
    if m30_idx is not None and m30_idx >= 6:
        m30_lows, _ = _find_swings_lr(m30_candles, m30_idx, left=2, right=2, lookback=40)
        ssl_candidates.extend(p for _, p in m30_lows[-5:])
    # Also include M5 confirmed equal lows / range low from earlier (> 8 bars ago)
    m5_lows, m5_highs = _find_swings_lr(m5_candles, m5_idx, left=2, right=2, lookback=55)
    prior_m5_lows = [p for i, p in m5_lows if m5_idx - 50 <= i <= m5_idx - 8]
    if prior_m5_lows:
        ssl_candidates.append(min(prior_m5_lows[-5:]))

    # Search for SSL Sweep + Reclaim within 1-3 M5 bars in the last 18 M5 bars
    sweep_info: Optional[Dict[str, Any]] = None
    scan_from = max(5, m5_idx - 18)
    for b in range(m5_idx, scan_from - 1, -1):
        bar = m5_candles[b]
        for ssl in ssl_candidates:
            if bar["low"] < ssl and bar["high"] >= ssl:
                # Verify reclaim (close > ssl) happens within 1-3 M5 candles (b .. b+2)
                reclaim_idx = None
                for r in range(b, min(m5_idx + 1, b + 3)):
                    if m5_candles[r]["close"] > ssl:
                        reclaim_idx = r
                        break
                if reclaim_idx is not None:
                    # Sweep extreme low across b..reclaim_idx
                    sweep_low = min(m5_candles[k]["low"] for k in range(b, reclaim_idx + 1))
                    # Verify NO subsequent bar after reclaim broke sweep_low again (invalidation rule!)
                    broken_again = any(
                        m5_candles[k]["low"] < sweep_low for k in range(reclaim_idx + 1, m5_idx + 1)
                    )
                    if not broken_again and price > sweep_low:
                        sweep_info = {
                            "sweep_idx": b,
                            "reclaim_idx": reclaim_idx,
                            "reclaim_bars": reclaim_idx - b + 1,
                            "ssl_level": ssl,
                            "sweep_low": sweep_low,
                        }
                        break
        if sweep_info:
            break

    if not sweep_info:
        return {
            "model": "REVERSAL",
            "sweep_ok": False,
            "mss_ok": False,
            "fvg_ok": False,
            "retest_ok": False,
            "m5_trigger_ok": False,
            "sweep_low": None,
            "ssl_level": None,
            "fvg": None,
            "m5_fvgs": [],
            "detail": "Belum ada Sweep SSL eksternal + Reclaim (1–3 candle M5)",
        }

    # Check M5 Bullish MSS/CHoCH after sweep_idx: closed M5 candle breaks above internal swing high
    sw_i = sweep_info["sweep_idx"]
    internal_highs = [p for i, p in m5_highs if sw_i - 12 <= i <= sw_i + 1]
    if internal_highs:
        internal_sh = internal_highs[-1]
    else:
        internal_sh = max(m5_candles[j]["high"] for j in range(max(0, sw_i - 4), sw_i + 1))

    mss_idx = None
    for b in range(sweep_info["reclaim_idx"], m5_idx + 1):
        bar = m5_candles[b]
        rng = max(bar["high"] - bar["low"], 1e-9)
        if bar["close"] > internal_sh and (bar["close"] - bar["open"]) / rng >= 0.42:
            mss_idx = b
            break
    mss_ok = mss_idx is not None

    # Check M5 Bullish FVG formed during/after displacement (>= sweep_idx)
    all_m5_fvgs = _find_bullish_fvgs(m5_candles, m5_ind["atr14"], m5_idx, lookback=22, min_gap_atr=0.10)
    rev_fvgs = [f for f in all_m5_fvgs if f["index"] >= sw_i - 1]
    target_fvg = rev_fvgs[-1] if rev_fvgs else None
    fvg_ok = target_fvg is not None

    # Retest check: after MSS/FVG formed, price pulled back to FVG or internal_sh and held above sweep_low
    retest_ok = False
    if mss_ok:
        ref_top = target_fvg["top"] if target_fvg else internal_sh + 0.2 * atr5
        ref_bot = target_fvg["bottom"] if target_fvg else sweep_info["ssl_level"]
        post_start = min(m5_idx, (mss_idx or m5_idx) + 1)
        if m5_idx >= post_start:
            min_post = min(m5_candles[j]["low"] for j in range(post_start, m5_idx + 1))
            if min_post <= ref_top + 0.25 * atr5 and price >= ref_bot - 0.15 * atr5 and (price - ref_top) <= 1.6 * atr5:
                retest_ok = True

    c_rng = max(c["high"] - c["low"], 1e-9)
    c_bull_react = (c["close"] > c["open"] and (c["close"] - c["low"]) / c_rng >= 0.52) or (
        (min(c["open"], c["close"]) - c["low"]) >= 0.40 * c_rng and (c["close"] - c["low"]) / c_rng >= 0.55
    )
    m5_trigger_ok = bool(sweep_info and mss_ok and (fvg_ok or retest_ok) and retest_ok and c_bull_react)

    if m5_trigger_ok:
        detail = f"Reversal VALID: Sweep {sweep_info['ssl_level']:,.2f} → Reclaim ({sweep_info['reclaim_bars']} bar) → MSS → Retest bertahan"
    elif not mss_ok:
        detail = f"Sweep + Reclaim @ {sweep_info['ssl_level']:,.2f} ok — menunggu M5 Bullish MSS di atas {internal_sh:,.2f}"
    elif not retest_ok:
        detail = "Sweep + MSS M5 sudah terbentuk — menunggu retrace/retest ke FVG/BOS (jangan kejar)"
    else:
        detail = "Retest FVG/MSS terdeteksi — menunggu candle reaksi bullish M5"

    return {
        "model": "REVERSAL",
        "sweep_ok": True,
        "mss_ok": mss_ok,
        "fvg_ok": fvg_ok,
        "retest_ok": retest_ok,
        "m5_trigger_ok": m5_trigger_ok,
        "sweep_low": sweep_info["sweep_low"],
        "ssl_level": sweep_info["ssl_level"],
        "reclaim_bars": sweep_info["reclaim_bars"],
        "internal_sh": internal_sh,
        "fvg": target_fvg,
        "m5_fvgs": rev_fvgs[-2:],
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# 4. M1 Precision Timing Filter (Page 3 & 8 — Only Valid After M5 Valid!)
# ---------------------------------------------------------------------------

def check_m1_timing(
    m1_candles: List[Dict[str, Any]],
    ref_time: int,
    m5_valid: bool,
    invalidation_low: float,
    fallback_candle: Dict[str, Any],
) -> Tuple[bool, str]:
    if not m5_valid:
        return (False, "M5 belum valid — aturan V2 melarang memaksa timing M1!")

    # Try exact causal M1 candles up to ref_time
    if m1_candles and m1_candles[0]["time"] <= ref_time:
        m1_idx = _find_causal_index(m1_candles, ref_time)
        if m1_idx is not None and m1_idx >= 3 and (ref_time - m1_candles[m1_idx]["close_time"]) <= 600:
            c1 = m1_candles[m1_idx]
            prev1 = m1_candles[m1_idx - 1]
            # Must not break M5 invalidation
            if c1["low"] < invalidation_low:
                return (False, "M1 menembus invalidasi M5 — batal!")
            rng = max(c1["high"] - c1["low"], 1e-9)
            lower_wick = min(c1["open"], c1["close"]) - c1["low"]
            bull_m1 = (
                (c1["close"] > c1["open"] and (c1["close"] - c1["low"]) / rng >= 0.55)
                or (lower_wick >= 0.40 * rng and (c1["close"] - c1["low"]) / rng >= 0.55)
                or (c1["close"] > prev1["high"])
            )
            if bull_m1:
                return (True, f"Timing M1 valid: micro rejection/reclaim close @ {c1['close']:,.2f}")
            return (False, "Menunggu candle close/rejection bullish M1 tanpa membatalkan M5")

    # For older historical M5 bars outside M1's 500-bar window: check M5 bar's own micro-close confirmation
    rng = max(fallback_candle["high"] - fallback_candle["low"], 1e-9)
    if fallback_candle["close"] > fallback_candle["open"] and (fallback_candle["close"] - fallback_candle["low"]) / rng >= 0.58:
        return (True, "Timing konfirmasi candle close valid (historical M5 proxy)")
    return (False, "Belum ada micro close bullish")


# ---------------------------------------------------------------------------
# 5. Master 8-Gate FIBOX$SMC V2 Evaluator (Page 10 Checklist)
# ---------------------------------------------------------------------------

def evaluate_fibox_v2_bar(
    symbol: str,
    sym_meta: Dict[str, Any],
    tf_candles: Dict[str, List[Dict[str, Any]]],
    tf_inds: Dict[str, Dict[str, Any]],
    active_tf: str,
    active_idx: int,
    gold_killzone_fn,
) -> Dict[str, Any]:
    dec = sym_meta["decimals"]
    pip_size = sym_meta["pip_size"]
    is_gold = (symbol == "XAUUSD")

    active_c = tf_candles[active_tf][active_idx]
    ref_time = active_c["close_time"]
    price = active_c["close"]

    h1_candles = tf_candles["1h"]
    h1_ind = tf_inds["1h"]
    m30_candles = tf_candles["30m"]
    m30_ind = tf_inds["30m"]
    m5_candles = tf_candles["5m"]
    m5_ind = tf_inds["5m"]
    m1_candles = tf_candles["1m"]

    # Strictly causal CLOSED H1, M30, M5 indices relative to active bar's close_time
    # (V2 Page 3 Step 5: "Tunggu H1 close dan baca M30 sebagai konteks")
    if active_idx == len(tf_candles[active_tf]) - 1:
        h1_idx = max(0, len(h1_candles) - 2)
        m30_idx = max(0, len(m30_candles) - 2)
    else:
        h1_idx = _find_causal_index(h1_candles, ref_time)
        if h1_idx is None:
            h1_idx = max(0, len(h1_candles) - 2)
        m30_idx = _find_causal_index(m30_candles, ref_time)

    if active_tf == "5m":
        m5_idx = active_idx
    elif active_idx == len(tf_candles[active_tf]) - 1:
        m5_idx = max(0, len(m5_candles) - 2)
    else:
        m5_idx = _find_causal_index(m5_candles, ref_time)
        if m5_idx is None:
            m5_idx = 0

    # Step 1: H1 Map
    h1_map = analyze_h1_map(h1_candles, h1_ind, h1_idx, price)
    # Step 2: M30 Context
    m30_ok, m30_txt, m30_bsl = check_m30_context(m30_candles, m30_ind, m30_idx, h1_map)

    # Step 3: Evaluate BOTH models separately, then pick ONE strictly (never mix!)
    cont = evaluate_m5_continuation(m5_candles, m5_ind, m5_idx, h1_map)
    rev = evaluate_m5_reversal(m5_candles, m5_ind, m5_idx, h1_map, m30_candles, m30_idx)

    # Strict Model Selection (Page 2 & 8):
    # - If H1 is BULLISH with valid quality BOS H1 -> CONTINUATION model
    # - Else if Reversal sweep exists at edge of H1 structure/range (or H1 not strong middle range) -> REVERSAL model
    # - Else if H1 is BULLISH (no BOS yet) -> CONTINUATION (waiting BOS)
    # - Else -> REVERSAL (waiting sweep at edge) or NONE if middle of H1 range
    if h1_map["condition"] == "BULLISH" and h1_map["quality_bos"] is not None:
        chosen_model = "CONTINUATION"
    elif rev["sweep_ok"] and (h1_map["near_lower_edge"] or h1_map["condition"] != "RANGE"):
        chosen_model = "REVERSAL"
    elif h1_map["condition"] == "BULLISH":
        chosen_model = "CONTINUATION"
    elif h1_map["condition"] == "RANGE" and h1_map["in_middle_range"]:
        chosen_model = "NO_MODEL"
    else:
        chosen_model = "REVERSAL"

    # Build the exact 8 Mandatory Decision Gates (Page 10)
    atr_active = tf_inds[active_tf]["atr14"][active_idx] or (price * 0.002)
    atr5 = m5_ind["atr14"][m5_idx] or atr_active
    atr50 = tf_inds[active_tf]["atr50_sma"][active_idx] or atr_active
    atr_ratio = atr_active / max(atr50, 1e-9)
    kz_code, kz_label = gold_killzone_fn(active_c["time"]) if is_gold else ("CRYPTO_24_7", "Crypto 24/7")

    # Gate 1: Konteks H1
    if h1_map["condition"] == "BULLISH":
        g1_pass = True
        g1_detail = f"H1 BULLISH (HH-HL jelas • Fibo HL {h1_map['fibo']['hl']:,.2f} → HH {h1_map['fibo']['hh']:,.2f})"
    elif h1_map["condition"] == "RANGE" and h1_map["near_lower_edge"]:
        g1_pass = True
        g1_detail = f"H1 RANGE di tepi bawah ({h1_map['pos_in_range']*100:.0f}%) — hanya Reversal Sweep diizinkan"
    elif h1_map["condition"] == "BEARISH" and chosen_model == "REVERSAL" and h1_map["near_lower_edge"]:
        g1_pass = True
        g1_detail = f"H1 BEARISH di area ekstrem bawah ({h1_map['pos_in_range']*100:.0f}%) — pantau Reversal selektif"
    else:
        g1_pass = False
        if h1_map["condition"] == "RANGE":
            if h1_map["pos_in_range"] > 0.68:
                g1_detail = f"H1 RANGE di tepi atas ({h1_map['pos_in_range']*100:.0f}%) — bukan area BUY (aturan V2: NO TRADE)"
            else:
                g1_detail = f"H1 RANGE di tengah ({h1_map['pos_in_range']*100:.0f}%) — aturan V2: DEFAULT NO TRADE!"
        else:
            g1_detail = "H1 BEARISH (LH-LL) jauh dari ekstrem bawah — hindari BUY lawan tren H1"

    # Gate 2: Model Setup (Continuation vs Reversal, strictly separated)
    if chosen_model in ("CONTINUATION", "REVERSAL"):
        g2_pass = True
        g2_detail = (
            "Model: CONTINUATION BUY (searah tren H1 — tidak dicampur Reversal)"
            if chosen_model == "CONTINUATION"
            else "Model: REVERSAL BUY (setelah Liquidity Sweep — tidak dicampur Continuation)"
        )
    else:
        g2_pass = False
        g2_detail = "Tidak ada model valid (harga di tengah range H1)"

    # Gates 3, 4, 5, 6 depend strictly on chosen_model!
    if chosen_model == "CONTINUATION":
        bos = h1_map["quality_bos"]
        g3_pass = bool(cont["location_ok"])
        g3_detail = f"Lokasi valid: {cont['location_name']} (Fibo V2 / BOS H1 / FVG)" if g3_pass else "Harga jauh dari zona BOS H1 / FVG / Fibo V2"

        g4_pass = bos is not None
        g4_detail = (
            f"BOS H1 Valid @ {bos['level']:,.2f} (Body {bos['body_ratio']}%, Top {bos['close_pos']}%, +{bos['pen_atr']}x ATR)"
            if bos
            else "Belum ada BOS H1 berkualitas (wajib close + body ≥50% + top 25% + ≥0.10 ATR)"
        )

        g5_pass = bool(cont["retest_ok"])
        g5_detail = f"Retest {cont['location_name']} terkonfirmasi & bertahan (bukan kejar harga)" if g5_pass else "Belum retest ke BOS H1 / FVG / Fibo — jangan kejar breakout!"

        g6_pass = bool(cont["m5_trigger_ok"] and m30_ok)
        g6_detail = cont["detail"] if m30_ok else f"M30 gagal konteks: {m30_txt}"

        inv_low = cont["invalidation_low"]
        poi_low = cont["retest_bot"] or h1_map["fibo"]["r618"]
        poi_high = cont["retest_top"] or h1_map["fibo"]["r500"]
        active_m5_fvgs = cont["m5_fvgs"]
    else:
        # REVERSAL (or NO_MODEL)
        g3_pass = bool(h1_map["near_lower_edge"] or rev["sweep_ok"])
        g3_detail = (
            f"Lokasi Liquidity SSL eksternal @ {rev['ssl_level']:,.2f}"
            if rev["ssl_level"] is not None
            else (
                f"Tepi bawah range H1 ({h1_map['pos_in_range']*100:.0f}%) — pantau SSL sweep"
                if h1_map["near_lower_edge"]
                else "Harga bukan di area liquidity eksternal / tepi range"
            )
        )

        g4_pass = bool(rev["sweep_ok"] and rev["mss_ok"])
        g4_detail = (
            f"Sweep @ {rev['ssl_level']:,.2f} + Reclaim ({rev['reclaim_bars']} bar M5) + Bullish MSS M5 valid!"
            if g4_pass
            else (
                f"Sweep + Reclaim @ {rev['ssl_level']:,.2f} ada, menunggu Bullish MSS M5"
                if rev["sweep_ok"]
                else "Belum ada Sweep SSL + Reclaim (1–3 bar M5) + MSS"
            )
        )

        g5_pass = bool(rev["retest_ok"])
        g5_detail = (
            f"Retest FVG/MSS M5 bertahan di atas ekstrem sweep ({rev['sweep_low']:,.2f})"
            if g5_pass
            else "Belum ada retest bersih ke FVG/MSS setelah reversal"
        )

        g6_pass = bool(rev["m5_trigger_ok"] and m30_ok)
        g6_detail = rev["detail"] if m30_ok else f"M30 gagal konteks: {m30_txt}"

        inv_low = rev["sweep_low"] if rev["sweep_low"] is not None else min(
            m5_candles[j]["low"] for j in range(max(0, m5_idx - 6), m5_idx + 1)
        )
        if rev["fvg"]:
            poi_low, poi_high = rev["fvg"]["bottom"], rev["fvg"]["top"]
        else:
            poi_low, poi_high = h1_map["fibo"]["r786"], h1_map["fibo"]["r618"]
        active_m5_fvgs = rev["m5_fvgs"]

    # Gate 7: Timing M1 (strictly requires M5 gate 6 to be LULUS first!)
    g7_pass, g7_detail = check_m1_timing(m1_candles, ref_time, g6_pass, inv_low, m5_candles[m5_idx])

    # Gate 8: Risiko & Target Reward >= 1.5R (Page 9)
    # Fixed Structural SL strictly outside invalidation (HL for Continuation, Sweep Extreme for Reversal) + buffer
    # Anchored to closed-bar ATR & POI mid so SL NEVER floats upward when live price rises!
    is_live_active = (active_idx == len(tf_candles[active_tf]) - 1)
    atr5_ref_idx = max(0, m5_idx - 1) if (is_live_active and active_tf == "5m") else m5_idx
    atr_a_ref_idx = max(0, active_idx - 1) if is_live_active else active_idx
    atr5_s = m5_ind["atr14"][atr5_ref_idx] or atr5
    atr_s = tf_inds[active_tf]["atr14"][atr_a_ref_idx] or atr_active

    if poi_low > poi_high:
        poi_low, poi_high = poi_high, poi_low
    limit_mid = (poi_low + poi_high) / 2.0
    # Enforce broker limit-order geometry: BUY Limit Zone must sit at or below live price
    if poi_low > price - 0.05 * atr5_s or limit_mid > price + 0.05 * atr5_s:
        recent_m5_lo = min(m5_candles[j]["low"] for j in range(max(0, atr5_ref_idx - 8), atr5_ref_idx + 1))
        zw = max(0.30 * atr5_s, min(0.90 * atr5_s, poi_high - poi_low))
        base_lo = min(recent_m5_lo, price - 0.15 * atr5_s)
        if price - base_lo > 2.0 * atr5_s:
            base_lo = price - 0.85 * atr5_s
        poi_low = base_lo
        poi_high = min(price, poi_low + zw)
        if poi_high - poi_low < 0.15 * atr5_s:
            poi_low = poi_high - zw
        limit_mid = (poi_low + poi_high) / 2.0
    zone_start = (
        active_m5_fvgs[0]["time"]
        if active_m5_fvgs
        else tf_candles[active_tf][max(0, atr_a_ref_idx - 35)]["time"]
    )

    sl_buf = 0.25 * atr5_s
    raw_sl = min(inv_low, poi_low) - sl_buf
    min_sl = max(0.65 * atr5_s, 1.00 if is_gold else limit_mid * 0.0008)
    max_sl = max(2.20 * atr5_s, 1.80 * atr_s)
    poi_dist = max(min_sl, min(max_sl, limit_mid - raw_sl))
    sl_price = min(limit_mid - poi_dist, poi_low - 0.15 * atr5_s)
    if sl_price >= price - 0.10 * atr5_s:
        recent_m5_low = min(m5_candles[j]["low"] for j in range(max(0, atr5_ref_idx - 8), atr5_ref_idx + 1))
        sl_price = min(recent_m5_low, price) - max(sl_buf, min_sl * 0.5)
        if price - sl_price < min_sl:
            sl_price = price - min_sl

    # Gate 8 uses risk from limit_mid (or market if at POI) against next H1/M30 external liquidity
    risk_check = max(price - sl_price, min_sl)
    cost_est = 0.70 if is_gold else 15.0
    logical_targets = [t for t in [m30_bsl, h1_map["next_bsl"], h1_map["far_bsl"]] if t is not None and t > price]
    logical_target = min(logical_targets) if logical_targets else (price + 2.0 * risk_check)
    h1_target = max(h1_map["next_bsl"], logical_target)
    net_reward = max(0.0, (h1_target - price) - cost_est)
    rr_to_target = net_reward / max(risk_check, 1e-9)

    spread_risk = (is_gold and kz_code == "ROLLOVER") or (atr_ratio > 2.4)
    g8_pass = (not spread_risk) and (rr_to_target >= 1.50)
    if spread_risk:
        g8_detail = "NO TRADE: Spread rollover / volatilitas news ekstrem!"
    elif rr_to_target < 1.50:
        g8_detail = f"Reward ke liquidity H1 ({h1_target:,.2f}) hanya {rr_to_target:.2f}R (< 1.5R wajib V2) — SKIP!"
    else:
        g8_detail = f"SL di invalidasi ({sl_price:,.2f}), ruang ke BSL H1 {rr_to_target:.2f}R (≥ 1.5R ✓ • Risk saran 0.25–0.5%)"

    gates = [
        {"id": "v2_h1", "title": "1. Konteks H1", "passed": g1_pass, "detail": g1_detail},
        {"id": "v2_model", "title": "2. Model Setup", "passed": g2_pass, "detail": g2_detail},
        {"id": "v2_loc", "title": "3. Lokasi (Fibo/BOS/FVG/Liq)", "passed": g3_pass, "detail": g3_detail},
        {"id": "v2_conf", "title": "4. Konfirmasi (Close/Sweep+MSS)", "passed": g4_pass, "detail": g4_detail},
        {"id": "v2_retest", "title": "5. Retest & Reaksi", "passed": g5_pass, "detail": g5_detail},
        {"id": "v2_m5", "title": "6. Trigger M5 (+Konteks M30)", "passed": g6_pass, "detail": g6_detail},
        {"id": "v2_m1", "title": "7. Timing M1 (Anti-Prematur)", "passed": g7_pass, "detail": g7_detail},
        {"id": "v2_risk", "title": "8. Risiko & Target ≥ 1.5R", "passed": g8_pass, "detail": g8_detail},
    ]

    passed_cnt = sum(1 for g in gates if g["passed"])
    failed_names = [g["title"].split(". ", 1)[1] for g in gates if not g["passed"]]
    score = int(round((passed_cnt / 8.0) * 100))

    # V2 Execution Rule (Page 10): "Satu gerbang wajib gagal = NO TRADE"
    if passed_cnt == 8:
        if rr_to_target >= 2.5:
            verdict, verdict_code = "STRONG BUY", "strong_buy"
            verdict_hint = f"8/8 GERBANG LULUS ({chosen_model})! Ruang ke BSL H1 {rr_to_target:.1f}R. Risk konservatif V2: 0.25%–0.5%."
        else:
            verdict, verdict_code = "BUY ENTRY", "buy"
            verdict_hint = f"8/8 GERBANG LULUS ({chosen_model})! Semua syarat anti-fakeout V2 terpenuhi."
    elif passed_cnt >= 6 and g1_pass and g2_pass and g8_pass:
        verdict, verdict_code = "WATCH / PULLBACK", "watch"
        verdict_hint = f"{passed_cnt}/8 Lulus ({chosen_model}) — NO TRADE dulu, tunggu: {', '.join(failed_names)}."
    else:
        verdict, verdict_code = "NO TRADE", "wait"
        verdict_hint = f"NO TRADE ({passed_cnt}/8 Lulus — V2 wajib 8/8). Gagal: {', '.join(failed_names[:3])}."

    checklist = [
        {
            "id": g["id"],
            "title": g["title"],
            "score": 1 if g["passed"] else 0,
            "max": 1,
            "status": "pass" if g["passed"] else "fail",
            "detail": ("LULUS — " if g["passed"] else "GAGAL — ") + g["detail"],
        }
        for g in gates
    ]

    # Trade Plan: Always anchor Entry to Limit Zone midpoint & Single Fixed 1:2.0 TP (no market order!)
    entry_ref = limit_mid
    if entry_ref - sl_price < min_sl:
        sl_price = entry_ref - min_sl
    risk_dist = max(entry_ref - sl_price, 1e-9)
    tp_price = entry_ref + FIBO_TP_R * risk_dist

    def _dist_obj(target: float, ref: float) -> Dict[str, Any]:
        diff = abs(target - ref)
        return {
            "price": round(target, dec),
            "diff_usd": round(diff, dec),
            "pct": round((diff / ref) * 100.0, 2) if ref > 0 else 0.0,
            "pips": round(diff / pip_size, 1),
        }

    tp_obj = {**_dist_obj(tp_price, entry_ref), "rr": "1:2"}
    trade_plan = {
        "entry_market": round(price, dec),
        "entry_ref": round(entry_ref, dec),
        "tp_ref": "LIMIT ZONE",
        "limit_zone_low": round(poi_low, dec),
        "limit_zone_high": round(poi_high, dec),
        "limit_entry_mid": round(limit_mid, dec),
        "limit_zone_start": zone_start,
        "sl": _dist_obj(sl_price, entry_ref),
        "sl_style": f"V2 {chosen_model[:4]} SL",
        "sl_atr_mult": round(risk_dist / max(atr_s, 1e-9), 2),
        "tp": tp_obj,
        "tp1": tp_obj,
        "atr": round(atr_active, dec),
        "nearest_support": round(inv_low, dec),
        "nearest_resistance": round(h1_target, dec),
        "risk_to_resistance_rr": round(rr_to_target, 2),
    }

    ind_a = tf_inds[active_tf]
    rsi_v = ind_a["rsi14"][active_idx]
    sk = ind_a["stoch_k"][active_idx]
    sd = ind_a["stoch_d"][active_idx]
    mh = ind_a["macd_hist"][active_idx]
    adx_v = ind_a["adx14"][active_idx]

    indicators_snapshot = {
        "ema9": round(ind_a["ema9"][active_idx], dec) if ind_a["ema9"][active_idx] is not None else None,
        "ema20": round(ind_a["ema20"][active_idx], dec) if ind_a["ema20"][active_idx] is not None else None,
        "ema50": round(ind_a["ema50"][active_idx], dec) if ind_a["ema50"][active_idx] is not None else None,
        "ema200": round(ind_a["ema200"][active_idx], dec) if ind_a["ema200"][active_idx] is not None else None,
        "vwap": round(ind_a["vwap"][active_idx], dec),
        "rsi14": round(rsi_v, 1) if rsi_v is not None else 50.0,
        "stoch_k": round(sk, 1) if sk is not None else None,
        "stoch_d": round(sd, 1) if sd is not None else None,
        "macd_hist": round(mh, 3) if mh is not None else None,
        "atr14": round(atr_active, dec),
        "adx14": round(adx_v, 1) if adx_v is not None else None,
        "bull_div": False,
        "pattern": f"V2 {chosen_model} ({passed_cnt}/8 Lulus)",
    }

    fibo = h1_map["fibo"]
    fibox_meta = {
        "model": chosen_model,
        "gates_passed": passed_cnt,
        "gates_total": 8,
        "h1_condition": h1_map["condition"],
        "m30_ok": m30_ok,
        "bos_h1_level": round(h1_map["quality_bos"]["level"], dec) if h1_map["quality_bos"] else None,
        "false_breakout_rate": h1_map["false_breakout_rate"],
        "fibo": {
            "hl": round(fibo["hl"], dec),
            "hh": round(fibo["hh"], dec),
            "r382": round(fibo["r382"], dec),
            "r500": round(fibo["r500"], dec),
            "r618": round(fibo["r618"], dec),
            "r786": round(fibo["r786"], dec),
            "depth_pct": round(fibo["depth"] * 100.0, 1),
        },
        "rr_to_bsl": round(rr_to_target, 2),
    }

    # Populate compatible SMC summary so existing chart overlays draw FVG & Fibo seamlessly
    combined_fvgs = active_m5_fvgs if active_m5_fvgs else h1_map["h1_fvgs"]
    smc_summary = {
        "bos_bull": h1_map["quality_bos"] is not None,
        "bos_level": round(h1_map["quality_bos"]["level"], dec) if h1_map["quality_bos"] else None,
        "ssl_sweep": bool(rev["sweep_ok"]),
        "ssl_level": round(rev["ssl_level"], dec) if rev["ssl_level"] is not None else None,
        "fvg_tapped": bool(g5_pass and combined_fvgs),
        "ob_tapped": False,
        "in_discount": fibo["depth"] >= 0.50,
        "in_ote": 0.618 <= fibo["depth"] <= 0.786,
        "pos_pct": round((1.0 - min(1.0, fibo["depth"])) * 100.0, 1),
        "equilibrium": round(fibo["r500"], dec),
        "ote_bot": round(fibo["r786"], dec),
        "ote_top": round(fibo["r618"], dec),
        "bsl_target": round(h1_target, dec),
        "fvgs": [
            {
                "time": f["time"],
                "bottom": round(f["bottom"], dec),
                "top": round(f["top"], dec),
                "mid": round(f["mid"], dec),
                "fresh": f["fresh"],
                "tapped_now": bool(g5_pass),
            }
            for f in combined_fvgs[:2]
        ],
        "obs": [],
    }

    return {
        "score": score,
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": verdict_hint,
        "guard_reasons": failed_names,
        "checklist": checklist,
        "trade_plan": trade_plan,
        "indicators": indicators_snapshot,
        "smc": smc_summary,
        "fibox_v2": fibox_meta,
    }


# ---------------------------------------------------------------------------
# 6. Causal Historical Backtest (Separating Continuation vs Reversal per Page 10)
# ---------------------------------------------------------------------------

def scan_fibox_v2_history(
    symbol: str,
    sym_meta: Dict[str, Any],
    tf_candles: Dict[str, List[Dict[str, Any]]],
    tf_inds: Dict[str, Dict[str, Any]],
    active_tf: str,
    gold_killzone_fn,
    lookback_bars: int = 340,
) -> Dict[str, Any]:
    candles = tf_candles[active_tf]
    m5_candles = tf_candles["5m"]
    m5_min_time = m5_candles[25]["close_time"] if len(m5_candles) > 25 else 0
    n = len(candles)
    start_i = max(65, n - lookback_bars)
    # Strictly restrict historical scan to bars where causal M5 history exists (zero lookahead!)
    while start_i < n - 2 and candles[start_i]["close_time"] < m5_min_time:
        start_i += 1
    end_i = n - 2
    cooldown_bars = 8 if active_tf in ("1m", "5m") else 6
    last_sig_i = -999

    signals: List[Dict[str, Any]] = []
    gross_win_r = 0.0
    gross_loss_r = 0.0
    tp2_hits = 0
    tp3_hits = 0
    max_r_list: List[float] = []

    # Separate tracking for Continuation vs Reversal (Page 10 Rule #2!)
    split = {
        "CONTINUATION": {"total": 0, "wins": 0, "losses": 0, "open": 0, "net_r": 0.0},
        "REVERSAL": {"total": 0, "wins": 0, "losses": 0, "open": 0, "net_r": 0.0},
    }

    for i in range(start_i, end_i + 1):
        if i - last_sig_i < cooldown_bars:
            continue
        ev = evaluate_fibox_v2_bar(symbol, sym_meta, tf_candles, tf_inds, active_tf, i, gold_killzone_fn)
        if ev["verdict_code"] in ("buy", "strong_buy"):
            last_sig_i = i
            tp = ev["trade_plan"]
            model = ev["fibox_v2"]["model"]
            entry = tp["entry_market"]
            sl = tp["sl"]["price"]
            tp1 = tp["tp1"]["price"]
            tp2 = tp["tp2"]["price"]
            tp3 = tp["tp3"]["price"]
            risk = max(entry - sl, 1e-9)

            outcome = "OPEN"
            hit_tp1 = False
            hit_tp2 = False
            hit_tp3 = False
            stopped = False
            max_r = 0.0
            active_sl = sl

            for j in range(i + 1, n):
                lo = candles[j]["low"]
                hi = candles[j]["high"]
                bar_r = (hi - entry) / risk
                if bar_r > max_r:
                    max_r = bar_r
                if lo <= active_sl:
                    if hit_tp3:
                        outcome = "TP3"
                    elif hit_tp2:
                        outcome = "TP2"
                    elif hit_tp1:
                        outcome = "TP1"
                    else:
                        outcome = "SL"
                        stopped = True
                    break
                if hi >= tp1:
                    hit_tp1 = True
                    active_sl = entry  # Move runner SL to Breakeven after TP1 (1:1.0R)
                if hi >= tp2:
                    hit_tp2 = True
                if hi >= tp3:
                    hit_tp3 = True
                    outcome = "TP3"
                    break

            if outcome == "OPEN":
                if hit_tp2:
                    outcome = "TP2+"
                elif hit_tp1:
                    outcome = "TP1+"

            realized_r = 0.0
            if hit_tp3:
                realized_r = FIBO_W[0] * FIBO_TP[0] + FIBO_W[1] * FIBO_TP[1] + FIBO_W[2] * FIBO_TP[2]
                tp3_hits += 1
                tp2_hits += 1
                gross_win_r += realized_r
            elif hit_tp2:
                realized_r = FIBO_W[0] * FIBO_TP[0] + FIBO_W[1] * FIBO_TP[1]
                tp2_hits += 1
                gross_win_r += realized_r
            elif hit_tp1:
                realized_r = FIBO_W[0] * FIBO_TP[0]
                gross_win_r += realized_r
            elif stopped:
                realized_r = -1.0
                gross_loss_r += 1.0

            if model in split:
                split[model]["total"] += 1
                if hit_tp1:
                    split[model]["wins"] += 1
                elif stopped:
                    split[model]["losses"] += 1
                else:
                    split[model]["open"] += 1
                split[model]["net_r"] = round(split[model]["net_r"] + realized_r, 2)

            max_r_list.append(max_r)
            signals.append({
                "index": i,
                "time": candles[i]["time"],
                "verdict": f"{'CONT' if model == 'CONTINUATION' else 'REV'} BUY",
                "verdict_code": ev["verdict_code"],
                "model": model,
                "score": ev["score"],
                "entry": entry,
                "sl": sl,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "pattern": f"[{model[:4]}] {ev['checklist'][2]['detail'].replace('LULUS — ', '')[:36]}",
                "rsi": ev["indicators"]["rsi14"],
                "outcome": outcome,
                "max_r": round(max_r, 2),
                "realized_r": round(realized_r, 2),
                "hit_tp1": hit_tp1,
                "stopped": stopped,
            })

    total = len(signals)
    wins_tp1 = sum(1 for s in signals if s["hit_tp1"])
    losses = sum(1 for s in signals if s["outcome"] == "SL")
    open_cnt = sum(1 for s in signals if s["outcome"] == "OPEN")
    decided = wins_tp1 + losses
    win_rate = round((wins_tp1 / decided) * 100.0, 1) if decided > 0 else None
    net_r = round(gross_win_r - gross_loss_r, 2)
    profit_factor: Any = (
        round(gross_win_r / gross_loss_r, 2)
        if gross_loss_r > 0
        else (99.0 if gross_win_r > 0 else None)
    )

    for mkey in ("CONTINUATION", "REVERSAL"):
        dec_m = split[mkey]["wins"] + split[mkey]["losses"]
        split[mkey]["win_rate"] = round((split[mkey]["wins"] / dec_m) * 100.0, 1) if dec_m > 0 else None

    # Latest H1 false breakout rate
    h1_now = analyze_h1_map(tf_candles["1h"], tf_inds["1h"], len(tf_candles["1h"]) - 1, candles[-1]["close"])

    return {
        "signals": list(reversed(signals[-30:])),
        "chart_markers": signals[-35:],
        "stats": {
            "total_trades": total,
            "closed_trades": decided,
            "total": total,
            "hit_tp1": wins_tp1,
            "hit_tp2": tp2_hits,
            "hit_tp3": tp3_hits,
            "stopped": losses,
            "open": open_cnt,
            "win_rate_tp1": win_rate,
            "net_r": net_r,
            "profit_factor": profit_factor,
            "avg_max_r": round(sum(max_r_list) / len(max_r_list), 2) if max_r_list else None,
            "best_r": round(max(max_r_list), 2) if max_r_list else None,
            "window_bars": max(0, end_i - start_i + 1),
            "model_split": split,
            "false_breakout_rate": h1_now["false_breakout_rate"],
        },
    }
