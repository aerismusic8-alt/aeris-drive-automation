#!/usr/bin/env python3
r"""What can AR actually do inside TikTok Studio?

Attaches to the Chrome AR started (port 9223, profile the AR owns — see
tt-open.bat), opens Studio in a tab, and reports what the page says: the signed-in
handle, the left-nav items it can see, and whether the upload page renders a file
input. Read-only: it navigates and reads the DOM, it never clicks Publish.

    python3 ops/pc1_agent/tt_studio.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import websocket  # noqa: E402

from tt_attach import page_ws  # noqa: E402

PAGES = {
    "home": "https://www.tiktok.com/tiktokstudio",
    "analytics": "https://www.tiktok.com/tiktokstudio/analytics",
    "upload": "https://www.tiktok.com/tiktokstudio/upload",
}


def evaluate(conn, expr: str) -> str:
    conn.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                          "params": {"expression": expr, "returnByValue": True,
                                     "awaitPromise": True}}))
    while True:
        msg = json.loads(conn.recv())
        if msg.get("id") == 1:
            res = msg.get("result", {}).get("result", {})
            return res.get("value") if res.get("value") is not None else ""


def main() -> int:
    ws = websocket.create_connection(page_ws(), timeout=25, http_proxy_host=None,
                                     suppress_origin=True)
    for name, url in PAGES.items():
        evaluate(ws, f"location.href = {url!r}")
        time.sleep(8)
        print(f"--- {name} ---")
        print("  url  :", evaluate(ws, "location.href")[:110])
        print("  title:", evaluate(ws, "document.title")[:100])
        print("  login form:", evaluate(
            ws, "!!document.querySelector('input[name=\"username\"],"
                "input[type=\"password\"],form[action*=\"login\"]')"))
        print("  file input:", evaluate(ws, "!!document.querySelector('input[type=file]')"))
        print("  nav  :", evaluate(
            ws, "Array.from(document.querySelectorAll('a[href]'))"
                ".map(a=>a.textContent.trim()).filter(Boolean).slice(0,14).join(' | ')")[:200])
    # The dashboard numbers, in the page's own words — the follower count is the
    # metric the revenue gate is judged on, so read it from the source.
    evaluate(ws, f"location.href = {PAGES['home']!r}")
    time.sleep(10)
    text = evaluate(ws, "document.body.innerText.replace(/\\s+/g, ' ')")
    print("--- dashboard text ---")
    print(" ", text[:1200])
    ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
