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
- `state.json` — paper cash, positions, closed trades, pending order
- `report.md` — latest public report
- `scan.json` / `scan.md` — latest scan output
- `indicator_lab.py` — 20 community-indicator rules, causal, SPY-relative, `--self-test` / `--report`
- `indicator-study.md` — the indicator study: what survives, what does not, and why
- `strategy-study.md` — the five-trader backtest and its caveats
- `gemini-review.md` — Gemini's preflight review of the paper system
- `cache/` — downloaded bars (gitignored)

## The dashboard (Thai, phone-first)

```bash
./ops/trading/desk-up.sh                     # idempotent, serves :12000
python3 ops/trading/webui.py --port 12000 --self-test
```

The launcher skips a port that is already taken (noVNC holds 12000 and the live
view 12001 when the cloud desktop is up), so it never steals the desktop's link.
`webui.py` is the window on the paper account and AR's hand on it. It is
server-rendered with no external asset, so it works on the sandbox link with no
network of its own: equity and the sparkline, open positions, the pending order,
closed trades, the last scan, AR's written note, and the indicator study result.
The one button that acts is **"ให้ AR รันรอบใหม่"**, which runs
`paper_trader.py --once` — paper only, one cycle at a time (a second click is
refused by a lock and a 120 s cooldown), and it appends AR's note for the run.
Nothing here can place a real order; the lane holds no broker credential.

The page is pinned by `test_trading_webui_is_the_window_and_the_hands`: every
number must come from `state.json` (a template literal would fail), a position
must appear, the page must be Thai, and it must reference no `http(s)://` asset.

## Indicator lab — what the twenty rules say

`indicator_lab.py --report` tests RSI(2), Bollinger %B, StochRSI, MFI, CCI,
Donchian, Keltner, Supertrend, MACD, ADX/DMI, Ichimoku, Aroon, Fisher, Hull MA,
Chandelier Exit, Ultimate Oscillator, TSI, Vortex, OBV and WaveTrend on five
years of free daily bars, with 0.30% round trip, a 2.5 ATR stop and a 20-session
hold. Signal on the close, fill on the next open.

Two rules keep the result honest, and both are pinned by tests:

- **Beats SPY over the same dates**, not just "made money". In a window where
  SPY rose 61%, every long rule has a positive mean; only the excess is signal.
- **Clustered by entry month.** Hundreds of trades on the same market days are
  not hundreds of observations, so the t-test runs on monthly means.

Measured 2026-12-17 (498 symbols, 2021-12-17 → 2026-12-16): **no rule cleared
the bar.** MFI, Keltner, Supertrend and Donchian stay positive vs SPY at every
neighbouring parameter setting (+0.14 to +0.59% per trade) but the monthly test
cannot separate that from zero (p 0.15–0.99). They are watchlist material, not
orders. RSI(2) and Bollinger %B — the classic mean-reversion pair — lose to SPY
by 0.15% per trade after costs, which is the whole round trip.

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
