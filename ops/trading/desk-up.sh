#!/usr/bin/env bash
# Bring up the paper-trading dashboard if it is not already answering.
# Idempotent: safe to call from a fresh pod, a rail, or by hand.
set -u
cd "$(dirname "$0")/../.." || exit 1
PORT="${PORT:-12000}"
if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
  echo "trading dashboard already up on :${PORT}"
  exit 0
fi
nohup python3 ops/trading/webui.py --port "$PORT" --host 0.0.0.0 \
  > /tmp/trading-webui.log 2>&1 &
sleep 2
if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
  echo "trading dashboard up on :${PORT} (log /tmp/trading-webui.log)"
else
  echo "failed to start; see /tmp/trading-webui.log" >&2
  exit 1
fi
