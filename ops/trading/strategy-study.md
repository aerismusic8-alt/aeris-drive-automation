# Trader strategy study and backtest

## What was studied
Rules were paraphrased from books, interviews and public summaries; no paid data or paid API was used.

| Trader | Source | Mechanical rule tested |
|---|---|---|
| Mark Minervini | *Trade Like a Stock Market Wizard*; public Trend Template interviews | Price > SMA50 > SMA150 > SMA200; SMA200 rising; near 52W high; 6M momentum > 0; breakout above 20D high on volume |
| William O'Neil | *How to Make Money in Stocks* (CAN SLIM) | Price > SMA50 > SMA200; within 15% of 52W high; 3M momentum > 5%; breakout above 20D high on volume |
| Stan Weinstein | *Secrets for Profiting in Bull and Bear Markets* | Price above rising 30-week MA (SMA150); breakout above 20D high; exit below SMA150 |
| Larry Connors | *Short Term Trading Strategies That Work* (RSI-2) | Price > SMA200; RSI(2) < 10; exit above SMA5 or after 2 weeks |
| Nicolas Darvas | *How I Made $2,000,000 in the Stock Market* | Box breakout above 20D high; stop at box bottom; exit below SMA50 |

## Backtest setup
- Period: 2022-10-28 to 2026-12-14 (~4.1 years, weekly decisions; 200-day warm-up consumed the first 45 weeks of the downloaded data)
- Universe: current S&P 500 constituents (survivorship bias)
- Capital: $150; max 2 positions; whole shares; max $75/share
- Entry: next Monday open; signal at Friday close
- Costs: 0.15% per side (commission + slippage)
- Stops: strategy-specific; checked against next week's low
- Benchmark: SPY buy-and-hold
- Reproduce: the historical replay used the same daily-bar fetcher; the live rail is `ops/trading/paper_trader.py` (paper only).

## Results
| Strategy | Total return | Max drawdown | Trades | Win rate | Ex-top-2 winners |
|---|---:|---:|---:|---:|---:|
| SPY | +97.6% | -16.9% | — | — | — |
| Minervini | +159.2% | -23.5% | 35 | 40.0% | +19.6% |
| O'Neil | +179.8% | -38.9% | 37 | 40.5% | +15.2% |
| Weinstein | +460.0% | -37.8% | 18 | 44.4% | +30.5% |
| Connors RSI2 | +76.1% | -19.9% | 276 | 60.9% | +33.9% |
| Darvas | +43.2% | -29.6% | 43 | 32.6% | +0.5% |

## Key finding
The high raw returns are outlier-driven:
- Weinstein: SNDK +$461 and PLTR +$249 on a $150 account.
- O'Neil: SNDK +$245.
- Minervini: PLTR +$109 and INTC +$95.
- Connors: MRNA +$80.

After removing the two best symbols per strategy, every strategy falls below SPY. With $150 and only two positions, one or two outliers decide the result.

## Verdict
Do **not** put real money on these rules yet. The backtest is useful for learning, but it does not prove an edge. Next steps: forward paper test for 8-12 weeks, at least 30 trades, then re-test with more capital and 5+ positions.

Caveats: survivorship bias, Yahoo data quality, limit-order fill assumption, taxes excluded, and only 18-37 trades for four of the five strategies. Adjusted prices include dividends.
