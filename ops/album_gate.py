#!/usr/bin/env python3
"""K (2026-12-01): "พอเราออกเพลงใหม่ครบ 10 เพลง ก็ทำคลิปรวมอัลบั้ม เก็บงานคลิปยาวฟังต่อเนื่อง".

Every ten *new* songs become one long-form album: the ten tracks played back to
back with a chapter list, kept as the channel's continuous-listening asset. The
count comes from the release ledger, not from a calendar — a week with three
songs does not make an album, and a week with twelve makes one and leaves two
towards the next.

"New" means released on or after the day K set the rule, so the albums collect
what the rule was written for rather than re-packaging the back catalogue (the
volume series already covers the older songs).

    python3 ops/album_gate.py --status
    python3 ops/album_gate.py --next --json      # {"n": 1, "songs": [...]} or empty
    python3 ops/album_gate.py --record 1 --video VIDEOID --songs a,b,c
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# The pack's ledger is tracked; a repo-root `work/` does not exist on a fresh
# checkout, so reading it made the gate count zero forever.
WORK = ROOT / "music938-1" / "work"
RELEASES = WORK / "release-state.json"
EPOCH = "2026-12-01"   # K's rule, in UTC days
BATCH = 10


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def published_songs(ch: str = "ch3") -> list[str]:
    """Slugs of the songs released since the rule began, oldest first.

    The source is the release ledger: it is written back through the Contents
    API by every release run, so a fresh CI checkout has it. The upload ledger
    (`work/yt-uploads-ledger.json`) is written on the runner and committed by
    nobody, so counting from it meant counting to zero forever. `ch` is the
    label only — this ledger is the channel's own record (`music938-1` = ch3).
    """
    rows = [r for r in _load(RELEASES, {}).get("released", [])
            if r.get("kind") == "song" and r.get("slug")
            and not r.get("retired_at") and r.get("at", "") >= EPOCH]
    seen: list[str] = []
    for r in sorted(rows, key=lambda r: r.get("at", "")):
        if r["slug"] not in seen:
            seen.append(r["slug"])
    return seen


def albums() -> list[dict]:
    """Every album already published, oldest number first.

    The record is the upload rail's own `compilation-state-album-<n>.json`, which
    the compilation workflow commits with the rest of its state. A separate
    ledger would have to be added to that commit and to `.gitignore` by hand, and
    a ledger nobody commits is a ledger that always reads empty on a fresh
    checkout — which is how the gate silently never fired.
    """
    out = []
    for path in sorted(WORK.glob("compilation-state-album-*.json")):
        data = _load(path, {})
        n = data.get("n")
        if not isinstance(n, int):
            digits = "".join(c for c in path.stem.rsplit("-", 1)[-1] if c.isdigit())
            n = int(digits) if digits else None
        if n is not None:
            out.append({**data, "n": n})
    return sorted(out, key=lambda a: a["n"])


def archived() -> set[str]:
    return {s for a in albums() for s in a.get("songs", [])}


def next_batch(ch: str = "ch3") -> dict | None:
    """The ten oldest songs that are not in an album yet, or None."""
    have = archived()
    waiting = [s for s in published_songs(ch) if s not in have]
    if len(waiting) < BATCH:
        return None
    return {"n": len(albums()) + 1, "songs": waiting[:BATCH]}


def record(n: int, songs: list[str], video_id: str) -> None:
    """Attach the album's songs to its own upload record.

    The upload rail has already written `compilation-state-album-<n>.json` when
    this runs; writing the songs there keeps one file per album and needs no new
    path in the rail's commit step.
    """
    path = WORK / f"compilation-state-album-{n}.json"
    data = _load(path, {})
    if data.get("songs"):
        raise SystemExit(f"album {n} is already recorded")
    data.update({
        "n": n,
        "songs": list(songs),
        "video_id": video_id or data.get("video_id"),
        "at": data.get("at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def status(ch: str = "ch3") -> int:
    songs, done = published_songs(ch), archived()
    waiting = [s for s in songs if s not in done]
    print(f"{ch}: {len(songs)} new songs on record, {len(done)} in albums, "
          f"{len(waiting)} waiting")
    for a in albums():
        print(f"  album {a['n']}: {len(a['songs'])} songs  {a.get('video_id', '-')}  {a.get('at', '')[:10]}")
    nxt = next_batch(ch)
    print(f"next album: {'#' + str(nxt['n']) + ' due now (' + str(len(nxt['songs'])) + ' songs)' if nxt else f'{len(waiting)}/{BATCH} songs towards the next album'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ch", default="ch3")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--next", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--record", type=int)
    ap.add_argument("--video")
    ap.add_argument("--songs")
    a = ap.parse_args()
    if a.record is not None:
        if not (a.video and a.songs):
            raise SystemExit("--record needs --video and --songs")
        record(a.record, [s.strip() for s in a.songs.split(",") if s.strip()], a.video)
        print(f"album {a.record} recorded")
        return 0
    if a.next:
        nxt = next_batch(a.ch)
        print(json.dumps(nxt or {}, ensure_ascii=False) if a.json
              else ("due: " + ",".join(nxt["songs"]) if nxt else "not due"))
        return 0
    return status(a.ch)


if __name__ == "__main__":
    sys.exit(main())
