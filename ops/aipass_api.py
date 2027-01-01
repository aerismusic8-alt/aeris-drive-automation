#!/usr/bin/env python3
"""Call the AiPASS 3.0 API (Developer Route) once a key is held.

The key is never committed or passed as an argument: it is read from the vault
(`axsecrets:aipass-api-key`) or the `AIPASS_API_KEY` env var. The endpoint is
OpenAI-compatible and configurable (`AIPASS_API_BASE`); the models on the key are
DeepSeek Flash and NVIDIA Nemotron.

    AIPASS_API_KEY=... python3 ops/aipass_api.py store   # vault-save the key
    python3 ops/aipass_api.py key-status
    python3 ops/aipass_api.py models
    python3 ops/aipass_api.py chat "สวัสดี" --model deepseek-flash

The exact model ids and base URL are published with the key; set AIPASS_API_BASE
(and --model) to whatever the claim page names. Nothing here needs a desktop.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_BASE = os.environ.get("AIPASS_API_BASE", "https://api.aipass.net/v1")
KEY_NAME = "axsecrets:aipass-api-key"


def _key() -> str | None:
    if os.environ.get("AIPASS_API_KEY"):
        return os.environ["AIPASS_API_KEY"]
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
        import ax_vault
        return ax_vault.kv_get(ax_vault.ensure_anchor(), KEY_NAME)
    except Exception:
        return None


def _call(method: str, path: str, base: str, key: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:400]}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": str(e)[:200]}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["store", "key-status", "models", "chat"])
    ap.add_argument("text", nargs="?", help="user message for `chat`")
    ap.add_argument("--model", default=os.environ.get("AIPASS_MODEL", "deepseek-flash"))
    ap.add_argument("--base", default=DEFAULT_BASE)
    a = ap.parse_args(argv)

    if a.command == "store":
        k = os.environ.get("AIPASS_API_KEY")
        if not k:
            print("set AIPASS_API_KEY=... to store it", file=sys.stderr)
            return 2
        import ax_vault
        ax_vault.kv_put(ax_vault.ensure_anchor(), KEY_NAME, k)
        print(f"stored {KEY_NAME} (len {len(k)})")
        return 0

    key = _key()
    if a.command == "key-status":
        print("key: " + ("PRESENT len=%d" % len(key) if key else "MISSING"))
        return 0 if key else 2
    if not key:
        print("no key (vault or AIPASS_API_KEY)", file=sys.stderr)
        return 2

    if a.command == "models":
        st, d = _call("GET", "/models", a.base, key)
        print(st, json.dumps(d, ensure_ascii=False)[:1200])
        return 0 if st == 200 else 1

    msg = a.text or "ping"
    st, d = _call("POST", "/chat/completions", a.base, key, {
        "model": a.model,
        "messages": [{"role": "user", "content": msg}],
    })
    print(st, json.dumps(d, ensure_ascii=False)[:1500])
    return 0 if st == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
