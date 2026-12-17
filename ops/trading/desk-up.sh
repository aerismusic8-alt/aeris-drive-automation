#!/usr/bin/env bash
# Bring up the paper-trading dashboard if it is not already answering.
# Idempotent, and it will not steal a port: the cloud desktop's noVNC (12000) and
# live view (12001) matter more than this page, so a taken port is skipped.
#
#   ./ops/trading/desk-up.sh              # picks 12000, else 12001, else 8787
#   PORT=8788 ./ops/trading/desk-up.sh    # force a port
set -u
cd "$(dirname "$0")/../.." || exit 1

ours() { curl -fsS "http://127.0.0.1:$1/api/health" 2>/dev/null | grep -q '"paper": true'; }
free_port() { python3 - "$1" <<'EOF'
import socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
EOF
}

if [ -n "${PORT:-}" ]; then
  CANDIDATES="$PORT"
else
  CANDIDATES="12000 12001 8787"
fi

for p in $CANDIDATES; do
  if ours "$p"; then
    echo "trading dashboard already up on :$p"
    exit 0
  fi
  if ! free_port "$p"; then
    echo "port $p is taken by something else, trying the next one" >&2
    continue
  fi
  nohup python3 ops/trading/webui.py --port "$p" --host 0.0.0.0 \
    > /tmp/trading-webui.log 2>&1 &
  sleep 2
  if ours "$p"; then
    echo "trading dashboard up on :$p (log /tmp/trading-webui.log)"
    exit 0
  fi
  echo "failed to start on :$p; see /tmp/trading-webui.log" >&2
done
echo "no free port among: $CANDIDATES" >&2
exit 1
