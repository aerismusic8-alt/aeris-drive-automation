#!/usr/bin/env python3
"""K (2026-12-01): "พอเราออกเพลงใหม่ครบ 10 เพลง ก็ทำคลิปรวมอัลบั้ม เก็บงานคลิปยาวฟังต่อเนื่อง".

Every ten *new* songs become one long-form album: the ten tracks played back to
back with a chapter list, kept as the channel's continuous-listening asset. The
count comes from the upload ledger, not from a calendar — a week with three
songs does not make an album, and a week with twelve makes one and leaves two
towards the next.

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
UPLOADS = ROOT / "work" / "yt-uploads-ledger.json"
ALBUMS = ROOT / "work" / "album-ledger.json"
BATCH = 10


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def published_songs(ch: str = "ch3") -> list[str]:
    """Slugs of the songs uploaded to `ch`, oldest first, one entry per song.

    Only uploads stamped with `--song` count: an album needs the audio that is
    on disk, and a record without a slug cannot be compiled.
    """
    ledger = _load(UPLOADS, {})
    seen: list[str] = []
    for rec in sorted(ledger.values(), key=lambda r: r.get("at", "")):
        if rec.get("ch") != ch:
            continue
        for slug in rec.get("songs") or []:
            if slug not in seen:
                seen.append(slug)
    return seen


def albums() -> list[dict]:
    return _load(ALBUMS, [])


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
    data = albums()
    if any(a.get("n") == n for a in data):
        raise SystemExit(f"album {n} is already recorded")
    data.append({"n": n, "songs": songs, "video_id": video_id,
                 "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    ALBUMS.parent.mkdir(parents=True, exist_ok=True)
    ALBUMS.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                      encoding="utf-8")


def status(ch: str = "ch3") -> int:
    songs, done = published_songs(ch), archived()
    waiting = [s for s in songs if s not in done]
    print(f"{ch}: {len(songs)} songs with audio on record, {len(done)} in albums, "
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
