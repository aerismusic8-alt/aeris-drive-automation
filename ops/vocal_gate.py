#!/usr/bin/env python3
"""Is there a voice in this song? Measured against the instrumental, not guessed.

A master can lose its vocal and still pass every technical rule: 48 kHz, -14 LUFS,
no clipping, a good picture. It is simply an instrumental. Nine masters did, and
six of them shipped inside a compilation album (K, 2026-12-03: "เพลงที่มีแต่ดนตรี
เอาไปใส่อัลบั้มรวมนี่หลุดอัพได้ยังไง").

**The measurement.** Every song is rendered twice from the same backing: the
master (`song-<slug>.mp3`) and the karaoke (`karaoke-<slug>.mp3`), which is that
backing with the voice removed. The instrumental is therefore not a guess — it is
on disk next to the master. If the master still contains a voice the two differ a
lot; if the vocal never rendered the master *is* the karaoke.

Measured on 2026-12-03 across all 42 master/karaoke pairs in `library/songs`:

    songs with a voice    r = 0.53 .. 0.79   (log-spectrum correlation)
    instrumental masters  r = 0.998           (nine of them)

Nothing sat between 0.79 and 0.91, so the line is drawn at `LIMITS["twin_max"]`.

Fallbacks, in order, because a twin is not always on disk:
  1. the render manifest (`library/songs/manifest.json`) records `vocal_rms` and
     how many syllables were actually voiced — exact, written by `make_song.py`;
  2. nothing known → **refused**, because a song is not publishable on a guess.

Usage:
  python3 ops/vocal_gate.py song.mp3
  python3 ops/vocal_gate.py --scan                 # every master in library/songs
  python3 ops/vocal_gate.py --scan --quarantine    # write work/instrumental-masters.json
  python3 ops/vocal_gate.py --assert song.mp3      # exit 1 when there is no voice
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = ROOT / "music938-1" / "library"
SONGS = LIBRARY / "songs"
QUARANTINE = ROOT / "music938-1" / "work" / "instrumental-masters.json"
# The produce lane records the beds it renders in its own queue as well: the
# produce workflow commits that file and not this one, so a record written only
# here dies with the runner's pod.
PRODUCE_QUEUE = ROOT / "music938-1" / "work" / "produce-queue.json"

SR = 22050
FRAME = 1024
HOP = 256
SECONDS = 60          # a minute from the middle is enough to hear a voice
LIMITS = {
    "twin_max": 0.90,        # above this the master is the karaoke: no voice
    "vocal_rms_min": 1e-4,   # the manifest's own floor
}


def decode(path: str | Path, start: float = 0.0, dur: float = SECONDS):
    import numpy as np  # noqa: PLC0415  (compass imports this module for the ledger only)

    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(path),
         "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(out.stdout, dtype=np.float32)


def _logspec(x):
    import numpy as np  # noqa: PLC0415

    n = 1 + max(0, (len(x) - FRAME)) // HOP
    idx = np.arange(FRAME)[None, :] + HOP * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * np.hanning(FRAME)[None, :], axis=1))
    return np.log1p(spec)


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def twin_path(master: Path) -> Path | None:
    """The karaoke rendered from the same backing, if it is on disk."""
    if not master.name.startswith("song-"):
        return None
    twin = master.with_name("karaoke-" + master.name[len("song-"):])
    return twin if twin.exists() else None


def twin_correlation(master: Path) -> float | None:
    """Correlation of the master's log spectrum with its karaoke's, 0..1."""
    twin = twin_path(master)
    if twin is None:
        return None
    start = max(0.0, min(_duration(master), _duration(twin)) / 2 - SECONDS / 2)
    import numpy as np  # noqa: PLC0415

    a, b = _logspec(decode(master, start)), _logspec(decode(twin, start))
    n = min(len(a), len(b))
    if n < 50:
        return None
    a, b = a[:n].ravel(), b[:n].ravel()
    if a.std() < 1e-9 or b.std() < 1e-9:
        return 1.0
    return float(np.corrcoef(a, b)[0, 1])


def manifest_entry(master: Path) -> dict | None:
    man = SONGS / "manifest.json"
    if not man.exists():
        return None
    try:
        data = json.loads(man.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    for e in data.get("entries", []):
        if e.get("id") == f"song-{master.stem[len('song-'):]}" or e.get("file", "").endswith(master.name):
            return e
    return None


def measure(master: str | Path) -> dict:
    """Decide whether this master carries a voice, and say what decided it."""
    master = Path(master)
    r = twin_correlation(master)
    entry = manifest_entry(master)
    vocal_rms = entry.get("vocal_rms") if entry else None

    if r is not None:
        has_voice = r <= LIMITS["twin_max"]
        basis = f"twin correlation {r:.3f} (max {LIMITS['twin_max']})"
    elif vocal_rms is not None:
        has_voice = float(vocal_rms) >= LIMITS["vocal_rms_min"]
        basis = f"manifest vocal_rms {vocal_rms}"
    else:
        has_voice = False
        basis = "no karaoke twin and no manifest record — cannot prove a voice"
    return {"path": str(master), "has_voice": bool(has_voice), "twin_r": r,
            "vocal_rms": vocal_rms, "basis": basis}


def assert_voice(master: str | Path) -> dict:
    """Refuse a master with no voice. Call this before any song is published."""
    m = measure(master)
    if not m["has_voice"]:
        raise SystemExit(
            f"REFUSED by the vocal gate: {master}\n  {m['basis']}\n"
            "  This track is an instrumental. A song without its voice is not a "
            "song — re-render it (the vocal failed to synthesise) before publishing.")
    return m


def scan() -> list[dict]:
    return [measure(p) for p in sorted(SONGS.glob("song-*.mp3"))]


def write_quarantine(rows: list[dict], prune_missing: bool = False) -> list[str]:
    """Write the proven-instrumental slugs, and list the unproven ones separately.

    A master with a twin that matches is *proven* instrumental: the file on disk
    is the karaoke. A master with neither a twin nor a manifest record is only
    *unproven*, and quarantining it on a guess would shrink the catalogue for no
    reason — it goes in `unproven` for a re-render, which then writes the evidence.

    **A record whose file is not on disk is kept.** `scan()` can only measure what
    this machine has pulled, and a pod that has not fetched the media release has
    none of the older masters; rewriting from the scan alone deleted 8 of 9 known
    instrumentals on 2026-12-29, which would have let a bed ship under a song
    title the moment one was pulled back. Pass `prune_missing=True` to drop them
    deliberately.
    """
    measured = {Path(r["path"]).stem[len("song-"):] for r in rows}
    proven = [r for r in rows if not r["has_voice"] and r["twin_r"] is not None]
    unproven = [r for r in rows if not r["has_voice"] and r["twin_r"] is None]
    slugs = [Path(r["path"]).stem[len("song-"):] for r in proven]
    unproven_slugs = [Path(r["path"]).stem[len("song-"):] for r in unproven]

    previous = _ledger()
    if not prune_missing:
        for stale in previous.get("slugs") or []:
            if stale not in measured and stale not in slugs:
                slugs.append(stale)
        for stale in previous.get("unproven") or []:
            if stale not in measured and stale not in unproven_slugs:
                unproven_slugs.append(stale)

    data = {"why": "no voice measured (ops/vocal_gate.py) — re-render before it may "
                   "appear in a compilation or a post",
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "slugs": sorted(slugs),
            "unproven": sorted(unproven_slugs)}
    for carry in ("cleared", "cleared_note"):
        if carry in previous:
            data[carry] = previous[carry]
    QUARANTINE.parent.mkdir(parents=True, exist_ok=True)
    QUARANTINE.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                          encoding="utf-8")
    return data["slugs"]


def quarantined() -> set[str]:
    """Slugs with no voice: the measured ledger plus the produce lane's own record.

    The ledger is where a measurement lands. The produce lane's queue carries the
    beds it rendered itself, because the produce workflow commits the queue and not
    the ledger, so a record written only to the ledger dies with the runner's pod.
    """
    slugs = set(_ledger().get("slugs") or [])
    try:
        queued = json.loads(PRODUCE_QUEUE.read_text(encoding="utf-8")).get("beds")
    except (OSError, ValueError):
        queued = None
    return slugs | set(queued or [])


def _ledger() -> dict:
    try:
        data = json.loads(QUARANTINE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_ledger(data: dict) -> None:
    QUARANTINE.parent.mkdir(parents=True, exist_ok=True)
    QUARANTINE.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                          encoding="utf-8")


def mark(slugs, why: str) -> set[str]:
    """Quarantine slugs without a scan, for a lane that *knows* it made no vocal.

    The keyless render knows by construction that there is no voice, so it must
    record that here: the remaster re-encodes the bed at 48 kHz, the same rate a
    Flow render arrives at, so `provenance.is_bed` cannot tell them apart once the
    master is remastered (measured 2026-12-21: song-82 is a bed and reads as a
    song). Without this record the MV lane renders a 4K video for an instrumental
    and the release rail ships it under a song title — the 2026-11-07 bug.
    """
    data = _ledger()
    keep = set(data.get("slugs") or []) | set(slugs)
    data["slugs"] = sorted(keep)
    data["why"] = why
    data["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _save_ledger(data)
    return keep


def unmark(slugs) -> set[str]:
    """Forget slugs after a render that did produce a vocal (a Flow take).

    A slug that is re-rendered with a voice must leave the ledger and the produce
    queue's bed list, or the compass hides a real song for good and `quarantined()`
    keeps refusing it. Both records are cleared here so a re-render needs one
    command, not a hand edit of two JSON files (2026-12-29: it was a hand edit).
    """
    data = _ledger()
    gone = set(slugs)
    keep = set(data.get("slugs") or []) - gone
    data["slugs"] = sorted(keep)
    data["unproven"] = sorted(set(data.get("unproven") or []) - gone)
    data["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    data.setdefault("cleared", [])
    data["cleared"] = sorted(set(data["cleared"]) | gone)
    _save_ledger(data)
    try:
        queue = json.loads(PRODUCE_QUEUE.read_text(encoding="utf-8"))
        beds = queue.get("beds") or []
        left = [b for b in beds if b not in gone]
        if left != beds:
            queue["beds"] = left
            PRODUCE_QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    except (OSError, ValueError):
        pass
    return keep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--scan", action="store_true", help="every master in library/songs")
    ap.add_argument("--quarantine", action="store_true",
                    help="with --scan: write work/instrumental-masters.json")
    ap.add_argument("--prune-missing", action="store_true",
                    help="with --quarantine: also drop records whose file is not on disk")
    ap.add_argument("--assert", dest="must_have_voice", action="store_true")
    ap.add_argument("--unmark", nargs="+", metavar="SLUG",
                    help="clear slugs from the ledger and the produce queue's beds "
                         "after a re-render that produced a vocal")
    args = ap.parse_args(argv)

    if args.scan:
        rows = scan()
        bad = [r for r in rows if not r["has_voice"]]
        for r in rows:
            mark = "ok      " if r["has_voice"] else "NO VOICE"
            print(f"  {mark} {Path(r['path']).name[:44]:44s} {r['basis']}")
        print(f"{len(rows) - len(bad)}/{len(rows)} carry a voice")
        if args.quarantine:
            slugs = write_quarantine(rows, prune_missing=args.prune_missing)
            print(f"quarantined {len(slugs)}: {', '.join(slugs) or '-'}")
        return 0

    if args.unmark:
        left = unmark(args.unmark)
        print(f"unmarked {len(args.unmark)}; ledger now {len(left)} slug(s)")
        return 0

    if not args.files:
        ap.error("give a file, or --scan")
    bad = 0
    for f in args.files:
        m = measure(f)
        bad += not m["has_voice"]
        mark = "ok      " if m["has_voice"] else "NO VOICE"
        print(f"  {mark} {Path(f).name[:44]:44s} {m['basis']}")
    if args.must_have_voice and bad:
        print(f"REFUSED: {bad} track(s) with no voice", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
