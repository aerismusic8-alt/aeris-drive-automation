# Indicator lab — which TradingView rules survive a fair test

Paper research only. No order, no broker, no paid data. Reproduce with
`python3 ops/trading/indicator_lab.py --report`.

- data: 498 symbols, 2021-12-17 → 2026-12-16 (free Yahoo daily bars)
- split: in-sample before **2024-12-16**, out-of-sample from 2024-12-16
- costs: 0.30% round trip · stop: 2.5 ATR(14) capped at 7% · max hold 20 sessions
- fill: signal at the close of bar t, entry at the open of t+1; a gap through the stop fills at the open
- pass bar (pre-registered): ≥100 trades, **beats SPY over the same dates** in both halves, still beats it without the two best trades, and the monthly-clustered p < 0.0025
- why vs SPY: in a market that rose 61%, any long rule shows a positive mean; only the excess over holding SPY for the same days is signal
- SPY buy-and-hold over the same window: +61.3%

| Rule | n | days | win% | mean% | vs SPY% | ex-top2 vs SPY% | IS vs SPY% | OOS vs SPY% | month p | verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| MFI(14) cross above 20 | 1369 | 14.2 | 44.2 | +0.74 | +0.39 | +0.18 | +0.13 | +0.90 | 0.1875 | WEAK (not significant by month after 20 tests) |
| Keltner upper breakout | 3114 | 13.0 | 38.0 | +0.60 | +0.36 | +0.28 | +0.41 | +0.23 | 0.9269 | WEAK (not significant by month after 20 tests) |
| Supertrend(10,3) flip up | 2983 | 15.1 | 46.8 | +1.14 | +0.33 | +0.24 | +0.35 | +0.28 | 0.9260 | WEAK (not significant by month after 20 tests) |
| Donchian 20d breakout | 4248 | 14.2 | 42.7 | +0.86 | +0.33 | +0.27 | +0.39 | +0.20 | 0.9996 | WEAK (not significant by month after 20 tests) |
| Chandelier Exit(22,3) cross up | 7508 | 9.5 | 33.1 | +0.64 | +0.19 | +0.14 | +0.24 | +0.09 | 0.5456 | WEAK (not significant by month after 20 tests) |
| Aroon(25) up>70 cross | 3307 | 12.4 | 46.5 | +0.87 | +0.15 | +0.10 | +0.30 | -0.14 | 0.4712 | FAIL (loses to SPY in one half) |
| WaveTrend green dot | 905 | 15.5 | 49.4 | +1.55 | +0.10 | -0.04 | -0.33 | +0.90 | 0.2112 | FAIL (loses to SPY in one half) |
| MACD(12,26,9) cross up below zero | 4631 | 12.4 | 39.3 | +0.86 | +0.09 | +0.02 | -0.00 | +0.28 | 0.9670 | FAIL (loses to SPY in one half) |
| Vortex(14) VI+ cross up | 8750 | 8.3 | 36.9 | +0.42 | +0.09 | +0.05 | +0.11 | +0.05 | 0.9706 | WEAK (not significant by month after 20 tests) |
| OBV > SMA20(OBV) with close > SMA50 | 9494 | 8.0 | 34.5 | +0.26 | +0.04 | +0.01 | +0.05 | +0.02 | 0.9561 | WEAK (not significant by month after 20 tests) |
| TSI(25,13) cross up | 6420 | 11.7 | 38.4 | +0.65 | +0.04 | +0.01 | +0.07 | -0.02 | 0.8035 | FAIL (loses to SPY in one half) |
| CCI(20) cross above -100 | 6852 | 9.1 | 55.4 | +0.32 | -0.00 | -0.02 | -0.11 | +0.23 | 0.8411 | FAIL (loses to SPY in one half) |
| StochRSI(14,14) K<20 cross up | 6646 | 8.1 | 55.0 | +0.28 | -0.02 | -0.04 | -0.06 | +0.07 | 0.9232 | FAIL (loses to SPY in one half) |
| Fisher(9) cross up below -1 | 6038 | 6.0 | 37.6 | +0.10 | -0.07 | -0.10 | -0.16 | +0.10 | 0.9819 | FAIL (loses to SPY in one half) |
| Ultimate Osc(7,14,28) cross 30 | 1497 | 14.7 | 46.0 | +0.99 | -0.08 | -0.25 | -0.30 | +0.27 | 0.5638 | FAIL (loses to SPY in one half) |
| ADX/DMI +DI cross with ADX>20 | 2830 | 8.3 | 33.9 | +0.39 | -0.11 | -0.15 | -0.12 | -0.08 | 0.3556 | FAIL (loses to SPY in one half) |
| Hull MA(21) cross up | 17188 | 4.9 | 37.2 | +0.05 | -0.11 | -0.12 | -0.10 | -0.12 | 0.2807 | FAIL (loses to SPY in one half) |
| Bollinger %B below lower band | 1393 | 8.0 | 58.9 | +0.52 | -0.15 | -0.20 | -0.12 | -0.18 | 0.7594 | FAIL (loses to SPY in one half) |
| RSI(2) <10 above 200SMA | 4122 | 3.3 | 59.4 | +0.10 | -0.15 | -0.16 | -0.14 | -0.16 | 0.7048 | FAIL (loses to SPY in one half) |
| Ichimoku tenkan/kijun cross above cloud | 1734 | 11.7 | 36.4 | +0.50 | -0.18 | -0.29 | +0.10 | -0.71 | 0.1381 | FAIL (loses to SPY in one half) |
| **Baseline** (every 20th bar, 10d hold) | 10132 | 8.4 | 49.9 | +0.44 | +0.05 | +0.02 | +0.06 | +0.03 | — | reference |

## Reading

`vs SPY%` is the trade's return minus SPY's return over the same entry and
exit dates. `month p` clusters trades by entry month before testing, because
hundreds of trades on the same market days are not hundreds of observations.
The baseline row is the same universe entered at random and held 10 days; it
should sit near zero vs SPY, which is how a fair benchmark is recognised. A
rule that passes the bar is still a candidate for paper forward-testing,
not an order: the universe is current constituents (survivorship), Yahoo
daily bars cannot order the high and the low inside a session, and twenty
rules were tried, which is exactly how a random one reaches p < 0.05.

## Decision

- No rule cleared the bar, so **no indicator is promoted to an order** and
  the paper trader's order logic stays exactly as it is.
- 7 rule(s) point the right way but cannot be told apart from zero: MFI(14) cross above 20, Donchian 20d breakout, Keltner upper breakout, Supertrend(10,3) flip up, Chandelier Exit(22,3) cross up, Vortex(14) VI+ cross up, OBV > SMA20(OBV) with close > SMA50.
- Donchian, Keltner, MFI, Supertrend stay positive vs SPY at every neighbouring setting,
  so the sign is not a fitted parameter. The size is too small to act on:
  roughly 0.3-0.5% per trade against a 0.30% round trip and a market that
  rose 61%. They belong on the scanner watchlist for forward tracking only.

## Parameter neighbourhood

The four best-looking families re-run one step either side. A rule
that only works at its favourite setting is a fitted parameter.

| Variant | n | mean% | vs SPY% | month p |
|---|---:|---:|---:|---:|
| MFI cross 15 | 610 | +0.54 | +0.14 | 0.3330 |
| MFI cross 20 | 1369 | +0.74 | +0.39 | 0.1875 |
| MFI cross 25 | 2449 | +0.76 | +0.30 | 0.1569 |
| Keltner 1.5 ATR | 4669 | +0.56 | +0.27 | 0.9551 |
| Keltner 2.0 ATR | 3114 | +0.60 | +0.36 | 0.9269 |
| Keltner 2.5 ATR | 1864 | +0.71 | +0.50 | 0.7262 |
| Supertrend 10/2.0 | 5292 | +0.67 | +0.24 | 0.9289 |
| Supertrend 10/3.0 | 2983 | +1.14 | +0.33 | 0.9260 |
| Supertrend 10/4.0 | 1953 | +1.26 | +0.59 | 0.9407 |
| Donchian 15d | 4937 | +0.70 | +0.29 | 0.6722 |
| Donchian 20d | 4248 | +0.86 | +0.33 | 0.9996 |
| Donchian 30d | 3454 | +0.75 | +0.46 | 0.5063 |

