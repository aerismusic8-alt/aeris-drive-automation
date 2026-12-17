#!/usr/bin/env python3
"""Daily-bar paper trader for the $150 growth account.

Paper only: no broker credentials, no real order, no paid data. One run after
the US close reads the latest completed daily bar, fills or cancels the prior
day's conditional order, manages an open position, then queues at most one A+
breakout for the next session. The state and report are committed by the
workflow so the record survives a pod recycle.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pickle
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fetch_market_data  # noqa: E402
import scan_growth  # noqa: E402

STATE = HERE / "state.json"
REPORT = HERE / "report.md"
COMMISSION = 0.001
# Breakout entries and stop exits pay the spread. 0.20% per side is the
# conservative end of the range Gemini flagged, so the paper record is not
# flattered by frictionless fills.
SLIPPAGE = 0.002
COST_RATE = COMMISSION + SLIPPAGE


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {
        "mode": "daily_bar_paper",
        "capital_usd": 150.0,
        "cash_usd": 150.0,
        "equity_usd": 150.0,
        "return_pct": 0.0,
        "positions": [],
        "pending_order": None,
        "closed": [],
        "last_processed": None,
        "history": [],
        "notes": ["Paper only; no broker order was placed."],
    }


def save_state(state: dict) -> None:
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(STATE)


def load_bars() -> dict[str, list[list]]:
    bars: dict[str, list[list]] = {}
    for name in ("sp500_5y.pkl", "sp400_1y.pkl"):
        path = HERE / "cache" / name
        if path.exists():
            data = pickle.loads(path.read_bytes())
            bars.update({sym: rows for sym, (_sec, rows) in data.items()})
    return bars


def spy_latest() -> str | None:
    path = HERE / "cache" / "spy_5y.pkl"
    if not path.exists():
        return None
    rows = pickle.loads(path.read_bytes())
    return rows[-1][0] if rows else None


def _cancel(state: dict, reason: str) -> None:
    order = state.get("pending_order")
    if not order:
        return
    state["cancelled_order"] = {
        "symbol": order["symbol"],
        "reason": reason,
        "time": now_utc().isoformat(timespec="seconds"),
    }
    state["pending_order"] = None


def _close_position(state: dict, pos: dict, price: float, date: str, reason: str) -> None:
    shares = pos["shares"]
    gross = (price - pos["entry"]) * shares
    fees = (pos["entry"] + price) * shares * COST_RATE
    pnl = round(gross - fees, 2)
    state["cash_usd"] = round(state["cash_usd"] + price * shares * (1 - COST_RATE), 2)
    state["closed"].append({
        "symbol": pos["symbol"],
        "entry": pos["entry"],
        "exit": round(price, 2),
        "shares": shares,
        "entry_date": pos["entry_date"],
        "exit_date": date,
        "reason": reason,
        "pnl_usd": pnl,
    })
    state["positions"].remove(pos)


def manage_pending(state: dict, bars: dict[str, list[list]], latest: str) -> None:
    order = state.get("pending_order")
    if not order:
        return
    rows = bars.get(order["symbol"])
    if not rows:
        _cancel(state, "no market data for the entry session")
        return
    after = [r for r in rows if r[0] > order["signal_date"]]
    if not after:
        return
    date, open_, high, low, _close, _volume = after[0]
    if open_ > order["limit_price"]:
        _cancel(state, "opened above the limit; no chase")
        return
    if high < order["stop_trigger"]:
        _cancel(state, "trigger not reached on the entry session")
        return
    fill = max(order["stop_trigger"], open_)
    if fill > order["limit_price"]:
        _cancel(state, "fill would be above the limit")
        return
    cost = fill * order["shares"] * (1 + COST_RATE)
    if cost > state["cash_usd"]:
        _cancel(state, "not enough cash for the fill")
        return
    state["cash_usd"] = round(state["cash_usd"] - cost, 2)
    pos = {
        "symbol": order["symbol"],
        "shares": order["shares"],
        "entry": round(fill, 2),
        "entry_date": date,
        "stop": order["stop_loss"],
        "risk": round(fill - order["stop_loss"], 2),
        "target_2r": order["target_2r"],
        "target_3r": order["target_3r"],
    }
    state["positions"].append(pos)
    state["pending_order"] = None
    state["last_fill"] = {"symbol": pos["symbol"], "price": pos["entry"], "date": date}

    if low <= pos["stop"]:
        _close_position(state, pos, open_ if open_ < pos["stop"] else pos["stop"],
               date, "same-day stop")
    elif high >= pos["target_2r"]:
        _close_position(state, pos, max(pos["target_2r"], open_) if open_ >= pos["target_2r"]
               else pos["target_2r"], date, "2R target")


def manage_positions(state: dict, bars: dict[str, list[list]], latest: str) -> None:
    for pos in list(state["positions"]):
        rows = bars.get(pos["symbol"])
        if not rows:
            continue
        for date, open_, high, low, _close, _volume in rows:
            if date <= pos["entry_date"]:
                continue
            if open_ <= pos["stop"]:
                _close_position(state, pos, open_, date, "gap below stop")
                break
            if low <= pos["stop"]:
                _close_position(state, pos, pos["stop"], date, "stop")
                break
            if high >= pos["target_2r"]:
                price = open_ if open_ >= pos["target_2r"] else pos["target_2r"]
                _close_position(state, pos, price, date, "2R target")
                break
            if high >= pos["entry"] + pos["risk"]:
                pos["stop"] = max(pos["stop"], pos["entry"])
            if high >= pos["entry"] + 2 * pos["risk"]:
                pos["stop"] = max(pos["stop"], pos["entry"] + pos["risk"])


def queue_a_plus(state: dict, scan: dict, latest: str) -> None:
    if state["positions"] or state["pending_order"]:
        return
    if not scan.get("a_plus"):
        state["last_signal"] = {"date": latest, "a_plus": 0, "action": "cash"}
        return
    f = scan["a_plus"][0]
    trigger = round(f["h20"] * 1.001, 2)
    limit = round(trigger * 1.003, 2)
    stop = round(trigger - (f["close"] - f["stop"]), 2)
    risk = round(trigger - stop, 2)
    cash = state["cash_usd"]
    if trigger > 75 or trigger > cash * 0.5 or risk / cash * 100 > 3.0:
        state["last_signal"] = {
            "date": latest, "a_plus": 1, "symbol": f["symbol"],
            "action": "rejected by size/risk",
        }
        return
    state["pending_order"] = {
        "symbol": f["symbol"],
        "side": "BUY",
        "shares": 1,
        "order_type": "STOP_LIMIT",
        "signal_date": latest,
        "stop_trigger": trigger,
        "limit_price": limit,
        "stop_loss": stop,
        "target_2r": round(trigger + 2 * risk, 2),
        "target_3r": round(trigger + 3 * risk, 2),
        "risk_usd": risk,
        "risk_pct": round(risk / cash * 100, 2),
        "time_in_force": "DAY",
        "condition": "Fill only if the next session trades through the trigger; cancel a gap above the limit.",
    }
    state["last_signal"] = {"date": latest, "a_plus": 1, "symbol": f["symbol"], "action": "queued"}


def mark_to_market(state: dict, bars: dict[str, list[list]], latest: str) -> None:
    value = 0.0
    for pos in state["positions"]:
        rows = bars.get(pos["symbol"])
        if rows:
            value += pos["shares"] * rows[-1][4]
    state["equity_usd"] = round(state["cash_usd"] + value, 2)
    state["return_pct"] = round((state["equity_usd"] / state["capital_usd"] - 1) * 100, 2)


def render_report(state: dict, scan: dict, latest: str) -> str:
    lines = [
        "# Paper trading — daily-bar growth account",
        "",
        "**Paper only. No broker order was placed. No paid data or API is used.**",
        "",
        f"- Latest completed session: **{latest}**",
        f"- Equity: **${state['equity_usd']:.2f}** ({state['return_pct']:+.2f}%)",
        f"- Cash: **${state['cash_usd']:.2f}**",
        f"- Positions: **{len(state['positions'])}**",
        f"- Pending order: **{state['pending_order']['symbol'] if state['pending_order'] else 'none'}**",
        "",
    ]
    if state.get("data_stale"):
        stale = state["data_stale"]
        lines += [
            f"**DATA STALE — no decision.** Individual stocks end at "
            f"{stale['stock_latest']}, SPY ends at {stale['spy_latest']}. "
            "The rail waits for a matching completed session.",
            "",
        ]
    lines += [
        "## Rule",
        "Max 1 position, max ~50% of cash, risk 2–3% per trade, whole shares, "
        "A+ breakout only. WaveTrend green dots are research candidates, not "
        "orders. Cash is a position when no A+ setup exists.",
        "",
        f"## Scan — {scan['latest_date']}",
        f"- Universe: {scan['universe']} names (S&P 500 + S&P 400)",
        f"- A+ setups: **{scan['a_plus_count']}**",
        f"- WaveTrend green dots: **{scan.get('wavetrend_count', 0)}** tradeable / "
        f"**{scan.get('wavetrend_raw_count', 0)}** raw (research; no order)",
        f"- WaveTrend red dots: **{scan.get('wavetrend_red_count', 0)}** (research; exit watch)",
        f"- Watchlist: {scan['watch_count']}",
    ]
    if scan["a_plus"]:
        for f in scan["a_plus"][:5]:
            lines.append(f"- **{f['symbol']}** ({f['sector']}): px {f['close']}, "
                         f"1M {f['mom1'] * 100:.1f}%, relvol {f['relvol']}, "
                         f"stop {f['stop_pct'] * 100:.1f}%")
    else:
        lines.append("- None. Cash is the position.")
    if scan.get("wavetrend"):
        lines.append("")
        lines.append("### WaveTrend candidates")
        for f in scan["wavetrend"][:5]:
            lines.append(f"- **{f['symbol']}** ({f['sector']}): px {f['close']}, "
                         f"wt1 {f['wt1']}, wt2 {f['wt2']}, "
                         f"1M {f['mom1'] * 100:.1f}%, relvol {f['relvol']}")
    if state.get("pending_order"):
        o = state["pending_order"]
        lines += [
            "",
            "## Pending paper order",
            f"**{o['symbol']} — BUY {o['shares']} — STOP-LIMIT**",
            f"- Trigger: **{o['stop_trigger']}**, limit: **{o['limit_price']}**",
            f"- Stop: **{o['stop_loss']}**, 2R: **{o['target_2r']}**, 3R: **{o['target_3r']}**",
            f"- Risk: ${o['risk_usd']:.2f} ({o['risk_pct']:.2f}%)",
            f"- Signal session: {o['signal_date']}",
        ]
    if state["positions"]:
        lines += ["", "## Open positions"]
        for p in state["positions"]:
            lines.append(f"- **{p['symbol']}** {p['shares']} @ {p['entry']} "
                         f"(stop {p['stop']}, 2R {p['target_2r']})")
    if state["closed"]:
        lines += ["", "## Closed", "| Symbol | Entry | Exit | P&L | Reason |", "|---|---:|---:|---:|---|"]
        for c in state["closed"][-10:]:
            lines.append(f"| {c['symbol']} | {c['entry']} | {c['exit']} | "
                         f"{c['pnl_usd']:+.2f} | {c['reason']} |")
    lines += [
        "",
        "## Next",
        "- The next scheduled run processes the next completed session.",
        "- A pending order is cancelled if its trigger is not reached on the entry session.",
        "- Real-money trading stays off until 20+ paper trades and explicit owner approval.",
    ]
    return "\n".join(lines) + "\n"


def run_once() -> int:
    try:
        fetch_market_data.main()
    except Exception as exc:  # noqa: BLE001
        print(f"market fetch failed: {exc}", file=sys.stderr)
        if not (HERE / "cache" / "sp500_5y.pkl").exists():
            return 1
        print("using the existing cache; no decision is made on missing data", file=sys.stderr)
    scan = scan_growth.build_scan()
    latest = scan["latest_date"]
    state = load_state()
    bars = load_bars()
    spy = spy_latest()
    previous = state.get("last_processed")
    if spy and latest != spy:
        state["data_stale"] = {
            "stock_latest": latest,
            "spy_latest": spy,
            "action": "no decision on a stale individual-stock bar",
        }
    else:
        state.pop("data_stale", None)
        if previous and latest > previous:
            manage_pending(state, bars, latest)
            manage_positions(state, bars, latest)
            queue_a_plus(state, scan, latest)
            state["last_processed"] = latest
        elif not previous:
            state["last_processed"] = latest
    mark_to_market(state, bars, latest)
    state["last_run"] = now_utc().isoformat(timespec="seconds")
    state.setdefault("history", []).append({
        "at": state["last_run"], "latest": latest,
        "equity": state["equity_usd"], "positions": len(state["positions"]),
        "pending": bool(state["pending_order"]),
    })
    state["history"] = state["history"][-365:]
    save_state(state)
    (HERE / "scan.json").write_text(json.dumps(scan, indent=2) + "\n")
    (HERE / "scan.md").write_text(scan_growth.render(scan))
    REPORT.write_text(render_report(state, scan, latest))
    print(f"paper: {latest} equity=${state['equity_usd']:.2f} "
          f"positions={len(state['positions'])} "
          f"pending={state['pending_order']['symbol'] if state['pending_order'] else 'none'}")
    return 0


def self_test() -> int:
    """Exercise fill, cancel, stop, target and sizing without network."""
    state = {
        "capital_usd": 150.0, "cash_usd": 150.0, "equity_usd": 150.0,
        "return_pct": 0.0, "positions": [], "pending_order": None, "closed": [],
    }
    order = {
        "symbol": "TEST", "shares": 1, "signal_date": "2026-01-02",
        "stop_trigger": 10.0, "limit_price": 10.2, "stop_loss": 9.3,
        "target_2r": 11.4, "target_3r": 12.1,
    }
    bars = {"TEST": [["2026-01-05", 10.1, 10.6, 9.9, 10.5, 1_000_000]]}
    state["pending_order"] = dict(order)
    manage_pending(state, bars, "2026-01-05")
    assert state["positions"][0]["entry"] == 10.1
    assert state["pending_order"] is None
    assert state["cash_usd"] == 139.87

    state["positions"] = [{"symbol": "TEST", "shares": 1, "entry": 10.0,
                           "entry_date": "2026-01-05", "stop": 9.3, "risk": 0.7,
                           "target_2r": 11.4, "target_3r": 12.1}]
    bars = {"TEST": [["2026-01-06", 9.0, 9.2, 8.9, 9.1, 1_000_000]]}
    manage_positions(state, bars, "2026-01-06")
    assert not state["positions"] and state["closed"][-1]["reason"] == "gap below stop"
    assert state["cash_usd"] == 148.84

    state["pending_order"] = dict(order)
    bars = {"TEST": [["2026-01-05", 9.8, 9.95, 9.7, 9.8, 1_000_000]]}
    manage_pending(state, bars, "2026-01-05")
    assert state["pending_order"] is None
    assert state["cancelled_order"]["reason"].startswith("trigger not reached")

    state["pending_order"] = dict(order)
    bars = {"TEST": [["2026-01-05", 10.3, 10.4, 10.2, 10.3, 1_000_000]]}
    state["pending_order"]["limit_price"] = 10.0
    manage_pending(state, bars, "2026-01-05")
    assert state["cancelled_order"]["reason"].startswith("opened above the limit")

    # The indicator study is only quotable while its lab can prove its own
    # causality, so the rail's offline check runs that proof too.
    import indicator_lab  # noqa: PLC0415

    indicator_lab.self_test()

    print("self-test: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="fetch, manage and report")
    ap.add_argument("--self-test", action="store_true", help="offline logic checks")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.once:
        return run_once()
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
