#!/usr/bin/env python3
"""Cut a 30-second vertical Short from a song we own.

The channel's only clips that ever reached more than a thousand views are the
"ร้องต่อไหม?" verticals; the long mixes get a few hundred. Shorts do not count
toward the 4,000 watch-hour gate, so their job is to bring people in — the
description and the pinned comment point at the latest long mix.

    python3 ops/shorts_song.py 01-khon-di-thi-chak-pai
    python3 ops/shorts_song.py 01-khon-di-thi-chak-pai --start 62 --seconds 28
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SONGS = ROOT / "music938-1" / "library" / "songs"
GE = ROOT / "work" / "ge-songs"
FONT_B = ROOT / "work" / "prapian" / "fonts" / "Kanit-Bold.ttf"
FONT_S = ROOT / "work" / "prapian" / "fonts" / "Kanit-SemiBold.ttf"


def meta(slug: str) -> dict:
    import re
    p = ROOT / "music938-1" / "lyrics" / f"{slug}.txt"
    out = {"title": slug, "subtitle": ""}
    if p.exists():
        for line in p.read_text().splitlines()[:10]:
            m = re.match(r"#\s*(TITLE|SUBTITLE):\s*(.+)", line)
            if m:
                out[m.group(1).lower()] = m.group(2).strip()
    return out


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def art_for(slug: str) -> Path | None:
    d = GE / slug
    for pat in ("img2.png", "img1.png", "cover*.jpg", "cover*.png"):
        hit = sorted(d.glob(pat)) if any(c in pat for c in "*?") else ([d / pat] if (d / pat).exists() else [])
        if hit:
            return hit[0]
    return None


def render(slug: str, start: float | None, seconds: float, out: Path) -> dict:
    song = SONGS / f"song-{slug}.mp3"
    if not song.exists():
        song = SONGS / f"song-{slug}.wav"
    if not song.exists():
        raise SystemExit(f"no master for {slug} in {SONGS}")
    art = art_for(slug)
    if not art:
        raise SystemExit(f"no GE picture for {slug}; run ops/ge_song_visuals.py generate")
    info = meta(slug)
    total = duration(song)
    if start is None:
        start = round(total * 0.28, 2)
    start = max(0.0, min(start, max(0.0, total - seconds - 1)))
    txt = info["title"].replace("'", "")
    vf = (
        "scale=1920:3440:force_original_aspect_ratio=increase,crop=1920:3440,zoompan=z='1+0.0004*on':x='iw/2-(iw/zoom/2)':"
        "y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=30,"
        f"drawtext=fontfile={FONT_B}:text='{txt}':fontsize=68:fontcolor=white:"
        "shadowcolor=black@0.7:shadowx=3:shadowy=4:x=(w-text_w)/2:y=h*0.70:text_shaping=1,"
        f"drawtext=fontfile={FONT_S}:text='ร้องต่อไหม?':fontsize=44:fontcolor=white:"
        "shadowcolor=black@0.7:shadowx=2:shadowy=3:x=(w-text_w)/2:y=h*0.70+90:text_shaping=1"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-loop", "1", "-i", str(art),
           "-ss", str(start), "-t", str(seconds), "-i", str(song),
           "-vf", vf, "-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
           "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    sys.path.insert(0, str(ROOT / "ops"))
    import clip_standard  # noqa: PLC0415
    problems = clip_standard.check(str(out), "vertical")
    bad = [p for p in problems if not p[1]]
    if bad:
        out.unlink(missing_ok=True)
        raise SystemExit("short below the clip floor: " + "; ".join(p[0] for p in bad))
    return {"slug": slug, "path": str(out), "start": start, "seconds": seconds,
            "bytes": out.stat().st_size}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("slug")
    ap.add_argument("--start", type=float)
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = Path(a.out) if a.out else GE / a.slug / f"short-{a.slug}.mp4"
    info = render(a.slug, a.start, a.seconds, out)
    print(json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
