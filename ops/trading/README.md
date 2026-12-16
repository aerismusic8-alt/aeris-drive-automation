# Paper trading — daily-bar growth account

Paper only. No broker credentials, no real order, no paid data or API. The
workflow runs after the US close, reads Yahoo's public daily bars, and advances
one paper account by one completed session.

## Rules

- Starting capital: **$150**
- Max **1 position**, max ~50% of cash, whole shares
- Risk **2–3%** of equity per trade
- Entry: A+ breakout above the prior 20-day high, next session, stop-limit
- Stop: 2.5 ATR below the signal close, capped at 7% risk
- Target: 2R; stop moves to breakeven at +1R
- **Cash is a position** when no A+ setup exists
- Real money stays off until 20+ paper trades and explicit owner approval

## Files

- `paper_trader.py` — daily cycle, state, report, `--self-test`
- `fetch_market_data.py` — free Yahoo daily bars for S&P 500 + S&P 400 + SPY
- `scan_growth.py` — Minervini-style A+ filter + WaveTrend candidates
- `wavetrend.py` — WaveTrend Oscillator [LazyBear], causal daily-bar signal
- `webull_client.py` — read-only Webull OpenAPI probe (test environment verified)
- `webull-setup.md` — Webull endpoint, credentials and limits
- `state.json` — paper cash, positions, closed trades, pending order
- `report.md` — latest public report
- `scan.json` / `scan.md` — latest scan output
- `strategy-study.md` — the five-trader backtest and its caveats
- `gemini-review.md` — Gemini's preflight review of the paper system
- `cache/` — downloaded bars (gitignored)

## WaveTrend [LazyBear] scanner

TradingView settings: `n1=10`, `n2=21`, `sma=4`. The scanner uses the same
formula:

```
ap  = (high + low + close) / 3
esa = EMA(ap, 10)
d   = EMA(abs(ap - esa), 10)
ci  = (ap - esa) / (0.015 * d)
wt1 = EMA(ci, 21)
wt2 = SMA(wt1, 4)
```

- **Green dot:** `wt1` crosses above `wt2` while `wt1 < -60`.
- **Red dot:** `wt1` crosses below `wt2` while `wt1 > 60`.
- A signal is read from the **last completed bar**; the entry is the **next
  session's open**. No future bar is used.
- `scan.md` has two lists: **raw green dots** (watch-only) and **tradeable**
  green dots (green + uptrend + liquidity + price <= $75).
- WaveTrend is a **research filter**, not an order. The paper trader still
  queues A+ breakouts only; a WaveTrend signal never creates an order by itself.

Current cached scan (2026-12-14): 1 raw green dot (ROST, below its trend
filter), 0 tradeable. No candidate is forced when the filter says no.

The first event study is in `wavetrend-study.md`: raw green dots beat the
filtered baseline in this cache, but the trend filter sample is only 34 and
negative, and survivorship/costs are not solved. That is not an edge yet; it is
why WaveTrend stays a scanner, not an order.

Run:

```bash
python3 ops/trading/wavetrend.py
python3 ops/trading/scan_growth.py
```

## Webull OpenAPI (test environment)

Webull TH's free OpenAPI is connected read-only in the test environment:

```bash
export WEBULL_ENV=test
export WEBULL_APP_KEY='...'
export WEBULL_APP_SECRET='...'
python3 ops/trading/webull_client.py --probe
python3 ops/trading/webull_client.py --quote AAPL
```

Verified on 2026-12-16: account list, balance, positions, `AAPL` snapshot and
daily bars all return HTTP 200. The test account is shared and funded with a
test balance, so it is a connectivity check, not a model of this $150 account.
Production needs a real account plus an approved API application (1–2 business
days); see `webull-setup.md`. No order method is exposed.

## Execution realism

- Worst-case first: if a daily bar hits both the stop and the target, the stop wins.
- A gap above the stop-limit is a missed fill, never a chase.
- A gap below the stop exits at the open, not at the stop.
- Costs: 0.10% commission + 0.20% slippage per side.
- If the individual-stock bar date does not match SPY's completed session, the
  rail writes a stale-data warning and makes **no decision**.

## Gemini verdict (2026-12-16)

**Not ready for real money.** The rail and record-keeping pass; the strategy
math does not yet.

- Fixed after the review: 21:45 UTC cron, worst-case-first bars, gap handling,
  0.20% slippage per side, stale stock/SPY bar guard.
- Still open: whole-share math on a $150 account, the 2R hard target versus an
  outlier-driven edge, and survivorship bias in the 897-name universe.
- Go-live gate: 25–30 closed trades, expectancy > +0.20R after costs, skipped
  A+ signals < 30%, and 8 stable weeks. Until then this stays paper-only.

## Run

```bash
python3 ops/trading/paper_trader.py --self-test
python3 ops/trading/paper_trader.py --once
```

The GitHub Actions rail is `.github/workflows/ax-paper-trader.yml`; it runs at
21:45 UTC on weekdays (after the US close in both DST regimes) and commits the
new state and report.
