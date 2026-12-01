"""
Exact Price-Mirror Duality & Symmetric SELL Adapter for BTC & XAUUSD Engine.
Mirrors OHLC candles around an exact $100-aligned constant M > 2 * max_high:
  open' = M - open, close' = M - close, high' = M - low, low' = M - high
Under this exact reflection:
- EMA, VWAP, ATR, ADX are exact reflections (ATR' = ATR, ADX' = ADX, +DI' = -DI)
- RSI' = 100 - RSI, StochRSI' = 100 - StochRSI, MACD' = -MACD
- Bullish FVG' <=> Bearish FVG (low[1] > high[3]), Bullish OB' <=> Bearish OB
- SSL Sweep' <=> BSL Sweep, Discount/OTE' <=> Premium/Bearish OTE
- Bullish Fibo V2 (H' - R*(H'-L')) <=> Bearish Fibo V2 (L + R*(H-L)) exactly!
- Gold $10/$25/$50 psych levels map 1-to-1 since M is a multiple of 100.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Tuple


def compute_mirror_pivot(tf_candles: Dict[str, List[Dict[str, Any]]]) -> float:
    max_h = 0.0
    for candles in tf_candles.values():
        for c in candles:
            if c["high"] > max_h:
                max_h = c["high"]
    # Choose M as exact $100 multiple >= 2.5 * max_h so all mirrored prices stay > 0
    # and Gold $10/$25/$50 round levels map 1-to-1!
    return float(math.ceil((max(max_h, 100.0) * 2.5) / 100.0) * 100.0)


def mirror_candles(candles: List[Dict[str, Any]], m_pivot: float) -> List[Dict[str, Any]]:
    return [
        {
            "time": c["time"],
            "close_time": c["close_time"],
            "open": m_pivot - c["open"],
            "high": m_pivot - c["low"],
            "low": m_pivot - c["high"],
            "close": m_pivot - c["close"],
            "volume": c["volume"],
        }
        for c in candles
    ]


# Avoid double-flipping pairs by using single-pass regex alternation!
_SINGLE_PASS_MAP: Dict[str, str] = {
    "STRONG BUY": "STRONG SELL",
    "BUY ENTRY": "SELL ENTRY",
    "NO BUY": "NO SELL",
    "CONTINUATION BUY": "CONTINUATION SELL",
    "REVERSAL BUY": "REVERSAL SELL",
    "Bullish": "Bearish",
    "BULLISH": "BEARISH",
    "bullish": "bearish",
    "Bearish": "Bullish",
    "BEARISH": "BULLISH",
    "bearish": "bullish",
    "HH-HL": "LH-LL",
    "LH-LL": "HH-HL",
    "Fibo HL": "Fibo LH",
    "→ HH": "→ LL",
    "Higher Low": "Lower High",
    "Lower High": "Higher Low",
    ", Top ": ", Bot ",
    "Sell-Side Liquidity": "Buy-Side Liquidity",
    "Buy-Side Liquidity": "Sell-Side Liquidity",
    "SSL": "BSL",
    "BSL": "SSL",
    "Deep Premium": "Deep Discount",
    "Discount": "Premium",
    "Premium": "Discount",
    "Buy Limit": "Sell Limit",
    "Buy Entry": "Sell Entry",
    "BUY": "SELL",
    "Buy": "Sell",
    "Demand": "Supply",
    "Supply": "Demand",
    "Lower Band support": "Upper Band resistance",
    "macro support": "macro resistance",
    "Support": "Resistance",
    "Resistance": "Support",
    "support": "resistance",
    "resistance": "support",
    "Oversold": "Overbought",
    "oversold": "overbought",
    "Overbought": "Oversold",
    "overbought": "oversold",
    "uptrend": "downtrend",
    "Uptrend": "Downtrend",
    "EMA20 > EMA50 > EMA200": "EMA20 < EMA50 < EMA200",
    "EMA20 > EMA50": "EMA20 < EMA50",
    "EMA9 > EMA21": "EMA9 < EMA21",
    "+DI > -DI": "-DI > +DI",
    "+DI>-DI": "-DI>+DI",
    "-DI>+DI": "+DI>-DI",
    "di atas": "di bawah",
    "di bawah": "di atas",
    "above ": "below ",
    "below ": "above ",
    "Above ": "Below ",
    "Below ": "Above ",
    "rising ": "falling ",
    "falling ": "rising ",
    "curling up": "curling down",
    "dorongan naik": "tekanan turun",
    "high mikro": "low mikro",
    "tepi bawah": "tepi atas",
    "tepi atas": "tepi bawah",
    "ekstrem bawah": "ekstrem atas",
    "hijau": "merah",
    "falling knife": "melawan rally",
    "seller": "buyer",
    "Seller": "Buyer",
    "buyer": "seller",
    "Buyer": "Seller",
    "Breakout": "Breakdown",
    "breakout": "breakdown",
    "↑": "↓",
    "↓": "↑",
}

_TRANSLATE_RE = re.compile(
    "|".join(re.escape(k) for k in sorted(_SINGLE_PASS_MAP.keys(), key=len, reverse=True))
)
_PRICE_NUM_RE = re.compile(r"\b(\d{1,3}(?:,\d{3})+|\d{4,6})(?:\.(\d{1,2}))?\b")


def translate_sell_text(text: str, m_pivot: float, dec: int = 2) -> str:
    if not text:
        return text
    # First un-mirror any embedded mirrored prices in the detail text (e.g. 5,550.25 -> 3,649.75)
    def _unmirror_num(match: re.Match) -> str:
        raw = match.group(0).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            return match.group(0)
        # Only invert values clearly in the mirrored price band (around m_pivot/2 .. m_pivot)
        if m_pivot * 0.25 <= val <= m_pivot * 0.95:
            real_val = m_pivot - val
            if match.group(2) is not None:
                return f"{real_val:,.{dec}f}"
            return f"{real_val:,.0f}"
        return match.group(0)

    s = _PRICE_NUM_RE.sub(_unmirror_num, text)
    # Invert RSI values printed as "RSI 42.3" -> "RSI 57.7" and threshold "(> 72)" -> "(< 28)"
    def _invert_rsi(m: re.Match) -> str:
        try:
            v = float(m.group(2))
            if 0.0 <= v <= 100.0:
                return f"{m.group(1)}{100.0 - v:.1f}"
        except ValueError:
            pass
        return m.group(0)

    def _invert_rsi_thr(m: re.Match) -> str:
        try:
            v = float(m.group(2))
            if 50.0 <= v <= 95.0:
                return f"(< {100.0 - v:.0f})"
        except ValueError:
            pass
        return m.group(0)

    s = re.sub(r"(RSI\s+)(\d{1,2}\.\d)", _invert_rsi, s)
    s = re.sub(r"\((>\s*)(\d{2})\)", _invert_rsi_thr, s)
    return _TRANSLATE_RE.sub(lambda m: _SINGLE_PASS_MAP[m.group(0)], s)


def unmirror_sell_eval(
    ev: Dict[str, Any],
    m_pivot: float,
    real_price: float,
    real_ind_snapshot: Dict[str, Any],
    sym_meta: Dict[str, Any],
) -> Dict[str, Any]:
    """Convert a mirrored-space BUY evaluation into a real-space SELL evaluation."""
    dec = sym_meta["decimals"]
    pip_size = sym_meta["pip_size"]

    def _inv(p: Any) -> Any:
        return round(m_pivot - float(p), dec) if p is not None else None

    # Verdict mapping
    vc = ev["verdict_code"]
    if vc == "strong_buy":
        verdict, verdict_code = "STRONG SELL", "strong_sell"
    elif vc == "buy":
        verdict, verdict_code = "SELL ENTRY", "sell"
    elif vc == "watch":
        verdict, verdict_code = "WATCH SELL", "watch_sell"
    else:
        verdict = "NO TRADE" if ev["verdict"] == "NO TRADE" else "WAIT / NO SELL"
        verdict_code = "wait"

    # Un-mirror trade plan: for SELL, SL is ABOVE entry, TP1/TP2/TP3 are BELOW entry!
    tp = ev["trade_plan"]
    entry = round(real_price, dec)
    sl_price = _inv(tp["sl"]["price"])
    be_price = _inv(tp["be_trigger"]["price"])
    tp1_price = _inv(tp["tp1"]["price"])
    tp2_price = _inv(tp["tp2"]["price"])
    tp3_price = _inv(tp["tp3"]["price"])

    # Limit zone: in mirrored space low <= high; after M - x, (M - high) <= (M - low)
    lz_a = _inv(tp["limit_zone_high"])
    lz_b = _inv(tp["limit_zone_low"])
    limit_low, limit_high = (min(lz_a, lz_b), max(lz_a, lz_b))
    limit_mid = round((limit_low + limit_high) / 2.0, dec)

    def _dist_obj(target: float, entry_ref: float) -> Dict[str, Any]:
        diff = abs(target - entry_ref)
        return {
            "price": round(target, dec),
            "diff_usd": round(diff, dec),
            "pct": round((diff / entry_ref) * 100.0, 2) if entry_ref > 0 else 0.0,
            "pips": round(diff / pip_size, 1),
        }

    new_tp = {
        "direction": "SELL",
        "entry_market": entry,
        "limit_zone_low": limit_low,
        "limit_zone_high": limit_high,
        "limit_entry_mid": limit_mid,
        "limit_zone_start": tp.get("limit_zone_start"),
        "sl": _dist_obj(sl_price, entry),
        "sl_style": tp.get("sl_style", "STRUCTURAL SL"),
        "sl_atr_mult": tp.get("sl_atr_mult"),
        "be_trigger": _dist_obj(be_price, entry),
        "tp1": {**_dist_obj(tp1_price, entry), "rr": tp["tp1"]["rr"]},
        "tp2": {**_dist_obj(tp2_price, entry), "rr": tp["tp2"]["rr"]},
        "tp3": {**_dist_obj(tp3_price, entry), "rr": tp["tp3"]["rr"]},
        "atr": tp["atr"],
        # For SELL: nearest invalidation is Supply (above), nearest liquidity target is SSL/Support (below)
        "nearest_support": _inv(tp["nearest_resistance"]),
        "nearest_resistance": _inv(tp["nearest_support"]),
        "risk_to_resistance_rr": tp["risk_to_resistance_rr"],
    }

    # Un-mirror SMC summary
    smc = ev.get("smc") or {}
    new_fvgs = []
    for f in smc.get("fvgs", []):
        b = _inv(f["top"])
        t = _inv(f["bottom"])
        new_fvgs.append({
            "time": f["time"],
            "bottom": min(b, t),
            "top": max(b, t),
            "mid": round((b + t) / 2.0, dec),
            "fresh": f.get("fresh", True),
            "tapped_now": f.get("tapped_now", False),
            "side": "BEARISH",
        })
    new_obs = []
    for o in smc.get("obs", []):
        lo = _inv(o["high"])
        hi = _inv(o["low"])
        new_obs.append({
            "time": o["time"],
            "low": min(lo, hi),
            "high": max(lo, hi),
            "tapped_now": o.get("tapped_now", False),
            "side": "BEARISH",
        })

    new_smc = {
        "side": "SELL",
        "bos_bull": False,
        "bos_bear": bool(smc.get("bos_bull")),
        "bos_level": _inv(smc.get("bos_level")),
        "ssl_sweep": False,
        "bsl_sweep": bool(smc.get("ssl_sweep")),
        "ssl_level": _inv(smc.get("ssl_level")),
        "fvg_tapped": bool(smc.get("fvg_tapped")),
        "ob_tapped": bool(smc.get("ob_tapped")),
        "in_discount": not bool(smc.get("in_discount")),
        "in_premium": bool(smc.get("in_discount")),
        "in_ote": bool(smc.get("in_ote")),
        "pos_pct": round(100.0 - float(smc.get("pos_pct", 50.0)), 1),
        "equilibrium": _inv(smc.get("equilibrium")),
        "ote_bot": _inv(smc.get("ote_top")),
        "ote_top": _inv(smc.get("ote_bot")),
        "bsl_target": _inv(smc.get("bsl_target")),
        "fvgs": new_fvgs,
        "obs": new_obs,
    }

    # Un-mirror checklist
    new_checklist = [
        {
            **item,
            "title": translate_sell_text(item["title"], m_pivot, dec),
            "detail": translate_sell_text(item["detail"], m_pivot, dec),
        }
        for item in ev["checklist"]
    ]

    # Merge real indicators with translated pattern trigger name
    new_ind = dict(real_ind_snapshot)
    new_ind["pattern"] = translate_sell_text(ev["indicators"].get("pattern", ""), m_pivot, dec)
    new_ind["bear_div"] = bool(ev["indicators"].get("bull_div"))

    out: Dict[str, Any] = {
        "direction": "SELL",
        "score": ev["score"],
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": translate_sell_text(ev["verdict_hint"], m_pivot, dec),
        "guard_reasons": [translate_sell_text(r, m_pivot, dec) for r in ev.get("guard_reasons", [])],
        "checklist": new_checklist,
        "trade_plan": new_tp,
        "indicators": new_ind,
        "smc": new_smc,
    }

    # Un-mirror FiboX$SMC V2 metadata if present (Bearish Fibo V2: L + R*(H-L) exact!)
    if "fibox_v2" in ev and ev["fibox_v2"]:
        fv = ev["fibox_v2"]
        fb = fv["fibo"]
        h1_cond = fv["h1_condition"]
        real_h1_cond = "BEARISH" if h1_cond == "BULLISH" else ("BULLISH" if h1_cond == "BEARISH" else "RANGE")
        out["fibox_v2"] = {
            "direction": "SELL",
            "model": fv["model"],
            "gates_passed": fv["gates_passed"],
            "gates_total": fv["gates_total"],
            "h1_condition": real_h1_cond,
            "m30_ok": fv["m30_ok"],
            "bos_h1_level": _inv(fv["bos_h1_level"]),
            "false_breakout_rate": fv["false_breakout_rate"],
            "fibo": {
                # Bearish impulse: LH (high) -> LL (low); R = L + R*(H - L)
                "hl": _inv(fb["hl"]),   # LH (origin high)
                "hh": _inv(fb["hh"]),   # LL (impulse low)
                "r382": _inv(fb["r382"]),
                "r500": _inv(fb["r500"]),
                "r618": _inv(fb["r618"]),
                "r786": _inv(fb["r786"]),
                "depth_pct": fb["depth_pct"],
            },
            "rr_to_bsl": fv["rr_to_bsl"],
        }

    return out
