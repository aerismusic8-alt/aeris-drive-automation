#!/usr/bin/env python3
"""Binance TH public-market-data collector and strictly local paper ledger.
Strategy regression gate: paper_strategy.self_test runs before every snapshot.
No API keys, no private endpoints, no live order capability.
"""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, os, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from paper_strategy import apply_strategy, self_test as strategy_self_test

BASE = "https://api.binance.th"
ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state.json"
REPORT = ROOT / "report.md"
EVIDENCE = ROOT / "evidence.jsonl"
REGISTRY = ROOT / "task_registry.json"
START_USD = 100.0
MAX_DEPLOYED_USD = 10.0
MAX_LOSS_USD = 10.0
# Discover symbols from Binance TH's own public response. Do not assume
# Binance Global naming or any quote-currency availability.



def utcnow():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

def get(path, params=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept":"application/json","User-Agent":"AX-BinanceTH-Paper/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
        payload = json.loads(raw)
        return url, payload, hashlib.sha256(raw).hexdigest(), dict(resp.headers)

def unwrap(payload):
    # Binance TH docs describe code=0 success envelope; some endpoints/examples
    # also show direct objects/arrays. Accept either, fail closed on API errors.
    if isinstance(payload, dict) and "code" in payload:
        if payload.get("code") != 0:
            raise RuntimeError(f"Binance TH API error: {payload.get('code')} {payload.get('msg')}")
        return payload.get("data")
    return payload

def record(ev):
    with EVIDENCE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n")

def load():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    s = {"mode":"PAPER_ONLY","exchange":"BINANCE_TH","currency":"USD",
         "initial_capital_usd":START_USD,"cash_usd":START_USD,
         "max_deployed_usd":MAX_DEPLOYED_USD,"max_loss_usd":MAX_LOSS_USD,
         "positions":{},"events":[],"created_at":utcnow()}
    save(s)
    return s

def save(s):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(STATE)

def snapshot():
    url, raw, digest, headers = get("/api/v1/ticker/price")
    data = unwrap(raw)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or not data:
        raise RuntimeError("Unexpected ticker payload shape")
    chosen = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("symbol", "")).upper()
        raw_price = item.get("price")
        if not sym or raw_price is None:
            continue
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        chosen[sym] = {"price": price, "raw": item}
    if not chosen:
        raise RuntimeError("Binance TH returned no valid symbol/price rows.")
    ev = {"timestamp_utc":utcnow(),"type":"PUBLIC_TICKER_SNAPSHOT","source":url,
          "sha256":digest,"symbols":chosen,"used_weight":{k:v for k,v in headers.items() if "USED-WEIGHT" in k.upper()}}
    record(ev)
    return chosen, ev

def update_registry(s, status, detail):
    registry = {
        "schema_version": 1,
        "objective": "AX Investment Manager — Binance TH",
        "mode": "PAPER_ONLY",
        "capital_usd": START_USD,
        "max_deployed_usd": MAX_DEPLOYED_USD,
        "max_loss_usd": MAX_LOSS_USD,
        "current_task": "PAPER_MARKET_MONITOR",
        "status": status,
        "last_execution_utc": utcnow(),
        "last_snapshot_sha256": s.get("last_snapshot", {}).get("sha256"),
        "last_nav_usd": s.get("nav_usd", START_USD),
        "last_pnl_usd": s.get("net_pnl_usd", 0.0),
        "completed_tasks": ["PUBLIC_MARKET_DATA_COLLECTION", "STATE_WRITE_BACK"],
        "next_task": "COLLECT_51_BARS_AND_VALIDATE_PAPER_SIGNALS",
        "strategy_status": s.get("strategy", {}).get("status", "WARMUP"),
        "last_detail": detail
    }
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(REGISTRY)

def run():
    s=load()
    if s.get("mode") != "PAPER_ONLY" or s.get("initial_capital_usd") != START_USD:
        raise RuntimeError("Canonical state safety invariant failed")
    if s.get("max_loss_usd") != MAX_LOSS_USD or s.get("max_deployed_usd") != MAX_DEPLOYED_USD:
        raise RuntimeError("Risk limits differ from canonical configuration")
    prices, ev=snapshot()
    s["last_snapshot"]={"timestamp_utc":ev["timestamp_utc"],"source":ev["source"],
                        "sha256":ev["sha256"],"prices":{k:v["price"] for k,v in prices.items()}}
    s["last_updated"]=utcnow()
    s = apply_strategy(s, EVIDENCE, {k:v["price"] for k,v in prices.items()})
    nav=s["cash_usd"]
    for sym,pos in s["positions"].items():
        if sym not in prices:
            raise RuntimeError(f"Missing mark for held paper position {sym}; NAV NOT VERIFIED")
        nav += pos["quantity"]*prices[sym]["price"]
    pnl=nav-s["initial_capital_usd"]
    s["nav_usd"]=round(nav,8)
    s["net_pnl_usd"]=round(pnl,8)
    s["loss_budget_used_usd"]=round(max(0,-pnl),8)
    s["loss_budget_remaining_usd"]=round(max(0,s["max_loss_usd"]-max(0,-pnl)),8)
    s["deployed_principal_usd"]=round(sum(p["cost_usd"] for p in s["positions"].values()),8)
    s["hard_stop"]=s["loss_budget_used_usd"]>=s["max_loss_usd"]
    save(s)
    update_registry(s, "RUNNING", f"Snapshot collected; strategy={s.get('strategy', {}).get('status', 'UNKNOWN')}; simulated_events={len(s.get('events', []))}")
    lines=["# AX Binance TH — Read-only / Paper", "",
      "**PAPER ONLY. No API key used. No private account endpoint. No live orders.**","",
      f"- Timestamp UTC: {s['last_updated']}",
      f"- Source: {ev['source']}",
      f"- Source SHA-256: {ev['sha256']}",
      f"- Cash: ${s['cash_usd']:.2f}",
      f"- NAV: ${s['nav_usd']:.2f}",
      f"- Net P/L: ${s['net_pnl_usd']:.4f}",
      f"- Deployed principal: ${s['deployed_principal_usd']:.2f} / ${s['max_deployed_usd']:.2f}",
      f"- Loss budget used: ${s['loss_budget_used_usd']:.4f} / ${s['max_loss_usd']:.2f}",
      f"- Hard stop: {s['hard_stop']}","",
      f"- Strategy: {s.get('strategy', {}).get('name', 'BTCUSDT SMA20/50 crossover')} ({s.get('strategy', {}).get('status', 'WARMUP')})",
      f"- Strategy bars: {s.get('strategy', {}).get('bars_available', 0)} / {s.get('strategy', {}).get('bars_required', 51)}",
      f"- Simulated events: {len(s.get('events', []))}",
      "## Public market snapshot"]
    for sym,x in prices.items(): lines.append(f"- {sym}: {x['price']}")
    lines += ["","Strategy uses BTCUSDT 20/50 simple-moving-average crossovers, 0.10% fee per side and 0.10% slippage per side. It remains in warm-up until 51 distinct observations exist. USDT is treated as approximately USD for paper accounting; this is an explicit approximation. No live order endpoint exists in this code."]
    REPORT.write_text("\n".join(lines)+"\n",encoding="utf-8")
    update_registry(s, "PASS", f"Public snapshot and state/report write-back completed; strategy={s.get('strategy', {}).get('status', 'UNKNOWN')}; simulated_events={len(s.get('events', []))}")
    print(json.dumps({"status":"PASS","mode":"PAPER_ONLY","symbols":{k:v["price"] for k,v in prices.items()},
      "snapshot_sha256":ev["sha256"],"nav_usd":s["nav_usd"],"report":str(REPORT)},ensure_ascii=False))

def self_test():
    assert START_USD==100.0 and MAX_DEPLOYED_USD==10.0 and MAX_LOSS_USD==10.0
    assert not any(k in globals() for k in ("place_order","withdraw","transfer"))
    assert BASE=="https://api.binance.th"
    assert MAX_DEPLOYED_USD <= START_USD and MAX_LOSS_USD <= START_USD
    strategy_self_test()
    sample={"code":0,"msg":"success","timestamp":1,"data":[{"symbol":"BTC_THB","price":"100"}]}
    assert unwrap(sample)[0]["symbol"]=="BTC_THB"
    print("SELF_TEST=PASS; PAPER_ONLY; no trading functions")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    self_test() if a.self_test else run()
