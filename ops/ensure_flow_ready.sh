#!/usr/bin/env bash
# Make the saved Flow Music session reachable before any song generation.
# The login is already in the persistent Chromium profile; this only starts the
# browser that owns it (CDP :9222) and verifies the tools flow_song.py needs.
set -u
PROFILE="${AERIS_CHROME_PROFILE:-/workspace/ax-tools/aeris938-state/chrome-profile}"
CDP="${AERIS_CDP:-http://127.0.0.1:9222}"

if ! curl -s --max-time 2 "$CDP/json/version" >/dev/null; then
  # A stale SingletonLock from a recycled pod blocks the profile otherwise.
  rm -f "$PROFILE"/SingletonLock "$PROFILE"/SingletonCookie "$PROFILE"/SingletonSocket
  DISPLAY= /usr/bin/chromium --headless=new --no-sandbox --disable-gpu \
    --ozone-platform=headless --disable-dev-shm-usage \
    --user-data-dir="$PROFILE" --remote-debugging-address=127.0.0.1 \
    --remote-debugging-port=9222 --remote-allow-origins='*' \
    --no-first-run --no-default-browser-check --lang=th-TH about:blank \
    >/tmp/chrome-flow.log 2>&1 &
  for _ in $(seq 1 20); do
    sleep 1
    curl -s --max-time 2 "$CDP/json/version" >/dev/null && break
  done
fi

if ! curl -s --max-time 2 "$CDP/json/version" >/dev/null; then
  echo "Flow desktop: CDP not reachable; see /tmp/chrome-flow.log" >&2
  exit 1
fi

if ! command -v ffprobe >/dev/null; then
  echo "ffprobe missing: sudo apt-get install -y ffmpeg" >&2
  exit 1
fi

echo "Flow desktop ready (CDP $CDP, profile $PROFILE)"
