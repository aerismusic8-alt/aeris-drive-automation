#!/usr/bin/env python3
"""Check every `skipped: already-on-channel` ledger row against the real channel.

The board counts a publish as unconfirmed only when a row has neither `skipped`
nor `retired_at`, so the skip marker is trusted without ever being re-read. On
2026-12-31 that trust hid a real hole: `yt_no_repeat.song_key` was reading the
intent half of `<intent> | <song>` as the song name, refused song 98 as a repeat
of song 97, and `release.py` recorded the refusal as `already-on-channel`. The
song was never uploaded, the ledger said done, and the board said 0.

So the marker is a claim, and a claim is worth measuring. This reads the live
channel through the same cached `yt_no_repeat.uploads()` the upload gate uses and
names every skip whose song is not there.

    python3 ops/ledger_skip_audit.py                 # ch3, human readable
    python3 ops/ledger_skip_audit.py --ch ch3 --json
    python3 ops/ledger_skip_audit.py --ch ch3 --strict   # exit 1 unless every claim is backed
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE = ROOT / "music938-1" / "work" / "release-state.json"


def title_for(slug: str) -> str:
    """The song a slug's lyric file names, or "" when there is no lyric."""
    path = ROOT / "music938-1" / "lyrics" / f"{slug}.txt"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# TITLE:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def false_skips(rows: list[dict], live_keys: set[str], titles: dict[str, str]) -> list[dict]:
    """Skips whose song the channel does not carry. Pure, so it is testable.

    `live_keys` are `yt_no_repeat.song_key()` values for every live upload, so a
    song posted under a rewritten wrapper still counts as present. A row whose
    lyric is missing is reported too: nothing can confirm it.
    """
    bad = []
    for row in rows:
        if not str(row.get("skipped", "")).startswith("already-on-channel"):
            continue
        slug = row.get("slug") or ""
        title = titles.get(slug, "")
        if title and _key(title) in live_keys:
            continue
        bad.append({"slug": slug, "kind": row.get("kind", ""),
                    "at": row.get("at", ""), "title": title,
                    "why": "lyric missing" if not title else "not on the channel"})
    return bad


def _key(title: str) -> str:
    sys.path.insert(0, str(HERE))
    import yt_no_repeat  # noqa: PLC0415
    return yt_no_repeat.song_key(title)


def audit(ch: str, refresh: bool = False) -> dict:
    rows = json.loads(STATE.read_text(encoding="utf-8"))["released"]
    sys.path.insert(0, str(HERE))
    import yt_no_repeat  # noqa: PLC0415
    live = yt_no_repeat.uploads(ch, refresh=refresh)
    keys = {yt_no_repeat.song_key(r["title"]) for r in live}
    slugs = {r.get("slug") or "" for r in rows
             if str(r.get("skipped", "")).startswith("already-on-channel")}
    titles = {s: title_for(s) for s in slugs}
    skips = sum(1 for r in rows
                if str(r.get("skipped", "")).startswith("already-on-channel"))
    bad = false_skips(rows, keys, titles) if keys else []
    return {"channel": ch, "live_uploads": len(live),
            "live_readable": bool(keys), "skips": skips,
            "confirmed": skips - len(bad) if keys else 0,
            "false_skips": bad}


def strict_rc(out: dict) -> int:
    """The exit code `--strict` earns for one audit result.

    Fail closed. A channel this could not read backs no claim, so an unread
    channel with claims to check is not a pass: `--strict` exists to catch a
    marker the channel cannot back, and silence is the same answer as absence.
    A ledger with no claim at all has nothing to verify, so it stays 0.
    """
    if out["false_skips"]:
        return 1
    if out["skips"] and not out["live_readable"]:
        return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ch", default="ch3")
    ap.add_argument("--refresh", action="store_true",
                    help="ignore the 6h upload cache and re-read the channel")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 unless the channel backs every skip claim "
                         "(an unreadable channel backs none)")
    a = ap.parse_args()
    out = audit(a.ch, refresh=a.refresh)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print(f"{out['channel']}: {out['live_uploads']} live uploads, "
              f"{out['skips']} skip claim(s), {out['confirmed']} confirmed, "
              f"{len(out['false_skips'])} false")
        if not out["live_readable"]:
            print("channel unreadable — no claim was checked "
                  "(a token is missing, not a clean result)")
        for row in out["false_skips"]:
            print(f"  FALSE SKIP  {row['at'][:10]}  {row['slug']}  "
                  f"'{row['title']}'  ({row['why']})")
    if a.strict:
        return strict_rc(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
