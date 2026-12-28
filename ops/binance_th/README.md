# AX Binance TH Read-only / Paper Monitor

This is an isolated adapter. It does not modify the existing US-stock paper trader or its $150 state.

- Exchange: Binance TH (not Binance Global)
- Public endpoint: https://api.binance.th/api/v1/ticker/price
- No API key, account permission, or deposit required for this public-data phase.
- No private endpoints, live orders, withdrawals, transfers, margin, or leverage.
- Initial paper capital: USD 100.
- Maximum deployed principal: USD 10 total.
- Maximum cumulative loss: USD 10.
- First phase only records verified market snapshots and evidence. It does not fabricate fills or claim investment performance.
- Symbols are accepted only if actually returned by Binance TH; no symbol mapping from Binance Global is assumed.

Run:
```bash
python3 ops/binance_th/paper_monitor.py --self-test
python3 ops/binance_th/paper_monitor.py
```

The GitHub Actions workflow is `.github/workflows/ax-binance-th-paper.yml`. It is scheduled every 15 minutes once enabled on the default branch. GitHub may delay scheduled runs; this is not a guaranteed 24/7 execution SLA.
