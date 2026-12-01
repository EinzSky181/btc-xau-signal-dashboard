"""
BTC & XAUUSD Buy Entry Signal Engine
Live market data fetcher (with global cloud-safe mirrors + stale cache fallback)
+ Technical Indicators + 7-Pillar Confluence Engine + Institutional SMC/FVG Buy Engine
+ Causal Multi-Timeframe Alignment + 360-bar Historical Win Rate & Total Trade Backtest.
Pure Python standard library (zero external dependencies).
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import fibox_v2
import sell_mirror

# ---------------------------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------------------------

TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h"]
ALL_FETCH_TFS = ["1m", "5m", "15m", "30m", "1h", "4h", "1d"]
TF_LABELS = {"1m": "M1", "5m": "M5", "15m": "M15", "30m": "M30", "1h": "H1", "4h": "H4", "1d": "D1"}
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}

SYMBOLS = {
    "BTCUSD": {
        "id": "BTCUSD",
        "name": "Bitcoin / US Dollar",
        "short": "BTC/USD",
        "badge": "IC MARKETS",
        "tv_symbol": "ICMARKETS:BTCUSD",
        "decimals": 2,
        "pip_size": 1.0,        # $1 move display
        "pip_unit": "USD",
        "contract_size": 1.0,   # 1 BTC per unit
        "primary_feed": "TradingView IC Markets (BTCUSD) • Live Engine",
    },
    "XAUUSD": {
        "id": "XAUUSD",
        "name": "Gold Spot / US Dollar",
        "short": "XAU/USD",
        "badge": "IC MARKETS",
        "tv_symbol": "ICMARKETS:XAUUSD",
        "decimals": 2,
        "pip_size": 0.1,        # 1 pip = $0.10 (3650 -> 3653 = 30 pips)
        "pip_unit": "pips",
        "contract_size": 100.0, # 1.00 Standard Lot = 100 troy oz
        "primary_feed": "TradingView IC Markets (XAUUSD) • Spot-Aligned Engine",
    },
}

MODE_CONFIG = {
    "fibox_v2": {
        "label": "FiboX$SMC V2",
        "desc": "FO PHYSICS V2 Anti-Fakeout (H1→M30→M5→M1): 8 Gerbang Wajib (1 gagal = NO TRADE), Fibo V2 (0.382–0.786), Fixed TP 1:2",
        "strong_buy": 100,
        "buy_entry": 100,
        "watch": 75,
        "require_htf_non_bearish": False,
        "require_uptrend": False,
        "max_rsi": 75.0,
        "tp_r": 2.0,
        "sl_style": "V2 INVALIDATION SL",
    },
    "smc_fvg": {
        "label": "SMC / FVG",
        "desc": "Smart Money Concepts: HTF Orderflow + BOS/CHoCH + Fresh FVG/OB Mitigation + Liquidity Sweep (Fixed TP 1:2)",
        "strong_buy": 80,
        "buy_entry": 70,
        "watch": 52,
        "require_htf_non_bearish": False,
        "require_uptrend": False,
        "max_rsi": 68.0,
        "tp_r": 2.0,
        "sl_style": "STRUCTURAL SL",
    },
    "scalping": {
        "label": "Scalping",
        "desc": "Fast intraday EMA 9/21 + VWAP pullback bounce + Killzone momentum (Fixed TP 1:2)",
        "strong_buy": 78,
        "buy_entry": 68,
        "watch": 52,
        "require_htf_non_bearish": False,
        "require_uptrend": False,
        "max_rsi": 67.0,
        "tp_r": 2.0,
        "sl_style": "SCALP SL",
    },
    "sniper_tight": {
        "label": "Sniper Tight SL",
        "desc": "Precision Liquidity Sweep / FVG / OB / VWAP-EMA50 wick rejection dengan Tight SL (Fixed TP 1:2)",
        "strong_buy": 78,
        "buy_entry": 66,
        "watch": 50,
        "require_htf_non_bearish": False,
        "require_uptrend": False,
        "max_rsi": 65.0,
        "tp_r": 2.0,
        "sl_style": "TIGHT SL",
    },
    "conservative": {
        "label": "Conservative",
        "desc": "Strict HTF + LTF trend pullback, high confluence (>= 78, Fixed TP 1:2)",
        "strong_buy": 85,
        "buy_entry": 78,
        "watch": 60,
        "require_htf_non_bearish": True,
        "require_uptrend": True,
        "max_rsi": 65.0,
        "tp_r": 2.0,
        "sl_style": "STRUCTURAL SL",
    },
    "balanced": {
        "label": "Balanced",
        "desc": "Trend pullback + momentum & ADX confirmation (>= 70, Fixed TP 1:2)",
        "strong_buy": 80,
        "buy_entry": 70,
        "watch": 54,
        "require_htf_non_bearish": False,
        "require_uptrend": True,
        "max_rsi": 69.0,
        "tp_r": 2.0,
        "sl_style": "STRUCTURAL SL",
    },
    "aggressive": {
        "label": "Aggressive",
        "desc": "Includes oversold/overbought POI bounce & divergence reversal (>= 62, Fixed TP 1:2)",
        "strong_buy": 76,
        "buy_entry": 62,
        "watch": 48,
        "require_htf_non_bearish": False,
        "require_uptrend": False,
        "max_rsi": 72.0,
        "tp_r": 2.0,
        "sl_style": "STRUCTURAL SL",
    },
}

# Thread-safe TTL cache
_CACHE_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, Any]] = {}


def _cache_get(key: str, ttl: float) -> Optional[Any]:
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry and (time.time() - entry[0]) < ttl:
            return entry[1]
    return None


def _cache_get_stale(key: str) -> Optional[Any]:
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        return entry[1] if entry else None


def _cache_set(key: str, value: Any) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), value)


def _http_get_json(url: str, timeout: float = 8.0, retries: int = 2) -> Any:
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SignalTerminal/2.0",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            # Don't waste time retrying geo-blocks (451) or client errors (403/404)
            last_err = err
            if 400 <= err.code < 500:
                break
            if attempt + 1 < retries:
                time.sleep(0.2)
        except Exception as err:
            last_err = err
            if attempt + 1 < retries:
                time.sleep(0.25)
    raise last_err  # type: ignore[misc]


def _try_urls(urls: List[str], timeout: float = 8.0) -> Any:
    last_err: Optional[Exception] = None
    for u in urls:
        try:
            return _http_get_json(u, timeout=timeout, retries=2)
        except Exception as err:
            last_err = err
    raise last_err  # type: ignore[misc]


def _is_cloud_env() -> bool:
    return bool(os.environ.get("VERCEL") or os.environ.get("RENDER") or os.environ.get("RAILWAY_ENVIRONMENT"))


# ---------------------------------------------------------------------------
# Live Market Data Fetchers (Local + Global Cloud-Safe Mirrors)
# ---------------------------------------------------------------------------
# Multi-Exchange Smooth Gold (XAUUSD) Kline Providers (Zero Putus-Putus!)
# ---------------------------------------------------------------------------

def _parse_binance_klines(raw: Any) -> List[Dict[str, Any]]:
    candles: List[Dict[str, Any]] = []
    for k in raw:
        candles.append({
            "time": int(k[0]) // 1000,
            "close_time": int(k[6]) // 1000,
            "open": float(k[1]),
            "high": float(k[2]),
            "low": float(k[3]),
            "close": float(k[4]),
            "volume": float(k[5]),
        })
    return candles


def _fetch_xau_fapi(tf: str, limit: int) -> List[Dict[str, Any]]:
    raw = _http_get_json(f"https://fapi.binance.com/fapi/v1/klines?symbol=XAUUSDT&interval={tf}&limit={limit}", timeout=5.0, retries=1)
    return _parse_binance_klines(raw)


def _fetch_xau_bitget(tf: str, limit: int) -> List[Dict[str, Any]]:
    gr_map = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "4h": "4H", "1d": "1Dutc"}
    gr = gr_map[tf]
    d = _http_get_json(
        f"https://api.bitget.com/api/v2/mix/market/candles?symbol=XAUTUSDT&productType=USDT-FUTURES&granularity={gr}&limit={min(limit, 500)}",
        timeout=5.0,
        retries=1,
    )
    rows = d.get("data") or []
    tf_sec = TF_SECONDS[tf]
    candles = [
        {
            "time": int(r[0]) // 1000,
            "close_time": (int(r[0]) // 1000) + tf_sec - 1,
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
            "volume": float(r[5]),
        }
        for r in rows
    ]
    candles.sort(key=lambda x: x["time"])
    return candles


def _fetch_xau_okx(tf: str, limit: int) -> List[Dict[str, Any]]:
    bar_map = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "4h": "4H", "1d": "1Dutc"}
    bar = bar_map[tf]
    d = _http_get_json(
        f"https://www.okx.com/api/v5/market/candles?instId=XAU-USDT-SWAP&bar={bar}&limit={min(limit, 300)}",
        timeout=5.0,
        retries=1,
    )
    rows = d.get("data") or []
    tf_sec = TF_SECONDS[tf]
    candles = [
        {
            "time": int(r[0]) // 1000,
            "close_time": (int(r[0]) // 1000) + tf_sec - 1,
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
            "volume": float(r[5]),
        }
        for r in rows
    ]
    candles.sort(key=lambda x: x["time"])
    return candles


def _fetch_xau_yahoo_gcf(tf: str, limit: int) -> List[Dict[str, Any]]:
    # US-native COMEX Gold Futures (99% continuous non-flat M1 bars, never geo-blocked on US servers!)
    iv_map = {
        "1m": ("1m", "5d"),
        "5m": ("5m", "5d"),
        "15m": ("15m", "1mo"),
        "30m": ("30m", "1mo"),
        "1h": ("60m", "3mo"),
        "4h": ("60m", "6mo"),
        "1d": ("1d", "2y"),
    }
    iv, rng = iv_map[tf]
    d = _http_get_json(
        f"https://query1.finance.yahoo.com/v8/finance/chart/GC=F?interval={iv}&range={rng}",
        timeout=6.0,
        retries=1,
    )
    res0 = (d.get("chart", {}).get("result") or [None])[0]
    if not res0:
        raise RuntimeError("Empty Yahoo GC=F chart")
    ts_list = res0.get("timestamp") or []
    q = (res0.get("indicators", {}).get("quote") or [{}])[0]
    opens, highs, lows, closes, vols = q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", []), q.get("volume", [])
    raw_bars: List[Dict[str, Any]] = []
    base_sec = 3600 if tf == "4h" else TF_SECONDS[tf]
    for i, t in enumerate(ts_list):
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        if o is None or h is None or l is None or c is None:
            continue
        v = float(vols[i]) if (i < len(vols) and vols[i] is not None) else 1.0
        raw_bars.append({
            "time": int(t),
            "close_time": int(t) + base_sec - 1,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": max(v, 1.0),
        })
    if tf == "4h":
        buckets: Dict[int, Dict[str, Any]] = {}
        for b in raw_bars:
            bt = (b["time"] // 14400) * 14400
            if bt not in buckets:
                buckets[bt] = {
                    "time": bt,
                    "close_time": bt + 14400 - 1,
                    "open": b["open"],
                    "high": b["high"],
                    "low": b["low"],
                    "close": b["close"],
                    "volume": b["volume"],
                }
            else:
                cur = buckets[bt]
                cur["high"] = max(cur["high"], b["high"])
                cur["low"] = min(cur["low"], b["low"])
                cur["close"] = b["close"]
                cur["volume"] += b["volume"]
        raw_bars = [buckets[k] for k in sorted(buckets.keys())]
    return raw_bars[-limit:]


def _fetch_xau_paxg_fallback(tf: str, limit: int) -> List[Dict[str, Any]]:
    raw = _try_urls([
        f"https://data-api.binance.vision/api/v3/klines?symbol=PAXGUSDT&interval={tf}&limit={limit}",
        f"https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval={tf}&limit={limit}",
    ])
    return _parse_binance_klines(raw)


def _fetch_xau_smooth_klines(tf: str, limit: int) -> List[Dict[str, Any]]:
    """Try ultra-smooth continuous Gold feeds first (zero M1 gaps) with negative-cache for blocked hosts."""
    providers = [
        ("fapi_xau", _fetch_xau_fapi),
        ("bitget_xaut", _fetch_xau_bitget),
        ("okx_xau", _fetch_xau_okx),
        ("yahoo_gcf", _fetch_xau_yahoo_gcf),
        ("binance_paxg", _fetch_xau_paxg_fallback),
    ]
    last_err: Optional[Exception] = None
    for name, fn in providers:
        # Skip hosts that recently returned 4xx/block on this instance (5m negative cache)
        if name != "binance_paxg" and _cache_get(f"xau_down:{name}", 300.0):
            continue
        try:
            bars = fn(tf, limit)
            if len(bars) >= 65:
                _cache_set(f"xau_provider:{tf}", name)
                return bars
        except Exception as exc:
            last_err = exc
            if name != "binance_paxg":
                _cache_set(f"xau_down:{name}", True)
    if last_err:
        raise last_err
    raise RuntimeError("No XAUUSD kline provider available")


def fetch_klines(symbol: str, tf: str, limit: int = 500) -> List[Dict[str, Any]]:
    if tf not in ALL_FETCH_TFS:
        tf = "15m"
    ttl = 3.0 if tf == "1m" else (5.0 if tf in ("5m", "15m") else (10.0 if tf == "30m" else (12.0 if tf in ("1h", "4h") else 30.0)))
    cache_key = f"klines:{symbol}:{tf}:{limit}"
    cached = _cache_get(cache_key, ttl)
    if cached is not None:
        return cached

    cloud = _is_cloud_env()
    try:
        if symbol == "BTCUSD":
            urls = (
                [
                    f"https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval={tf}&limit={limit}",
                    f"https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval={tf}&limit={limit}",
                ]
                if cloud
                else [
                    f"https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval={tf}&limit={limit}",
                    f"https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval={tf}&limit={limit}",
                    f"https://api1.binance.com/api/v3/klines?symbol=BTCUSDT&interval={tf}&limit={limit}",
                ]
            )
            candles = _parse_binance_klines(_try_urls(urls))
        elif symbol == "XAUUSD":
            candles = _fetch_xau_smooth_klines(tf, limit)
        else:
            raise ValueError(f"Unsupported symbol: {symbol}")
    except Exception:
        stale = _cache_get_stale(cache_key)
        if stale is not None:
            return stale
        raise

    _cache_set(cache_key, candles)
    return candles


def fetch_ticker_24h(symbol: str) -> Dict[str, Any]:
    cache_key = f"ticker:{symbol}"
    cached = _cache_get(cache_key, 4.0)
    if cached is not None:
        return cached

    cloud = _is_cloud_env()
    try:
        if symbol == "BTCUSD":
            d = _try_urls(
                [
                    "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT",
                    "https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT",
                ]
                if cloud
                else [
                    "https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT",
                    "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT",
                ]
            )
        else:
            d = _try_urls(
                [
                    "https://fapi.binance.com/fapi/v1/ticker/24hr?symbol=XAUUSDT",
                    "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=PAXGUSDT",
                    "https://api.binance.com/api/v3/ticker/24hr?symbol=PAXGUSDT",
                ]
            )
    except Exception:
        stale = _cache_get_stale(cache_key)
        if stale is not None:
            return stale
        raise

    result = {
        "last": float(d["lastPrice"]),
        "change": float(d["priceChange"]),
        "change_pct": float(d["priceChangePercent"]),
        "high_24h": float(d["highPrice"]),
        "low_24h": float(d["lowPrice"]),
        "quote_volume_24h": float(d.get("quoteVolume", 0.0)),
    }
    _cache_set(cache_key, result)
    return result


def fetch_swissquote_xau() -> Optional[Dict[str, Any]]:
    cache_key = "swissquote:XAUUSD"
    cached = _cache_get(cache_key, 4.0)
    if cached is not None:
        return cached

    try:
        data = _http_get_json(
            "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD",
            timeout=5.0,
            retries=1,
        )
        if data and isinstance(data, list):
            profiles = data[0].get("spreadProfilePrices", [])
            chosen = None
            for p in profiles:
                if p.get("spreadProfile") in ("prime", "elite", "standard"):
                    chosen = p
                    break
            if chosen is None and profiles:
                chosen = profiles[0]
            if chosen:
                bid = float(chosen["bid"])
                ask = float(chosen["ask"])
                mid = (bid + ask) / 2.0
                spread = max(0.0, ask - bid)
                res = {
                    "source": "Swissquote Spot",
                    "bid": round(bid, 2),
                    "ask": round(ask, 2),
                    "mid": round(mid, 2),
                    "spread_usd": round(spread, 2),
                    "spread_pips": round(spread / 0.1, 1),
                }
                _cache_set(cache_key, res)
                return res
    except Exception:
        stale = _cache_get_stale(cache_key)
        if stale is not None:
            return stale
    return None


# ---------------------------------------------------------------------------
# Technical Indicators (Pure Python, Exact Standard Formulas)
# ---------------------------------------------------------------------------

def calc_ema(values: List[float], period: int) -> List[Optional[float]]:
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    sma = sum(values[:period]) / period
    out[period - 1] = sma
    k = 2.0 / (period + 1.0)
    prev = sma
    for i in range(period, n):
        val = values[i] * k + prev * (1.0 - k)
        out[i] = val
        prev = val
    return out


def calc_sma(values: List[Optional[float]], period: int) -> List[Optional[float]]:
    n = len(values)
    out: List[Optional[float]] = [None] * n
    for i in range(period - 1, n):
        window = values[i - period + 1 : i + 1]
        if any(v is None for v in window):
            continue
        out[i] = sum(window) / period  # type: ignore[arg-type]
    return out


def calc_rsi(closes: List[float], period: int = 14) -> List[Optional[float]]:
    n = len(closes)
    out: List[Optional[float]] = [None] * n
    if n <= period:
        return out
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out[period] = 100.0 if avg_loss == 0 else (100.0 - 100.0 / (1.0 + avg_gain / avg_loss))

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out[i + 1] = 100.0 if avg_loss == 0 else (100.0 - 100.0 / (1.0 + avg_gain / avg_loss))
    return out


def calc_stoch_rsi(
    rsi: List[Optional[float]],
    rsi_len: int = 14,
    k_smooth: int = 3,
    d_smooth: int = 3,
) -> Tuple[List[Optional[float]], List[Optional[float]]]:
    n = len(rsi)
    raw: List[Optional[float]] = [None] * n
    for i in range(rsi_len - 1, n):
        win = rsi[i - rsi_len + 1 : i + 1]
        if any(v is None for v in win):
            continue
        lo = min(win)  # type: ignore[type-var]
        hi = max(win)  # type: ignore[type-var]
        raw[i] = 50.0 if (hi - lo < 1e-9) else (((rsi[i] - lo) / (hi - lo)) * 100.0)  # type: ignore[operator]
    k_line = calc_sma(raw, k_smooth)
    d_line = calc_sma(k_line, d_smooth)
    return k_line, d_line


def calc_macd(
    closes: List[float], fast: int = 12, slow: int = 26, sig: int = 9
) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    n = len(closes)
    ema_fast = calc_ema(closes, fast)
    ema_slow = calc_ema(closes, slow)
    macd_line: List[Optional[float]] = [None] * n
    valid_indices: List[int] = []
    valid_vals: List[float] = []
    for i in range(n):
        if ema_fast[i] is not None and ema_slow[i] is not None:
            v = ema_fast[i] - ema_slow[i]  # type: ignore[operator]
            macd_line[i] = v
            valid_indices.append(i)
            valid_vals.append(v)

    signal_line: List[Optional[float]] = [None] * n
    hist_line: List[Optional[float]] = [None] * n
    if len(valid_vals) >= sig:
        sig_sub = calc_ema(valid_vals, sig)
        for idx_pos, bar_i in enumerate(valid_indices):
            s = sig_sub[idx_pos]
            if s is not None:
                signal_line[bar_i] = s
                hist_line[bar_i] = macd_line[bar_i] - s  # type: ignore[operator]
    return macd_line, signal_line, hist_line


def calc_atr(candles: List[Dict[str, Any]], period: int = 14) -> List[Optional[float]]:
    n = len(candles)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    trs: List[float] = [candles[0]["high"] - candles[0]["low"]]
    for i in range(1, n):
        h = candles[i]["high"]
        l = candles[i]["low"]
        pc = candles[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[1 : period + 1]) / period
    out[period] = atr
    for i in range(period + 1, n):
        atr = (atr * (period - 1) + trs[i]) / period
        out[i] = atr
    return out


def calc_adx(
    candles: List[Dict[str, Any]], period: int = 14
) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    n = len(candles)
    adx: List[Optional[float]] = [None] * n
    pdi: List[Optional[float]] = [None] * n
    mdi: List[Optional[float]] = [None] * n
    if n < period * 2 + 1:
        return adx, pdi, mdi

    tr_list: List[float] = [0.0]
    pdm_list: List[float] = [0.0]
    mdm_list: List[float] = [0.0]
    for i in range(1, n):
        h, l, pc = candles[i]["high"], candles[i]["low"], candles[i - 1]["close"]
        ph, pl = candles[i - 1]["high"], candles[i - 1]["low"]
        tr_list.append(max(h - l, abs(h - pc), abs(l - pc)))
        up = h - ph
        dn = pl - l
        pdm_list.append(up if (up > dn and up > 0) else 0.0)
        mdm_list.append(dn if (dn > up and dn > 0) else 0.0)

    sm_tr = sum(tr_list[1 : period + 1])
    sm_pdm = sum(pdm_list[1 : period + 1])
    sm_mdm = sum(mdm_list[1 : period + 1])

    dx_vals: List[Optional[float]] = [None] * n
    for i in range(period, n):
        if i > period:
            sm_tr = sm_tr - (sm_tr / period) + tr_list[i]
            sm_pdm = sm_pdm - (sm_pdm / period) + pdm_list[i]
            sm_mdm = sm_mdm - (sm_mdm / period) + mdm_list[i]
        if sm_tr > 1e-9:
            p = 100.0 * (sm_pdm / sm_tr)
            m = 100.0 * (sm_mdm / sm_tr)
            pdi[i] = p
            mdi[i] = m
            dx_vals[i] = 100.0 * abs(p - m) / (p + m) if (p + m) > 1e-9 else 0.0

    start_adx = period * 2 - 1
    first_dx = [dx_vals[j] for j in range(period, start_adx + 1) if dx_vals[j] is not None]
    if len(first_dx) == period:
        cur_adx = sum(first_dx) / period
        adx[start_adx] = cur_adx
        for i in range(start_adx + 1, n):
            if dx_vals[i] is not None:
                cur_adx = (cur_adx * (period - 1) + dx_vals[i]) / period  # type: ignore[operator]
                adx[i] = cur_adx
    return adx, pdi, mdi


def calc_bollinger(
    closes: List[float], period: int = 20, mult: float = 2.0
) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    n = len(closes)
    mid: List[Optional[float]] = [None] * n
    upper: List[Optional[float]] = [None] * n
    lower: List[Optional[float]] = [None] * n
    pct_b: List[Optional[float]] = [None] * n
    for i in range(period - 1, n):
        win = closes[i - period + 1 : i + 1]
        m = sum(win) / period
        sd = math.sqrt(sum((x - m) ** 2 for x in win) / period)
        u = m + mult * sd
        lo = m - mult * sd
        mid[i], upper[i], lower[i] = m, u, lo
        pct_b[i] = ((closes[i] - lo) / (u - lo)) if (u - lo) > 1e-9 else 0.5
    return upper, mid, lower, pct_b


def calc_session_vwap(candles: List[Dict[str, Any]]) -> List[float]:
    out: List[float] = []
    cur_day = None
    cum_pv = 0.0
    cum_v = 0.0
    for c in candles:
        day = c["time"] // 86400
        if day != cur_day:
            cur_day = day
            cum_pv = 0.0
            cum_v = 0.0
        tp = (c["high"] + c["low"] + c["close"]) / 3.0
        v = c["volume"] if c["volume"] > 0 else 1.0
        cum_pv += tp * v
        cum_v += v
        out.append(cum_pv / cum_v)
    return out


def find_confirmed_swings(
    candles: List[Dict[str, Any]], up_to_idx: int, left: int = 3, right: int = 3
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Strictly causal pivot finder: only returns pivots confirmed by `right` bars <= up_to_idx."""
    lows: List[Tuple[int, float]] = []
    highs: List[Tuple[int, float]] = []
    end = min(up_to_idx - right, len(candles) - 1 - right)
    start = max(left, up_to_idx - 100)
    for i in range(start, end + 1):
        lo = candles[i]["low"]
        hi = candles[i]["high"]
        is_low = all(lo <= candles[j]["low"] for j in range(i - left, i + right + 1) if j != i)
        is_high = all(hi >= candles[j]["high"] for j in range(i - left, i + right + 1) if j != i)
        if is_low:
            lows.append((i, lo))
        if is_high:
            highs.append((i, hi))
    return lows, highs


def compute_indicators(candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    closes = [c["close"] for c in candles]
    vols: List[Optional[float]] = [c["volume"] for c in candles]
    ema9 = calc_ema(closes, 9)
    ema21 = calc_ema(closes, 21)
    ema20 = calc_ema(closes, 20)
    ema50 = calc_ema(closes, 50)
    ema200 = calc_ema(closes, 200)
    rsi14 = calc_rsi(closes, 14)
    stoch_k, stoch_d = calc_stoch_rsi(rsi14, 14, 3, 3)
    macd, macd_sig, macd_hist = calc_macd(closes, 12, 26, 9)
    atr14 = calc_atr(candles, 14)
    atr50_sma = calc_sma(atr14, 50)
    adx14, pdi14, mdi14 = calc_adx(candles, 14)
    bb_up, bb_mid, bb_lo, bb_pct = calc_bollinger(closes, 20, 2.0)
    vwap = calc_session_vwap(candles)
    vol_sma20 = calc_sma(vols, 20)

    return {
        "ema9": ema9,
        "ema21": ema21,
        "ema20": ema20,
        "ema50": ema50,
        "ema200": ema200,
        "rsi14": rsi14,
        "stoch_k": stoch_k,
        "stoch_d": stoch_d,
        "macd": macd,
        "macd_sig": macd_sig,
        "macd_hist": macd_hist,
        "atr14": atr14,
        "atr50_sma": atr50_sma,
        "adx14": adx14,
        "pdi14": pdi14,
        "mdi14": mdi14,
        "bb_up": bb_up,
        "bb_mid": bb_mid,
        "bb_lo": bb_lo,
        "bb_pct": bb_pct,
        "vwap": vwap,
        "vol_sma20": vol_sma20,
    }


# ---------------------------------------------------------------------------
# Gold (XAUUSD) Microstructure Helpers (Causal Per Candle Timestamp)
# ---------------------------------------------------------------------------

def get_gold_killzone(unix_ts: int) -> Tuple[str, str]:
    """Causal Gold session/killzone classification from candle UTC timestamp."""
    dt = datetime.datetime.fromtimestamp(unix_ts, datetime.timezone.utc)
    h = dt.hour + dt.minute / 60.0
    if 12.0 <= h < 17.5:
        return ("NY_OVERLAP", "NY / Overlap Killzone (Prime XAUUSD)")
    if 7.0 <= h < 12.0:
        return ("LONDON_KZ", "London Killzone (Active XAUUSD)")
    if 20.5 <= h < 23.99:
        return ("ROLLOVER", "Late NY / Rollover Dead Zone (Wide Spread Risk)")
    return ("ASIA", "Asia Session (Range / Liquidity Build)")


def gold_psych_level_info(price: float, atr: float) -> Tuple[float, float, bool]:
    """Nearest $10 / $25 Gold psychological support level & whether price is reacting near it."""
    step = 10.0
    nearest_10 = round(price / step) * step
    nearest_25 = round(price / 25.0) * 25.0
    # Prefer major $25/$50/$00 level if within 0.8*ATR
    if abs(price - nearest_25) <= max(0.8 * atr, 3.0):
        lvl = nearest_25
    else:
        lvl = nearest_10
    dist_atr = abs(price - lvl) / max(atr, 0.5)
    near_psych = dist_atr <= 0.65
    return (lvl, dist_atr, near_psych)


# ---------------------------------------------------------------------------
# Causal Smart Money Concepts (SMC) + Fair Value Gap (FVG) Detector
# ---------------------------------------------------------------------------

def analyze_smc_context(
    candles: List[Dict[str, Any]],
    ind: Dict[str, Any],
    idx: int,
    swing_lows: List[Tuple[int, float]],
    swing_highs: List[Tuple[int, float]],
) -> Dict[str, Any]:
    """Strictly causal SMC/FVG analysis using only bars <= idx."""
    c = candles[idx]
    price = c["close"]
    atr = ind["atr14"][idx] or (price * 0.0025)

    # 1. Active Uninvalidated Bullish FVGs (3-candle imbalance: low[k] > high[k-2])
    # On live forming candle (idx == len-1), only count CLOSED 3-candle FVGs so zones stay fixed
    is_live_bar = (idx == len(candles) - 1)
    fvg_end = idx if is_live_bar else (idx + 1)
    active_fvgs: List[Dict[str, Any]] = []
    scan_start = max(2, idx - 65)
    for k in range(scan_start, fvg_end):
        c0 = candles[k - 2]
        c1 = candles[k - 1]
        c2 = candles[k]
        atr_k = ind["atr14"][k] or atr
        gap_bot = c0["high"]
        gap_top = c2["low"]
        gap_size = gap_top - gap_bot
        disp_body = c1["close"] - c1["open"]
        if gap_size >= 0.14 * atr_k and disp_body >= 0.40 * atr_k:
            # Verify no subsequent bar before idx closed strictly below gap_bot
            broken = False
            touched_before = False
            for m in range(k + 1, idx):
                if candles[m]["close"] < gap_bot - 0.05 * atr_k:
                    broken = True
                    break
                if candles[m]["low"] <= gap_top:
                    touched_before = True
            if not broken and c["close"] >= gap_bot - 0.15 * atr:
                # Check if current or immediately previous bar mitigated this FVG
                tapped_now = (
                    k < idx
                    and (
                        (c["low"] <= gap_top + 0.12 * atr and c["close"] >= gap_bot - 0.10 * atr)
                        or (
                            idx - 1 > k
                            and candles[idx - 1]["low"] <= gap_top + 0.10 * atr
                            and candles[idx - 1]["close"] >= gap_bot - 0.10 * atr
                            and c["close"] >= gap_bot
                        )
                    )
                )
                dist_atr = (price - gap_top) / atr if atr > 0 else 0.0
                active_fvgs.append({
                    "index": k - 1,
                    "time": c1["time"],
                    "bottom": gap_bot,
                    "top": gap_top,
                    "mid": (gap_bot + gap_top) / 2.0,
                    "size": gap_size,
                    "fresh": not touched_before,
                    "tapped_now": tapped_now,
                    "dist_atr": dist_atr,
                })

    # Prefer tapped FVGs first, then nearest below/around current price
    fvg_tapped = [f for f in active_fvgs if f["tapped_now"]]
    fvg_below = [f for f in active_fvgs if f["bottom"] <= price + 0.25 * atr]
    fvg_below.sort(key=lambda f: (0 if f["tapped_now"] else 1, abs(price - f["top"])))
    nearest_fvg = fvg_tapped[-1] if fvg_tapped else (fvg_below[0] if fvg_below else None)

    # 2. Active Bullish Order Blocks (last red candle before bullish displacement >= 1.0*ATR)
    # On live forming candle, require closed displacement candle so OB doesn't flicker
    ob_end = max(1, idx - 1) if is_live_bar else idx
    active_obs: List[Dict[str, Any]] = []
    for k in range(max(1, idx - 65), ob_end):
        prev = candles[k]
        nxt = candles[k + 1]
        atr_k = ind["atr14"][k] or atr
        if prev["close"] < prev["open"] and (nxt["close"] - nxt["open"]) >= 0.95 * atr_k and nxt["close"] > prev["high"]:
            ob_low = prev["low"]
            ob_high = prev["open"]  # institutional body top
            broken = False
            for m in range(k + 2, idx):
                if candles[m]["close"] < ob_low:
                    broken = True
                    break
            if not broken and c["close"] >= ob_low:
                tapped_now = (
                    (c["low"] <= ob_high + 0.12 * atr and c["close"] >= ob_low)
                    or (
                        idx - 1 > k + 1
                        and candles[idx - 1]["low"] <= ob_high + 0.10 * atr
                        and candles[idx - 1]["close"] >= ob_low
                    )
                )
                active_obs.append({
                    "index": k,
                    "time": prev["time"],
                    "low": ob_low,
                    "high": ob_high,
                    "mid": (ob_low + ob_high) / 2.0,
                    "tapped_now": tapped_now,
                    "dist_atr": (price - ob_high) / atr if atr > 0 else 0.0,
                })

    ob_tapped = [o for o in active_obs if o["tapped_now"]]
    ob_below = [o for o in active_obs if o["low"] <= price + 0.25 * atr]
    ob_below.sort(key=lambda o: (0 if o["tapped_now"] else 1, abs(price - o["high"])))
    nearest_ob = ob_tapped[-1] if ob_tapped else (ob_below[0] if ob_below else None)

    # 3. Bullish BOS / MSS Detection (close above a recent confirmed swing high within last 22 bars)
    bos_bull = False
    bos_level: Optional[float] = None
    bos_bars_ago: Optional[int] = None
    recent_shs = [s for s in swing_highs if s[0] >= idx - 55]
    if recent_shs:
        for sh_i, sh_p in reversed(recent_shs[-4:]):
            for b in range(max(sh_i + 1, idx - 22), idx + 1):
                if candles[b]["close"] > sh_p:
                    bos_bull = True
                    bos_level = sh_p
                    bos_bars_ago = idx - b
                    break
            if bos_bull:
                break

    higher_low = False
    if len(swing_lows) >= 2:
        higher_low = swing_lows[-1][1] > swing_lows[-2][1]

    # 4. Sell-Side Liquidity (SSL) Sweep / Stop Hunt in last 6 bars
    ssl_sweep = False
    ssl_level: Optional[float] = None
    prior_lows = [s for s in swing_lows if idx - 60 <= s[0] <= idx - 5]
    if prior_lows:
        for b in range(max(0, idx - 5), idx + 1):
            for sl_i, sl_p in reversed(prior_lows[-5:]):
                if b > sl_i and candles[b]["low"] < sl_p and candles[b]["close"] > sl_p and price >= sl_p:
                    ssl_sweep = True
                    ssl_level = sl_p
                    break
            if ssl_sweep:
                break

    # 5. Dealing Range, Equilibrium (50%), Discount & OTE (61.8% - 78.6% retracement)
    # Anchor dealing range to closed bars on live candle so OTE/EQ levels stay steady while price ticks
    rng_end = max(0, idx - 1) if is_live_bar else idx
    win_start = max(0, rng_end - 45)
    range_low = min(candles[j]["low"] for j in range(win_start, rng_end + 1))
    range_high = max(candles[j]["high"] for j in range(win_start, rng_end + 1))
    span = max(range_high - range_low, atr)
    equilibrium = (range_low + range_high) / 2.0
    pos_pct = ((price - range_low) / span) * 100.0  # 0% = low, 50% = EQ, 100% = high
    ote_top = range_high - 0.618 * span
    ote_bot = range_high - 0.786 * span
    in_ote = (ote_bot - 0.15 * atr) <= price <= (ote_top + 0.15 * atr)
    in_discount = pos_pct <= 52.0
    deep_premium = pos_pct > 74.0

    # Buy-Side Liquidity (BSL) target above price
    bsl_candidates = [p for _, p in swing_highs if p > price + 0.5 * atr]
    bsl_target = min(bsl_candidates[-5:]) if bsl_candidates else range_high

    return {
        "active_fvgs": fvg_below[:3],
        "nearest_fvg": nearest_fvg,
        "fvg_tapped": bool(fvg_tapped),
        "active_obs": ob_below[:2],
        "nearest_ob": nearest_ob,
        "ob_tapped": bool(ob_tapped),
        "bos_bull": bos_bull,
        "bos_level": bos_level,
        "bos_bars_ago": bos_bars_ago,
        "higher_low": higher_low,
        "ssl_sweep": ssl_sweep,
        "ssl_level": ssl_level,
        "range_low": range_low,
        "range_high": range_high,
        "equilibrium": equilibrium,
        "pos_pct": pos_pct,
        "ote_bot": ote_bot,
        "ote_top": ote_top,
        "in_ote": in_ote,
        "in_discount": in_discount,
        "deep_premium": deep_premium,
        "bsl_target": bsl_target,
    }


# ---------------------------------------------------------------------------
# Multi-Timeframe Bias Evaluation
# ---------------------------------------------------------------------------

def summarize_tf_bias(
    candles: List[Dict[str, Any]], ind: Dict[str, Any], idx: Optional[int] = None
) -> Dict[str, Any]:
    i = (len(candles) - 1) if idx is None else idx
    c = candles[i]["close"]
    e20 = ind["ema20"][i]
    e50 = ind["ema50"][i]
    e200 = ind["ema200"][i]
    rsi = ind["rsi14"][i]
    hist = ind["macd_hist"][i]

    pts = 0
    if e20 is not None and e50 is not None:
        if c > e20 > e50:
            pts += 2
        elif c > e50:
            pts += 1
        elif c < e20 < e50:
            pts -= 2
        elif c < e50:
            pts -= 1
    if e200 is not None:
        pts += 1 if c > e200 else -1
    if rsi is not None:
        if rsi >= 54:
            pts += 1
        elif rsi <= 44:
            pts -= 1

    bias = "BULLISH" if pts >= 2 else ("BEARISH" if pts <= -2 else "NEUTRAL")

    return {
        "bias": bias,
        "score": pts,
        "close": round(c, 2),
        "ema20": round(e20, 2) if e20 is not None else None,
        "ema50": round(e50, 2) if e50 is not None else None,
        "ema200": round(e200, 2) if e200 is not None else None,
        "rsi": round(rsi, 1) if rsi is not None else None,
        "macd_hist": round(hist, 4) if hist is not None else None,
        "above_ema50": (c > e50) if e50 is not None else None,
        "ema_stack": (
            "BULL STACK"
            if (e20 and e50 and e200 and e20 > e50 > e200)
            else "BEAR STACK"
            if (e20 and e50 and e200 and e20 < e50 < e200)
            else "MIXED"
        ),
    }


def _find_causal_tf_index(tf_candles: List[Dict[str, Any]], ref_time: int) -> Optional[int]:
    lo, hi = 0, len(tf_candles) - 1
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        if tf_candles[mid]["close_time"] <= ref_time:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


# ---------------------------------------------------------------------------
# Price Action & Divergence Helpers
# ---------------------------------------------------------------------------

def detect_candle_pattern(
    candles: List[Dict[str, Any]], idx: int, atr: float, ema20: Optional[float]
) -> Tuple[str, int]:
    if idx < 3:
        return ("Insufficient bars", 3)

    curr = candles[idx]
    prev = candles[idx - 1]
    o, h, l, c = curr["open"], curr["high"], curr["low"], curr["close"]
    rng = max(h - l, 1e-9)
    body = abs(c - o)
    is_green = c > o
    lower_wick = min(o, c) - l
    upper_wick = h - max(o, c)
    close_pos = (c - l) / rng

    po, pc = prev["open"], prev["close"]
    prev_red = pc < po
    prev_body = abs(pc - po)

    if prev_red and is_green and c > po and o <= pc + 0.1 * atr and body >= max(prev_body * 0.95, 0.3 * atr):
        return ("Bullish Engulfing", 10)
    if lower_wick >= max(body * 1.8, 0.42 * rng) and close_pos >= 0.58 and lower_wick >= 0.35 * atr:
        return ("Bullish Pin Bar / Rejection", 10)
    prev3_high = max(candles[j]["high"] for j in range(idx - 3, idx))
    if is_green and body >= 0.52 * rng and c > prev3_high:
        return ("Bullish BOS Breakout", 9)
    if is_green and ema20 is not None and l <= ema20 and c > ema20 and close_pos >= 0.62:
        return ("EMA20 Reclaim Candle", 9)
    if is_green and close_pos >= 0.6 and body >= 0.35 * rng:
        return ("Bullish Confirmation Candle", 7)
    if is_green or (lower_wick > upper_wick * 1.3 and close_pos >= 0.45):
        return ("Stabilizing / Mild Buyers", 5)
    if body <= 0.22 * rng:
        return ("Indecision / Doji", 4)
    return ("Bearish Candle (Wait)", 1)


def detect_bullish_rsi_divergence(
    candles: List[Dict[str, Any]],
    rsi: List[Optional[float]],
    swing_lows: List[Tuple[int, float]],
    idx: int,
    atr: float,
) -> bool:
    recent = [s for s in swing_lows if idx - 45 <= s[0] <= idx - 2]
    if len(recent) < 2:
        return False
    (i1, p1), (i2, p2) = recent[-2], recent[-1]
    if i2 - i1 < 4:
        return False
    r1, r2 = rsi[i1], rsi[i2]
    if r1 is None or r2 is None:
        return False
    return bool(p2 <= p1 + 0.2 * atr and r2 >= r1 + 2.5 and r1 <= 44.0)


# ---------------------------------------------------------------------------
# Fixed Structural SL & Fixed 1:2 TP Helper (NEVER floats with live price!)
# ---------------------------------------------------------------------------

def _enforce_buy_limit_below_price(
    price: float,
    limit_low: float,
    limit_high: float,
    fallback_low: float,
    atr_s: float,
) -> Tuple[float, float, float]:
    """
    Enforce real broker limit-order geometry:
    - BUY Limit Zone MUST sit at or below live price (never overhead resistance).
    - Under mirror duality, SELL Limit Zone MUST sit at or above live price.
    When already valid (limit_low <= price and limit_mid <= price), leaves zone 100% FIXED!
    """
    if limit_low > limit_high:
        limit_low, limit_high = limit_high, limit_low
    zone_w = max(0.25 * atr_s, min(0.85 * atr_s, limit_high - limit_low))
    limit_mid = (limit_low + limit_high) / 2.0

    if limit_low > price - 0.05 * atr_s or limit_mid > price + 0.05 * atr_s:
        base = min(fallback_low, price - 0.15 * atr_s)
        if price - base > 2.0 * atr_s:
            base = price - 0.85 * atr_s
        limit_low = base
        limit_high = min(price, limit_low + zone_w)
        if limit_high - limit_low < 0.15 * atr_s:
            limit_low = limit_high - zone_w
        limit_mid = (limit_low + limit_high) / 2.0

    return limit_low, limit_high, limit_mid


def _anchor_structural_sl(
    price: float,
    limit_low: float,
    limit_mid: float,
    inval_low: float,
    atr_s: float,
    sl_buf: float,
    min_poi_dist: float,
    max_poi_dist: float,
    min_gap_below_zone: float,
    fallback_low: float,
    is_triggered: bool = False,
    tp_r: float = 2.0,
) -> Tuple[float, float, float, float]:
    """
    Anchor Entry strictly to the Buy/Sell Limit Zone (`limit_mid`), SL strictly
    to structural invalidation below the Limit Zone, and single fixed 1:2 TP
    from `limit_mid` (NEVER market order!).
    Guarantees:
      - Entry, SL, and TP (1:2) are 100% FIXED to the Limit Zone & structure.
      - abs(entry_ref - sl_price) == risk_dist exactly (pure 1:2.0 R:R!).
    Returns (sl_price, entry_ref, risk_dist, tp_price).
    """
    raw_sl = min(inval_low, limit_low) - sl_buf
    poi_dist = max(min_poi_dist, min(max_poi_dist, limit_mid - raw_sl))
    sl_price = min(limit_mid - poi_dist, limit_low - min_gap_below_zone)

    if sl_price >= price - 0.10 * atr_s:
        sl_price = min(fallback_low, price) - max(sl_buf, min_poi_dist * 0.5)
        if price - sl_price < min_poi_dist:
            sl_price = price - min_poi_dist

    # Always anchor Entry to Limit Zone midpoint (no market order!)
    entry_ref = limit_mid
    if entry_ref - sl_price < min_poi_dist:
        sl_price = entry_ref - min_poi_dist

    risk_dist = max(entry_ref - sl_price, 1e-9)
    tp_price = entry_ref + tp_r * risk_dist
    return sl_price, entry_ref, risk_dist, tp_price


# ---------------------------------------------------------------------------
# Strategy 1: Institutional SMC / FVG Buy Evaluator
# ---------------------------------------------------------------------------

def evaluate_smc_fvg_signal(
    symbol: str,
    tf: str,
    candles: List[Dict[str, Any]],
    ind: Dict[str, Any],
    idx: int,
    htf_biases: List[str],
    swing_lows: List[Tuple[int, float]],
    swing_highs: List[Tuple[int, float]],
) -> Dict[str, Any]:
    cfg = MODE_CONFIG["smc_fvg"]
    sym_meta = SYMBOLS[symbol]
    dec = sym_meta["decimals"]
    pip_size = sym_meta["pip_size"]

    c = candles[idx]
    price = c["close"]
    e20 = ind["ema20"][idx]
    e50 = ind["ema50"][idx]
    e200 = ind["ema200"][idx]
    rsi = ind["rsi14"][idx]
    rsi_prev = ind["rsi14"][idx - 1] if idx > 0 else None
    rsi_val = rsi if rsi is not None else 50.0
    rsi_up = (rsi is not None and rsi_prev is not None and rsi > rsi_prev)
    sk = ind["stoch_k"][idx]
    sd = ind["stoch_d"][idx]
    macd_v = ind["macd"][idx]
    macd_s = ind["macd_sig"][idx]
    hist = ind["macd_hist"][idx]
    atr = ind["atr14"][idx] or (price * 0.0025)
    adx = ind["adx14"][idx]
    adx_val = adx if adx is not None else 20.0
    bb_pct = ind["bb_pct"][idx]
    vwap = ind["vwap"][idx]
    vol = c["volume"]
    vol_sma = ind["vol_sma20"][idx]
    vol_ratio = (vol / vol_sma) if (vol_sma and vol_sma > 0) else 1.0

    smc = analyze_smc_context(candles, ind, idx, swing_lows, swing_highs)
    bull_div = detect_bullish_rsi_divergence(candles, ind["rsi14"], swing_lows, idx, atr)
    pattern_name, pattern_pts = detect_candle_pattern(candles, idx, atr, e20)
    is_green = c["close"] > c["open"]

    checklist: List[Dict[str, Any]] = []
    total_score = 0

    # --- Pillar 1: HTF Institutional Orderflow (15 pts) ---
    bull_htf = sum(1 for b in htf_biases if b == "BULLISH")
    bear_htf = sum(1 for b in htf_biases if b == "BEARISH")
    n_htf = max(1, len(htf_biases))
    if bull_htf == n_htf:
        p1, p1_st = 15, "pass"
        p1_txt = f"HTF Institutional Orderflow BULLISH ({'/'.join(htf_biases)})"
    elif bull_htf > 0 and bear_htf == 0:
        p1, p1_st = 12, "pass"
        p1_txt = f"HTF leaning BULLISH ({'/'.join(htf_biases)})"
    elif bear_htf == 0:
        p1, p1_st = 9, "warn"
        p1_txt = f"HTF NEUTRAL / Range ({'/'.join(htf_biases)})"
    elif bull_htf > 0:
        p1, p1_st = 6, "warn"
        p1_txt = f"HTF mixed ({'/'.join(htf_biases)}) — fokus setup FVG/Sweep valid"
    else:
        p1, p1_st = 3, "fail"
        p1_txt = f"HTF BEARISH ({'/'.join(htf_biases)}) — counter-trend reversal"
    total_score += p1
    checklist.append({
        "id": "smc_htf",
        "title": "HTF Orderflow Bias",
        "score": p1,
        "max": 15,
        "status": p1_st,
        "detail": p1_txt,
    })

    # --- Pillar 2: Market Structure BOS / MSS (20 pts) ---
    if smc["bos_bull"] and smc["higher_low"]:
        p2, p2_st = 20, "pass"
        p2_txt = f"Bullish BOS @ {smc['bos_level']:,.2f} + Higher Low intact"
    elif smc["bos_bull"]:
        p2, p2_st = 16, "pass"
        p2_txt = f"Bullish BOS / MSS dikonfirmasi @ {smc['bos_level']:,.2f} ({smc['bos_bars_ago']} bar lalu)"
    elif smc["higher_low"] and e20 and e50 and e20 > e50:
        p2, p2_st = 12, "warn"
        p2_txt = "Higher Low terbentuk, menunggu BOS swing high baru"
    elif smc["ssl_sweep"]:
        p2, p2_st = 10, "warn"
        p2_txt = f"Sweep SSL @ {smc['ssl_level']:,.2f} — potensi awal MSS reversal"
    else:
        p2, p2_st = 3, "fail"
        p2_txt = "Belum ada Bullish BOS / Market Structure Shift"
    total_score += p2
    checklist.append({
        "id": "smc_bos",
        "title": "Market Structure (BOS / MSS)",
        "score": p2,
        "max": 20,
        "status": p2_st,
        "detail": p2_txt,
    })

    # --- Pillar 3: Fair Value Gap (FVG) Mitigation (25 pts) ---
    nfvg = smc["nearest_fvg"]
    if smc["fvg_tapped"] and nfvg and nfvg["fresh"]:
        p3, p3_st = 25, "pass"
        p3_txt = f"FRESH Bullish FVG Mitigation! Zona {nfvg['bottom']:,.2f}–{nfvg['top']:,.2f}"
    elif smc["fvg_tapped"] and nfvg:
        p3, p3_st = 19, "pass"
        p3_txt = f"Retest Bullish FVG ({nfvg['bottom']:,.2f}–{nfvg['top']:,.2f})"
    elif nfvg and nfvg["fresh"] and -0.2 <= nfvg["dist_atr"] <= 0.75:
        p3, p3_st = 18, "pass"
        p3_txt = f"Dekat Fresh Bullish FVG ({nfvg['bottom']:,.2f}–{nfvg['top']:,.2f}, {nfvg['dist_atr']:.2f}x ATR)"
    elif nfvg and nfvg["dist_atr"] <= 2.2:
        p3, p3_st = 11, "warn"
        p3_txt = f"FVG aktif di bawah ({nfvg['bottom']:,.2f}–{nfvg['top']:,.2f}) — ideal Buy Limit"
    else:
        p3, p3_st = 2, "fail"
        p3_txt = "Tidak ada Bullish FVG unmitigated di dekat harga"
    total_score += p3
    checklist.append({
        "id": "smc_fvg",
        "title": "Bullish FVG Mitigation",
        "score": p3,
        "max": 25,
        "status": p3_st,
        "detail": p3_txt,
    })

    # --- Pillar 4: Order Block (OB) & Liquidity Sweep (15 pts) ---
    nob = smc["nearest_ob"]
    if smc["ssl_sweep"] and smc["ob_tapped"] and nob:
        p4, p4_st = 15, "pass"
        p4_txt = f"SSL Sweep ({smc['ssl_level']:,.2f}) + Bullish OB Tap ({nob['low']:,.2f}–{nob['high']:,.2f})!"
    elif smc["ssl_sweep"]:
        p4, p4_st = 13, "pass"
        p4_txt = f"Sell-Side Liquidity (SSL) Sweep & Reclaim @ {smc['ssl_level']:,.2f}"
    elif smc["ob_tapped"] and nob:
        p4, p4_st = 13, "pass"
        p4_txt = f"Bullish Order Block mitigated ({nob['low']:,.2f}–{nob['high']:,.2f})"
    elif nob and nob["dist_atr"] <= 1.6:
        p4, p4_st = 8, "warn"
        p4_txt = f"Bullish OB aktif di bawah ({nob['low']:,.2f}–{nob['high']:,.2f})"
    else:
        p4, p4_st = 2, "fail"
        p4_txt = "Belum ada OB tap atau Liquidity Sweep terbaru"
    total_score += p4
    checklist.append({
        "id": "smc_ob_liq",
        "title": "Order Block & Liquidity Sweep",
        "score": p4,
        "max": 15,
        "status": p4_st,
        "detail": p4_txt,
    })

    # --- Pillar 5: Premium / Discount / OTE Zone (10 pts) ---
    pos_pct = smc["pos_pct"]
    if smc["in_ote"]:
        p5, p5_st = 10, "pass"
        p5_txt = f"Optimal Trade Entry (OTE 62%–79% • Range {pos_pct:.0f}%)"
    elif smc["in_discount"]:
        p5, p5_st = 8, "pass"
        p5_txt = f"Discount Zone (< 50% EQ {smc['equilibrium']:,.2f} • Range {pos_pct:.0f}%)"
    elif not smc["deep_premium"]:
        p5, p5_st = 5, "warn"
        p5_txt = f"Near Equilibrium ({pos_pct:.0f}% • EQ {smc['equilibrium']:,.2f})"
    else:
        p5, p5_st = 1, "fail"
        p5_txt = f"Deep Premium Zone ({pos_pct:.0f}%) — harga mahal, tunggu retrace ke Discount"
    total_score += p5
    checklist.append({
        "id": "smc_discount",
        "title": "Discount / OTE Dealing Range",
        "score": p5,
        "max": 10,
        "status": p5_st,
        "detail": p5_txt,
    })

    # --- Pillar 6: Displacement / Rejection Reaction (10 pts) ---
    p6 = pattern_pts
    p6_st = "pass" if p6 >= 7 else ("warn" if p6 >= 4 else "fail")
    total_score += p6
    checklist.append({
        "id": "smc_pa",
        "title": "Candle Reaction / Displacement",
        "score": p6,
        "max": 10,
        "status": p6_st,
        "detail": pattern_name,
    })

    # --- Pillar 7: Momentum & Gold Killzone / Psych Level Filter (5 pts) ---
    is_gold = (symbol == "XAUUSD")
    kz_code, kz_label = get_gold_killzone(c["time"]) if is_gold else ("CRYPTO_24_7", "Crypto 24/7")
    psych_lvl, _, near_psych = gold_psych_level_info(price, atr) if is_gold else (0.0, 9.0, False)

    if is_gold and kz_code == "ROLLOVER" and tf in ("1m", "5m", "15m"):
        p7, p7_st = 0, "fail"
        p7_txt = f"{kz_label} — hindari entry Gold saat spread melebar"
    elif bull_div and rsi_up:
        p7, p7_st = 5, "pass"
        p7_txt = f"Bullish RSI Divergence! RSI {rsi_val:.1f} ↑"
    elif is_gold and kz_code in ("LONDON_KZ", "NY_OVERLAP") and rsi_val <= cfg["max_rsi"]:
        p7, p7_st = 5, "pass"
        psych_note = f" + Psych ${psych_lvl:,.0f}" if near_psych else ""
        p7_txt = f"{kz_label}{psych_note} • RSI {rsi_val:.1f}"
    elif rsi_val <= cfg["max_rsi"] and (rsi_up or (sk is not None and sd is not None and sk >= sd)):
        p7, p7_st = 5, "pass"
        p7_txt = f"Momentum mendukung (RSI {rsi_val:.1f}, ADX {adx_val:.0f})"
    elif rsi_val <= cfg["max_rsi"]:
        p7, p7_st = 3, "warn"
        p7_txt = f"RSI netral ({rsi_val:.1f}) — menunggu dorongan"
    else:
        p7, p7_st = 0, "fail"
        p7_txt = f"RSI Overbought ({rsi_val:.1f}) — hindari kejar harga"
    total_score += p7
    checklist.append({
        "id": "smc_mom",
        "title": "Gold Killzone & Momentum" if is_gold else "Momentum & RSI Filter",
        "score": p7,
        "max": 5,
        "status": p7_st,
        "detail": p7_txt,
    })

    # --- SMC Guardrails (Institutional Orderflow & Gold Anti-Waterfall Discipline) ---
    guard_reasons: List[str] = []
    blocked_buy = False
    e50_prev5 = ind["ema50"][idx - 5] if idx >= 5 else None
    e50_falling = (e50 is not None and e50_prev5 is not None and e50 < e50_prev5)
    waterfall_down = bool(
        (e50 is not None and e200 is not None and price < e50 and price < e200 and e50_falling)
        or (e50 is not None and e200 is not None and e50 < e200 and e50_falling and bear_htf > 0)
    )
    has_poi_confluence = bool(
        smc["fvg_tapped"]
        or smc["ob_tapped"]
        or smc["ssl_sweep"]
        or (nfvg is not None and nfvg["fresh"] and nfvg["dist_atr"] <= 0.70 and smc["bos_bull"])
    )
    has_bull_trigger = (is_green and pattern_pts >= 7) or pattern_pts >= 9
    bearish_macro = (
        (bear_htf == n_htf)
        or (e50 is not None and price < e50 and bear_htf > 0)
        or (is_gold and e20 is not None and e50 is not None and e20 < e50 and not smc["ssl_sweep"])
        or waterfall_down
    )
    has_reversal_proof = (
        smc["ssl_sweep"] and smc["bos_bull"] and smc["in_discount"] and (bull_div or price > vwap)
    ) or (
        smc["fvg_tapped"] and nfvg and nfvg["fresh"] and smc["bos_bull"] and smc["higher_low"] and bear_htf == 0 and not waterfall_down
    )

    if is_gold and kz_code == "ROLLOVER" and tf in ("1m", "5m", "15m"):
        guard_reasons.append("Rollover Gold (spread melebar, tunggu sesi Asia/London)")
        blocked_buy = True
    if smc["deep_premium"]:
        guard_reasons.append(f"Harga di Deep Premium ({pos_pct:.0f}%), bukan Discount")
        blocked_buy = True
    if rsi_val > cfg["max_rsi"]:
        guard_reasons.append(f"RSI overbought ({rsi_val:.1f})")
        blocked_buy = True
    if not has_bull_trigger:
        guard_reasons.append("Belum ada displacement / rejection bullish di POI")
        blocked_buy = True
    if not has_poi_confluence:
        guard_reasons.append("Harga belum menyentuh Bullish FVG / OB / SSL Sweep")
        blocked_buy = True
    if bearish_macro and not has_reversal_proof:
        guard_reasons.append("Orderflow HTF/EMA50-200 masih bearish (anti falling knife)")
        blocked_buy = True

    if not blocked_buy and total_score >= cfg["strong_buy"]:
        verdict = "STRONG BUY"
        verdict_code = "strong_buy"
        verdict_hint = "A+ SMC/FVG Setup! POI termitigasi dengan konfluensi struktur & likuiditas."
    elif not blocked_buy and total_score >= cfg["buy_entry"]:
        verdict = "BUY ENTRY"
        verdict_code = "buy"
        verdict_hint = "Setup SMC/FVG valid. Entry market atau Buy Limit di zona FVG/OB."
    elif total_score >= cfg["watch"]:
        verdict = "WATCH / PULLBACK"
        verdict_code = "watch"
        verdict_hint = (
            f"POI SMC terdeteksi, tunggu trigger: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Struktur SMC bullish — tunggu retrace masuk zona Bullish FVG / OB."
        )
    else:
        verdict = "WAIT / NO BUY"
        verdict_code = "wait"
        verdict_hint = (
            f"Belum memenuhi aturan SMC/FVG: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Belum ada struktur BOS / FVG bullish aktif. Sabar tunggu POI."
        )

    # --- SMC Trade Plan (Fixed Structural POI & Fixed Structural SL — never drags up with live price) ---
    is_live = (idx == len(candles) - 1)
    ref_idx = max(0, idx - 1) if is_live else idx
    atr_s = ind["atr14"][ref_idx] or atr

    if nfvg:
        limit_low = nfvg["bottom"]
        limit_high = nfvg["top"]
        poi_low = nfvg["bottom"]
        zone_start = nfvg["time"]
    elif nob:
        limit_low = nob["low"]
        limit_high = nob["high"]
        poi_low = nob["low"]
        zone_start = nob["time"]
    else:
        limit_low = smc["ote_bot"]
        limit_high = smc["ote_top"]
        if limit_high - limit_low < 0.15 * atr_s:
            limit_high = limit_low + 0.45 * atr_s
        poi_low = limit_low
        zone_start = candles[max(0, ref_idx - 30)]["time"]
    limit_mid = (limit_low + limit_high) / 2.0

    recent_low = min(candles[j]["low"] for j in range(max(0, ref_idx - 14), ref_idx + 1))
    limit_low, limit_high, limit_mid = _enforce_buy_limit_below_price(price, limit_low, limit_high, recent_low, atr_s)
    closed_swings = [p for _, p in swing_lows if p <= limit_low + 0.25 * atr_s]
    nearest_sw = max(closed_swings[-4:]) if closed_swings else limit_low
    inval_low = min(poi_low, limit_low, smc["ssl_level"] or limit_low)
    if nearest_sw < inval_low and (limit_mid - nearest_sw) <= 2.2 * atr_s:
        inval_low = nearest_sw

    sl_buf = (0.35 if is_gold else 0.42) * atr_s
    min_poi_sl = max(
        (1.10 if (is_gold and tf in ("1m", "5m", "15m")) else 1.35) * atr_s,
        (1.00 if tf == "1m" else 1.40) if is_gold else 0.0,
    )
    max_poi_sl = (1.95 if (is_gold and tf in ("1m", "5m", "15m")) else 2.60) * atr_s
    is_triggered = verdict_code in ("buy", "strong_buy")
    sl_price, entry_ref, risk_dist, tp_price = _anchor_structural_sl(
        price=price,
        limit_low=limit_low,
        limit_mid=limit_mid,
        inval_low=inval_low,
        atr_s=atr_s,
        sl_buf=sl_buf,
        min_poi_dist=min_poi_sl,
        max_poi_dist=max_poi_sl,
        min_gap_below_zone=0.15 * atr_s,
        fallback_low=recent_low,
        is_triggered=is_triggered,
        tp_r=cfg["tp_r"],
    )

    def _dist_obj(target: float, ref: float) -> Dict[str, Any]:
        diff = abs(target - ref)
        pct = (diff / ref) * 100.0 if ref > 0 else 0.0
        pips = diff / pip_size
        return {
            "price": round(target, dec),
            "diff_usd": round(diff, dec),
            "pct": round(pct, 2),
            "pips": round(pips, 1),
        }

    nearest_support = round(poi_low, dec)
    nearest_resistance = round(smc["bsl_target"], dec)
    tp_obj = {**_dist_obj(tp_price, entry_ref), "rr": "1:2"}

    trade_plan = {
        "entry_market": round(price, dec),
        "entry_ref": round(entry_ref, dec),
        "tp_ref": "TRIGGERED ENTRY" if is_triggered else "ENTRY ZONE",
        "limit_zone_low": round(limit_low, dec),
        "limit_zone_high": round(limit_high, dec),
        "limit_entry_mid": round(limit_mid, dec),
        "limit_zone_start": zone_start,
        "sl": _dist_obj(sl_price, entry_ref),
        "sl_style": cfg["sl_style"],
        "sl_atr_mult": round(risk_dist / max(atr_s, 1e-9), 2),
        "tp": tp_obj,
        "tp1": tp_obj,
        "atr": round(atr, dec),
        "nearest_support": nearest_support,
        "nearest_resistance": nearest_resistance,
        "risk_to_resistance_rr": round(max(0.0, (smc["bsl_target"] - entry_ref) / risk_dist), 2),
    }

    smc_summary = {
        "bos_bull": smc["bos_bull"],
        "bos_level": round(smc["bos_level"], dec) if smc["bos_level"] is not None else None,
        "ssl_sweep": smc["ssl_sweep"],
        "ssl_level": round(smc["ssl_level"], dec) if smc["ssl_level"] is not None else None,
        "fvg_tapped": smc["fvg_tapped"],
        "ob_tapped": smc["ob_tapped"],
        "in_discount": smc["in_discount"],
        "in_ote": smc["in_ote"],
        "pos_pct": round(pos_pct, 1),
        "equilibrium": round(smc["equilibrium"], dec),
        "ote_bot": round(smc["ote_bot"], dec),
        "ote_top": round(smc["ote_top"], dec),
        "bsl_target": round(smc["bsl_target"], dec),
        "fvgs": [
            {
                "time": f["time"],
                "bottom": round(f["bottom"], dec),
                "top": round(f["top"], dec),
                "mid": round(f["mid"], dec),
                "fresh": f["fresh"],
                "tapped_now": f["tapped_now"],
            }
            for f in smc["active_fvgs"]
        ],
        "obs": [
            {
                "time": o["time"],
                "low": round(o["low"], dec),
                "high": round(o["high"], dec),
                "tapped_now": o["tapped_now"],
            }
            for o in smc["active_obs"]
        ],
    }

    trigger_label = (
        "FVG Tap + " + pattern_name
        if smc["fvg_tapped"]
        else ("SSL Sweep + " + pattern_name if smc["ssl_sweep"] else ("OB Tap + " + pattern_name if smc["ob_tapped"] else pattern_name))
    )

    indicators_snapshot = {
        "ema20": round(e20, dec) if e20 is not None else None,
        "ema50": round(e50, dec) if e50 is not None else None,
        "ema200": round(e200, dec) if e200 is not None else None,
        "vwap": round(vwap, dec),
        "rsi14": round(rsi_val, 1),
        "stoch_k": round(sk, 1) if sk is not None else None,
        "stoch_d": round(sd, 1) if sd is not None else None,
        "macd": round(macd_v, 3) if macd_v is not None else None,
        "macd_sig": round(macd_s, 3) if macd_s is not None else None,
        "macd_hist": round(hist, 3) if hist is not None else None,
        "atr14": round(atr, dec),
        "adx14": round(adx_val, 1),
        "bb_pct": round(bb_pct * 100.0, 1) if bb_pct is not None else None,
        "vol_ratio": round(vol_ratio, 2),
        "bull_div": bull_div,
        "pattern": trigger_label,
    }

    return {
        "score": int(total_score),
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": verdict_hint,
        "guard_reasons": guard_reasons,
        "checklist": checklist,
        "trade_plan": trade_plan,
        "indicators": indicators_snapshot,
        "smc": smc_summary,
    }


# ---------------------------------------------------------------------------
# Strategy 2: Fast Intraday SCALPING Evaluator (EMA 9/21 + VWAP + Killzone)
# ---------------------------------------------------------------------------

def _pack_smc_summary(smc: Dict[str, Any], dec: int) -> Dict[str, Any]:
    return {
        "bos_bull": smc["bos_bull"],
        "bos_level": round(smc["bos_level"], dec) if smc["bos_level"] is not None else None,
        "ssl_sweep": smc["ssl_sweep"],
        "ssl_level": round(smc["ssl_level"], dec) if smc["ssl_level"] is not None else None,
        "fvg_tapped": smc["fvg_tapped"],
        "ob_tapped": smc["ob_tapped"],
        "in_discount": smc["in_discount"],
        "in_ote": smc["in_ote"],
        "pos_pct": round(smc["pos_pct"], 1),
        "equilibrium": round(smc["equilibrium"], dec),
        "ote_bot": round(smc["ote_bot"], dec),
        "ote_top": round(smc["ote_top"], dec),
        "bsl_target": round(smc["bsl_target"], dec),
        "fvgs": [
            {
                "time": f["time"],
                "bottom": round(f["bottom"], dec),
                "top": round(f["top"], dec),
                "mid": round(f["mid"], dec),
                "fresh": f["fresh"],
                "tapped_now": f["tapped_now"],
            }
            for f in smc["active_fvgs"]
        ],
        "obs": [
            {
                "time": o["time"],
                "low": round(o["low"], dec),
                "high": round(o["high"], dec),
                "tapped_now": o["tapped_now"],
            }
            for o in smc["active_obs"]
        ],
    }


def evaluate_scalping_signal(
    symbol: str,
    tf: str,
    candles: List[Dict[str, Any]],
    ind: Dict[str, Any],
    idx: int,
    htf_biases: List[str],
    swing_lows: List[Tuple[int, float]],
    swing_highs: List[Tuple[int, float]],
) -> Dict[str, Any]:
    cfg = MODE_CONFIG["scalping"]
    sym_meta = SYMBOLS[symbol]
    dec = sym_meta["decimals"]
    pip_size = sym_meta["pip_size"]
    is_gold = (symbol == "XAUUSD")

    c = candles[idx]
    price = c["close"]
    e9 = ind["ema9"][idx]
    e9_prev = ind["ema9"][idx - 1] if idx > 0 else None
    e21 = ind["ema21"][idx]
    e20 = ind["ema20"][idx]
    e50 = ind["ema50"][idx]
    e200 = ind["ema200"][idx]
    rsi = ind["rsi14"][idx]
    rsi_prev = ind["rsi14"][idx - 1] if idx > 0 else None
    rsi_val = rsi if rsi is not None else 50.0
    rsi_up = (rsi is not None and rsi_prev is not None and rsi > rsi_prev)
    sk = ind["stoch_k"][idx]
    sd = ind["stoch_d"][idx]
    macd_v = ind["macd"][idx]
    macd_s = ind["macd_sig"][idx]
    hist = ind["macd_hist"][idx]
    atr = ind["atr14"][idx] or (price * 0.0025)
    atr50 = ind["atr50_sma"][idx] or atr
    adx = ind["adx14"][idx]
    adx_val = adx if adx is not None else 20.0
    pdi = ind["pdi14"][idx]
    mdi = ind["mdi14"][idx]
    bb_pct = ind["bb_pct"][idx]
    vwap = ind["vwap"][idx]
    vol = c["volume"]
    vol_sma = ind["vol_sma20"][idx]
    vol_ratio = (vol / vol_sma) if (vol_sma and vol_sma > 0) else 1.0
    atr_ratio = (atr / atr50) if (atr50 and atr50 > 0) else 1.0

    smc = analyze_smc_context(candles, ind, idx, swing_lows, swing_highs)
    bull_div = detect_bullish_rsi_divergence(candles, ind["rsi14"], swing_lows, idx, atr)
    pattern_name, pattern_pts = detect_candle_pattern(candles, idx, atr, e9 or e20)
    is_green = c["close"] > c["open"]

    kz_code, kz_label = get_gold_killzone(c["time"]) if is_gold else ("CRYPTO_24_7", "Crypto 24/7")
    psych_lvl, _, near_psych = gold_psych_level_info(price, atr) if is_gold else (0.0, 9.0, False)

    checklist: List[Dict[str, Any]] = []
    total_score = 0

    # Pillar 1: Fast Micro-Trend Stack (EMA 9 > EMA 21 + VWAP/EMA50) — 20 pts
    e9_rising = (e9 is not None and e9_prev is not None and e9 > e9_prev)
    if e9 and e21 and e50 and e9 > e21 and price > vwap and price > e50:
        p1, p1_st, p1_txt = 20, "pass", "Full Scalp Uptrend (EMA9 > EMA21, di atas VWAP & EMA50)"
    elif e9 and e21 and e9 > e21 and e9_rising:
        p1, p1_st, p1_txt = 15, "pass", "EMA9 > EMA21 bullish micro-trend aktif"
    elif e9 and price > e9 and price > vwap:
        p1, p1_st, p1_txt = 11, "warn", "Reclaim cepat di atas EMA9 & VWAP"
    else:
        p1, p1_st, p1_txt = 2, "fail", "EMA9/21 masih bearish — jangan scalp melawan arus"
    total_score += p1
    checklist.append({"id": "sc_trend", "title": "Fast EMA 9/21 & VWAP Flow", "score": p1, "max": 20, "status": p1_st, "detail": p1_txt})

    # Pillar 2: Micro Pullback Pocket (Tap EMA9 / EMA21 / VWAP without chasing) — 20 pts
    dist_e9 = ((price - e9) / atr) if (e9 and atr > 0) else 0.0
    tapped_pocket = bool(
        (e9 and c["low"] <= e9 + 0.15 * atr and c["close"] >= e9 - 0.10 * atr)
        or (e21 and c["low"] <= e21 + 0.20 * atr and c["close"] >= e21 - 0.15 * atr)
        or (c["low"] <= vwap + 0.15 * atr and c["close"] >= vwap - 0.10 * atr)
    )
    chasing = (dist_e9 > 1.35) or (bb_pct is not None and bb_pct > 0.90)
    if chasing:
        p2, p2_st, p2_txt = 2, "fail", f"Terlalu jauh di atas EMA9 (+{dist_e9:.2f}x ATR) — tunggu micro-pullback"
    elif tapped_pocket:
        p2, p2_st, p2_txt = 20, "pass", "Ideal Scalp Pocket! Wick menyentuh EMA9/21/VWAP & mantul naik"
    elif -0.35 <= dist_e9 <= 0.70:
        p2, p2_st, p2_txt = 15, "pass", f"Harga rapat di sekitar EMA9 ({dist_e9:+.2f}x ATR)"
    else:
        p2, p2_st, p2_txt = 7, "warn", f"Belum di pocket EMA9/VWAP ({dist_e9:+.2f}x ATR)"
    total_score += p2
    checklist.append({"id": "sc_pullback", "title": "EMA 9/21 / VWAP Bounce Pocket", "score": p2, "max": 20, "status": p2_st, "detail": p2_txt})

    # Pillar 3: Fast Momentum Hook (StochRSI + RSI) — 15 pts
    stoch_bull = (sk is not None and sd is not None and sk >= sd)
    if rsi_val > cfg["max_rsi"]:
        p3, p3_st, p3_txt = 2, "fail", f"RSI Overbought ({rsi_val:.1f}) — rawan pullback scalp"
    elif 42.0 <= rsi_val <= 64.0 and rsi_up and stoch_bull:
        p3, p3_st, p3_txt = 15, "pass", f"Fast momentum hook! RSI {rsi_val:.1f} ↑ + StochRSI %K > %D"
    elif (rsi_up and 36.0 <= rsi_val <= 66.0) or (stoch_bull and sk is not None and sk < 65):
        p3, p3_st, p3_txt = 11, "pass", f"Momentum naik stabil (RSI {rsi_val:.1f})"
    else:
        p3, p3_st, p3_txt = 4, "warn", f"Momentum lemah / belum hook up (RSI {rsi_val:.1f})"
    total_score += p3
    checklist.append({"id": "sc_mom", "title": "StochRSI & RSI Fast Hook", "score": p3, "max": 15, "status": p3_st, "detail": p3_txt})

    # Pillar 4: Scalp Candle Trigger — 15 pts
    p4 = int(round(pattern_pts * 1.5))
    p4_st = "pass" if p4 >= 10 else ("warn" if p4 >= 6 else "fail")
    total_score += p4
    checklist.append({"id": "sc_pa", "title": "Scalp Trigger Candle", "score": p4, "max": 15, "status": p4_st, "detail": pattern_name})

    # Pillar 5: HTF Intraday Guard — 10 pts
    bull_htf = sum(1 for b in htf_biases if b == "BULLISH")
    bear_htf = sum(1 for b in htf_biases if b == "BEARISH")
    n_htf = max(1, len(htf_biases))
    if bull_htf == n_htf:
        p5, p5_st, p5_txt = 10, "pass", f"HTF selaras BULLISH ({'/'.join(htf_biases)})"
    elif bear_htf == 0:
        p5, p5_st, p5_txt = 8, "pass", f"HTF aman ({'/'.join(htf_biases)})"
    elif bull_htf > 0:
        p5, p5_st, p5_txt = 5, "warn", f"HTF mixed ({'/'.join(htf_biases)}) — ambil TP1 cepat"
    else:
        p5, p5_st, p5_txt = 2, "fail", f"HTF BEARISH ({'/'.join(htf_biases)}) — counter-trend scalp"
    total_score += p5
    checklist.append({"id": "sc_htf", "title": "HTF Intraday Guard", "score": p5, "max": 10, "status": p5_st, "detail": p5_txt})

    # Pillar 6: Gold Killzone / Crypto Volume Liquidity — 10 pts
    if is_gold:
        if kz_code == "ROLLOVER":
            p6, p6_st, p6_txt = 0, "fail", f"{kz_label} — STOP scalping Gold saat rollover"
        elif kz_code in ("NY_OVERLAP", "LONDON_KZ"):
            p6, p6_st = 10, "pass"
            p6_txt = f"{kz_label}" + (f" • Psych ${psych_lvl:,.0f}" if near_psych else f" • Vol {vol_ratio:.2f}x")
        else:
            p6, p6_st = 6, "warn"
            p6_txt = f"{kz_label} — target TP1 lebih konservatif"
    else:
        if is_green and vol_ratio >= 1.1:
            p6, p6_st, p6_txt = 10, "pass", f"Volume buyer aktif ({vol_ratio:.2f}x avg)"
        elif vol_ratio >= 0.75:
            p6, p6_st, p6_txt = 7, "pass", f"Likuiditas normal ({vol_ratio:.2f}x avg)"
        else:
            p6, p6_st, p6_txt = 4, "warn", f"Volume sepi ({vol_ratio:.2f}x avg)"
    total_score += p6
    checklist.append({"id": "sc_liq", "title": "Gold Killzone & Liquidity" if is_gold else "Volume & Liquidity Flow", "score": p6, "max": 10, "status": p6_st, "detail": p6_txt})

    # Pillar 7: ADX & Volatility Sweet Spot — 10 pts
    di_bull = (pdi is not None and mdi is not None and pdi >= mdi)
    if atr_ratio > 2.4:
        p7, p7_st, p7_txt = 2, "warn", f"News spike (ATR {atr_ratio:.1f}x) — rawan slip SL scalp"
    elif adx_val >= 18.0 and di_bull:
        p7, p7_st, p7_txt = 10, "pass", f"Flow bersih (ADX {adx_val:.1f}, +DI > -DI)"
    elif adx_val >= 14.0:
        p7, p7_st, p7_txt = 6, "warn", f"Tren sedang (ADX {adx_val:.1f})"
    else:
        p7, p7_st, p7_txt = 2, "fail", f"Market chop (ADX {adx_val:.1f} < 14)"
    total_score += p7
    checklist.append({"id": "sc_vol", "title": "Volatility & ADX Flow", "score": p7, "max": 10, "status": p7_st, "detail": p7_txt})

    # --- Guardrails (Scalping + Gold Anti-Waterfall Discipline) ---
    guard_reasons: List[str] = []
    blocked_buy = False
    e21_prev = ind["ema21"][idx - 1] if idx > 0 else None
    e21_rising = (e21 is not None and e21_prev is not None and e21 >= e21_prev)
    e50_prev4 = ind["ema50"][idx - 4] if idx >= 4 else None
    e50_falling = (e50 is not None and e50_prev4 is not None and e50 < e50_prev4)

    if is_gold and kz_code == "ROLLOVER":
        guard_reasons.append("Sesi Rollover Gold (spread tinggi)")
        blocked_buy = True
    if chasing:
        guard_reasons.append("Harga terlalu jauh di atas EMA9")
        blocked_buy = True
    if rsi_val > cfg["max_rsi"]:
        guard_reasons.append(f"RSI overbought ({rsi_val:.1f})")
        blocked_buy = True
    if not (is_green or pattern_pts >= 9):
        guard_reasons.append("Candle trigger belum hijau")
        blocked_buy = True
    if not (e9 and e21 and e9 > e21 and price > vwap and e21_rising):
        guard_reasons.append("EMA9/21 atau VWAP belum bullish mengarah naik")
        blocked_buy = True
    if e50 is not None and (price < e50 or (is_gold and e50_falling and bear_htf > 0)):
        guard_reasons.append("EMA50 masih turun / di atas harga — tunggu reclaim EMA50")
        blocked_buy = True
    if is_gold and adx_val < 16.0:
        guard_reasons.append(f"Gold sideways chop (ADX {adx_val:.1f} < 16)")
        blocked_buy = True

    # Strictly cap counter-trend scalp score during clear opposing trend (EMA9 < EMA21 & price < EMA50)
    if e9 is not None and e21 is not None and e50 is not None and e9 < e21 and price < e50:
        total_score = min(total_score, 45)
        blocked_buy = True

    if not blocked_buy and total_score >= cfg["strong_buy"]:
        verdict, verdict_code = "STRONG BUY", "strong_buy"
        verdict_hint = "Scalp A+! Pantulan EMA9/21 + VWAP solid. Target TP tetap 1:2."
    elif not blocked_buy and total_score >= cfg["buy_entry"]:
        verdict, verdict_code = "BUY ENTRY", "buy"
        verdict_hint = "Setup Scalping valid! Disiplin SL tetap & target TP 1:2."
    elif total_score >= cfg["watch"]:
        verdict, verdict_code = "WATCH / PULLBACK", "watch"
        verdict_hint = (
            f"Siap-siap scalp, tunggu: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Trend intraday bullish — tunggu retrace ke EMA9/EMA21."
        )
    else:
        verdict, verdict_code = "WAIT / NO BUY", "wait"
        verdict_hint = (
            f"Skip scalp dulu: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Belum ada flow scalping bullish."
        )

    # --- Scalping Trade Plan (Fixed Structural Swing SL — never floats with live price) ---
    is_live = (idx == len(candles) - 1)
    ref_idx = max(0, idx - 1) if is_live else idx
    atr_s = ind["atr14"][ref_idx] or atr
    e9_s = ind["ema9"][ref_idx]
    e21_s = ind["ema21"][ref_idx]

    if e9_s is not None and e21_s is not None:
        limit_low = min(e9_s, e21_s) - 0.08 * atr_s
        limit_high = max(e9_s, e21_s) + 0.08 * atr_s
    else:
        ref_c = candles[ref_idx]["close"]
        limit_low = ref_c - 0.35 * atr_s
        limit_high = ref_c - 0.05 * atr_s
    if limit_high - limit_low < 0.12 * atr_s:
        limit_low -= 0.08 * atr_s
        limit_high += 0.08 * atr_s
    limit_mid = (limit_low + limit_high) / 2.0
    zone_start = candles[max(0, ref_idx - 20)]["time"]

    micro_low = min(candles[j]["low"] for j in range(max(0, ref_idx - 10), ref_idx + 1))
    limit_low, limit_high, limit_mid = _enforce_buy_limit_below_price(price, limit_low, limit_high, micro_low, atr_s)
    closed_swings = [p for _, p in swing_lows if p <= limit_low + 0.25 * atr_s]
    inval_low = (
        max(closed_swings[-3:])
        if (closed_swings and (limit_mid - max(closed_swings[-3:])) <= 1.8 * atr_s)
        else micro_low
    )
    is_triggered = verdict_code in ("buy", "strong_buy")
    sl_price, entry_ref, risk_dist, tp_price = _anchor_structural_sl(
        price=price,
        limit_low=limit_low,
        limit_mid=limit_mid,
        inval_low=inval_low,
        atr_s=atr_s,
        sl_buf=0.25 * atr_s,
        min_poi_dist=max(0.85 * atr_s, 1.20 if is_gold else 0.0),
        max_poi_dist=1.55 * atr_s,
        min_gap_below_zone=0.15 * atr_s,
        fallback_low=micro_low,
        is_triggered=is_triggered,
        tp_r=cfg["tp_r"],
    )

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
        "tp_ref": "TRIGGERED ENTRY" if is_triggered else "ENTRY ZONE",
        "limit_zone_low": round(limit_low, dec),
        "limit_zone_high": round(limit_high, dec),
        "limit_entry_mid": round(limit_mid, dec),
        "limit_zone_start": zone_start,
        "sl": _dist_obj(sl_price, entry_ref),
        "sl_style": cfg["sl_style"],
        "sl_atr_mult": round(risk_dist / max(atr_s, 1e-9), 2),
        "tp": tp_obj,
        "tp1": tp_obj,
        "atr": round(atr, dec),
        "nearest_support": round(micro_low, dec),
        "nearest_resistance": round(smc["bsl_target"], dec),
        "risk_to_resistance_rr": round(max(0.0, (smc["bsl_target"] - entry_ref) / risk_dist), 2),
    }

    indicators_snapshot = {
        "ema9": round(e9, dec) if e9 is not None else None,
        "ema21": round(e21, dec) if e21 is not None else None,
        "ema20": round(e20, dec) if e20 is not None else None,
        "ema50": round(e50, dec) if e50 is not None else None,
        "ema200": round(e200, dec) if e200 is not None else None,
        "vwap": round(vwap, dec),
        "rsi14": round(rsi_val, 1),
        "stoch_k": round(sk, 1) if sk is not None else None,
        "stoch_d": round(sd, 1) if sd is not None else None,
        "macd": round(macd_v, 3) if macd_v is not None else None,
        "macd_sig": round(macd_s, 3) if macd_s is not None else None,
        "macd_hist": round(hist, 3) if hist is not None else None,
        "atr14": round(atr, dec),
        "adx14": round(adx_val, 1),
        "bb_pct": round(bb_pct * 100.0, 1) if bb_pct is not None else None,
        "vol_ratio": round(vol_ratio, 2),
        "bull_div": bull_div,
        "pattern": ("Scalp Pocket + " + pattern_name) if tapped_pocket else pattern_name,
    }

    return {
        "score": int(total_score),
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": verdict_hint,
        "guard_reasons": guard_reasons,
        "checklist": checklist,
        "trade_plan": trade_plan,
        "indicators": indicators_snapshot,
        "smc": _pack_smc_summary(smc, dec),
    }


# ---------------------------------------------------------------------------
# Strategy 3: SNIPER ENTRY (TIGHT SL) Evaluator — High R:R Precision Reversal/POI
# ---------------------------------------------------------------------------

def evaluate_sniper_tight_signal(
    symbol: str,
    tf: str,
    candles: List[Dict[str, Any]],
    ind: Dict[str, Any],
    idx: int,
    htf_biases: List[str],
    swing_lows: List[Tuple[int, float]],
    swing_highs: List[Tuple[int, float]],
) -> Dict[str, Any]:
    cfg = MODE_CONFIG["sniper_tight"]
    sym_meta = SYMBOLS[symbol]
    dec = sym_meta["decimals"]
    pip_size = sym_meta["pip_size"]
    is_gold = (symbol == "XAUUSD")

    c = candles[idx]
    prev = candles[idx - 1] if idx > 0 else c
    price = c["close"]
    e9 = ind["ema9"][idx]
    e20 = ind["ema20"][idx]
    e50 = ind["ema50"][idx]
    e200 = ind["ema200"][idx]
    rsi = ind["rsi14"][idx]
    rsi_prev = ind["rsi14"][idx - 1] if idx > 0 else None
    rsi_val = rsi if rsi is not None else 50.0
    rsi_up = (rsi is not None and rsi_prev is not None and rsi > rsi_prev)
    sk = ind["stoch_k"][idx]
    sd = ind["stoch_d"][idx]
    macd_v = ind["macd"][idx]
    macd_s = ind["macd_sig"][idx]
    hist = ind["macd_hist"][idx]
    atr = ind["atr14"][idx] or (price * 0.0025)
    adx = ind["adx14"][idx]
    adx_val = adx if adx is not None else 20.0
    bb_pct = ind["bb_pct"][idx]
    vwap = ind["vwap"][idx]
    vol = c["volume"]
    vol_sma = ind["vol_sma20"][idx]
    vol_ratio = (vol / vol_sma) if (vol_sma and vol_sma > 0) else 1.0

    smc = analyze_smc_context(candles, ind, idx, swing_lows, swing_highs)
    bull_div = detect_bullish_rsi_divergence(candles, ind["rsi14"], swing_lows, idx, atr)
    pattern_name, pattern_pts = detect_candle_pattern(candles, idx, atr, e20)

    o, h, l = c["open"], c["high"], c["low"]
    rng = max(h - l, 1e-9)
    lower_wick = min(o, price) - l
    close_pos = (price - l) / rng
    is_green = price > o
    strong_wick_reject = (lower_wick >= 0.35 * rng and lower_wick >= 0.28 * atr and close_pos >= 0.55)

    kz_code, kz_label = get_gold_killzone(c["time"]) if is_gold else ("CRYPTO_24_7", "Crypto 24/7")
    psych_lvl, _, near_psych = gold_psych_level_info(price, atr) if is_gold else (0.0, 9.0, False)

    nfvg = smc["nearest_fvg"]
    nob = smc["nearest_ob"]
    support_candidates = [p for _, p in swing_lows if p <= price + 0.30 * atr]
    nearest_demand = max(support_candidates[-5:]) if support_candidates else smc["range_low"]
    tapped_demand = (l <= nearest_demand + 0.25 * atr and price >= nearest_demand - 0.10 * atr)
    tapped_ema50_vwap = bool(
        (e50 and l <= e50 + 0.20 * atr and price >= e50 - 0.10 * atr)
        or (l <= vwap + 0.18 * atr and price >= vwap - 0.10 * atr)
    )

    checklist: List[Dict[str, Any]] = []
    total_score = 0

    # Pillar 1: Liquidity Sweep (SSL) OR Extreme Wick Rejection — 25 pts
    if smc["ssl_sweep"] and (strong_wick_reject or pattern_pts >= 9):
        p1, p1_st = 25, "pass"
        p1_txt = f"SNIPER SSL SWEEP + Rejection @ {smc['ssl_level']:,.2f}!"
    elif smc["ssl_sweep"]:
        p1, p1_st = 20, "pass"
        p1_txt = f"Sell-Side Liquidity Sweep & Reclaim @ {smc['ssl_level']:,.2f}"
    elif strong_wick_reject and (smc["fvg_tapped"] or smc["ob_tapped"] or tapped_demand or (is_gold and near_psych)):
        p1, p1_st = 21, "pass"
        p1_txt = f"Precision Wick Rejection di POI (wick {lower_wick / atr:.2f}x ATR)"
    elif pattern_pts >= 9 and (smc["fvg_tapped"] or smc["ob_tapped"] or tapped_ema50_vwap):
        p1, p1_st = 17, "pass"
        p1_txt = f"Reversal {pattern_name} di area POI"
    else:
        p1, p1_st = 3, "fail"
        p1_txt = "Belum ada Liquidity Sweep atau Wick Rejection tajam di POI"
    total_score += p1
    checklist.append({"id": "sn_sweep", "title": "SSL Sweep / Wick Rejection", "score": p1, "max": 25, "status": p1_st, "detail": p1_txt})

    # Pillar 2: Hard POI Confluence (FVG / OB / Demand / VWAP-EMA50 / Gold Psych) — 20 pts
    poi_hits: List[str] = []
    if smc["fvg_tapped"] and nfvg:
        poi_hits.append(f"FVG {nfvg['bottom']:,.2f}–{nfvg['top']:,.2f}")
    if smc["ob_tapped"] and nob:
        poi_hits.append(f"Bull OB {nob['low']:,.2f}")
    if tapped_demand:
        poi_hits.append(f"Demand {nearest_demand:,.2f}")
    if tapped_ema50_vwap:
        poi_hits.append("VWAP/EMA50")
    if is_gold and near_psych:
        poi_hits.append(f"Gold Psych ${psych_lvl:,.0f}")

    if len(poi_hits) >= 2:
        p2, p2_st, p2_txt = 20, "pass", f"Multi-POI Confluence: {' + '.join(poi_hits[:3])}"
    elif len(poi_hits) == 1:
        p2, p2_st, p2_txt = 15, "pass", f"POI Mitigated: {poi_hits[0]}"
    elif smc["in_ote"] or (nfvg and nfvg["dist_atr"] <= 1.2):
        p2, p2_st, p2_txt = 8, "warn", "Dekat zona OTE / FVG — pasang Sniper Limit"
    else:
        p2, p2_st, p2_txt = 2, "fail", "Harga di tengah range (bukan area Sniper POI)"
    total_score += p2
    checklist.append({"id": "sn_poi", "title": "Hard Sniper POI Confluence", "score": p2, "max": 20, "status": p2_st, "detail": p2_txt})

    # Pillar 3: Sharp Confirmation Trigger Candle — 20 pts
    if pattern_pts >= 9 or (is_green and strong_wick_reject):
        p3, p3_st, p3_txt = 20, "pass", f"Razor Trigger: {pattern_name}"
    elif is_green and close_pos >= 0.60:
        p3, p3_st, p3_txt = 14, "pass", f"Bullish close confirmation ({pattern_name})"
    elif strong_wick_reject:
        p3, p3_st, p3_txt = 11, "warn", "Rejection wick kuat, menunggu close hijau"
    else:
        p3, p3_st, p3_txt = 2, "fail", f"Belum ada candle konfirmasi sniper ({pattern_name})"
    total_score += p3
    checklist.append({"id": "sn_trigger", "title": "Sniper Confirmation Candle", "score": p3, "max": 20, "status": p3_st, "detail": p3_txt})

    # Pillar 4: Seller Exhaustion (Oversold Hook / Bullish Div / StochRSI) — 15 pts
    stoch_low_cross = (sk is not None and sd is not None and sk > sd and sk <= 42)
    if bull_div and rsi_up:
        p4, p4_st, p4_txt = 15, "pass", f"Bullish RSI Divergence! Exhaustion seller (RSI {rsi_val:.1f} ↑)"
    elif (rsi_val <= 42.0 and rsi_up) or stoch_low_cross:
        p4, p4_st, p4_txt = 13, "pass", f"Oversold Rebound! RSI {rsi_val:.1f} ↑ / StochRSI cross up"
    elif 42.0 < rsi_val <= 60.0 and rsi_up:
        p4, p4_st, p4_txt = 9, "pass", f"Momentum mulai berbalik naik (RSI {rsi_val:.1f} ↑)"
    elif rsi_val > cfg["max_rsi"]:
        p4, p4_st, p4_txt = 1, "fail", f"RSI terlalu tinggi ({rsi_val:.1f}) untuk Sniper Entry"
    else:
        p4, p4_st, p4_txt = 4, "warn", f"Belum tampak kelelahan seller (RSI {rsi_val:.1f})"
    total_score += p4
    checklist.append({"id": "sn_exh", "title": "Seller Exhaustion & Divergence", "score": p4, "max": 15, "status": p4_st, "detail": p4_txt})

    # Pillar 5: Structure & Discount Alignment — 10 pts
    bull_htf = sum(1 for b in htf_biases if b == "BULLISH")
    bear_htf = sum(1 for b in htf_biases if b == "BEARISH")
    if (smc["bos_bull"] or bull_htf > 0) and (smc["in_ote"] or smc["in_discount"]):
        p5, p5_st, p5_txt = 10, "pass", f"Discount/OTE ({smc['pos_pct']:.0f}%) + Bullish Structure"
    elif smc["in_ote"] or smc["in_discount"]:
        p5, p5_st, p5_txt = 7, "pass", f"Berada di zona Discount ({smc['pos_pct']:.0f}%)"
    elif bull_htf > bear_htf:
        p5, p5_st, p5_txt = 6, "warn", "HTF Bullish tapi harga mendekati Equilibrium"
    else:
        p5, p5_st, p5_txt = 2, "fail", f"Di Premium ({smc['pos_pct']:.0f}%) / struktur lemah"
    total_score += p5
    checklist.append({"id": "sn_disc", "title": "Discount / OTE & Structure", "score": p5, "max": 10, "status": p5_st, "detail": p5_txt})

    # Pillar 6: Killzone / Absorption Volume — 5 pts
    if is_gold and kz_code == "ROLLOVER":
        p6, p6_st, p6_txt = 0, "fail", "Rollover Gold — risiko spread kena Tight SL!"
    elif (is_gold and kz_code in ("LONDON_KZ", "NY_OVERLAP")) or vol_ratio >= 1.2:
        p6, p6_st, p6_txt = 5, "pass", (f"{kz_label} • Vol {vol_ratio:.2f}x" if is_gold else f"Absorption volume spike ({vol_ratio:.2f}x)")
    else:
        p6, p6_st, p6_txt = 3, "warn", (f"{kz_label}" if is_gold else f"Volume normal ({vol_ratio:.2f}x)")
    total_score += p6
    checklist.append({"id": "sn_kz", "title": "Gold Killzone / Volume Climax" if is_gold else "Volume Absorption", "score": p6, "max": 5, "status": p6_st, "detail": p6_txt})

    # Pillar 7: Fixed Structural Sniper POI & Tight-SL Geometry Feasibility Check — 5 pts
    is_live = (idx == len(candles) - 1)
    ref_idx = max(0, idx - 1) if is_live else idx
    atr_s = ind["atr14"][ref_idx] or atr

    # Anchor Limit Zone strictly to closed structural POI (FVG / OB / SSL Sweep / Demand) — NEVER floats with live price!
    if nfvg:
        limit_low = nfvg["bottom"]
        limit_high = nfvg["top"]
        zone_start = nfvg["time"]
    elif nob:
        limit_low = nob["low"]
        limit_high = nob["high"]
        zone_start = nob["time"]
    elif smc["ssl_sweep"] and smc["ssl_level"] is not None:
        sweep_lo = min(candles[j]["low"] for j in range(max(0, ref_idx - 5), ref_idx + 1))
        limit_low = sweep_lo
        limit_high = max(smc["ssl_level"], sweep_lo + 0.30 * atr_s)
        zone_start = candles[max(0, ref_idx - 5)]["time"]
    else:
        limit_low = nearest_demand
        limit_high = nearest_demand + 0.38 * atr_s
        zone_start = candles[max(0, ref_idx - 25)]["time"]
    if limit_high - limit_low < 0.12 * atr_s:
        limit_high = limit_low + 0.25 * atr_s
    limit_mid = (limit_low + limit_high) / 2.0

    fallback_low = min(candles[j]["low"] for j in range(max(0, ref_idx - 6), ref_idx + 1))
    limit_low, limit_high, limit_mid = _enforce_buy_limit_below_price(price, limit_low, limit_high, fallback_low, atr_s)
    inval_low = min(limit_low, smc["ssl_level"] if (smc["ssl_sweep"] and smc["ssl_level"] is not None) else limit_low)
    min_poi_sl = max(0.55 * atr_s, 1.00 if is_gold else 0.0)
    pre_sl, _, _, _ = _anchor_structural_sl(
        price=price,
        limit_low=limit_low,
        limit_mid=limit_mid,
        inval_low=inval_low,
        atr_s=atr_s,
        sl_buf=max(0.20 * atr_s, 0.35 if is_gold else 0.0),
        min_poi_dist=min_poi_sl,
        max_poi_dist=1.15 * atr_s,
        min_gap_below_zone=0.12 * atr_s,
        fallback_low=fallback_low,
        is_triggered=False,
        tp_r=cfg["tp_r"],
    )
    trigger_low = inval_low
    tight_atr_mult = max(price - pre_sl, min_poi_sl) / max(atr_s, 1e-9)
    sl_is_compact = tight_atr_mult <= 1.35
    if sl_is_compact:
        p7, p7_st, p7_txt = 5, "pass", f"Tight SL ideal: {tight_atr_mult:.2f}x ATR tepat di bawah POI/wick!"
    else:
        p7, p7_st, p7_txt = 1, "fail", f"Harga sudah jauh dari SL tetap ({tight_atr_mult:.2f}x ATR) — antre di Limit Zone"
    total_score += p7
    checklist.append({"id": "sn_geom", "title": "Tight SL Geometry (≤ 1.35x ATR)", "score": p7, "max": 5, "status": p7_st, "detail": p7_txt})

    # --- Sniper Guardrails (Precision POI + Anti-Waterfall Tight SL Protection) ---
    guard_reasons: List[str] = []
    blocked_buy = False
    e50_prev5 = ind["ema50"][idx - 5] if idx >= 5 else None
    e50_falling = (e50 is not None and e50_prev5 is not None and e50 < e50_prev5)
    severe_waterfall = bool(
        e50 is not None and e200 is not None and price < e50 and price < e200 and e50_falling and bear_htf > 0
    )

    if is_gold and kz_code == "ROLLOVER":
        guard_reasons.append("Rollover Gold berisiko spread kena Tight SL")
        blocked_buy = True
    if not sl_is_compact:
        guard_reasons.append(f"Jarak SL terlalu lebar ({tight_atr_mult:.2f}x ATR) — antre Sniper Limit")
        blocked_buy = True
    if len(poi_hits) == 0 and not smc["ssl_sweep"]:
        guard_reasons.append("Belum menyentuh Hard POI (FVG/OB/Demand) atau SSL Sweep")
        blocked_buy = True
    if not (is_green or strong_wick_reject):
        guard_reasons.append("Belum ada candle rejection bullish")
        blocked_buy = True
    if smc["deep_premium"]:
        guard_reasons.append(f"Harga di Deep Premium ({smc['pos_pct']:.0f}%)")
        blocked_buy = True
    # Anti-Waterfall: don't take tight-SL sniper buys during heavy selloff unless climax SSL Sweep + Bullish Div or RSI < 34
    if severe_waterfall and not ((smc["ssl_sweep"] and bull_div) or (smc["ssl_sweep"] and rsi_val <= 36.0)):
        guard_reasons.append("Waterfall bearish (di bawah EMA50 & EMA200) — tunggu SSL Sweep + Oversold/Div")
        blocked_buy = True

    if not blocked_buy and total_score >= cfg["strong_buy"]:
        verdict, verdict_code = "STRONG BUY", "strong_buy"
        verdict_hint = "A+ SNIPER TIGHT SL! Sweep/POI rejection presisi dengan target TP tetap 1:2."
    elif not blocked_buy and total_score >= cfg["buy_entry"]:
        verdict, verdict_code = "BUY ENTRY", "buy"
        verdict_hint = "Sniper Tight SL valid! Bisa entry market atau cicil di kotak Limit Zone (TP 1:2)."
    elif total_score >= cfg["watch"]:
        verdict, verdict_code = "WATCH / PULLBACK", "watch"
        verdict_hint = (
            f"Area Sniper dekat, tunggu: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Menunggu sweep / sentuhan tepat di POI untuk Tight SL."
        )
    else:
        verdict, verdict_code = "WAIT / NO BUY", "wait"
        verdict_hint = (
            f"Belum ada setup Sniper: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Belum ada titik ekstrem POI/Sweep untuk Tight SL."
        )

    # --- Sniper Fixed Structural Tight SL & Single Fixed 1:2 TP ---
    is_triggered = verdict_code in ("buy", "strong_buy")
    sl_price, entry_ref, risk_dist, tp_price = _anchor_structural_sl(
        price=price,
        limit_low=limit_low,
        limit_mid=limit_mid,
        inval_low=inval_low,
        atr_s=atr_s,
        sl_buf=max(0.20 * atr_s, 0.35 if is_gold else 0.0),
        min_poi_dist=min_poi_sl,
        max_poi_dist=1.15 * atr_s,
        min_gap_below_zone=0.12 * atr_s,
        fallback_low=fallback_low,
        is_triggered=is_triggered,
        tp_r=cfg["tp_r"],
    )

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
        "tp_ref": "TRIGGERED ENTRY" if is_triggered else "ENTRY ZONE",
        "limit_zone_low": round(limit_low, dec),
        "limit_zone_high": round(limit_high, dec),
        "limit_entry_mid": round(limit_mid, dec),
        "limit_zone_start": zone_start,
        "sl": _dist_obj(sl_price, entry_ref),
        "sl_style": cfg["sl_style"],
        "sl_atr_mult": round(risk_dist / max(atr_s, 1e-9), 2),
        "tp": tp_obj,
        "tp1": tp_obj,
        "atr": round(atr, dec),
        "nearest_support": round(trigger_low, dec),
        "nearest_resistance": round(smc["bsl_target"], dec),
        "risk_to_resistance_rr": round(max(0.0, (smc["bsl_target"] - entry_ref) / risk_dist), 2),
    }

    trig_prefix = "SSL Sniper" if smc["ssl_sweep"] else ("FVG Sniper" if smc["fvg_tapped"] else ("OB Sniper" if smc["ob_tapped"] else "POI Sniper"))
    indicators_snapshot = {
        "ema9": round(e9, dec) if e9 is not None else None,
        "ema20": round(e20, dec) if e20 is not None else None,
        "ema50": round(e50, dec) if e50 is not None else None,
        "ema200": round(e200, dec) if e200 is not None else None,
        "vwap": round(vwap, dec),
        "rsi14": round(rsi_val, 1),
        "stoch_k": round(sk, 1) if sk is not None else None,
        "stoch_d": round(sd, 1) if sd is not None else None,
        "macd": round(macd_v, 3) if macd_v is not None else None,
        "macd_sig": round(macd_s, 3) if macd_s is not None else None,
        "macd_hist": round(hist, 3) if hist is not None else None,
        "atr14": round(atr, dec),
        "adx14": round(adx_val, 1),
        "bb_pct": round(bb_pct * 100.0, 1) if bb_pct is not None else None,
        "vol_ratio": round(vol_ratio, 2),
        "bull_div": bull_div,
        "pattern": f"{trig_prefix} • {pattern_name}",
    }

    return {
        "score": int(total_score),
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": verdict_hint,
        "guard_reasons": guard_reasons,
        "checklist": checklist,
        "trade_plan": trade_plan,
        "indicators": indicators_snapshot,
        "smc": _pack_smc_summary(smc, dec),
    }


# ---------------------------------------------------------------------------
# Strategy 4: Classic 7-Pillar EMA / Momentum Confluence Evaluator & Dispatcher
# ---------------------------------------------------------------------------

def evaluate_buy_signal(
    symbol: str,
    tf: str,
    candles: List[Dict[str, Any]],
    ind: Dict[str, Any],
    idx: int,
    htf_biases: List[str],
    mode: str = "smc_fvg",
) -> Dict[str, Any]:
    swing_lows, swing_highs = find_confirmed_swings(candles, idx, left=3, right=3)

    if mode == "smc_fvg":
        return evaluate_smc_fvg_signal(
            symbol, tf, candles, ind, idx, htf_biases, swing_lows, swing_highs
        )
    if mode == "scalping":
        return evaluate_scalping_signal(
            symbol, tf, candles, ind, idx, htf_biases, swing_lows, swing_highs
        )
    if mode == "sniper_tight":
        return evaluate_sniper_tight_signal(
            symbol, tf, candles, ind, idx, htf_biases, swing_lows, swing_highs
        )

    cfg = MODE_CONFIG.get(mode, MODE_CONFIG["balanced"])
    sym_meta = SYMBOLS[symbol]
    c = candles[idx]
    price = c["close"]
    e20 = ind["ema20"][idx]
    e50 = ind["ema50"][idx]
    e200 = ind["ema200"][idx]
    e20_prev = ind["ema20"][idx - 1] if idx > 0 else None
    rsi = ind["rsi14"][idx]
    rsi_prev = ind["rsi14"][idx - 1] if idx > 0 else None
    sk = ind["stoch_k"][idx]
    sd = ind["stoch_d"][idx]
    macd_v = ind["macd"][idx]
    macd_s = ind["macd_sig"][idx]
    hist = ind["macd_hist"][idx]
    hist_p1 = ind["macd_hist"][idx - 1] if idx > 0 else None
    hist_p2 = ind["macd_hist"][idx - 2] if idx > 1 else None
    atr = ind["atr14"][idx] or (price * 0.0025)
    atr50 = ind["atr50_sma"][idx] or atr
    adx = ind["adx14"][idx]
    pdi = ind["pdi14"][idx]
    mdi = ind["mdi14"][idx]
    bb_pct = ind["bb_pct"][idx]
    vwap = ind["vwap"][idx]
    vol = c["volume"]
    vol_sma = ind["vol_sma20"][idx]

    # Always compute light SMC context so chart can still show active FVGs even in other modes
    smc = analyze_smc_context(candles, ind, idx, swing_lows, swing_highs)

    support_candidates = [p for _, p in swing_lows if p <= price + 0.35 * atr]
    nearest_support = max(support_candidates[-6:]) if support_candidates else (e50 or price - 1.5 * atr)
    resistance_candidates = [p for _, p in swing_highs if p > price + 0.35 * atr]
    nearest_resistance = min(resistance_candidates[-6:]) if resistance_candidates else (price + 2.5 * atr)

    bull_div = detect_bullish_rsi_divergence(candles, ind["rsi14"], swing_lows, idx, atr)
    pattern_name, pattern_pts = detect_candle_pattern(candles, idx, atr, e20)

    checklist: List[Dict[str, Any]] = []
    total_score = 0

    # --- Pillar 1: HTF Trend Alignment (20 pts) ---
    bull_htf = sum(1 for b in htf_biases if b == "BULLISH")
    bear_htf = sum(1 for b in htf_biases if b == "BEARISH")
    n_htf = max(1, len(htf_biases))
    if bull_htf == n_htf:
        p1, p1_st = 20, "pass"
        p1_txt = f"HTF aligned BULLISH ({'/'.join(htf_biases)})"
    elif bull_htf > 0 and bear_htf == 0:
        p1, p1_st = 15, "pass"
        p1_txt = f"HTF leaning BULLISH ({'/'.join(htf_biases)})"
    elif bear_htf == 0:
        p1, p1_st = 10, "warn"
        p1_txt = f"HTF NEUTRAL ({'/'.join(htf_biases)})"
    elif bull_htf > 0:
        p1, p1_st = 8, "warn"
        p1_txt = f"HTF mixed ({'/'.join(htf_biases)})"
    else:
        p1 = 5 if (mode == "aggressive" and (bull_div or (rsi is not None and rsi < 36))) else 2
        p1_st = "fail"
        p1_txt = f"HTF BEARISH ({'/'.join(htf_biases)}) — counter-trend risk"
    total_score += p1
    checklist.append({"id": "htf_trend", "title": "HTF Trend Alignment", "score": p1, "max": 20, "status": p1_st, "detail": p1_txt})

    # --- Pillar 2: LTF EMA Structure (15 pts) ---
    ema20_rising = (e20 is not None and e20_prev is not None and e20 > e20_prev)
    if e20 and e50 and e200 and e20 > e50 > e200 and price > e50:
        p2, p2_st, p2_txt = 15, "pass", "Full Bullish Stack (EMA20 > EMA50 > EMA200)"
    elif e20 and e50 and e20 > e50 and price >= e50 - 0.3 * atr:
        p2, p2_st, p2_txt = 12, "pass", "EMA20 > EMA50 bullish structure"
    elif e20 and price > e20 and ema20_rising:
        p2, p2_st, p2_txt = 9, "warn", "Early reclaim above rising EMA20"
    elif e200 and price > e200:
        p2, p2_st, p2_txt = 7, "warn", "Above EMA200 macro support, LTF consolidating"
    else:
        p2, p2_st, p2_txt = 2, "fail", "Price below EMA20/50 bearish stack"
    total_score += p2
    checklist.append({"id": "ema_structure", "title": "EMA Trend Structure", "score": p2, "max": 15, "status": p2_st, "detail": p2_txt})

    # --- Pillar 3: Pullback / Value Zone (20 pts) ---
    dist_ema20_atr = ((price - e20) / atr) if (e20 and atr > 0) else 0.0
    dist_ema50_atr = ((price - e50) / atr) if (e50 and atr > 0) else 0.0
    dist_vwap_atr = ((price - vwap) / atr) if atr > 0 else 0.0
    dist_sup_atr = ((price - nearest_support) / atr) if atr > 0 else 2.0

    in_ema_pullback = (-0.85 <= dist_ema20_atr <= 0.85) or (-0.6 <= dist_ema50_atr <= 0.85)
    near_vwap = (-0.65 <= dist_vwap_atr <= 0.75)
    near_demand = (0.0 <= dist_sup_atr <= 1.1)
    overextended = (dist_ema20_atr > 1.75) or (bb_pct is not None and bb_pct > 0.93)

    if overextended:
        p3, p3_st = 3, "fail"
        p3_txt = f"Overextended +{dist_ema20_atr:.2f}x ATR di atas EMA20 (tunggu pullback)"
    elif in_ema_pullback and (near_demand or near_vwap):
        p3, p3_st = 20, "pass"
        p3_txt = f"Prime Value Zone: EMA/VWAP + Demand ({nearest_support:,.2f})"
    elif in_ema_pullback:
        p3, p3_st = 17, "pass"
        p3_txt = f"Healthy pullback near EMA20/50 ({dist_ema20_atr:+.2f}x ATR)"
    elif near_demand or (bb_pct is not None and bb_pct <= 0.25):
        p3, p3_st = 16, "pass"
        p3_txt = f"Testing Demand / Lower Band support ({nearest_support:,.2f})"
    elif dist_ema20_atr <= 1.45:
        p3, p3_st = 11, "warn"
        p3_txt = f"Slightly above EMA20 ({dist_ema20_atr:+.2f}x ATR) — consider limit entry"
    else:
        p3, p3_st = 6, "warn"
        p3_txt = f"Away from key value zone ({dist_ema20_atr:+.2f}x ATR)"
    total_score += p3
    checklist.append({"id": "value_zone", "title": "Pullback / Value Zone", "score": p3, "max": 20, "status": p3_st, "detail": p3_txt})

    # --- Pillar 4: RSI & Momentum Recovery (15 pts) ---
    rsi_val = rsi if rsi is not None else 50.0
    rsi_up = (rsi is not None and rsi_prev is not None and rsi > rsi_prev)
    stoch_bull = (sk is not None and sd is not None and sk >= sd)
    stoch_oversold_cross = (sk is not None and sd is not None and sk > sd and sk < 42)

    if bull_div and rsi_up:
        p4, p4_st, p4_txt = 15, "pass", f"Bullish RSI Divergence! RSI {rsi_val:.1f} ↑"
    elif rsi_val > cfg["max_rsi"]:
        p4, p4_st, p4_txt = 2, "fail", f"Overbought RSI {rsi_val:.1f} (> {cfg['max_rsi']:.0f}) — rawan koreksi"
    elif 35.0 <= rsi_val <= 62.0 and rsi_up and stoch_bull:
        p4, p4_st, p4_txt = 15, "pass", f"Sweet-spot RSI {rsi_val:.1f} ↑ + StochRSI bullish"
    elif (rsi_val < 38.0 and rsi_up) or stoch_oversold_cross:
        p4, p4_st, p4_txt = 13, "pass", f"Oversold recovery RSI {rsi_val:.1f} ↑"
    elif 40.0 <= rsi_val <= 64.0 and (rsi_up or stoch_bull):
        p4, p4_st, p4_txt = 10, "pass", f"Healthy bullish momentum RSI {rsi_val:.1f}"
    elif 32.0 <= rsi_val <= 66.0:
        p4, p4_st, p4_txt = 7, "warn", f"Neutral RSI {rsi_val:.1f} — menunggu dorongan naik"
    else:
        p4, p4_st, p4_txt = 3, "fail", f"Weak falling RSI {rsi_val:.1f} ↓"
    total_score += p4
    checklist.append({"id": "rsi_momentum", "title": "RSI & StochRSI Momentum", "score": p4, "max": 15, "status": p4_st, "detail": p4_txt})

    # --- Pillar 5: MACD Confirmation (10 pts) ---
    if macd_v is not None and macd_s is not None and hist is not None and hist_p1 is not None:
        fresh_cross = (hist > 0 and hist_p1 <= 0) or (hist > 0 and hist_p2 is not None and hist_p2 <= 0)
        if fresh_cross:
            p5, p5_st, p5_txt = 10, "pass", "Fresh MACD Bullish Crossover!"
        elif macd_v > macd_s and hist > hist_p1:
            p5, p5_st, p5_txt = 9, "pass", "MACD bullish & histogram expanding ↑"
        elif hist <= 0 and hist > hist_p1 and (hist_p2 is not None and hist_p1 > hist_p2):
            p5, p5_st, p5_txt = 7, "warn", "MACD bearish momentum fading (curling up)"
        elif macd_v > macd_s:
            p5, p5_st, p5_txt = 6, "warn", "MACD above signal (momentum steady)"
        else:
            p5, p5_st, p5_txt = 1, "fail", "MACD below signal & weakening"
    else:
        p5, p5_st, p5_txt = 5, "warn", "MACD warming up"
    total_score += p5
    checklist.append({"id": "macd", "title": "MACD Momentum", "score": p5, "max": 10, "status": p5_st, "detail": p5_txt})

    # --- Pillar 6: Candle / Price Action Trigger (10 pts) ---
    p6 = pattern_pts
    p6_st = "pass" if p6 >= 7 else ("warn" if p6 >= 4 else "fail")
    total_score += p6
    checklist.append({"id": "price_action", "title": "Price Action Trigger", "score": p6, "max": 10, "status": p6_st, "detail": pattern_name})

    # --- Pillar 7: ADX Trend Strength & Volume (10 pts) ---
    vol_ratio = (vol / vol_sma) if (vol_sma and vol_sma > 0) else 1.0
    atr_ratio = (atr / atr50) if (atr50 and atr50 > 0) else 1.0
    is_green = c["close"] > c["open"]
    adx_val = adx if adx is not None else 20.0
    di_bull = (pdi is not None and mdi is not None and pdi >= mdi)

    if atr_ratio > 2.3:
        p7, p7_st, p7_txt = 3, "warn", f"News/Spike volatility (ATR {atr_ratio:.1f}x avg, ADX {adx_val:.0f})"
    elif adx_val < 15.0:
        p7, p7_st, p7_txt = 3, "warn", f"Sideways chop (ADX {adx_val:.1f} < 15) — rawan false signal"
    elif di_bull and adx_val >= 20.0 and is_green and vol_ratio >= 1.0:
        p7, p7_st, p7_txt = 10, "pass", f"Strong bullish trend (ADX {adx_val:.1f}, +DI>-DI, Vol {vol_ratio:.2f}x)"
    elif di_bull and adx_val >= 16.0:
        p7, p7_st, p7_txt = 8, "pass", f"Healthy bullish directional flow (ADX {adx_val:.1f}, Vol {vol_ratio:.2f}x)"
    elif vol_ratio >= 0.9:
        p7, p7_st, p7_txt = 5, "warn", f"Bearish DI pressure (-DI>+DI, ADX {adx_val:.1f}, Vol {vol_ratio:.2f}x)"
    else:
        p7, p7_st, p7_txt = 3, "fail", f"Weak directional flow (ADX {adx_val:.1f}, Vol {vol_ratio:.2f}x)"
    total_score += p7
    checklist.append({"id": "vol_atr", "title": "ADX Trend & Volume Health", "score": p7, "max": 10, "status": p7_st, "detail": p7_txt})

    # --- Guardrails ---
    guard_reasons: List[str] = []
    blocked_buy = False
    is_uptrend = bool(
        (e20 is not None and e50 is not None and e20 > e50 and price >= e50 - 0.35 * atr)
        or (bull_htf == n_htf and e20 is not None and price > e20)
    )
    has_bull_trigger = (is_green or pattern_pts >= 9)

    if overextended:
        guard_reasons.append("Harga overextended di atas EMA20")
        blocked_buy = True
    if rsi_val > cfg["max_rsi"]:
        guard_reasons.append(f"RSI overbought ({rsi_val:.1f})")
        blocked_buy = True
    if not has_bull_trigger:
        guard_reasons.append("Candle belum konfirmasi bullish")
        blocked_buy = True
    if cfg.get("require_uptrend") and not is_uptrend:
        guard_reasons.append("Struktur EMA belum uptrend (anti falling knife)")
        blocked_buy = True
    if cfg["require_htf_non_bearish"] and bear_htf > 0:
        guard_reasons.append("Mode Conservative menunggu HTF tidak bearish")
        blocked_buy = True

    if not blocked_buy and total_score >= cfg["strong_buy"]:
        verdict, verdict_code = "STRONG BUY", "strong_buy"
        verdict_hint = "Konfluensi tinggi + trend selaras. Siap eksekusi Buy Entry sesuai manajemen risiko."
    elif not blocked_buy and total_score >= cfg["buy_entry"]:
        verdict, verdict_code = "BUY ENTRY", "buy"
        verdict_hint = "Setup Buy valid. Bisa entry market atau pasang Buy Limit di Value Zone."
    elif total_score >= cfg["watch"]:
        verdict, verdict_code = "WATCH / PULLBACK", "watch"
        verdict_hint = (
            f"Potensi menarik tapi ditahan: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Struktur mulai bullish — tunggu pullback ke EMA20/Demand atau candle konfirmasi."
        )
    else:
        verdict, verdict_code = "WAIT / NO BUY", "wait"
        verdict_hint = (
            f"Jangan Buy dulu: {'; '.join(guard_reasons)}."
            if guard_reasons
            else "Momentum/struktur belum mendukung Buy Entry. Sabar tunggu konfirmasi."
        )

    # --- Trade Plan (Fixed Structural Limit Zone & Structural SL — never drags up with live price) ---
    is_live = (idx == len(candles) - 1)
    ref_idx = max(0, idx - 1) if is_live else idx
    atr_s = ind["atr14"][ref_idx] or atr
    e20_s = ind["ema20"][ref_idx]
    e50_s = ind["ema50"][ref_idx]
    vwap_s = ind["vwap"][ref_idx]

    nfvg_c = smc["nearest_fvg"]
    if nfvg_c:
        limit_low = nfvg_c["bottom"]
        limit_high = nfvg_c["top"]
        zone_start = nfvg_c["time"]
    else:
        closed_anchors = [
            lvl for lvl in [e20_s, vwap_s, nearest_support]
            if lvl is not None and lvl <= candles[ref_idx]["high"] + 0.5 * atr_s
        ]
        if closed_anchors:
            limit_high = max(closed_anchors) + 0.12 * atr_s
            limit_low = min(closed_anchors) - 0.15 * atr_s
            if limit_high - limit_low > 1.35 * atr_s:
                limit_low = limit_high - 0.90 * atr_s
        else:
            ref_base = e50_s or nearest_support
            limit_low = ref_base - 0.15 * atr_s
            limit_high = ref_base + 0.35 * atr_s
        zone_start = candles[max(0, ref_idx - 28)]["time"]
    if limit_high - limit_low < 0.15 * atr_s:
        limit_low -= 0.10 * atr_s
        limit_high += 0.10 * atr_s
    limit_mid = (limit_low + limit_high) / 2.0

    recent_low = min(candles[j]["low"] for j in range(max(0, ref_idx - 20), ref_idx + 1))
    limit_low, limit_high, limit_mid = _enforce_buy_limit_below_price(price, limit_low, limit_high, recent_low, atr_s)
    inval_low = min(nearest_support, limit_low)
    if recent_low < inval_low and (limit_mid - recent_low) <= 2.4 * atr_s:
        inval_low = recent_low
    is_triggered = verdict_code in ("buy", "strong_buy")
    sl_price, entry_ref, risk_dist, tp_price = _anchor_structural_sl(
        price=price,
        limit_low=limit_low,
        limit_mid=limit_mid,
        inval_low=inval_low,
        atr_s=atr_s,
        sl_buf=0.45 * atr_s,
        min_poi_dist=1.40 * atr_s,
        max_poi_dist=2.80 * atr_s,
        min_gap_below_zone=0.20 * atr_s,
        fallback_low=recent_low,
        is_triggered=is_triggered,
        tp_r=cfg["tp_r"],
    )

    dec = sym_meta["decimals"]
    pip_size = sym_meta["pip_size"]

    def _dist_obj(target: float, ref: float) -> Dict[str, Any]:
        diff = abs(target - ref)
        pct = (diff / ref) * 100.0 if ref > 0 else 0.0
        pips = diff / pip_size
        return {"price": round(target, dec), "diff_usd": round(diff, dec), "pct": round(pct, 2), "pips": round(pips, 1)}

    tp_obj = {**_dist_obj(tp_price, entry_ref), "rr": "1:2"}
    trade_plan = {
        "entry_market": round(price, dec),
        "entry_ref": round(entry_ref, dec),
        "tp_ref": "TRIGGERED ENTRY" if is_triggered else "ENTRY ZONE",
        "limit_zone_low": round(limit_low, dec),
        "limit_zone_high": round(limit_high, dec),
        "limit_entry_mid": round(limit_mid, dec),
        "limit_zone_start": zone_start,
        "sl": _dist_obj(sl_price, entry_ref),
        "sl_style": cfg.get("sl_style", "STRUCTURAL SL"),
        "sl_atr_mult": round(risk_dist / max(atr_s, 1e-9), 2),
        "tp": tp_obj,
        "tp1": tp_obj,
        "atr": round(atr, dec),
        "nearest_support": round(nearest_support, dec),
        "nearest_resistance": round(nearest_resistance, dec),
        "risk_to_resistance_rr": round(max(0.0, (nearest_resistance - entry_ref) / risk_dist), 2),
    }

    indicators_snapshot = {
        "ema20": round(e20, dec) if e20 is not None else None,
        "ema50": round(e50, dec) if e50 is not None else None,
        "ema200": round(e200, dec) if e200 is not None else None,
        "vwap": round(vwap, dec),
        "rsi14": round(rsi_val, 1),
        "stoch_k": round(sk, 1) if sk is not None else None,
        "stoch_d": round(sd, 1) if sd is not None else None,
        "macd": round(macd_v, 3) if macd_v is not None else None,
        "macd_sig": round(macd_s, 3) if macd_s is not None else None,
        "macd_hist": round(hist, 3) if hist is not None else None,
        "atr14": round(atr, dec),
        "adx14": round(adx_val, 1),
        "bb_pct": round(bb_pct * 100.0, 1) if bb_pct is not None else None,
        "vol_ratio": round(vol_ratio, 2),
        "bull_div": bull_div,
        "pattern": pattern_name,
    }

    smc_summary = {
        "bos_bull": smc["bos_bull"],
        "bos_level": round(smc["bos_level"], dec) if smc["bos_level"] is not None else None,
        "ssl_sweep": smc["ssl_sweep"],
        "ssl_level": round(smc["ssl_level"], dec) if smc["ssl_level"] is not None else None,
        "fvg_tapped": smc["fvg_tapped"],
        "ob_tapped": smc["ob_tapped"],
        "in_discount": smc["in_discount"],
        "in_ote": smc["in_ote"],
        "pos_pct": round(smc["pos_pct"], 1),
        "equilibrium": round(smc["equilibrium"], dec),
        "ote_bot": round(smc["ote_bot"], dec),
        "ote_top": round(smc["ote_top"], dec),
        "bsl_target": round(smc["bsl_target"], dec),
        "fvgs": [
            {
                "time": f["time"],
                "bottom": round(f["bottom"], dec),
                "top": round(f["top"], dec),
                "mid": round(f["mid"], dec),
                "fresh": f["fresh"],
                "tapped_now": f["tapped_now"],
            }
            for f in smc["active_fvgs"]
        ],
        "obs": [
            {
                "time": o["time"],
                "low": round(o["low"], dec),
                "high": round(o["high"], dec),
                "tapped_now": o["tapped_now"],
            }
            for o in smc["active_obs"]
        ],
    }

    return {
        "score": int(total_score),
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": verdict_hint,
        "guard_reasons": guard_reasons,
        "checklist": checklist,
        "trade_plan": trade_plan,
        "indicators": indicators_snapshot,
        "smc": smc_summary,
    }


# ---------------------------------------------------------------------------
# Causal Historical Signal Scanner (Win Rate, Total Trade, Net R, Profit Factor)
# ---------------------------------------------------------------------------

def scan_historical_signals(
    symbol: str,
    tf: str,
    candles: List[Dict[str, Any]],
    ind: Dict[str, Any],
    htf_datasets: List[Tuple[List[Dict[str, Any]], Dict[str, Any]]],
    mode: str = "smc_fvg",
    lookback_bars: int = 360,
) -> Dict[str, Any]:
    cfg = MODE_CONFIG.get(mode, MODE_CONFIG["smc_fvg"])
    tp1_r = cfg["tp1_r"]
    tp2_r = cfg["tp2_r"]
    tp3_r = cfg["tp3_r"]
    w1, w2, w3 = cfg.get("tp_w", (0.5, 0.25, 0.25))

    n = len(candles)
    start_i = max(65, n - lookback_bars)
    end_i = n - 2  # Closed candles only
    cooldown_map = {"scalping": 6, "sniper_tight": 7, "smc_fvg": 8}
    cooldown_bars = cooldown_map.get(mode, 10)
    last_signal_i = -999

    signals: List[Dict[str, Any]] = []
    gross_win_r = 0.0
    gross_loss_r = 0.0
    tp2_hits = 0
    tp3_hits = 0
    max_r_list: List[float] = []

    for i in range(start_i, end_i + 1):
        if i - last_signal_i < cooldown_bars:
            continue
        bar_close_time = candles[i]["close_time"]
        htf_biases: List[str] = []
        for h_candles, h_ind in htf_datasets:
            hi = _find_causal_tf_index(h_candles, bar_close_time)
            if hi is not None and hi >= 55:
                htf_biases.append(summarize_tf_bias(h_candles, h_ind, hi)["bias"])
        if not htf_biases:
            e200 = ind["ema200"][i]
            htf_biases = ["BULLISH" if (e200 and candles[i]["close"] > e200) else "NEUTRAL"]

        ev = evaluate_buy_signal(symbol, tf, candles, ind, i, htf_biases, mode=mode)
        if ev["verdict_code"] in ("buy", "strong_buy"):
            last_signal_i = i
            tp = ev["trade_plan"]
            entry = tp["entry_market"]
            sl = tp["sl"]["price"]
            tp1 = tp["tp1"]["price"]
            tp2 = tp["tp2"]["price"]
            tp3 = tp["tp3"]["price"]

            outcome = "OPEN"
            hit_tp1 = False
            hit_tp2 = False
            hit_tp3 = False
            stopped = False
            max_r = 0.0
            risk = max(entry - sl, 1e-9)

            # Conservative bar-by-bar forward simulation (SL checked before TP on same candle)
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
                    active_sl = entry  # Move remaining runner SL to Breakeven after TP1!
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

            # Realized R under conservative scale-out (50% TP1, 25% TP2, 25% TP3 + BE after TP1)
            realized_r = 0.0
            if hit_tp3:
                realized_r = w1 * tp1_r + w2 * tp2_r + w3 * tp3_r
                tp3_hits += 1
                tp2_hits += 1
                gross_win_r += realized_r
            elif hit_tp2:
                realized_r = w1 * tp1_r + w2 * tp2_r
                tp2_hits += 1
                gross_win_r += realized_r
            elif hit_tp1:
                realized_r = w1 * tp1_r
                gross_win_r += realized_r
            elif stopped:
                realized_r = -1.0
                gross_loss_r += 1.0

            max_r_list.append(max_r)
            signals.append({
                "index": i,
                "time": candles[i]["time"],
                "verdict": ev["verdict"],
                "verdict_code": ev["verdict_code"],
                "score": ev["score"],
                "entry": entry,
                "sl": sl,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "pattern": ev["indicators"]["pattern"],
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
    if gross_loss_r > 0:
        profit_factor: Any = round(gross_win_r / gross_loss_r, 2)
    elif gross_win_r > 0:
        profit_factor = 99.0  # All wins (displayed as ∞ in UI)
    else:
        profit_factor = None

    avg_max_r = round(sum(max_r_list) / len(max_r_list), 2) if max_r_list else None
    best_r = round(max(max_r_list), 2) if max_r_list else None

    return {
        "signals": list(reversed(signals[-30:])),  # newest first for table
        "chart_markers": signals[-35:],           # chronological for chart markers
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
            "avg_max_r": avg_max_r,
            "best_r": best_r,
            "window_bars": max(0, end_i - start_i + 1),
        },
    }


# ---------------------------------------------------------------------------
# Market Session Context (WIB UTC+7 & UTC)
# ---------------------------------------------------------------------------

def get_market_sessions() -> Dict[str, Any]:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    wib_tz = datetime.timezone(datetime.timedelta(hours=7))
    now_wib = now_utc.astimezone(wib_tz)
    h_utc = now_utc.hour + now_utc.minute / 60.0

    sessions = [
        {"name": "Sydney", "active": (h_utc >= 22.0 or h_utc < 7.0), "wib_hours": "05:00 - 14:00 WIB"},
        {"name": "Tokyo (Asia)", "active": (0.0 <= h_utc < 9.0), "wib_hours": "07:00 - 16:00 WIB"},
        {"name": "London", "active": (7.0 <= h_utc < 16.0), "wib_hours": "14:00 - 23:00 WIB"},
        {"name": "New York", "active": (12.0 <= h_utc < 21.0), "wib_hours": "19:00 - 04:00 WIB"},
    ]
    active_names = [s["name"] for s in sessions if s["active"]]
    is_overlap = (12.0 <= h_utc < 16.0)
    is_weekend = now_utc.weekday() >= 5

    if is_overlap and not is_weekend:
        note = "London–NY Overlap (Prime Killzone SMC/FVG XAUUSD & BTC)"
        quality = "prime"
    elif "London" in active_names or "New York" in active_names:
        note = "Active Institutional Killzone (Good Liquidity)"
        quality = "good"
    else:
        note = "Asia / Quiet Session (BTC 24/7 aktif, XAUUSD cenderung membentuk Asia Range)"
        quality = "calm"

    if is_weekend:
        note = "Weekend: BTC aktif 24/7, pasar Forex/Gold Spot libur"
        quality = "weekend"

    return {
        "utc_time": now_utc.strftime("%H:%M:%S UTC"),
        "wib_time": now_wib.strftime("%H:%M:%S WIB"),
        "wib_date": now_wib.strftime("%d %b %Y"),
        "active_sessions": active_names,
        "is_overlap": is_overlap and not is_weekend,
        "is_weekend": is_weekend,
        "quality": quality,
        "note": note,
        "sessions": sessions,
    }


# ---------------------------------------------------------------------------
# High-Level Orchestrators for API Endpoints
# ---------------------------------------------------------------------------

def _get_htf_list(tf: str) -> List[str]:
    if tf == "1m":
        return ["5m", "15m"]
    if tf == "5m":
        return ["15m", "1h"]
    if tf == "15m":
        return ["1h", "4h"]
    if tf == "30m":
        return ["1h", "4h"]
    if tf == "1h":
        return ["4h", "1d"]
    return ["1d"]


def _invert_bias(bias: str) -> str:
    if bias == "BULLISH":
        return "BEARISH"
    if bias == "BEARISH":
        return "BULLISH"
    return "NEUTRAL"


def _verdict_rank(code: str) -> int:
    if code in ("strong_buy", "strong_sell"):
        return 3
    if code in ("buy", "sell"):
        return 2
    if code in ("watch", "watch_sell"):
        return 1
    return 0


def _real_ind_snapshot(
    symbol: str, candles: List[Dict[str, Any]], ind: Dict[str, Any], idx: int
) -> Dict[str, Any]:
    dec = SYMBOLS[symbol]["decimals"]
    e9 = ind["ema9"][idx]
    e20 = ind["ema20"][idx]
    e50 = ind["ema50"][idx]
    e200 = ind["ema200"][idx]
    rsi = ind["rsi14"][idx]
    sk = ind["stoch_k"][idx]
    sd = ind["stoch_d"][idx]
    mv = ind["macd"][idx]
    ms = ind["macd_sig"][idx]
    mh = ind["macd_hist"][idx]
    atr = ind["atr14"][idx] or (candles[idx]["close"] * 0.002)
    adx = ind["adx14"][idx]
    bbp = ind["bb_pct"][idx]
    vol_sma = ind["vol_sma20"][idx]
    vr = (candles[idx]["volume"] / vol_sma) if (vol_sma and vol_sma > 0) else 1.0
    return {
        "ema9": round(e9, dec) if e9 is not None else None,
        "ema20": round(e20, dec) if e20 is not None else None,
        "ema50": round(e50, dec) if e50 is not None else None,
        "ema200": round(e200, dec) if e200 is not None else None,
        "vwap": round(ind["vwap"][idx], dec),
        "rsi14": round(rsi, 1) if rsi is not None else 50.0,
        "stoch_k": round(sk, 1) if sk is not None else None,
        "stoch_d": round(sd, 1) if sd is not None else None,
        "macd": round(mv, 3) if mv is not None else None,
        "macd_sig": round(ms, 3) if ms is not None else None,
        "macd_hist": round(mh, 3) if mh is not None else None,
        "atr14": round(atr, dec),
        "adx14": round(adx, 1) if adx is not None else None,
        "bb_pct": round(bbp * 100.0, 1) if bbp is not None else None,
        "vol_ratio": round(vr, 2),
        "bull_div": False,
        "pattern": "",
    }


def _tag_buy_eval(ev: Dict[str, Any]) -> Dict[str, Any]:
    ev["direction"] = "BUY"
    ev["trade_plan"]["direction"] = "BUY"
    if "smc" in ev and ev["smc"] is not None:
        ev["smc"]["side"] = "BUY"
    if "fibox_v2" in ev and ev["fibox_v2"] is not None:
        ev["fibox_v2"]["direction"] = "BUY"
    return ev


def _evaluate_directional_bar(
    symbol: str,
    tf: str,
    mode: str,
    direction: str,
    idx: int,
    tf_candles: Dict[str, List[Dict[str, Any]]],
    tf_inds: Dict[str, Dict[str, Any]],
    tf_candles_m: Optional[Dict[str, List[Dict[str, Any]]]],
    tf_inds_m: Optional[Dict[str, Dict[str, Any]]],
    m_pivot: float,
    htf_biases: List[str],
) -> Dict[str, Any]:
    active_candles = tf_candles[tf]
    active_ind = tf_inds[tf]
    sym_meta = SYMBOLS[symbol]

    buy_ev = None
    sell_ev = None

    if direction in ("both", "buy"):
        if mode == "fibox_v2":
            buy_ev = fibox_v2.evaluate_fibox_v2_bar(
                symbol, sym_meta, tf_candles, tf_inds, tf, idx, get_gold_killzone
            )
        else:
            buy_ev = evaluate_buy_signal(symbol, tf, active_candles, active_ind, idx, htf_biases, mode=mode)
        _tag_buy_eval(buy_ev)

    if direction in ("both", "sell") and tf_candles_m is not None and tf_inds_m is not None:
        if mode == "fibox_v2":
            raw_sell = fibox_v2.evaluate_fibox_v2_bar(
                symbol, sym_meta, tf_candles_m, tf_inds_m, tf, idx, get_gold_killzone
            )
        else:
            htf_biases_m = [_invert_bias(b) for b in htf_biases]
            raw_sell = evaluate_buy_signal(
                symbol, tf, tf_candles_m[tf], tf_inds_m[tf], idx, htf_biases_m, mode=mode
            )
        real_snap = _real_ind_snapshot(symbol, active_candles, active_ind, idx)
        sell_ev = sell_mirror.unmirror_sell_eval(
            raw_sell, m_pivot, active_candles[idx]["close"], real_snap, sym_meta
        )

    if buy_ev is not None and sell_ev is None:
        return buy_ev
    if sell_ev is not None and buy_ev is None:
        return sell_ev

    assert buy_ev is not None and sell_ev is not None
    b_trig = buy_ev["verdict_code"] in ("buy", "strong_buy")
    s_trig = sell_ev["verdict_code"] in ("sell", "strong_sell")

    if s_trig and not b_trig:
        chosen, alt = sell_ev, buy_ev
    elif b_trig and not s_trig:
        chosen, alt = buy_ev, sell_ev
    elif b_trig and s_trig:
        b_key = (_verdict_rank(buy_ev["verdict_code"]), buy_ev["score"])
        s_key = (_verdict_rank(sell_ev["verdict_code"]), sell_ev["score"])
        chosen, alt = (sell_ev, buy_ev) if s_key > b_key else (buy_ev, sell_ev)
    else:
        # Neither side is triggered yet (WATCH / WAIT): follow CLOSED-BAR trend regime
        # so ALL mode NEVER flip-flops randomly to counter-trend BUY during a bearish dump!
        regime = "NEUTRAL"
        if mode == "fibox_v2" and buy_ev.get("fibox_v2"):
            h1c = buy_ev["fibox_v2"]["h1_condition"]
            if h1c == "BEARISH":
                regime = "SELL"
            elif h1c == "BULLISH":
                regime = "BUY"
        else:
            ref_i = max(0, idx - 1) if (idx == len(active_candles) - 1) else idx
            c_ref = active_candles[ref_i]["close"]
            e9_r = active_ind["ema9"][ref_i]
            e21_r = active_ind["ema21"][ref_i]
            e21_p = active_ind["ema21"][max(0, ref_i - 2)]
            e20_r = active_ind["ema20"][ref_i]
            e50_r = active_ind["ema50"][ref_i]
            vw_r = active_ind["vwap"][ref_i]
            bias = 0
            if e9_r is not None and e21_r is not None:
                bias += 2 if e9_r > e21_r else -2
            if e21_r is not None and e21_p is not None:
                bias += 1 if e21_r > e21_p else (-1 if e21_r < e21_p else 0)
            if e50_r is not None:
                bias += 2 if c_ref > e50_r else -2
            if e20_r is not None and e50_r is not None:
                bias += 1 if e20_r > e50_r else -1
            if vw_r is not None:
                bias += 1 if c_ref > vw_r else -1
            if bias <= -2:
                regime = "SELL"
            elif bias >= 2:
                regime = "BUY"

        if regime == "SELL":
            chosen, alt = sell_ev, buy_ev
        elif regime == "BUY":
            chosen, alt = buy_ev, sell_ev
        else:
            b_key = (_verdict_rank(buy_ev["verdict_code"]), buy_ev["score"])
            s_key = (_verdict_rank(sell_ev["verdict_code"]), sell_ev["score"])
            chosen, alt = (sell_ev, buy_ev) if s_key > b_key else (buy_ev, sell_ev)

    chosen["alt_signal"] = {
        "direction": alt["direction"],
        "verdict": alt["verdict"],
        "verdict_code": alt["verdict_code"],
        "score": alt["score"],
    }
    return chosen


def scan_directional_history(
    symbol: str,
    tf: str,
    mode: str,
    direction: str,
    tf_candles: Dict[str, List[Dict[str, Any]]],
    tf_inds: Dict[str, Dict[str, Any]],
    tf_candles_m: Optional[Dict[str, List[Dict[str, Any]]]],
    tf_inds_m: Optional[Dict[str, Dict[str, Any]]],
    m_pivot: float,
    htf_keys: List[str],
    lookback_bars: int = 360,
) -> Dict[str, Any]:
    cfg = MODE_CONFIG.get(mode, MODE_CONFIG["smc_fvg"])
    tp_r = cfg.get("tp_r", 2.0)
    sym_meta = SYMBOLS[symbol]
    pip_size = sym_meta["pip_size"]
    pip_unit = sym_meta["pip_unit"]

    candles = tf_candles[tf]
    ind = tf_inds[tf]
    n = len(candles)
    lb = 340 if mode == "fibox_v2" else lookback_bars
    start_i = max(65, n - lb)

    if mode == "fibox_v2":
        m5_candles = tf_candles["5m"]
        m5_min_time = m5_candles[25]["close_time"] if len(m5_candles) > 25 else 0
        while start_i < n - 2 and candles[start_i]["close_time"] < m5_min_time:
            start_i += 1
        cooldown_bars = 8 if tf in ("1m", "5m") else 6
    else:
        cooldown_bars = {"scalping": 6, "sniper_tight": 7, "smc_fvg": 8}.get(mode, 10)

    end_i = n - 2
    blocked_until_i = -1
    htf_datasets = [(tf_candles[hk], tf_inds[hk]) for hk in htf_keys if hk != tf]

    signals: List[Dict[str, Any]] = []
    active_trade_full: Optional[Dict[str, Any]] = None
    gross_win_r = 0.0
    gross_loss_r = 0.0
    total_tp_pips = 0.0
    total_sl_pips = 0.0
    max_r_list: List[float] = []

    side_split: Dict[str, Dict[str, Any]] = {
        "BUY": {"total": 0, "wins": 0, "losses": 0, "open": 0, "net_r": 0.0, "tp_pips": 0.0, "sl_pips": 0.0, "net_pips": 0.0},
        "SELL": {"total": 0, "wins": 0, "losses": 0, "open": 0, "net_r": 0.0, "tp_pips": 0.0, "sl_pips": 0.0, "net_pips": 0.0},
    }
    model_split: Dict[str, Dict[str, Any]] = {
        "CONTINUATION": {"total": 0, "wins": 0, "losses": 0, "open": 0, "net_r": 0.0},
        "REVERSAL": {"total": 0, "wins": 0, "losses": 0, "open": 0, "net_r": 0.0},
    }

    for i in range(start_i, end_i + 1):
        # Single Active Position Rule: never generate a new entry while a triggered trade is still running!
        if i <= blocked_until_i:
            continue
        bar_close_time = candles[i]["close_time"]
        htf_biases: List[str] = []
        if mode != "fibox_v2":
            for h_candles, h_ind in htf_datasets:
                hi = _find_causal_tf_index(h_candles, bar_close_time)
                if hi is not None and hi >= 55:
                    htf_biases.append(summarize_tf_bias(h_candles, h_ind, hi)["bias"])
            if not htf_biases:
                e200 = ind["ema200"][i]
                htf_biases = ["BULLISH" if (e200 and candles[i]["close"] > e200) else "NEUTRAL"]

        ev = _evaluate_directional_bar(
            symbol, tf, mode, direction, i,
            tf_candles, tf_inds, tf_candles_m, tf_inds_m, m_pivot, htf_biases
        )
        if ev["verdict_code"] in ("buy", "strong_buy", "sell", "strong_sell"):
            sig_dir = ev["direction"]
            tp_plan = ev["trade_plan"]
            # Triggered Entry MUST come from Buy/Sell Limit Zone (limit_entry_mid), NEVER market order!
            entry = tp_plan["limit_entry_mid"]
            sl = tp_plan["sl"]["price"]
            tp_target = (tp_plan.get("tp") or tp_plan["tp1"])["price"]
            risk = max(abs(entry - sl), 1e-9)
            dec = sym_meta["decimals"]
            # Ensure exact 1:2.0 from Limit Zone entry
            tp_target = round((entry + tp_r * risk) if sig_dir == "BUY" else (entry - tp_r * risk), dec)

            # Wait up to 20 bars after closed signal bar for price to pull back & FILL Limit Zone!
            fill_idx: Optional[int] = None
            max_wait_end = min(n, i + 21)
            for f in range(i + 1, max_wait_end):
                f_lo, f_hi, f_op = candles[f]["low"], candles[f]["high"], candles[f]["open"]
                if sig_dir == "BUY":
                    if f_op <= entry and f_op > sl:
                        fill_idx = f
                        break
                    if f_hi >= tp_target or f_lo <= sl:
                        if f_lo <= entry and f_op > sl:
                            fill_idx = f
                        break
                    if f_lo <= entry:
                        fill_idx = f
                        break
                else:
                    if f_op >= entry and f_op < sl:
                        fill_idx = f
                        break
                    if f_lo <= tp_target or f_hi >= sl:
                        if f_hi >= entry and f_op < sl:
                            fill_idx = f
                        break
                    if f_hi >= entry:
                        fill_idx = f
                        break

            # If price never pulled back into Buy/Sell Limit Zone, limit order was NOT triggered
            if fill_idx is None:
                continue

            outcome = "OPEN"
            hit_tp = False
            stopped = False
            max_r = 0.0
            close_idx: Optional[int] = None

            for j in range(fill_idx, n):
                lo = candles[j]["low"]
                hi = candles[j]["high"]
                if sig_dir == "BUY":
                    bar_r = (hi - entry) / risk
                    if bar_r > max_r:
                        max_r = bar_r
                    if lo <= sl:
                        outcome = "SL"
                        stopped = True
                        close_idx = j
                        break
                    if j > fill_idx and hi >= tp_target:
                        hit_tp = True
                        outcome = "TP"
                        close_idx = j
                        break
                else:
                    bar_r = (entry - lo) / risk
                    if bar_r > max_r:
                        max_r = bar_r
                    if hi >= sl:
                        outcome = "SL"
                        stopped = True
                        close_idx = j
                        break
                    if j > fill_idx and lo <= tp_target:
                        hit_tp = True
                        outcome = "TP"
                        close_idx = j
                        break

            # Lock out overlapping signals until this filled Limit position closes (TP 1:2 or SL)!
            if close_idx is not None:
                blocked_until_i = max(close_idx, fill_idx + cooldown_bars - 1)
            else:
                blocked_until_i = n

            sl_pips = round(abs(entry - sl) / pip_size, 1)
            tp_pips = round(abs(tp_target - entry) / pip_size, 1)
            realized_r = 0.0
            realized_pips = 0.0
            if hit_tp:
                realized_r = tp_r  # Pure +2.00R (no partial TP!)
                realized_pips = tp_pips
                gross_win_r += realized_r
                total_tp_pips = round(total_tp_pips + tp_pips, 1)
            elif stopped:
                realized_r = -1.0  # Pure -1.00R
                realized_pips = -sl_pips
                gross_loss_r += 1.0
                total_sl_pips = round(total_sl_pips + sl_pips, 1)

            sp = side_split[sig_dir]
            sp["total"] += 1
            if hit_tp:
                sp["wins"] += 1
                sp["tp_pips"] = round(sp["tp_pips"] + tp_pips, 1)
            elif stopped:
                sp["losses"] += 1
                sp["sl_pips"] = round(sp["sl_pips"] + sl_pips, 1)
            else:
                sp["open"] += 1
            sp["net_r"] = round(sp["net_r"] + realized_r, 2)
            sp["net_pips"] = round(sp["tp_pips"] - sp["sl_pips"], 1)

            verdict_lbl = ev["verdict"]
            pat_lbl = ev["indicators"].get("pattern", "")
            model_name = None
            if mode == "fibox_v2" and ev.get("fibox_v2"):
                model_name = ev["fibox_v2"]["model"]
                verdict_lbl = f"{'CONT' if model_name == 'CONTINUATION' else 'REV'} {sig_dir}"
                pat_lbl = f"[{model_name[:4]}] {ev['checklist'][2]['detail'].replace('LULUS — ', '')[:36]}"
                if model_name in model_split:
                    ms = model_split[model_name]
                    ms["total"] += 1
                    if hit_tp:
                        ms["wins"] += 1
                    elif stopped:
                        ms["losses"] += 1
                    else:
                        ms["open"] += 1
                    ms["net_r"] = round(ms["net_r"] + realized_r, 2)

            live_px = candles[-1]["close"]
            flt_pips = round((((live_px - entry) if sig_dir == "BUY" else (entry - live_px)) / pip_size), 1)
            max_r_list.append(max_r)
            sig_record = {
                "index": fill_idx,
                "signal_index": i,
                "time": candles[fill_idx]["time"],
                "signal_time": candles[i]["time"],
                "direction": sig_dir,
                "verdict": verdict_lbl,
                "verdict_code": ev["verdict_code"],
                "model": model_name,
                "score": ev["score"],
                "entry": entry,
                "entry_type": "LIMIT",
                "sl": sl,
                "tp": tp_target,
                "tp1": tp_target,
                "sl_pips": sl_pips,
                "tp_pips": tp_pips,
                "realized_pips": round(realized_pips, 1),
                "floating_pips": flt_pips if close_idx is None else 0.0,
                "pattern": pat_lbl,
                "rsi": ev["indicators"]["rsi14"],
                "outcome": outcome,
                "max_r": round(max_r, 2),
                "realized_r": round(realized_r, 2),
                "hit_tp": hit_tp,
                "hit_tp1": hit_tp,
                "stopped": stopped,
            }
            signals.append(sig_record)

            if close_idx is None:
                flt_r = ((live_px - entry) / risk) if sig_dir == "BUY" else ((entry - live_px) / risk)
                active_trade_full = {
                    "record": sig_record,
                    "eval": ev,
                    "floating_r": round(flt_r, 2),
                    "floating_pips": flt_pips,
                    "live_price": live_px,
                    "outcome": outcome,
                    "max_r": round(max_r, 2),
                }

    total = len(signals)
    wins = sum(1 for s in signals if s["hit_tp"])
    losses = sum(1 for s in signals if s["outcome"] == "SL")
    open_cnt = sum(1 for s in signals if s["outcome"] == "OPEN")
    decided = wins + losses
    win_rate = round((wins / decided) * 100.0, 1) if decided > 0 else None
    net_r = round(gross_win_r - gross_loss_r, 2)
    net_pips = round(total_tp_pips - total_sl_pips, 1)
    profit_factor: Any = (
        round(total_tp_pips / total_sl_pips, 2)
        if total_sl_pips > 0
        else (99.0 if total_tp_pips > 0 else None)
    )

    for skey in ("BUY", "SELL"):
        dm = side_split[skey]["wins"] + side_split[skey]["losses"]
        side_split[skey]["win_rate"] = round((side_split[skey]["wins"] / dm) * 100.0, 1) if dm > 0 else None

    stats: Dict[str, Any] = {
        "total_trades": total,
        "closed_trades": decided,
        "total": total,
        "hit_tp": wins,
        "hit_tp1": wins,
        "stopped": losses,
        "open": open_cnt,
        "win_rate_tp1": win_rate,
        "net_r": net_r,
        "total_tp_pips": total_tp_pips,
        "total_sl_pips": total_sl_pips,
        "net_pips": net_pips,
        "pip_unit": pip_unit,
        "profit_factor": profit_factor,
        "avg_max_r": round(sum(max_r_list) / len(max_r_list), 2) if max_r_list else None,
        "best_r": round(max(max_r_list), 2) if max_r_list else None,
        "window_bars": max(0, end_i - start_i + 1),
        "side_split": side_split,
        "tp_r": tp_r,
    }

    if mode == "fibox_v2":
        for mkey in ("CONTINUATION", "REVERSAL"):
            dm = model_split[mkey]["wins"] + model_split[mkey]["losses"]
            model_split[mkey]["win_rate"] = round((model_split[mkey]["wins"] / dm) * 100.0, 1) if dm > 0 else None
        h1_now = fibox_v2.analyze_h1_map(tf_candles["1h"], tf_inds["1h"], len(tf_candles["1h"]) - 1, candles[-1]["close"])
        stats["model_split"] = model_split
        stats["false_breakout_rate"] = h1_now["false_breakout_rate"]

    return {
        "signals": list(reversed(signals[-60:])),
        "chart_markers": signals[-60:],
        "stats": stats,
        "_active_trade_full": active_trade_full,
    }


def _lock_live_signal_to_active_trade(
    live_eval: Dict[str, Any],
    active_full: Dict[str, Any],
    sym_meta: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Freeze Entry, Limit Zone, Fixed SL, and Fixed 1:2 TP to the currently running triggered trade
    so the dashboard NEVER moves SL/TP or re-generates overlapping signals until exit!
    """
    rec = active_full["record"]
    orig_ev = active_full["eval"]
    sig_dir = rec["direction"]
    dec = sym_meta["decimals"]
    pip_unit = sym_meta["pip_unit"]
    flt_r = active_full["floating_r"]
    flt_pips = active_full.get("floating_pips", 0.0)

    verdict = f"ACTIVE {sig_dir}"
    verdict_code = "active_sell" if sig_dir == "SELL" else "active_buy"

    # Format trigger time in WIB (UTC+7)
    wib_dt = datetime.datetime.fromtimestamp(rec["time"] + 7 * 3600, tz=datetime.timezone.utc)
    trig_wib = wib_dt.strftime("%d %b %H:%M WIB")
    flt_sign = "+" if flt_pips >= 0 else ""

    verdict_hint = (
        f"🔒 Limit {sig_dir} tertrigger sejak {trig_wib} @ ${rec['entry']:,.{dec}f} "
        f"(Floating {flt_sign}{flt_pips:.1f} {pip_unit}) — SL terkunci di ${rec['sl']:,.{dec}f}, "
        f"TP (1:2) di ${rec['tp']:,.{dec}f}. Tidak generate signal baru sampai kena TP atau SL."
    )

    locked_tp = dict(orig_ev["trade_plan"])
    locked_tp["entry_market"] = rec["entry"]
    locked_tp["entry_ref"] = rec["entry"]
    locked_tp["tp_ref"] = "LIMIT ZONE"
    locked_tp["locked"] = True
    locked_tp["triggered_at"] = rec["time"]
    locked_tp["triggered_wib"] = trig_wib

    out = {
        "direction": sig_dir,
        "locked_active": True,
        "score": rec["score"],
        "verdict": verdict,
        "verdict_code": verdict_code,
        "verdict_hint": verdict_hint,
        "guard_reasons": [],
        "checklist": orig_ev["checklist"],
        "trade_plan": locked_tp,
        # Keep live indicators for real-time OHLC/RSI header, while preserving triggered pattern name
        "indicators": {
            **live_eval["indicators"],
            "pattern": rec["pattern"],
        },
        "smc": orig_ev.get("smc"),
        "active_trade": {
            "time": rec["time"],
            "time_wib": trig_wib,
            "direction": sig_dir,
            "orig_verdict": rec["verdict"],
            "score": rec["score"],
            "entry": rec["entry"],
            "sl": rec["sl"],
            "tp": rec["tp"],
            "outcome": active_full["outcome"],
            "floating_r": flt_r,
            "floating_pips": flt_pips,
            "pip_unit": pip_unit,
            "max_r": active_full["max_r"],
            "live_price": round(active_full["live_price"], dec),
        },
    }
    if orig_ev.get("fibox_v2"):
        out["fibox_v2"] = orig_ev["fibox_v2"]
    return out


def analyze_symbol(
    symbol: str,
    tf: str = "15m",
    mode: str = "smc_fvg",
    include_chart: bool = False,
    direction: str = "both",
) -> Dict[str, Any]:
    if symbol not in SYMBOLS:
        raise ValueError(f"Unknown symbol: {symbol}")
    if tf not in TIMEFRAMES:
        tf = "15m"
    if mode not in MODE_CONFIG:
        mode = "smc_fvg"
    if direction not in ("both", "buy", "sell"):
        direction = "both"

    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
        tf_futures = {t: pool.submit(fetch_klines, symbol, t, 500) for t in ALL_FETCH_TFS}
        ticker_fut = pool.submit(fetch_ticker_24h, symbol)
        sq_fut = pool.submit(fetch_swissquote_xau) if symbol == "XAUUSD" else None

        tf_candles = {t: fut.result() for t, fut in tf_futures.items()}
        ticker = dict(ticker_fut.result())
        spot_ref = sq_fut.result() if sq_fut else None

    # Spot-align XAUUSD OHLC & ticker to live Forex Spot (matches IC Markets XAUUSD within ~1-2 pips
    # instead of PAXG/Perp/Futures basis gap). Cache per-provider basis for 15m so SL/Limit Zone never wiggle!
    if symbol == "XAUUSD" and spot_ref and spot_ref.get("mid"):
        spot_mid = float(spot_ref["mid"])
        prov_basis: Dict[str, float] = {}
        aligned_tf: Dict[str, List[Dict[str, Any]]] = {}
        for t, clist in tf_candles.items():
            prov = _cache_get(f"xau_provider:{t}", 3600.0) or "default"
            if prov not in prov_basis:
                b = _cache_get(f"xau_spot_basis:{prov}", 900.0)
                if b is None:
                    ref_c = clist[-1]["close"] if clist else ticker["last"]
                    raw_b = round(spot_mid - float(ref_c), 2)
                    b = raw_b if abs(raw_b) <= ref_c * 0.05 else 0.0
                    _cache_set(f"xau_spot_basis:{prov}", b)
                prov_basis[prov] = b
            b = prov_basis[prov]
            if abs(b) >= 0.01:
                aligned_tf[t] = [
                    {
                        **c,
                        "open": round(c["open"] + b, 2),
                        "high": round(c["high"] + b, 2),
                        "low": round(c["low"] + b, 2),
                        "close": round(c["close"] + b, 2),
                    }
                    for c in clist
                ]
            else:
                aligned_tf[t] = clist
        tf_candles = aligned_tf
        # Align 24h ticker independently to Spot mid (ticker source may differ from kline fallback source)
        t_last = float(ticker["last"])
        raw_tb = round(spot_mid - t_last, 2)
        t_basis = raw_tb if abs(raw_tb) <= t_last * 0.05 else 0.0
        if abs(t_basis) >= 0.01:
            ticker["last"] = round(t_last + t_basis, 2)
            ticker["high_24h"] = round(ticker["high_24h"] + t_basis, 2)
            ticker["low_24h"] = round(ticker["low_24h"] + t_basis, 2)

    tf_inds = {t: compute_indicators(tf_candles[t]) for t in ALL_FETCH_TFS}
    mtf_matrix = {
        t: {
            "tf": t,
            "label": TF_LABELS[t],
            **summarize_tf_bias(tf_candles[t], tf_inds[t]),
        }
        for t in ALL_FETCH_TFS
    }

    # Build exact mirrored dataset when SELL evaluation is requested
    m_pivot = 0.0
    tf_candles_m = None
    tf_inds_m = None
    if direction in ("both", "sell"):
        m_pivot = sell_mirror.compute_mirror_pivot(tf_candles)
        tf_candles_m = {t: sell_mirror.mirror_candles(tf_candles[t], m_pivot) for t in ALL_FETCH_TFS}
        tf_inds_m = {t: compute_indicators(tf_candles_m[t]) for t in ALL_FETCH_TFS}

    active_candles = tf_candles[tf]
    active_ind = tf_inds[tf]
    htf_keys = _get_htf_list(tf)
    htf_biases = [mtf_matrix[hk]["bias"] for hk in htf_keys]

    live_eval = _evaluate_directional_bar(
        symbol=symbol,
        tf=tf,
        mode=mode,
        direction=direction,
        idx=len(active_candles) - 1,
        tf_candles=tf_candles,
        tf_inds=tf_inds,
        tf_candles_m=tf_candles_m,
        tf_inds_m=tf_inds_m,
        m_pivot=m_pivot,
        htf_biases=htf_biases,
    )

    history = scan_directional_history(
        symbol=symbol,
        tf=tf,
        mode=mode,
        direction=direction,
        tf_candles=tf_candles,
        tf_inds=tf_inds,
        tf_candles_m=tf_candles_m,
        tf_inds_m=tf_inds_m,
        m_pivot=m_pivot,
        htf_keys=htf_keys,
        lookback_bars=360,
    )

    active_full = history.pop("_active_trade_full", None)
    if active_full is not None:
        live_eval = _lock_live_signal_to_active_trade(live_eval, active_full, SYMBOLS[symbol])
        history["active_trade"] = live_eval["active_trade"]
    else:
        history["active_trade"] = None

    payload: Dict[str, Any] = {
        "symbol": SYMBOLS[symbol],
        "tf": tf,
        "tf_label": TF_LABELS[tf],
        "mode": mode,
        "direction": direction,
        "ticker": ticker,
        "spot_ref": spot_ref,
        "mtf": [mtf_matrix[t] for t in ALL_FETCH_TFS],
        "signal": live_eval,
        "history": history,
        "updated_at": int(time.time()),
    }

    if include_chart:
        cut = max(0, len(active_candles) - 260)
        dec = SYMBOLS[symbol]["decimals"]

        def _series(arr: List[Optional[float]]) -> List[Dict[str, Any]]:
            res = []
            for j in range(cut, len(active_candles)):
                v = arr[j]
                if v is not None:
                    res.append({"time": active_candles[j]["time"], "value": round(v, dec)})
            return res

        chart_candles = [
            {
                "time": c["time"],
                "open": round(c["open"], dec),
                "high": round(c["high"], dec),
                "low": round(c["low"], dec),
                "close": round(c["close"], dec),
                "volume": round(c["volume"], 4),
            }
            for c in active_candles[cut:]
        ]
        rsi_series = [
            {"time": active_candles[j]["time"], "value": round(active_ind["rsi14"][j], 2)}
            for j in range(cut, len(active_candles))
            if active_ind["rsi14"][j] is not None
        ]
        macd_hist_series = [
            {"time": active_candles[j]["time"], "value": round(active_ind["macd_hist"][j], 4)}
            for j in range(cut, len(active_candles))
            if active_ind["macd_hist"][j] is not None
        ]

        payload["chart"] = {
            "candles": chart_candles,
            "ema9": _series(active_ind["ema9"]),
            "ema20": _series(active_ind["ema20"]),
            "ema50": _series(active_ind["ema50"]),
            "ema200": _series(active_ind["ema200"]),
            "vwap": [
                {"time": active_candles[j]["time"], "value": round(active_ind["vwap"][j], dec)}
                for j in range(cut, len(active_candles))
            ],
            "rsi14": rsi_series,
            "macd_hist": macd_hist_series,
        }

    return payload


def get_full_dashboard_data(
    active_symbol: str = "BTCUSD", tf: str = "15m", mode: str = "smc_fvg", direction: str = "both"
) -> Dict[str, Any]:
    if active_symbol not in SYMBOLS:
        active_symbol = "BTCUSD"
    if direction not in ("both", "buy", "sell"):
        direction = "both"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_btc = pool.submit(analyze_symbol, "BTCUSD", tf, mode, active_symbol == "BTCUSD", direction)
        f_xau = pool.submit(analyze_symbol, "XAUUSD", tf, mode, active_symbol == "XAUUSD", direction)
        btc = f_btc.result()
        xau = f_xau.result()

    return {
        "active_symbol": active_symbol,
        "tf": tf,
        "mode": mode,
        "direction": direction,
        "modes": MODE_CONFIG,
        "sessions": get_market_sessions(),
        "assets": {
            "BTCUSD": btc,
            "XAUUSD": xau,
        },
        "server_ts": int(time.time()),
    }


if __name__ == "__main__":
    t0 = time.time()
    for sym in ("BTCUSD", "XAUUSD"):
        print(f"\n=== {sym} (SMC/FVG Causal 360-bar Scan) ===")
        for tf in TIMEFRAMES:
            res = analyze_symbol(sym, tf, "smc_fvg")
            st = res["history"]["stats"]
            sig = res["signal"]
            smc = sig["smc"]
            print(
                f"  {tf:3s} | Live={sig['score']:2d} {sig['verdict']:16s} | "
                f"Trades={st['total_trades']:2d} ({st['hit_tp1']}W/{st['stopped']}L/{st['open']}O) | "
                f"WR={st['win_rate_tp1']}% | NetR={st['net_r']:+.2f}R | PF={st['profit_factor']} | "
                f"FVGs={len(smc['fvgs'])} OBs={len(smc['obs'])} BOS={smc['bos_bull']} Disc={smc['in_discount']}"
            )
    print(f"\nDone in {time.time() - t0:.2f}s")
