#!/usr/bin/env python3
r"""Read the cookies of a Chrome that is already open on a debug port.

Chrome 136+ refuses `--remote-debugging-port` on the *default* profile, and
Chrome 127+ app-bound encryption makes a copied cookie store unreadable (it comes
back as zero cookies and looks like "not signed in"). So the only profile we can
read is one AR started itself: `--user-data-dir=C:\Users\<user>\AppData\Local\
AXTikTok --remote-debugging-port=9223`. K signs in there once; this reports what
the browser sees, and can save the storage state for the posting rail.

    python3 ops/pc1_agent/tt_attach.py            # report
    python3 ops/pc1_agent/tt_attach.py --save     # write the state to config.json
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

PORT = 9223
STATE = Path(r"C:\AX-Runtime\pc1-agent\config.json")


def page_ws(port: int = PORT) -> str:
    for _ in range(30):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list",
                                        timeout=2) as r:
                for target in json.load(r):
                    if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                        return target["webSocketDebuggerUrl"]
        except Exception:
            pass
    raise SystemExit("nothing is listening on the debug port")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--upload", action="store_true",
                    help="seal the state into the Actions secret the rails read")
    a = ap.parse_args()

    from tiktok_session import read_cookies, signed_in, to_state  # noqa: PLC0415

    state = to_state(read_cookies(page_ws()))
    names = sorted({c["name"] for c in state["cookies"] if "tiktok" in c["domain"]})
    print(f"cookies={len(state['cookies'])} tiktok={','.join(names) or 'none'}")
    ok = signed_in(state)
    print("tiktok:", "signed in" if ok else "not signed in")
    if a.save and ok:
        import base64  # noqa: PLC0415

        cfg = json.loads(STATE.read_text(encoding="utf-8-sig"))
        cfg["AERIS_STORAGE_STATE_B64"] = base64.b64encode(
            json.dumps(state).encode()).decode()
        STATE.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        print("state saved to config.json")
    if a.upload and ok:
        from tiktok_session import upload  # noqa: PLC0415

        upload(state)
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
