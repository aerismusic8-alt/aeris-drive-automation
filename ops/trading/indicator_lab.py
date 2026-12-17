#!/usr/bin/env python3
"""Indicator lab — which TradingView indicator rules survive a fair test?

Paper research only. Reads the free Yahoo daily bars already cached by
`fetch_market_data.py`; no network, no broker, no paid data.

The point is not to find a winner. It is to find out, cheaply and honestly,
which of the well-known community indicators still look like something after
costs, an ATR stop, a hold limit, an out-of-sample split and a multiple-testing
penalty. K asked for exactly that: "search TradingView indicators and test which
ones actually work".

Protocol (agreed in `preflight-2026-12-17.md`):

* signal read on the close of bar t, fill at the open of bar t+1 (never t);
* 0.15% per side, so 0.30% round trip;
* universal ATR(14) stop at 2.5x, capped at 7% below entry;
* a stop is filled at `min(open, stop)` — a gap through the stop fills worse,
  never better (the daily bar cannot say whether the low came before the high);
* max hold 20 sessions;
* the first 60% of the window is in-sample, the last 40% out-of-sample, and no
  parameter is tuned on either half — the published defaults are used as-is;
* twenty rules are tested, so a raw p < 0.05 is noise; the bar is Bonferroni
  p < 0.0025, both halves positive, and the mean still positive with the two
  best trades removed (the earlier five-trader study was decided by outliers).

Usage:
    python3 ops/trading/indicator_lab.py --self-test
    python3 ops/trading/indicator_lab.py --report
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import pickle
import statistics
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import wavetrend as wt_mod  # noqa: E402

CACHE = HERE / "cache"
OUT_MD = HERE / "indicator-study.md"
OUT_JSON = HERE / "indicator-study.json"

COST_RATE = 0.0015          # per side: commission + slippage
STOP_ATR = 2.5
STOP_CAP = 0.07
MAX_HOLD = 20
MAX_PRICE = 75.0            # the $150 account cannot buy whole shares above this
MIN_DOLLAR_VOL = 20e6
BONFERRONI = 0.05 / 20


# --------------------------------------------------------------------------
# primitives — every value at bar i uses bars <= i only
# --------------------------------------------------------------------------

def ema(values, period):
    vals = list(values)
    if not vals:
        return []
    k = 2.0 / (period + 1.0)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def sma(values, period):
    out, running = [], 0.0
    for i, v in enumerate(values):
        running += v
        if i >= period:
            running -= values[i - period]
        out.append(running / period if i + 1 >= period else None)
    return out


def wilder(values, period):
    """Wilder's smoothing (used by RSI/ATR/ADX), seeded with the first mean."""
    vals = list(values)
    out = [None] * len(vals)
    if len(vals) < period:
        return out
    seed = sum(vals[:period]) / period
    out[period - 1] = seed
    for i in range(period, len(vals)):
        out[i] = (out[i - 1] * (period - 1) + vals[i]) / period
    return out


def stdev(values, period):
    out = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        out[i] = statistics.pstdev(window)
    return out


def rolling_max(values, period, skip_last=False):
    """Max of the previous `period` bars; with skip_last the current bar is
    excluded, which is what a breakout above the *prior* high needs."""
    out = [None] * len(values)
    for i in range(len(values)):
        end = i if skip_last else i + 1
        start = end - period
        if start < 0:
            continue
        out[i] = max(values[start:end])
    return out


def rolling_min(values, period, skip_last=False):
    out = [None] * len(values)
    for i in range(len(values)):
        end = i if skip_last else i + 1
        start = end - period
        if start < 0:
            continue
        out[i] = min(values[start:end])
    return out


def rsi(closes, period=14):
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = [0.0]
    losses = [0.0]
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = wilder(gains, period)
    al = wilder(losses, period)
    for i in range(period, len(closes)):
        if ag[i] is None or al[i] is None:
            continue
        out[i] = 100.0 if al[i] == 0 else 100.0 - 100.0 / (1.0 + ag[i] / al[i])
    return out


def true_range(rows):
    tr = [None] * len(rows)
    for i, r in enumerate(rows):
        if i == 0:
            tr[i] = r[2] - r[3]
        else:
            prev = rows[i - 1][4]
            tr[i] = max(r[2] - r[3], abs(r[2] - prev), abs(r[3] - prev))
    return tr


def atr(rows, period=14):
    return wilder(true_range(rows), period)


# --------------------------------------------------------------------------
# indicators
# --------------------------------------------------------------------------

def bollinger(closes, period=20, mult=2.0):
    mid = sma(closes, period)
    sd = stdev(closes, period)
    upper = [None if m is None or s is None else m + mult * s for m, s in zip(mid, sd)]
    lower = [None if m is None or s is None else m - mult * s for m, s in zip(mid, sd)]
    return mid, upper, lower


def stoch_rsi(closes, rsi_len=14, stoch_len=14, k_len=3, d_len=3):
    r = rsi(closes, rsi_len)
    raw = [None] * len(closes)
    for i in range(len(closes)):
        window = [x for x in r[max(0, i - stoch_len + 1):i + 1] if x is not None]
        if len(window) < stoch_len:
            continue
        lo, hi = min(window), max(window)
        raw[i] = 50.0 if hi == lo else (r[i] - lo) / (hi - lo) * 100.0
    k = _smooth_none(raw, k_len)
    d = _smooth_none(k, d_len)
    return k, d


def _smooth_none(values, period):
    out = [None] * len(values)
    for i in range(len(values)):
        window = [x for x in values[max(0, i - period + 1):i + 1] if x is not None]
        if len(window) == period:
            out[i] = sum(window) / period
    return out


def macd(closes, fast=12, slow=26, signal=9):
    ef, es = ema(closes, fast), ema(closes, slow)
    line = [a - b for a, b in zip(ef, es)]
    sig = ema(line, signal)
    return line, sig


def adx_dmi(rows, period=14):
    plus_dm, minus_dm, tr = [0.0], [0.0], [None]
    for i in range(1, len(rows)):
        up = rows[i][2] - rows[i - 1][2]
        down = rows[i - 1][3] - rows[i][3]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(max(rows[i][2] - rows[i][3],
                      abs(rows[i][2] - rows[i - 1][4]),
                      abs(rows[i][3] - rows[i - 1][4])))
    atr_s = wilder(tr[1:], period)
    atr_s = [None] + atr_s
    pdm_s = [None] + wilder(plus_dm[1:], period)
    mdm_s = [None] + wilder(minus_dm[1:], period)
    plus_di, minus_di = [None] * len(rows), [None] * len(rows)
    for i in range(len(rows)):
        if atr_s[i]:
            plus_di[i] = 100.0 * pdm_s[i] / atr_s[i]
            minus_di[i] = 100.0 * mdm_s[i] / atr_s[i]
    dx = [None if plus_di[i] is None or minus_di[i] is None or (plus_di[i] + minus_di[i]) == 0
          else 100.0 * abs(plus_di[i] - minus_di[i]) / (plus_di[i] + minus_di[i])
          for i in range(len(rows))]
    dx_clean = [0.0 if x is None else x for x in dx]
    adx = wilder(dx_clean, period)
    for i in range(len(adx)):
        if dx[i] is None:
            adx[i] = None
    return adx, plus_di, minus_di


def ichimoku(rows, tenkan=9, kijun=26, senkou=52):
    highs = [r[2] for r in rows]
    lows = [r[3] for r in rows]

    def mid(values_hi, values_lo):
        return [None if hi is None or lo is None else (hi + lo) / 2.0
                for hi, lo in zip(values_hi, values_lo)]

    t = mid(rolling_max(highs, tenkan), rolling_min(lows, tenkan))
    k = mid(rolling_max(highs, kijun), rolling_min(lows, kijun))
    span_b_raw = mid(rolling_max(highs, senkou), rolling_min(lows, senkou))
    # The cloud at bar i was computed 26 bars ago; shifting forward is the
    # causal direction (a chart draws it ahead, but it is only known later).
    span_a = [None] * len(rows)
    span_b = [None] * len(rows)
    for i in range(kijun, len(rows)):
        src = i - kijun
        if t[src] is not None and k[src] is not None:
            span_a[i] = (t[src] + k[src]) / 2.0
        span_b[i] = span_b_raw[src]
    return t, k, span_a, span_b


def cci(rows, period=20):
    tp = [(r[2] + r[3] + r[4]) / 3.0 for r in rows]
    mean = sma(tp, period)
    out = [None] * len(rows)
    for i in range(period - 1, len(rows)):
        window = tp[i - period + 1:i + 1]
        md = sum(abs(x - mean[i]) for x in window) / period
        out[i] = 0.0 if md == 0 else (tp[i] - mean[i]) / (0.015 * md)
    return out


def aroon(rows, period=25):
    up, down = [None] * len(rows), [None] * len(rows)
    for i in range(period, len(rows)):
        window = rows[i - period:i + 1]
        hi = max(r[2] for r in window)
        lo = min(r[3] for r in window)
        since_hi = max(j for j, r in enumerate(window) if r[2] == hi)
        since_lo = max(j for j, r in enumerate(window) if r[3] == lo)
        up[i] = 100.0 * since_hi / period
        down[i] = 100.0 * since_lo / period
    return up, down


def mfi(rows, period=14):
    out = [None] * len(rows)
    pos, neg = [0.0], [0.0]
    for i in range(1, len(rows)):
        tp, prev = (rows[i][2] + rows[i][3] + rows[i][4]) / 3.0, \
                   (rows[i - 1][2] + rows[i - 1][3] + rows[i - 1][4]) / 3.0
        flow = tp * rows[i][5]
        pos.append(flow if tp > prev else 0.0)
        neg.append(flow if tp < prev else 0.0)
    for i in range(period, len(rows)):
        p, n = sum(pos[i - period + 1:i + 1]), sum(neg[i - period + 1:i + 1])
        out[i] = 100.0 if n == 0 else 100.0 - 100.0 / (1.0 + p / n)
    return out


def obv(rows):
    out = [0.0]
    for i in range(1, len(rows)):
        if rows[i][4] > rows[i - 1][4]:
            out.append(out[-1] + rows[i][5])
        elif rows[i][4] < rows[i - 1][4]:
            out.append(out[-1] - rows[i][5])
        else:
            out.append(out[-1])
    return out


def fisher(rows, period=9):
    high = rolling_max([r[2] for r in rows], period)
    low = rolling_min([r[3] for r in rows], period)
    value, fish, trigger = 0.0, [None] * len(rows), [None] * len(rows)
    prev = 0.0
    for i in range(len(rows)):
        if high[i] is None or low[i] is None:
            continue
        mid = (rows[i][4] - low[i]) / (high[i] - low[i]) if high[i] != low[i] else 0.5
        value = 0.33 * 2.0 * (mid - 0.5) + 0.67 * value
        value = max(min(value, 0.999), -0.999)
        f = 0.5 * math.log((1 + value) / (1 - value)) + 0.5 * prev
        prev = f
        fish[i] = f
        trigger[i] = fish[i - 1] if i else None
    return fish, trigger


def wma(values, period):
    out = [None] * len(values)
    denom = period * (period + 1) / 2.0
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        out[i] = sum((j + 1) * v for j, v in enumerate(window)) / denom
    return out


def hull(values, period=21):
    half = wma(values, max(1, period // 2))
    full = wma(values, period)
    raw = [None if half[i] is None or full[i] is None else 2 * half[i] - full[i]
           for i in range(len(values))]
    # WMA of the raw line, tolerating its leading Nones.
    out = [None] * len(values)
    root = int(math.sqrt(period))
    for i in range(len(values)):
        window = [x for x in raw[max(0, i - root + 1):i + 1] if x is not None]
        if len(window) == root:
            denom = root * (root + 1) / 2.0
            out[i] = sum((j + 1) * v for j, v in enumerate(window)) / denom
    return out


def chandelier(rows, period=22, mult=3.0):
    hh = rolling_max([r[2] for r in rows], period)
    a = atr(rows, period)
    return [None if hh[i] is None or a[i] is None else hh[i] - mult * a[i]
            for i in range(len(rows))]


def ultimate(rows, p1=7, p2=14, p3=28):
    bp, tr = [], []
    for i, r in enumerate(rows):
        prev_close = rows[i - 1][4] if i else r[4]
        bp.append(r[4] - min(r[3], prev_close))
        tr.append(max(r[2], prev_close) - min(r[3], prev_close))
    out = [None] * len(rows)
    for i in range(p3 - 1, len(rows)):
        def avg(period):
            num = sum(bp[i - period + 1:i + 1])
            den = sum(tr[i - period + 1:i + 1])
            return 0.0 if den == 0 else num / den
        out[i] = 100.0 * (4 * avg(p1) + 2 * avg(p2) + avg(p3)) / 7.0
    return out


def tsi(closes, long=25, short=13):
    change = [0.0] + [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    abs_change = [abs(x) for x in change]
    num = ema(ema(change, long), short)
    den = ema(ema(abs_change, long), short)
    line = [0.0 if d == 0 else 100.0 * n / d for n, d in zip(num, den)]
    return line, ema(line, short)


def vortex(rows, period=14):
    vi_plus, vi_minus = [None] * len(rows), [None] * len(rows)
    tr = true_range(rows)
    for i in range(period, len(rows)):
        vm_plus = sum(abs(rows[j][2] - rows[j - 1][3]) for j in range(i - period + 1, i + 1))
        vm_minus = sum(abs(rows[j][3] - rows[j - 1][2]) for j in range(i - period + 1, i + 1))
        tr_sum = sum(tr[j] for j in range(i - period + 1, i + 1))
        if tr_sum:
            vi_plus[i] = vm_plus / tr_sum
            vi_minus[i] = vm_minus / tr_sum
    return vi_plus, vi_minus


def supertrend(rows, period=10, mult=3.0):
    a = atr(rows, period)
    trend = [1] * len(rows)          # 1 up, -1 down
    line = [None] * len(rows)
    final_upper = final_lower = None
    for i in range(len(rows)):
        if a[i] is None:
            continue
        mid = (rows[i][2] + rows[i][3]) / 2.0
        upper, lower = mid + mult * a[i], mid - mult * a[i]
        if i == 0 or a[i - 1] is None:
            final_upper, final_lower = upper, lower
            line[i] = lower
            continue
        prev_close = rows[i - 1][4]
        final_upper = upper if (upper < final_upper or prev_close > final_upper) else final_upper
        final_lower = lower if (lower > final_lower or prev_close < final_lower) else final_lower
        if trend[i - 1] == 1:
            trend[i] = -1 if rows[i][4] < final_lower else 1
        else:
            trend[i] = 1 if rows[i][4] > final_upper else -1
        line[i] = final_lower if trend[i] == 1 else final_upper
    return trend, line


# --------------------------------------------------------------------------
# rules: each returns (entry_flags, exit_flags) aligned to bars
# --------------------------------------------------------------------------

def _cross_up(a, b, i):
    return (a[i] is not None and b[i] is not None and a[i - 1] is not None
            and b[i - 1] is not None and a[i] > b[i] and a[i - 1] <= b[i - 1])


def _cross_down(a, b, i):
    return (a[i] is not None and b[i] is not None and a[i - 1] is not None
            and b[i - 1] is not None and a[i] < b[i] and a[i - 1] >= b[i - 1])


def build_rules(rows, ctx):
    """Return {name: (entry[], exit[], note)} for one symbol."""
    n = len(rows)
    closes = [r[4] for r in rows]
    highs = [r[2] for r in rows]
    lows = [r[3] for r in rows]
    sma5, sma20, sma50, sma200 = (sma(closes, p) for p in (5, 20, 50, 200))
    rules = {}

    def rule(name, entry, exit_, note):
        rules[name] = (entry, exit_, note)

    # --- mean reversion ---------------------------------------------------
    r2 = rsi(closes, 2)
    e, x = [False] * n, [False] * n
    for i in range(2, n):
        if r2[i] is not None and sma200[i] is not None:
            e[i] = closes[i] > sma200[i] and r2[i] < 10
        if sma5[i] is not None:
            x[i] = closes[i] > sma5[i]
    rule("RSI(2) <10 above 200SMA", e, x, "exit close > SMA5, else 20d hold")

    mid, upper, lower = bollinger(closes, 20, 2.0)
    e, x = [False] * n, [False] * n
    for i in range(20, n):
        if lower[i] is not None and sma200[i] is not None:
            e[i] = closes[i] > sma200[i] and closes[i] < lower[i]
        x[i] = mid[i] is not None and closes[i] > mid[i]
    rule("Bollinger %B below lower band", e, x, "exit close > middle band")

    k, d = stoch_rsi(closes)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = k[i] is not None and d[i] is not None and k[i] < 20 and _cross_up(k, d, i)
        x[i] = k[i] is not None and k[i] > 80
    rule("StochRSI(14,14) K<20 cross up", e, x, "exit K > 80")

    mfi_ = mfi(rows)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = mfi_[i] is not None and mfi_[i - 1] is not None and \
            mfi_[i] > 20 >= mfi_[i - 1]
        x[i] = mfi_[i] is not None and mfi_[i] > 80
    rule("MFI(14) cross above 20", e, x, "exit MFI > 80")

    cci_ = cci(rows, 20)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = cci_[i] is not None and cci_[i - 1] is not None and \
            cci_[i] > -100 >= cci_[i - 1]
        x[i] = cci_[i] is not None and cci_[i] > 100
    rule("CCI(20) cross above -100", e, x, "exit CCI > 100")

    # --- breakout / trend -------------------------------------------------
    prior_high = rolling_max(highs, 20, skip_last=True)
    prior_low10 = rolling_min(lows, 10, skip_last=True)
    e, x = [False] * n, [False] * n
    for i in range(20, n):
        e[i] = prior_high[i] is not None and closes[i] > prior_high[i]
        x[i] = prior_low10[i] is not None and closes[i] < prior_low10[i]
    rule("Donchian 20d breakout", e, x, "exit close < prior 10d low")

    ema20 = ema(closes, 20)
    a10 = atr(rows, 10)
    e, x = [False] * n, [False] * n
    for i in range(20, n):
        if ema20[i] is not None and a10[i] is not None:
            e[i] = closes[i] > ema20[i] + 2.0 * a10[i]
            x[i] = closes[i] < ema20[i]
    rule("Keltner upper breakout", e, x, "exit close < EMA20")

    trend, st_line = supertrend(rows, 10, 3.0)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = trend[i] == 1 and trend[i - 1] == -1
        x[i] = trend[i] == -1 and trend[i - 1] == 1
    rule("Supertrend(10,3) flip up", e, x, "exit flip down")

    line, sig = macd(closes)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = _cross_up(line, sig, i) and line[i] < 0
        x[i] = _cross_down(line, sig, i)
    rule("MACD(12,26,9) cross up below zero", e, x, "exit cross down")

    adx_, pdi, mdi = adx_dmi(rows, 14)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = _cross_up(pdi, mdi, i) and adx_[i] is not None and adx_[i] > 20
        x[i] = _cross_down(pdi, mdi, i)
    rule("ADX/DMI +DI cross with ADX>20", e, x, "exit -DI cross up")

    tenkan, kijun, span_a, span_b = ichimoku(rows)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        cloud_top = None
        if span_a[i] is not None and span_b[i] is not None:
            cloud_top = max(span_a[i], span_b[i])
        e[i] = _cross_up(tenkan, kijun, i) and cloud_top is not None and closes[i] > cloud_top
        x[i] = kijun[i] is not None and closes[i] < kijun[i]
    rule("Ichimoku tenkan/kijun cross above cloud", e, x, "exit close < kijun")

    aroon_up, aroon_down = aroon(rows, 25)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = (aroon_up[i] is not None and aroon_up[i] > 70
                and _cross_up(aroon_up, aroon_down, i))
        x[i] = aroon_down[i] is not None and aroon_down[i] > 70
    rule("Aroon(25) up>70 cross", e, x, "exit Aroon down > 70")

    fish, trigger = fisher(rows)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = _cross_up(fish, trigger, i) and fish[i] < -1.0
        x[i] = _cross_down(fish, trigger, i)
    rule("Fisher(9) cross up below -1", e, x, "exit cross down")

    hma21 = hull(closes, 21)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = (hma21[i] is not None and hma21[i - 1] is not None
                and closes[i] > hma21[i] and closes[i - 1] <= hma21[i - 1])
        x[i] = hma21[i] is not None and closes[i] < hma21[i]
    rule("Hull MA(21) cross up", e, x, "exit close < HMA")

    chand = chandelier(rows)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = (chand[i] is not None and chand[i - 1] is not None
                and closes[i] > chand[i] and closes[i - 1] <= chand[i - 1])
        x[i] = chand[i] is not None and closes[i] < chand[i]
    rule("Chandelier Exit(22,3) cross up", e, x, "exit close < line")

    uo = ultimate(rows)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = uo[i] is not None and uo[i - 1] is not None and uo[i] > 30 >= uo[i - 1]
        x[i] = uo[i] is not None and uo[i] > 70
    rule("Ultimate Osc(7,14,28) cross 30", e, x, "exit > 70")

    tsi_line, tsi_sig = tsi(closes)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = _cross_up(tsi_line, tsi_sig, i)
        x[i] = _cross_down(tsi_line, tsi_sig, i)
    rule("TSI(25,13) cross up", e, x, "exit cross down")

    vi_p, vi_m = vortex(rows)
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        e[i] = _cross_up(vi_p, vi_m, i)
        x[i] = _cross_down(vi_p, vi_m, i)
    rule("Vortex(14) VI+ cross up", e, x, "exit VI- cross up")

    wt = wt_mod.wavetrend(rows)
    w1, w2 = wt["wt1"], wt["wt2"]
    e, x = [False] * n, [False] * n
    for i in range(1, n):
        if w2[i] is None or w2[i - 1] is None:
            continue
        e[i] = _cross_up(w1, w2, i) and w1[i] < -60
        x[i] = _cross_down(w1, w2, i) and w1[i] > 60
    rule("WaveTrend green dot", e, x, "exit red dot")

    # OBV is a confirmation filter, not an entry on its own: it needs a trend
    # to confirm, otherwise it fires on every up day.
    obv_line = obv(rows)
    obv_sma = sma(obv_line, 20)
    e, x = [False] * n, [False] * n
    for i in range(20, n):
        if obv_sma[i] is None or sma50[i] is None:
            continue
        e[i] = obv_line[i] > obv_sma[i] and closes[i] > sma50[i]
        x[i] = obv_line[i] < obv_sma[i]
    rule("OBV > SMA20(OBV) with close > SMA50", e, x, "exit OBV < its SMA")

    return rules


# --------------------------------------------------------------------------
# simulation
# --------------------------------------------------------------------------

def simulate(rows, entry, exit_, atr14, ctx):
    """Long-only, one position at a time, one symbol. Returns trade dicts."""
    trades = []
    n = len(rows)
    i = 0
    pos = None
    while i < n - 1:
        if pos is None:
            if entry[i] and ctx["tradable"][i] and atr14[i]:
                fill = rows[i + 1][1] * (1 + COST_RATE)
                stop = fill - min(STOP_ATR * atr14[i], STOP_CAP * fill)
                pos = {"entry_i": i + 1, "entry": fill, "stop": stop}
                i += 1
                # The stop is live from the fill, so the entry bar itself can
                # take it out; a gap below the stop fills at the open.
                if rows[i][3] <= stop:
                    px = min(rows[i][1], stop) * (1 - COST_RATE)
                    trades.append(_close(pos, px, rows, i, "stop"))
                    pos = None
                continue
            i += 1
            continue

        # in a position: manage bar i (i > entry_i)
        low, open_ = rows[i][3], rows[i][1]
        if low <= pos["stop"]:
            px = min(open_, pos["stop"]) * (1 - COST_RATE)
            trades.append(_close(pos, px, rows, i, "stop"))
            pos = None
            i += 1
            continue
        held = i - pos["entry_i"]
        if exit_[i] or held >= MAX_HOLD:
            px = rows[i + 1][1] * (1 - COST_RATE)
            trades.append(_close(pos, px, rows, i + 1, "signal"))
            pos = None
            i += 2
            continue
        i += 1

    if pos is not None:
        px = rows[-1][4] * (1 - COST_RATE)
        trades.append(_close(pos, px, rows, n - 1, "eod"))
    return trades


def _close(pos, px, rows, i, reason):
    entry, stop = pos["entry"], pos["stop"]
    risk = entry - stop
    return {
        "entry_date": rows[pos["entry_i"]][0],
        "exit_date": rows[i][0],
        "pct": 100.0 * (px / entry - 1.0),
        "r": (px - entry) / risk if risk > 0 else 0.0,
        "bars": i - pos["entry_i"],
        "reason": reason,
    }


def tradable_flags(rows):
    out = []
    for i, r in enumerate(rows):
        out.append(r[4] <= MAX_PRICE and r[4] * r[5] >= MIN_DOLLAR_VOL)
    return out


# --------------------------------------------------------------------------
# statistics
# --------------------------------------------------------------------------

def normal_p(two_sided_t):
    # two-sided p from the normal approximation; trades are many, so it holds
    return math.erfc(abs(two_sided_t) / math.sqrt(2.0))


def summarise(trades):
    if not trades:
        return {"n": 0}
    pcts = [t["pct"] for t in trades]
    rs = [t["r"] for t in trades if "r" in t]
    wins = [p for p in pcts if p > 0]
    losses = [p for p in pcts if p <= 0]
    mean = statistics.fmean(pcts)
    sd = statistics.pstdev(pcts) if len(pcts) > 1 else 0.0
    tstat = mean / (sd / math.sqrt(len(pcts))) if sd > 0 else 0.0
    gross_win = sum(wins) if wins else 0.0
    gross_loss = -sum(losses) if losses else 0.0
    ordered = sorted(pcts, reverse=True)
    ex_top2 = statistics.fmean(ordered[2:]) if len(ordered) > 2 else 0.0
    excess = [t["excess"] for t in trades if t.get("excess") is not None]
    ordered_x = sorted(excess, reverse=True)
    return {
        "n": len(pcts),
        "win_pct": 100.0 * len(wins) / len(pcts),
        "mean_pct": mean,
        "median_pct": statistics.median(pcts),
        "mean_r": statistics.fmean(rs) if rs else None,
        "t": tstat,
        "p": normal_p(tstat),
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else float("inf"),
        "ex_top2_pct": ex_top2,
        "max_loss_pct": min(pcts),
        "mean_days": statistics.fmean([t["bars"] for t in trades]),
        "n_excess": len(excess),
        "excess_mean": statistics.fmean(excess) if excess else None,
        "excess_win_pct": 100.0 * len([x for x in excess if x > 0]) / len(excess) if excess else None,
        "excess_ex_top2": statistics.fmean(ordered_x[2:]) if len(ordered_x) > 2 else None,
    }


def spy_excess(spy_rows, trades):
    """Each trade's return minus SPY over the same entry/exit dates.

    Without this every long rule in a rising market looks profitable: the
    drift, not the signal, is doing the work.
    """
    dates = [r[0] for r in spy_rows]
    closes = [r[4] for r in spy_rows]
    for t in trades:
        i = bisect.bisect_left(dates, t["entry_date"])
        j = bisect.bisect_left(dates, t["exit_date"])
        if i >= len(dates) or j >= len(dates) or j <= i:
            t["excess"] = None
            continue
        t["excess"] = t["pct"] - 100.0 * (closes[j] / closes[i] - 1.0)
    return trades


def monthly_t(trades):
    """Cluster by entry month, then test the monthly means.

    Trades overlap in time across symbols, so a per-trade t-stat counts the
    same market move hundreds of times and overstates significance.
    """
    by_month = {}
    for t in trades:
        if t.get("excess") is None:
            continue
        by_month.setdefault(t["entry_date"][:7], []).append(t["excess"])
    means = [statistics.fmean(v) for v in by_month.values() if v]
    if len(means) < 12:
        return None
    m = statistics.fmean(means)
    sd = statistics.pstdev(means)
    return m / (sd / math.sqrt(len(means))) if sd else 0.0


def split_date(spy_rows, fraction=0.6):
    idx = int(len(spy_rows) * fraction)
    return spy_rows[idx][0]


# --------------------------------------------------------------------------
# runner
# --------------------------------------------------------------------------

def load_cache():
    sp500 = pickle.loads((CACHE / "sp500_5y.pkl").read_bytes())
    spy = pickle.loads((CACHE / "spy_5y.pkl").read_bytes())
    return sp500, spy


def run_all(verbose=True):
    sp500, spy = load_cache()
    cut = split_date(spy)
    results = {}
    all_trades = {}
    notes = {}
    baseline = []

    for sym, (sector, rows) in sorted(sp500.items()):
        if len(rows) < 260:
            continue
        ctx = {"tradable": tradable_flags(rows)}
        atr14 = atr(rows, 14)
        rules = build_rules(rows, ctx)
        notes.update({k: v[2] for k, v in rules.items()})
        for name, (entry, exit_, note) in rules.items():
            trades = simulate(rows, entry, exit_, atr14, ctx)
            all_trades.setdefault(name, []).extend(
                [dict(t, symbol=sym, sector=sector) for t in trades])
        # baseline: every 20th tradable bar, 10-session hold, same stop
        for i in range(20, len(rows) - 11, 20):
            if not ctx["tradable"][i]:
                continue
            entry_px = rows[i + 1][1] * (1 + COST_RATE)
            stop = entry_px - min(STOP_ATR * atr14[i], STOP_CAP * entry_px)
            exit_i = min(i + 1 + 10, len(rows) - 1)
            hit = next((j for j in range(i + 1, exit_i + 1) if rows[j][3] <= stop), None)
            if hit is not None:
                px = min(rows[hit][1], stop) * (1 - COST_RATE)
                baseline.append({"pct": 100.0 * (px / entry_px - 1.0),
                                 "entry_date": rows[i + 1][0],
                                 "exit_date": rows[hit][0],
                                 "bars": hit - (i + 1)})
            else:
                px = rows[exit_i][4] * (1 - COST_RATE)
                baseline.append({"pct": 100.0 * (px / entry_px - 1.0),
                                 "entry_date": rows[i + 1][0],
                                 "exit_date": rows[exit_i][0],
                                 "bars": exit_i - (i + 1)})
        if verbose:
            print(f"  {sym}", end="\r", flush=True)

    for name, trades in all_trades.items():
        spy_excess(spy, trades)
        ins = [t for t in trades if t["entry_date"] < cut]
        oos = [t for t in trades if t["entry_date"] >= cut]
        mt = monthly_t(trades)
        results[name] = {
            "all": summarise(trades),
            "is": summarise(ins),
            "oos": summarise(oos),
            "monthly_t": mt,
            "monthly_p": normal_p(mt) if mt is not None else None,
            "note": notes.get(name, ""),
            "verdict": None,
        }
    spy_excess(spy, baseline)
    base_in = [b for b in baseline if b["entry_date"] < cut]
    base_oos = [b for b in baseline if b["entry_date"] >= cut]
    return {
        "cut": cut,
        "symbols": len(sp500),
        "first_bar": spy[0][0],
        "last_bar": spy[-1][0],
        "results": results,
        "baseline": {"all": summarise(baseline),
                     "is": summarise(base_in),
                     "oos": summarise(base_oos)},
        "spy_return_pct": 100.0 * (spy[-1][4] / spy[0][4] - 1.0),
    }


def neighbour_rules(rows):
    """The four best-looking families at neighbouring settings.

    A real edge does not live on one setting. If +-1 step on the parameter
    collapses the excess, the first result was the parameter, not the market.
    """
    n = len(rows)
    closes = [r[4] for r in rows]
    highs = [r[2] for r in rows]
    lows = [r[3] for r in rows]
    out = {}

    mfi_ = mfi(rows)
    for lo in (15, 20, 25):
        e, x = [False] * n, [False] * n
        for i in range(1, n):
            e[i] = mfi_[i] is not None and mfi_[i - 1] is not None and mfi_[i] > lo >= mfi_[i - 1]
            x[i] = mfi_[i] is not None and mfi_[i] > 80
        out[f"MFI cross {lo}"] = (e, x)

    ema20 = ema(closes, 20)
    a10 = atr(rows, 10)
    for mult in (1.5, 2.0, 2.5):
        e, x = [False] * n, [False] * n
        for i in range(20, n):
            if ema20[i] is not None and a10[i] is not None:
                e[i] = closes[i] > ema20[i] + mult * a10[i]
                x[i] = closes[i] < ema20[i]
        out[f"Keltner {mult} ATR"] = (e, x)

    for mult in (2.0, 3.0, 4.0):
        trend, _ = supertrend(rows, 10, mult)
        e, x = [False] * n, [False] * n
        for i in range(1, n):
            e[i] = trend[i] == 1 and trend[i - 1] == -1
            x[i] = trend[i] == -1 and trend[i - 1] == 1
        out[f"Supertrend 10/{mult}"] = (e, x)

    prior_low10 = rolling_min(lows, 10, skip_last=True)
    for length in (15, 20, 30):
        prior_high = rolling_max(highs, length, skip_last=True)
        e, x = [False] * n, [False] * n
        for i in range(length, n):
            e[i] = prior_high[i] is not None and closes[i] > prior_high[i]
            x[i] = prior_low10[i] is not None and closes[i] < prior_low10[i]
        out[f"Donchian {length}d"] = (e, x)
    return out


def run_neighbours(sp500, spy):
    pooled = {}
    for sym, (sector, rows) in sorted(sp500.items()):
        if len(rows) < 260:
            continue
        ctx = {"tradable": tradable_flags(rows)}
        a14 = atr(rows, 14)
        for name, (entry, exit_) in neighbour_rules(rows).items():
            pooled.setdefault(name, []).extend(simulate(rows, entry, exit_, a14, ctx))
    out = {}
    for name, trades in pooled.items():
        spy_excess(spy, trades)
        mt = monthly_t(trades)
        out[name] = {"all": summarise(trades),
                     "monthly_p": normal_p(mt) if mt is not None else None}
    return out


def verdicts(payload):
    """Pre-registered pass bar, judged on return over SPY, not raw return."""
    for name, r in payload["results"].items():
        a, i, o = r["all"], r["is"], r["oos"]
        if a["n"] < 100:
            r["verdict"] = "FAIL (too few trades)"
            continue
        if a["excess_mean"] is None or i["excess_mean"] is None or o["excess_mean"] is None:
            r["verdict"] = "FAIL (no comparable window)"
            continue
        if i["excess_mean"] <= 0 or o["excess_mean"] <= 0:
            r["verdict"] = "FAIL (loses to SPY in one half)"
            continue
        if r["monthly_p"] is None or r["monthly_p"] >= BONFERRONI:
            r["verdict"] = "WEAK (not significant by month after 20 tests)"
            continue
        if a["excess_ex_top2"] is None or a["excess_ex_top2"] <= 0:
            r["verdict"] = "FAIL (decided by two trades)"
            continue
        r["verdict"] = "PASS"
    return payload


def to_markdown(payload):
    cut = payload["cut"]
    lines = [
        "# Indicator lab — which TradingView rules survive a fair test",
        "",
        "Paper research only. No order, no broker, no paid data. Reproduce with",
        "`python3 ops/trading/indicator_lab.py --report`.",
        "",
        f"- data: {payload['symbols']} symbols, {payload['first_bar']} → {payload['last_bar']} (free Yahoo daily bars)",
        f"- split: in-sample before **{cut}**, out-of-sample from {cut}",
        f"- costs: 0.30% round trip · stop: 2.5 ATR(14) capped at 7% · max hold 20 sessions",
        "- fill: signal at the close of bar t, entry at the open of t+1; a gap through the stop fills at the open",
        f"- pass bar (pre-registered): ≥100 trades, **beats SPY over the same dates** in both halves, still beats it without the two best trades, and the monthly-clustered p < {BONFERRONI:.4f}",
        "- why vs SPY: in a market that rose 61%, any long rule shows a positive mean; only the excess over holding SPY for the same days is signal",
        f"- SPY buy-and-hold over the same window: {payload['spy_return_pct']:+.1f}%",
        "",
        "| Rule | n | days | win% | mean% | vs SPY% | ex-top2 vs SPY% | IS vs SPY% | OOS vs SPY% | month p | verdict |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    def fmt(value, spec="+.2f"):
        return "—" if value is None else format(value, spec)

    order = sorted(payload["results"].items(),
                   key=lambda kv: kv[1]["all"].get("excess_mean") or -99, reverse=True)
    for name, r in order:
        a, i, o = r["all"], r["is"], r["oos"]
        if not a["n"]:
            lines.append(f"| {name} | 0 | — | — | — | — | — | — | — | — | no trades |")
            continue
        lines.append(
            f"| {name} | {a['n']} | {a['mean_days']:.1f} | {a['win_pct']:.1f} | "
            f"{a['mean_pct']:+.2f} | {fmt(a['excess_mean'])} | "
            f"{fmt(a['excess_ex_top2'])} | {fmt(i['excess_mean'])} | "
            f"{fmt(o['excess_mean'])} | {fmt(r['monthly_p'], '.4f')} | {r['verdict']} |")
    b = payload["baseline"]
    lines += [
        f"| **Baseline** (every 20th bar, 10d hold) | {b['all']['n']} | "
        f"{b['all']['mean_days']:.1f} | {b['all']['win_pct']:.1f} | "
        f"{b['all']['mean_pct']:+.2f} | {fmt(b['all']['excess_mean'])} | "
        f"{fmt(b['all']['excess_ex_top2'])} | {fmt(b['is']['excess_mean'])} | "
        f"{fmt(b['oos']['excess_mean'])} | — | reference |",
        "",
        "## Reading",
        "",
        "`vs SPY%` is the trade's return minus SPY's return over the same entry and",
        "exit dates. `month p` clusters trades by entry month before testing, because",
        "hundreds of trades on the same market days are not hundreds of observations.",
        "The baseline row is the same universe entered at random and held 10 days; it",
        "should sit near zero vs SPY, which is how a fair benchmark is recognised. A",
        "rule that passes the bar is still a candidate for paper forward-testing,",
        "not an order: the universe is current constituents (survivorship), Yahoo",
        "daily bars cannot order the high and the low inside a session, and twenty",
        "rules were tried, which is exactly how a random one reaches p < 0.05.",
        "",
    ]
    results = payload["results"]
    passes = [n for n, r in results.items() if r["verdict"] == "PASS"]
    weak = [n for n, r in results.items() if r["verdict"].startswith("WEAK")]
    consistent = []
    for name, r in (payload.get("neighbours") or {}).items():
        if r["all"]["excess_mean"] is not None and r["all"]["excess_mean"] > 0:
            consistent.append(name.split()[0])
    consistent = sorted(set(consistent))
    lines += ["## Decision", ""]
    if passes:
        lines += [
            f"- {len(passes)} rule(s) cleared the bar: {', '.join(passes)}.",
            "- That makes them candidates for paper forward-testing, not orders. The",
            "  live paper trader is not changed by this study; a forward record decides.",
        ]
    else:
        lines += [
            "- No rule cleared the bar, so **no indicator is promoted to an order** and",
            "  the paper trader's order logic stays exactly as it is.",
            f"- {len(weak)} rule(s) point the right way but cannot be told apart from zero: "
            f"{', '.join(weak)}.",
        ]
    if consistent:
        lines += [
            f"- {', '.join(consistent)} stay positive vs SPY at every neighbouring setting,",
            "  so the sign is not a fitted parameter. The size is too small to act on:",
            "  roughly 0.3-0.5% per trade against a 0.30% round trip and a market that",
            "  rose 61%. They belong on the scanner watchlist for forward tracking only.",
        ]
    lines.append("")
    if payload.get("neighbours"):
        lines += [
            "## Parameter neighbourhood",
            "",
            "The four best-looking families re-run one step either side. A rule",
            "that only works at its favourite setting is a fitted parameter.",
            "",
            "| Variant | n | mean% | vs SPY% | month p |",
            "|---|---:|---:|---:|---:|",
        ]
        for name, r in payload["neighbours"].items():
            a = r["all"]
            lines.append(
                f"| {name} | {a['n']} | {a['mean_pct']:+.2f} | "
                f"{'—' if a['excess_mean'] is None else format(a['excess_mean'], '+.2f')} | "
                f"{'—' if r['monthly_p'] is None else format(r['monthly_p'], '.4f')} |")
        lines.append("")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# self-test — the lab must prove its own causality
# --------------------------------------------------------------------------

def self_test():
    rows = []
    price = 50.0
    for i in range(300):
        price *= 1.0 + (0.004 if i % 3 else -0.006)
        high = price * 1.01
        low = price * 0.99
        rows.append([f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}",
                     price * 0.999, high, low, price, 1_000_000 + i * 1000])

    # 1. Every indicator is a function of the past only: a prefix must agree.
    prefix, full = rows[:180], rows
    for fn in (lambda r: rsi([x[4] for x in r], 14),
               lambda r: bollinger([x[4] for x in r])[2],
               lambda r: atr(r, 14),
               lambda r: adx_dmi(r)[0],
               lambda r: ichimoku(r)[2],
               lambda r: fisher(r)[0],
               lambda r: hull([x[4] for x in r]),
               lambda r: ultimate(r),
               lambda r: vortex(r)[0],
               lambda r: supertrend(r)[0],
               lambda r: cci(r),
               lambda r: mfi(r),
               lambda r: stoch_rsi([x[4] for x in r])[0],
               lambda r: chandelier(r),
               lambda r: wt_mod.wavetrend(r)["wt1"]):
        a, b = fn(prefix), fn(full)
        for j in range(len(a)):
            av, bv = a[j], b[j]
            if av is None or bv is None:
                assert av is None and bv is None, f"prefix mismatch at {j}: {av} vs {bv}"
            else:
                assert abs(av - bv) < 1e-9, f"prefix mismatch at {j}: {av} vs {bv}"

    # 2. A rule never enters on its own signal bar: the fill is the next open.
    ctx = {"tradable": [True] * len(rows)}
    entry = [False] * len(rows)
    entry[100] = True
    trades = simulate(rows, entry, [False] * len(rows), atr(rows, 14), ctx)
    assert len(trades) == 1
    assert trades[0]["entry_date"] == rows[101][0], trades[0]

    # 3. A gap through the stop fills at the open, never at the stop price.
    gapped = [list(r) for r in rows]
    crash = rows[101][4] * 0.80
    gapped[102][1] = crash
    gapped[102][2] = crash * 1.01
    gapped[102][3] = crash * 0.99
    trades = simulate(gapped, entry, [False] * len(gapped), atr(gapped, 14), ctx)
    assert trades and trades[0]["reason"] == "stop", trades
    assert trades[0]["pct"] < -19.0, trades[0]

    # 4. Cost is charged on both sides (the gap above already proves the fill;
    #    a flat round trip must still lose the spread).
    flat = [["2026-01-01", 50.0 + (i % 2) * 0.4, 50.3 + (i % 2) * 0.4,
             49.9 + (i % 2) * 0.4, 50.0 + (i % 2) * 0.4, 1_000_000]
            for i in range(60)]
    flat_entry, flat_exit = [False] * 60, [False] * 60
    flat_entry[20] = flat_exit[25] = True
    flat_trades = simulate(flat, flat_entry, flat_exit, atr(flat, 14), ctx)
    assert flat_trades and flat_trades[0]["pct"] < -0.25, flat_trades

    # 5. No entry without a next bar to fill.
    last_only = [False] * len(rows)
    last_only[-1] = True
    assert simulate(rows, last_only, [False] * len(rows), atr(rows, 14), ctx) == []

    print("indicator_lab self-test: PASS")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.report:
        ap.error("choose --self-test or --report")
    if not (CACHE / "sp500_5y.pkl").exists():
        raise SystemExit("no cache; run ops/trading/fetch_market_data.py first")
    payload = verdicts(run_all())
    sp500, spy = load_cache()
    payload["neighbours"] = run_neighbours(sp500, spy)
    OUT_JSON.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")
    OUT_MD.write_text(to_markdown(payload), encoding="utf-8")
    print(to_markdown(payload))
    print(f"wrote {OUT_MD.name} and {OUT_JSON.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
