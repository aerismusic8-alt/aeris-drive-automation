#!/usr/bin/env python3
"""Long-only, deterministic paper strategy. Never connects to trading endpoints."""
from __future__ import annotations
import datetime as dt
import json, tempfile
from pathlib import Path

SYMBOL = "BTCUSDT"
FAST = 20
SLOW = 50
MAX_DEPLOYED_USD = 10.0
FEE_RATE = 0.001
SLIPPAGE_RATE = 0.001
USDT_USD_ASSUMPTION = 1.0
# Reject CI push bursts as strategy bars; allow small scheduler jitter.
MIN_BAR_INTERVAL_SECONDS = 14 * 60


def history(evidence_path: Path) -> list[tuple[str, float]]:
    rows = []
    if not evidence_path.exists():
        return rows
    for line in evidence_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        price = item.get("symbols", {}).get(SYMBOL, {}).get("price")
        stamp = item.get("timestamp_utc")
        if stamp and isinstance(price, (int, float)) and price > 0:
            rows.append((stamp, float(price)))
    # Preserve one observation per timestamp, then enforce near-15-minute spacing.
    # Push-triggered CI bursts must not accelerate strategy warm-up.
    unique = {stamp: price for stamp, price in rows}
    ordered = sorted(unique.items())
    accepted: list[tuple[str, float]] = []
    last_time: dt.datetime | None = None
    for stamp, price in ordered:
        try:
            parsed = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if parsed.tzinfo is None:
            continue
        if last_time is None or (parsed - last_time).total_seconds() >= MIN_BAR_INTERVAL_SECONDS:
            accepted.append((stamp, price))
            last_time = parsed
    return accepted


def sma(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("insufficient observations")
    return sum(values[-period:]) / period


def apply_strategy(state: dict, evidence_path: Path, current_prices: dict) -> dict:
    """Apply at most one simulated action; all amounts are USD-equivalent estimates."""
    state.setdefault("strategy", {
        "name": "BTCUSDT SMA20/50 crossover",
        "status": "WARMUP",
        "bars_required": SLOW + 1,
        "bars_available": 0,
        "fee_rate": FEE_RATE,
        "slippage_rate": SLIPPAGE_RATE,
        "quote_conversion_assumption": "1 USDT = 1 USD (approximation)",
        "last_signal": "NONE"
    })
    rows = history(evidence_path)
    state["strategy"]["bars_available"] = len(rows)
    if SYMBOL not in current_prices:
        state["strategy"]["status"] = "WAITING_FOR_MARKET_DATA"
        return state
    if len(rows) < SLOW + 1:
        state["strategy"]["status"] = "WARMUP"
        state["strategy"]["last_signal"] = "INSUFFICIENT_HISTORY"
        return state

    closes = [price for _, price in rows]
    fast_now = sma(closes, FAST)
    slow_now = sma(closes, SLOW)
    fast_prev = sum(closes[-FAST-1:-1]) / FAST
    slow_prev = sum(closes[-SLOW-1:-1]) / SLOW
    cross_up = fast_prev <= slow_prev and fast_now > slow_now
    cross_down = fast_prev >= slow_prev and fast_now < slow_now
    pos = state.setdefault("positions", {}).get(SYMBOL)
    price = float(current_prices[SYMBOL]) * USDT_USD_ASSUMPTION
    events = state.setdefault("events", [])

    # Estimate liquidation NAV before any new action, including exit fee/slippage.
    position_value = 0.0
    if pos is not None:
        position_value = float(pos["quantity"]) * price * (1 - SLIPPAGE_RATE) * (1 - FEE_RATE)
    liquidation_nav = float(state["cash_usd"]) + position_value
    loss_used = max(0.0, float(state.get("initial_capital_usd", 100.0)) - liquidation_nav)
    if state.get("hard_stop") or loss_used >= float(state.get("max_loss_usd", 10.0)):
        # Paper-only liquidation at the current snapshot; gaps can still exceed the
        # threshold between observations, so this is a monitoring stop, not a guarantee.
        if pos is not None:
            fill = price * (1 - SLIPPAGE_RATE)
            gross = float(pos["quantity"]) * fill
            fee = gross * FEE_RATE
            proceeds = gross - fee
            state["cash_usd"] = round(float(state["cash_usd"]) + proceeds, 8)
            events.append({"type":"PAPER_RISK_STOP_EXIT","symbol":SYMBOL,"time_utc":rows[-1][0],
                           "reference_price":price,"fill_price":fill,"gross_proceeds_usd":gross,
                           "fee_usd":fee,"realized_pnl_usd":proceeds-float(pos["cost_usd"])-float(pos.get("entry_fee_usd",0))})
            del state["positions"][SYMBOL]
        state["hard_stop"] = True
        state["strategy"]["status"] = "HARD_STOP"
        state["strategy"]["last_signal"] = "MAX_LOSS_STOP"
        return state

    if pos is None and cross_up:
        deployed = sum(float(p.get("cost_usd", 0)) for p in state["positions"].values())
        notional = min(MAX_DEPLOYED_USD, float(state["max_deployed_usd"]) - deployed)
        # Fee is charged in addition to notional; preserve a positive cash reserve.
        if notional > 0 and float(state["cash_usd"]) >= notional * (1 + FEE_RATE):
            fill = price * (1 + SLIPPAGE_RATE)
            fee = notional * FEE_RATE
            qty = notional / fill
            state["cash_usd"] = round(float(state["cash_usd"]) - notional - fee, 8)
            state["positions"][SYMBOL] = {
                "quantity": qty, "cost_usd": notional, "entry_price": fill,
                "entry_fee_usd": fee, "entry_time_utc": rows[-1][0]
            }
            events.append({"type":"PAPER_BUY","symbol":SYMBOL,"time_utc":rows[-1][0],
                           "reference_price":price,"fill_price":fill,"notional_usd":notional,
                           "fee_usd":fee,"slippage_rate":SLIPPAGE_RATE})
            state["strategy"]["last_signal"] = "CROSS_UP_BUY"
    elif pos is not None and cross_down:
        fill = price * (1 - SLIPPAGE_RATE)
        gross = float(pos["quantity"]) * fill
        fee = gross * FEE_RATE
        proceeds = gross - fee
        state["cash_usd"] = round(float(state["cash_usd"]) + proceeds, 8)
        events.append({"type":"PAPER_SELL","symbol":SYMBOL,"time_utc":rows[-1][0],
                       "reference_price":price,"fill_price":fill,"gross_proceeds_usd":gross,
                       "fee_usd":fee,"realized_pnl_usd":proceeds-float(pos["cost_usd"])-float(pos.get("entry_fee_usd",0))})
        del state["positions"][SYMBOL]
        state["strategy"]["last_signal"] = "CROSS_DOWN_SELL"
    else:
        state["strategy"]["last_signal"] = "HOLD"

    state["strategy"]["status"] = "ACTIVE"
    state["strategy"]["fast_sma"] = round(fast_now, 8)
    state["strategy"]["slow_sma"] = round(slow_now, 8)
    state["strategy"]["last_bar_utc"] = rows[-1][0]
    return state


def self_test() -> None:
    assert sma(list(range(1, 21)), 20) == 10.5
    assert FEE_RATE == 0.001 and SLIPPAGE_RATE == 0.001
    assert MAX_DEPLOYED_USD <= 10.0
    assert MIN_BAR_INTERVAL_SECONDS == 14 * 60
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "evidence.jsonl"
        base = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)

        def write_bars(prices: list[float], spacing_minutes: int) -> None:
            records = []
            for i, price in enumerate(prices):
                stamp = (base + dt.timedelta(minutes=i * spacing_minutes)).isoformat()
                records.append(json.dumps({"timestamp_utc": stamp,
                    "symbols": {SYMBOL: {"price": price}}}))
            path.write_text("\n".join(records) + "\n", encoding="utf-8")

        # A burst of 51 snapshots one minute apart must not satisfy warm-up.
        write_bars([100.0] * 50 + [101.0], 1)
        burst_state = {"initial_capital_usd":100.0,"cash_usd":100.0,"max_deployed_usd":10.0,
                       "max_loss_usd":10.0,"positions":{},"events":[],"hard_stop":False,"strategy":{}}
        apply_strategy(burst_state, path, {SYMBOL:101.0})
        assert burst_state["strategy"]["bars_available"] < SLOW + 1
        assert burst_state["strategy"]["status"] == "WARMUP"
        assert not burst_state["positions"]

        # 51 correctly spaced observations create a deterministic bullish crossover.
        write_bars([100.0] * 50 + [101.0], 15)
        state = {"initial_capital_usd":100.0,"cash_usd":100.0,"max_deployed_usd":10.0,
                 "max_loss_usd":10.0,"positions":{},"events":[],"hard_stop":False,"strategy":{}}
        apply_strategy(state, path, {SYMBOL:101.0})
        assert len(state["positions"]) == 1 and state["events"][-1]["type"] == "PAPER_BUY"
        buy = state["events"][-1]
        assert abs(buy["fee_usd"] - 0.01) < 1e-8
        assert buy["fill_price"] > buy["reference_price"]

        # A mark-to-market loss at/over the $10 budget must force paper liquidation.
        loss_state = json.loads(json.dumps(state))
        write_bars([100.0] * 50 + [0.1], 15)
        apply_strategy(loss_state, path, {SYMBOL:0.1})
        assert loss_state["hard_stop"] is True
        assert not loss_state["positions"]
        assert loss_state["events"][-1]["type"] == "PAPER_RISK_STOP_EXIT"

        # A bearish cross with a held position must close it and charge the exit fee.
        write_bars([100.0] * 50 + [99.0], 15)
        state["strategy"] = {}
        apply_strategy(state, path, {SYMBOL:99.0})
        assert not state["positions"] and state["events"][-1]["type"] == "PAPER_SELL"
        sell = state["events"][-1]
        assert sell["fee_usd"] > 0 and sell["fill_price"] < sell["reference_price"]

        # A pre-triggered loss stop must block any new position.
        state["hard_stop"] = True
        state["positions"] = {}
        state["strategy"] = {}
        apply_strategy(state, path, {SYMBOL:99.0})
        assert not state["positions"] and state["strategy"]["status"] == "HARD_STOP"
    print("PAPER_STRATEGY_SELF_TEST=PASS; interval guard; BUY/SELL/fees/slippage/hard-stop; PAPER_ONLY")
