# WaveTrend [LazyBear] — first event study

Paper only. This is a research note, not a go-live approval.

## Setup

- Data: cached Yahoo daily bars, 897 S&P 500 + S&P 400 names, last bar 2026-12-14.
- Signal: `wt1` crosses above `wt2` while `wt1 < -60` (green dot), read on the
  signal bar; entry at the next session's open.
- Exit: close after 5 / 10 / 20 trading days. No costs, no stop.
- Trend-filtered: green + `close > sma200`, `sma50 > sma200`, `sma200` rising,
  `close >= 0.85 * 52w high`, dollar volume > $20M, price <= $75.
- Baseline: every 20th bar in the same filtered universe, same holding period.

## Results

| Group | Hold | Signals | Mean % | Win % |
|---|---:|---:|---:|---:|
| Raw green | 5d | 1,882 | +0.42 | 53.7 |
| Raw green | 10d | 1,882 | +1.22 | 59.9 |
| Raw green | 20d | 1,868 | +2.45 | 61.2 |
| Trend-filtered | 5d | 34 | -1.01 | 35.3 |
| Trend-filtered | 10d | 34 | -0.71 | 41.2 |
| Trend-filtered | 20d | 34 | -0.48 | 41.2 |
| Baseline | 5d | 3,008 | +0.47 | 53.2 |
| Baseline | 10d | 3,008 | +0.64 | 54.8 |
| Baseline | 20d | 3,008 | +1.67 | 57.9 |

## Reading

- Raw green dots beat the baseline in this cache, especially at 10–20 days.
- The trend filter cuts the sample to 34 and flips the result negative. That is
  too small to trust, and it may be filtering out the very pullbacks the signal
  is meant to catch.
- Overlapping signals, survivorship bias in the 897-name universe, no costs, and
  no stop mean this is **not** proof of an edge. It is a reason to keep collecting
  forward signals, not a reason to trade it.

## Decision

- Ship the scanner: raw green/red dots are visible in `scan.md` and `scan.json`.
- Do **not** queue a WaveTrend order. The paper trader still queues A+ breakouts
  only.
- Re-run the study after 3 months of forward signals and add costs/stops before
  considering a strategy change.

Current bar (2026-12-14): 1 raw green dot, **ROST** at $192.96 with `wt1=-64.21`
and `wt2=-64.94`; it is below its trend filter and too expensive for the $150
whole-share account. Tradeable green dots: 0. No candidate is forced.
