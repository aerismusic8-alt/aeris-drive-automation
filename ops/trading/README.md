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
- `scan_growth.py` — Minervini-style A+ filter
- `state.json` — paper cash, positions, closed trades, pending order
- `report.md` — latest public report
- `scan.json` / `scan.md` — latest scan output
- `strategy-study.md` — the five-trader backtest and its caveats
- `cache/` — downloaded bars (gitignored)

## Run

```bash
python3 ops/trading/paper_trader.py --self-test
python3 ops/trading/paper_trader.py --once
```

The GitHub Actions rail is `.github/workflows/ax-paper-trader.yml`; it runs at
21:10 UTC on weekdays (after the US close in both DST regimes) and commits the
new state and report.
