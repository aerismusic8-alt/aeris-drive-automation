#!/usr/bin/env python3
"""Post rendered MVs and shorts to YouTube, newest first, one at a time.

  python3 ops/yt_post_rail.py --limit 1            # post one new video
  python3 ops/yt_post_rail.py --dry-run            # say what would post

YouTube was the one surface with no rail: `post_song.py` could upload, but only
by hand, so a rendered MV sat on disk until someone ran it. The MV rail calls
this right after it renders, while the file is still local, which is why this
reads the working tree rather than the media release.

The ledger (`work/posted-songs.json`) is the record of what already has a
YouTube id; a slug in it is never uploaded twice, because a duplicate upload is
worse than a missed one.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "work" / "posted-songs.json"
MV_DIR = ROOT / "music938-1" / "library" / "musicvideo"
SHORT_DIR = ROOT / "music938-1" / "library" / "shorts"


def ensure_ffmpeg() -> None:
    """The floor shells out to ffprobe; a sandbox without it refuses every clip."""
    if shutil.which("ffprobe") is None:
        try:
            import static_ffmpeg  # noqa: PLC0415

            static_ffmpeg.add_paths()
        except ImportError:
            pass


def ledger() -> list[dict]:
    if not LEDGER.exists():
        return []
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def posted_slugs(entries: list[dict], key: str) -> set[str]:
    return {e["slug"] for e in entries if e.get(key)}


def candidates(hooks: bool) -> list[tuple[str, Path, bool]]:
    """(slug, path, is_hook) for every video on disk, newest first."""
    found: list[tuple[str, Path, bool]] = []
    if hooks:
        for p in SHORT_DIR.glob("short-song-*.mp4"):
            # short-song-h3-01-khon-di-thi-chak-pai -> 01-khon-di-thi-chak-pai
            slug = re.sub(r"^h\d+-", "", p.stem.replace("short-song-", ""))
            found.append((slug, p, True))
    for p in MV_DIR.glob("mv-*-full.mp4"):
        found.append((p.stem[len("mv-"):-len("-full")], p, False))
    found.sort(key=lambda t: t[1].stat().st_mtime, reverse=True)
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--hooks", action="store_true", help="include the 58 s shorts")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    ensure_ffmpeg()
    entries = ledger()
    done_full = posted_slugs(entries, "youtube")
    done_hook = posted_slugs([e for e in entries if e.get("hook")], "youtube")
    todo = [(s, p, h) for s, p, h in candidates(a.hooks)
            if s not in (done_hook if h else done_full)]
    if not todo:
        print("nothing new to post")
        return 0

    posted = 0
    for slug, path, is_hook in todo:
        if posted >= a.limit:
            break
        print(f"{'would post' if a.dry_run else 'posting'} {path.name} ({path.stat().st_size // 1_000_000} MB)")
        if a.dry_run:
            posted += 1
            continue
        cmd = [sys.executable, str(ROOT / "ops" / "post_song.py"), slug,
               "--video", str(path), "--yt-only"]
        if is_hook:
            cmd.append("--hook")
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            blob = f"{r.stdout}\n{r.stderr}"
            if "uploadLimitExceeded" in blob:
                # The channel's daily upload cap. A cap is a retry, not a failure:
                # stop here and let the next run pick the queue up again.
                print("  daily upload cap reached — the rest waits for the next run")
                break
            said = ((r.stderr or r.stdout).strip().splitlines() or [""])[-1]
            print(f"  {slug}: not posted (rc {r.returncode}) — {said[:200]}")
            continue
        if is_hook:
            # post_song logs the slug only; mark the hook separately so the full
            # MV of the same song can still post.
            data = ledger()
            data[-1]["hook"] = True
            LEDGER.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        posted += 1
    print(f"posted {posted} video(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
