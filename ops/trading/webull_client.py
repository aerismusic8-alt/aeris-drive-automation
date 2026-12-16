#!/usr/bin/env python3
"""Read-only Webull OpenAPI probe for the trading lane.

Credentials come from the environment, never from this file:
    WEBULL_ENV=test|prod
    WEBULL_APP_KEY=...
    WEBULL_APP_SECRET=...
    WEBULL_ACCOUNT_ID=...   # optional; first account is used

Test and production share the same code; only the endpoint changes. This module
deliberately exposes no order-placement method. Paper orders stay in
`paper_trader.py` until the strategy has a measured edge and K approves live
trading.
"""
from __future__ import annotations

import argparse
import json
import os
import time

ENDPOINTS = {
    "test": "th-api.uat.webullbroker.com",
    "prod": "api.webull.co.th",
}


def _call(fn, *args, **kwargs):
    """Retry the SDK's 429s; shared test accounts are rate-limited."""
    for attempt in range(3):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            if "429" not in text and "TOO_MANY_REQUESTS" not in text:
                raise
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def _client(env: str):
    try:
        from webull.core.client import ApiClient
        from webull.trade.trade_client import TradeClient
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "webull-openapi-python-sdk is missing; "
            "pip install -r requirements.txt"
        ) from exc

    key = os.environ.get("WEBULL_APP_KEY")
    secret = os.environ.get("WEBULL_APP_SECRET")
    if not key or not secret:
        raise SystemExit("WEBULL_APP_KEY and WEBULL_APP_SECRET must be set")
    api = ApiClient(key, secret, "th")
    api.add_endpoint("th", ENDPOINTS[env])
    return TradeClient(api), api


def account_snapshot(env: str = "test") -> dict:
    trade, _ = _client(env)
    accounts = _call(trade.account_v2.get_account_list).json()
    if not accounts:
        raise SystemExit("Webull returned no accounts")
    wanted = os.environ.get("WEBULL_ACCOUNT_ID")
    account = next(
        (a for a in accounts if a["account_id"] == wanted),
        accounts[0],
    )
    account_id = account["account_id"]
    balance = _call(trade.account_v2.get_account_balance, account_id).json()
    positions = _call(trade.account_v2.get_account_position, account_id).json()
    return {
        "env": env,
        "endpoint": ENDPOINTS[env],
        "account": {
            "account_id": account_id,
            "account_number": account.get("account_number"),
            "type": account.get("account_type"),
            "label": account.get("account_label"),
        },
        "balance": {
            "currency": balance.get("total_asset_currency"),
            "market_value": balance.get("total_market_value"),
            "cash": balance.get("total_cash_balance"),
            "unrealized_pnl": balance.get("total_unrealized_profit_loss"),
        },
        "positions": [
            {
                "symbol": p.get("symbol"),
                "quantity": p.get("quantity"),
                "cost": p.get("cost_price"),
                "last": p.get("last_price"),
                "unrealized_pnl": p.get("unrealized_profit_loss"),
            }
            for p in positions
        ],
    }


def quote(symbol: str, env: str = "test") -> dict:
    try:
        from webull.data.data_client import DataClient
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "webull-openapi-python-sdk is missing; "
            "pip install -r requirements.txt"
        ) from exc
    _, api = _client(env)
    data = DataClient(api)
    rows = _call(data.market_data.get_snapshot, [symbol.upper()], "US_STOCK").json()
    if not rows:
        raise SystemExit(f"no snapshot for {symbol}")
    r = rows[0]
    return {
        "symbol": r.get("symbol"),
        "price": r.get("price"),
        "open": r.get("open"),
        "high": r.get("high"),
        "low": r.get("low"),
        "pre_close": r.get("pre_close"),
        "volume": r.get("volume"),
        "trade_status": r.get("trade_status"),
        "time": r.get("quote_time"),
    }


def history(symbol: str, count: int = 5, env: str = "test") -> dict:
    try:
        from webull.data.data_client import DataClient
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "webull-openapi-python-sdk is missing; "
            "pip install -r requirements.txt"
        ) from exc
    _, api = _client(env)
    data = DataClient(api)
    payload = _call(
        data.market_data.get_history_bar, symbol.upper(), "US_STOCK", "D", str(count)
    ).json()
    bars = payload.get("result", [{}])[0].get("result", [])
    return {"symbol": symbol.upper(), "bars": bars}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--env", choices=sorted(ENDPOINTS), default=os.environ.get("WEBULL_ENV", "test"))
    ap.add_argument("--probe", action="store_true", help="account, balance and positions")
    ap.add_argument("--quote", metavar="SYMBOL")
    ap.add_argument("--history", metavar="SYMBOL")
    ap.add_argument("--count", type=int, default=5)
    args = ap.parse_args()
    if args.probe:
        print(json.dumps(account_snapshot(args.env), indent=2))
        return 0
    if args.quote:
        print(json.dumps(quote(args.quote, args.env), indent=2))
        return 0
    if args.history:
        print(json.dumps(history(args.history, args.count, args.env), indent=2))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
