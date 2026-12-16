#!/usr/bin/env python3
"""WaveTrend Oscillator [LazyBear] for the daily-bar paper scanner.

Formula (LazyBear):
    ap  = (high + low + close) / 3
    esa = EMA(ap, n1)
    d   = EMA(abs(ap - esa), n1)
    ci  = (ap - esa) / (0.015 * d)
    wt1 = EMA(ci, n2)
    wt2 = SMA(wt1, 4)

A green dot is a wt1/wt2 cross up while wt1 is below -60; a red dot is a cross
down while wt1 is above 60. Every value at bar t uses only bars <= t, so a
signal on the last completed bar is filled at the next session's open.
"""
from __future__ import annotations

from typing import Iterable


def ema(values: Iterable[float], period: int) -> list[float]:
    vals = list(values)
    if not vals:
        return []
    k = 2.0 / (period + 1.0)
    out = [vals[0]]
    for value in vals[1:]:
        out.append(value * k + out[-1] * (1.0 - k))
    return out


def sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = []
    running = 0.0
    for i, value in enumerate(values):
        running += value
        if i >= period:
            running -= values[i - period]
        out.append(running / period if i + 1 >= period else None)
    return out


def wavetrend(rows: list[list], n1: int = 10, n2: int = 21, sma_len: int = 4) -> dict:
    """Return causal wt1/wt2 series; `rows` are [date, open, high, low, close, volume]."""
    if len(rows) < 2:
        return {"wt1": [], "wt2": []}
    ap = [(r[2] + r[3] + r[4]) / 3.0 for r in rows]
    esa = ema(ap, n1)
    dev = ema([abs(a - e) for a, e in zip(ap, esa)], n1)
    ci = [
        0.0 if d == 0 else (a - e) / (0.015 * d)
        for a, e, d in zip(ap, esa, dev)
    ]
    wt1 = ema(ci, n2)
    wt2 = sma(wt1, sma_len)
    return {"wt1": wt1, "wt2": wt2}


def latest_signal(rows: list[list], n1: int = 10, n2: int = 21, sma_len: int = 4) -> dict:
    """Signal from the last completed bar only; never reads a future bar."""
    wt = wavetrend(rows, n1, n2, sma_len)
    wt1, wt2 = wt["wt1"], wt["wt2"]
    if len(wt1) < 2 or wt2[-1] is None or wt2[-2] is None:
        return {
            "wt1": None, "wt2": None, "cross_up": False, "cross_down": False,
            "green": False, "red": False,
        }
    cross_up = wt1[-1] > wt2[-1] and wt1[-2] <= wt2[-2]
    cross_down = wt1[-1] < wt2[-1] and wt1[-2] >= wt2[-2]
    return {
        "wt1": round(wt1[-1], 2),
        "wt2": round(wt2[-1], 2),
        "cross_up": cross_up,
        "cross_down": cross_down,
        "green": cross_up and wt1[-1] < -60.0,
        "red": cross_down and wt1[-1] > 60.0,
    }


def self_test() -> int:
    assert ema([5.0, 5.0, 5.0], 3) == [5.0, 5.0, 5.0]
    assert sma([1.0, 2.0, 3.0, 4.0, 5.0], 4) == [None, None, None, 2.5, 3.5]
    flat = [["2026-01-01", 10, 10, 10, 10, 1000] for _ in range(40)]
    sig = latest_signal(flat)
    assert sig["green"] is False and sig["red"] is False
    # Causality: values for a prefix must not change when future bars are added.
    rows = [
        ["2026-01-01", 10 + i, 11 + i, 9 + i, 10.5 + i, 1000]
        for i in range(60)
    ]
    prefix = wavetrend(rows[:30])
    full = wavetrend(rows)
    for a, b in zip(prefix["wt1"], full["wt1"]):
        assert abs(a - b) < 1e-9
    print("wavetrend self-test: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(self_test())
