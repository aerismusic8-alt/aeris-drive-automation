#!/usr/bin/env python3
"""Webull TH read-only US stock/ETF snapshot adapter. No trading/account client."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state.json"
REPORT = ROOT / "report.md"
EVIDENCE = ROOT / "evidence.jsonl"
MODE = "PAPER_ONLY"
REGION = "th"
CATEGORY = "US_STOCK"
SDK_VERSION = "3.0.4"


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def parse_symbols(raw: str) -> list[str]:
    symbols = list(dict.fromkeys(x.strip().upper() for x in raw.split(",") if x.strip()))
    if not symbols:
        raise ValueError("WEBULL_SYMBOLS must contain at least one US stock/ETF symbol")
    if len(symbols) > 50:
        raise ValueError("At most 50 symbols per snapshot")
    return symbols


def validate_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, (dict, list)) or not payload:
        raise ValueError("Webull returned an empty or unsupported snapshot payload")
    return {"payload": payload, "payload_sha256": hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()
    ).hexdigest()}


def self_test() -> None:
    assert MODE == "PAPER_ONLY" and REGION == "th" and CATEGORY == "US_STOCK"
    assert parse_symbols("aapl, MSFT,AAPL") == ["AAPL", "MSFT"]
    assert len(parse_symbols(",".join(f"S{i}" for i in range(50)))) == 50
    try:
        parse_symbols(" , ")
        raise AssertionError("empty symbol list was accepted")
    except ValueError:
        pass
    sample = validate_payload({"data": [{"symbol": "AAPL", "price": "100.0"}]})
    assert len(sample["payload_sha256"]) == 64
    try:
        validate_payload({})
        raise AssertionError("empty payload was accepted")
    except ValueError:
        pass
    # This module deliberately has no TradeClient, order, account, withdrawal or transfer imports.
    print("WEBULL_TH_SELF_TEST=PASS; PAPER_ONLY; US_STOCK snapshots only; no trading client")


def load_client():
    app_key = os.environ.get("WEBULL_APP_KEY", "").strip()
    app_secret = os.environ.get("WEBULL_APP_SECRET", "").strip()
    region = os.environ.get("WEBULL_REGION_ID", REGION).strip().lower()
    environment = os.environ.get("WEBULL_ENVIRONMENT", "uat").strip().lower()
    if not app_key or not app_secret:
        raise RuntimeError("BLOCKED: WEBULL_APP_KEY / WEBULL_APP_SECRET are not configured")
    if region != REGION:
        raise RuntimeError("Fail-closed: this adapter only accepts WEBULL_REGION_ID=th")
    if environment not in {"prod", "uat"}:
        raise RuntimeError("WEBULL_ENVIRONMENT must be prod or uat")

    try:
        from webull.core.client import ApiClient
        from webull.data.data_client import DataClient
        from webull.core.common.api_type import QUOTES
    except ImportError as exc:
        raise RuntimeError(f"Install webull-openapi-python-sdk=={SDK_VERSION}: {exc}") from exc

    client = ApiClient(app_key, app_secret, REGION)
    if environment == "uat":
        # Webull TH UAT uses the documented regional API and quotes host.
        uat_host = "th-api.uat.webullbroker.com"
        client.add_endpoint(REGION, uat_host)
        client.add_endpoint(REGION, uat_host, QUOTES)
    token_dir = os.environ.get("WEBULL_TOKEN_DIR", "").strip()
    if token_dir:
        client.set_token_dir(token_dir)
    data_client = DataClient(client)
    return data_client, environment


def append_evidence(event: dict[str, Any]) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    with EVIDENCE.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")


def run() -> None:
    if MODE != "PAPER_ONLY":
        raise RuntimeError("Safety invariant failed")
    symbols = parse_symbols(os.environ.get("WEBULL_SYMBOLS", ""))
    data_client, environment = load_client()
    response = data_client.market_data.get_snapshot(symbols=symbols, category=CATEGORY)
    status = getattr(response, "status_code", None)
    if status != 200:
        raise RuntimeError(f"Webull snapshot request failed; HTTP status={status}")
    payload = response.json()
    checked = validate_payload(payload)
    event = {
        "timestamp_utc": utcnow(),
        "type": "WEBULL_TH_US_STOCK_SNAPSHOT",
        "mode": MODE,
        "region": REGION,
        "environment": environment,
        "category": CATEGORY,
        "requested_symbols": symbols,
        "source_host": "api.webull.co.th",
        "http_status": status,
        "payload_sha256": checked["payload_sha256"],
        "payload": checked["payload"],
        "entitlement_status": "NOT_INFERRED_FROM_HTTP_200",
        "market_data_delay": "UNKNOWN_UNTIL_CONFIRMED_FROM_RESPONSE_OR_ACCOUNT",
    }
    append_evidence(event)
    state = {
        "mode": MODE,
        "adapter": "WEBULL_TH",
        "status": "SNAPSHOT_COLLECTED_ENTITLEMENT_UNVERIFIED",
        "region": REGION,
        "category": CATEGORY,
        "environment": environment,
        "requested_symbols": symbols,
        "last_timestamp_utc": event["timestamp_utc"],
        "last_payload_sha256": event["payload_sha256"],
        "market_data_delay": event["market_data_delay"],
        "entitlement_status": event["entitlement_status"],
        "trading_enabled": False,
        "account_data_enabled": False,
    }
    STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    REPORT.write_text(
        "# AX Webull TH — Read-only Market Data\n\n"
        "**PAPER ONLY. No account endpoints. No trading client. No orders.**\n\n"
        f"- Timestamp UTC: {event['timestamp_utc']}\n"
        f"- Environment: {environment}\n"
        f"- Symbols requested: {', '.join(symbols)}\n"
        f"- HTTP status: {status}\n"
        f"- Payload SHA-256: {event['payload_sha256']}\n"
        "- Market-data entitlement/delay: NOT VERIFIED\n",
        encoding="utf-8",
    )
    print(json.dumps({"status": state["status"], "mode": MODE,
                      "symbols": symbols, "payload_sha256": event["payload_sha256"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    try:
        self_test() if args.self_test else run()
    except Exception as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        raise SystemExit(2)
