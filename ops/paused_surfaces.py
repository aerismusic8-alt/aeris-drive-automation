"""Lanes that are off on purpose, and must never send K back into the loop.

K's rule (2026-12-02): the account runs without him. A surface whose login cannot
be rebuilt without a human — TikTok's slide puzzle, a dead OAuth refresh token —
is *paused*: its lane is skipped, a dead session is recorded, and nothing asks K
to sign in. Before this existed, every dead TikTok cookie produced an ntfy ping
telling K to log in, which is exactly the loop he complained about.

Edit `paused-surfaces.json` to pause or resume a lane. No code change needed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

FILE = Path(__file__).with_name("paused-surfaces.json")


def lanes() -> dict[str, dict]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_")}


def names() -> set[str]:
    """Bare surface names, e.g. {"tiktok"} — the form a cookie domain reduces to."""
    return {k.lstrip(".").split(".")[0] for k in lanes()}


def is_paused(surface: str) -> bool:
    return surface.lstrip(".").split(".")[0] in names()


def main(argv: list[str]) -> int:
    if "--report" in argv:
        found = lanes()
        if not found:
            print("no paused lanes")
        for name, meta in found.items():
            print(f"::notice::lane {name} PAUSED since {meta.get('since')} — "
                  f"{meta.get('reason')}")
        return 0
    for name, meta in lanes().items():
        print(f"{name}\tsince {meta.get('since')}\t{meta.get('reason')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
