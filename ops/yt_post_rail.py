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

**It defers to the release rail for anything on the media release.** The MV
workflow pushes its render to `media-938` and then calls this tool, so the same
video is reachable by two publishers: this one and `music938-1/scripts/
release.py` (the declared single publish chokepoint, and the one that measures
the clip floor and the thumbnail floor on the way out). Whichever posts first
makes the other fail: when this tool posted song 81's MV on 2026-12-17 12:55,
the release rail's 14:59 tick found the song "already on the channel", uploaded
nothing, and went red with "release produced 0 uploads" — and on 2026-12-18 it
had nothing left to plan at all. A file that is on the release is left to the
release rail; `--force` posts it from here anyway (a local render the release
does not carry is still posted normally).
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


def deferred_to_release(name: str, assets: set[str]) -> bool:
    """True when the release rail can publish this file from the media release.

    One publisher per channel: a file the release carries is `release.py`'s to
    upload, so this tool leaves it alone rather than racing it.
    """
    return name in assets


def on_media_release(name: str) -> bool | None:
    """Is `name` on the media release? `None` when the listing cannot be read.

    Unreadable fails closed (defer), because a video posted from here is one the
    release rail can no longer ship: it would then find the song "already on the
    channel" and report the day as dry.
    """
    try:
        sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))
        import release  # noqa: PLC0415

        return deferred_to_release(name, set(release._media_assets()))
    except Exception as exc:  # noqa: BLE001 - an unreadable listing is not a licence to post
        print(f"  media release listing unavailable ({type(exc).__name__}); "
              f"leaving {name} to the release rail", file=sys.stderr)
        return None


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
    ap.add_argument("--force", action="store_true",
                    help="post even a file the media release carries (the release "
                         "rail normally publishes those)")
    a = ap.parse_args(argv)

    ensure_ffmpeg()
    entries = ledger()
    done_full = posted_slugs(entries, "youtube")
    done_hook = posted_slugs([e for e in entries if e.get("hook")], "youtube")
    todo = [(s, p, h) for s, p, h in candidates(a.hooks)
            if s not in (done_hook if h else done_full)]
    if not a.force:
        keep: list[tuple[str, Path, bool]] = []
        left = 0
        for slug, path, is_hook in todo:
            if on_media_release(path.name) is not False:
                left += 1
                continue
            keep.append((slug, path, is_hook))
        if left:
            print(f"{left} video(s) are on the media release — left for the "
                  f"release rail to publish (one chokepoint per channel)")
        todo = keep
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
