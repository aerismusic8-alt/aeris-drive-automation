#!/usr/bin/env python3
"""Audit `release-state.json` rows against the live channel, one row at a time.

The ledger only knows what it wrote. A row with `video_id: ""` may be a publish
that failed, a video that was deleted, or a video that exists under a title the
ledger never recorded — and a bulk fix cannot tell them apart.

The channel is the evidence. For each unconfirmed row this looks up the song on
ch3 by title, then checks the *duration* of the match, because a 41 s Short and
a 4 minute song share a title and are different rows:

  confirmed   a video exists and its length matches the row's kind
  mismatch    a video exists but is the other kind (a Short standing in for a
              song row, which is a publish that never happened)
  missing     nothing on the channel carries this song name

Usage:
  python3 ops/ledger_audit.py                 # print the table
  python3 ops/ledger_audit.py --json out.json # also write it
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "music938-1/work/release-state.json"
UPLOADS = ROOT / "ops/out/ch3-uploads.json"
CHORUSES = ROOT / "music938-1/work/published-choruses.json"

SHORT_MAX_S = 65      # a Short; anything longer is a full song or a compilation


def song_name(title: str) -> str:
    """The Thai song name a title starts with, before the ' | ' hook."""
    return re.split(r"\s*[|｜]\s*", title or "")[0].strip()


def parse_iso8601_duration(text: str) -> int:
    m = re.match(r"PT(?:(\d+)M)?(?:(\d+)S)?$", text or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def load_uploads() -> list[dict]:
    d = json.loads(UPLOADS.read_text())
    ups = d if isinstance(d, list) else d.get("videos", [])
    return [{"id": u["id"], "title": u.get("title") or "",
             "name": song_name(u.get("title") or "")} for u in ups]


def durations(ids: list[str]) -> dict[str, int]:
    """Length in seconds per id. Needs a token; returns {} when unavailable."""
    if not ids:
        return {}
    sys.path.insert(0, str(ROOT / "ops"))
    import yt_auth  # noqa: PLC0415  only needed for a live audit

    tok = yt_auth.access_token("ch3")
    status, items = yt_auth.get_videos(tok, ids, part="contentDetails")
    if status != 200:
        print(f"::warning::videos.list returned {status}; lengths unknown",
              file=sys.stderr)
    return {v["id"]: parse_iso8601_duration(v["contentDetails"]["duration"])
            for v in items}


def audit() -> list[dict]:
    state = json.loads(STATE.read_text())
    rows = [r for r in state["released"] if not r.get("video_id")]
    chor = json.loads(CHORUSES.read_text()) if CHORUSES.exists() else {}
    ups = load_uploads()

    expected: dict[str, str] = {}
    for r in rows:
        slug = r.get("slug") or ""
        if slug in expected:
            continue
        key = next((k for k in chor if k.startswith(slug + "#")), None)
        if key:
            expected[slug] = song_name(chor[key].get("first", ""))

    names = {r.get("slug") for r in rows}
    cand = [u for u in ups if u["name"] in {expected.get(s) for s in names}]
    secs = durations([u["id"] for u in cand])

    out, used = [], set()
    for r in rows:
        slug = r.get("slug") or ""
        want = expected.get(slug)
        hits = [u for u in cand if want and u["name"] == want]
        is_short_row = (r.get("kind") == "short")
        verdict, vid = "missing", ""
        if len(hits) == 1:
            length = secs.get(hits[0]["id"], 0)
            looks_short = 0 < length <= SHORT_MAX_S
            if hits[0]["id"] in used:
                # One upload is one row. A second row matching it is a phantom,
                # not a second video.
                verdict = "duplicate"
            elif length and looks_short == is_short_row:
                verdict, vid = "confirmed", hits[0]["id"]
                used.add(vid)
            elif length:
                verdict = "mismatch"
        elif len(hits) > 1:
            verdict = "ambiguous"
        out.append({"variant": r.get("variant") or slug, "kind": r.get("kind"),
                    "slug": slug, "song": want, "verdict": verdict,
                    "video_id": vid,
                    "candidates": [u["id"] for u in hits]})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", metavar="PATH", help="write the table here")
    a = ap.parse_args()

    rows = audit()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    for r in rows:
        tag = r["video_id"] or r["verdict"]
        print(f"  {r['variant'][:50]:<50} {str(r['song'])[:20]:<20} {tag}")
    print("\n" + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if a.json:
        Path(a.json).write_text(json.dumps(
            {"generated_by": "ops/ledger_audit.py", "rows": rows,
             "counts": counts}, ensure_ascii=False, indent=1) + "\n")
        print(f"-> {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
