#!/usr/bin/env python3
"""Render a vertical (1080x1920) lyric video from a REAL aligned timing.

The lyric appears at its real sung time (from ops/lyric_align.py), not an
estimate — that is what let K approve lyrics on screen again (2026-12-24) after
the drifting estimated sweep was rejected. The default window is the first
chorus (the hook), ~58 s, so the file drops straight into a FB Reel / Short.

  python3 ops/lyric_align.py 91-yang-hai-chai-yu         # build the timing first
  python3 ops/lyric_reel.py  91-yang-hai-chai-yu         # -> library/vertical/lyric-<slug>.mp4
  python3 ops/lyric_reel.py  <slug> --start 29 --end 87  # explicit window

The reel uses the full mix (song-<slug>.mp3) so the vocal is heard with the
words; loudnorm brings it into the clip floor's band.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SONGS = ROOT / "music938-1"
sys.path.insert(0, str(SONGS / "scripts"))
sys.path.insert(0, str(ROOT / "ops"))

from make_karaoke import _ts, _escape, ass_filter, FONT  # noqa: E402  reuse the lyric engine
from lyric_align import sung_lines  # noqa: E402

W, H, FPS = 1080, 1920, 30
HOOK_SECONDS = 58.0
LEAD_IN = 1.0
SHOT_SECONDS = 4.5   # one 4K still on screen; a cut every ~4.5s keeps it moving
MIN_SHOTS = 6        # fewer than this reads as a slideshow — refill the library
ZMAX = 1.16          # zoom cap within one shot


def chorus_indices(slug: str) -> list[int]:
    """Indices (into sung_lines order) of lines inside a [chorus] section."""
    text = (SONGS / "lyrics" / f"{slug}.txt").read_text(encoding="utf-8")
    idx: list[int] = []
    section = ""
    n = 0
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if section == "chorus":
            idx.append(n)
        n += 1
    return idx


def build_ass(lines: list[dict]) -> str:
    """ASS with one line on screen per sung line, at its real (window-relative) time."""
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lyric,{FONT},60,&H00FFFFFF,&H00FFFFFF,&H00141414,&H80000000,1,0,0,0,100,100,0.5,0,1,4,3,2,64,64,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for i, ln in enumerate(lines):
        start = ln["start"]
        # Hold a line until the next begins (no flicker), but never past the clip.
        nxt = lines[i + 1]["start"] if i + 1 < len(lines) else start + 2.0
        end = max(start + 0.8, min(nxt, ln["end"] + 1.2))
        events.append(
            f"Dialogue: 0,{_ts(start)},{_ts(end)},Lyric,,0,0,0,,"
            f"{{\\fad(160,160)}}{_escape(ln['text'])}")
    return head + "\n".join(events) + "\n"


def _shots_for(slug: str, dur: float) -> list[Path]:
    """The 4K stills for this reel: the song's mood shelf first, no repeats.

    Uses the same no-repeat 4K picker the MV rail uses (`library_scenes`), so a
    reel cycles many distinct photographs instead of one looping cover — K's
    "use new pictures, stop repeating the old ones". Falls back to make_short's
    art, then the cover, so a thin library never blocks a render.
    """
    want = max(MIN_SHOTS, round(dur / SHOT_SECONDS))
    sys.path.insert(0, str(SONGS / "scripts"))
    try:
        import make_music_video as mmv  # noqa: PLC0415
        shots = mmv.library_scenes(slug, want, log=lambda *_a, **_k: None)
        if len(shots) >= MIN_SHOTS:
            return shots[:want]
    except Exception:  # noqa: BLE001
        pass
    try:
        import make_short  # noqa: PLC0415
        arts = make_short.vertical_art(slug, want)
        if len(arts) >= MIN_SHOTS:
            return arts[:want]
    except Exception:  # noqa: BLE001
        pass
    cover = SONGS / "library" / "covers" / f"cover-{slug}.jpg"
    return [cover] if cover.exists() else []


def render(slug: str, start: float | None, end: float | None,
           timing: Path | None = None) -> Path:
    timing = timing or (SONGS / "library" / "songs" / f"timing-{slug}.json")
    if not timing.exists():
        raise SystemExit(f"no {timing}; run: python3 ops/lyric_align.py {slug}")
    data = json.loads(timing.read_text(encoding="utf-8"))
    lines = data["lines"]

    if start is None:
        ci = chorus_indices(slug)
        start = lines[ci[0]]["start"] if ci else lines[0]["start"]
        start = max(0.0, start - LEAD_IN)
    if end is None:
        end = min(start + HOOK_SECONDS, lines[-1]["end"] + 1.5)
    dur = end - start

    audio = SONGS / "library" / "songs" / f"song-{slug}.mp3"
    if not audio.exists():
        raise SystemExit(f"missing {audio}")

    window = [dict(ln, start=round(ln["start"] - start, 3),
                   end=round(ln["end"] - start, 3))
              for ln in lines if start <= ln["start"] < end]
    if not window:
        raise SystemExit(f"no lyric lines inside {start:.1f}-{end:.1f}s")

    work = SONGS / "work" / slug
    work.mkdir(parents=True, exist_ok=True)
    ass_path = work / "lyric-reel.ass"
    ass_path.write_text(build_ass(window), encoding="utf-8")

    out = SONGS / "library" / "vertical" / f"lyric-{slug}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)

    # A montage of many distinct 4K stills (not one looping cover), each held with
    # a slow zoom/pan and cut every ~4.5s, with the lyrics laid over the top. Each
    # still is a single input to its own zoompan with d=<its frames> so the zoom
    # accumulates within the shot (d=1 would freeze it — measured median 0.0).
    shots = _shots_for(slug, dur)
    if not shots:
        raise SystemExit(f"{slug}: no pictures — fill the library "
                         "(python3 ops/picture_library.py fill --theme nature --want 16)")
    n = len(shots)
    per = dur / n
    total = max(1, int(round(dur * FPS)))
    chains = []
    for i in range(n):
        fr = (int(round(per * FPS)) if i < n - 1
              else max(1, total - int(round(per * FPS)) * (n - 1)))
        fr = max(1, fr)
        incr = (ZMAX - 1.0) / fr
        z = (f"min(zoom+{incr:.6f},{ZMAX})" if i % 2 == 0
             else f"if(eq(on,0),{ZMAX},max(zoom-{incr:.6f},1.0))")
        xd = 40 if i % 3 == 0 else (-40 if i % 3 == 1 else 0)
        chains.append(
            f"[{i}:v]scale=1620:2880:force_original_aspect_ratio=increase,"
            f"crop=1620:2880,"
            f"zoompan=z='{z}':d={fr}:x='iw/2-(iw/zoom/2)+{xd}*(on/{fr})':"
            f"y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},setsar=1[v{i}]")
    concat = "".join(f"[v{i}]" for i in range(n))
    chains.append(f"{concat}concat=n={n}:v=1:a=0[vc]")
    chains.append(f"[vc]{ass_filter(ass_path)}[v]")
    chains.append(f"[{n}:a]loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.9:level=0[a]")

    inputs: list[str] = []
    for p in shots:
        inputs += ["-i", str(p)]
    inputs += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(audio)]
    args = inputs + [
        "-filter_complex", ";".join(chains),
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-maxrate", "5M", "-bufsize", "10M",
        "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
        "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out)]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)
    return out


def render_all() -> int:
    """Render every publishable song that already has a timing file.

    Songs without a timing need `ops/lyric_align.py <slug>` first (Whisper, slow),
    so they are skipped with a note rather than aligned inline.
    """
    import compass  # the one way a song lane lists songs (fails closed)

    n = 0
    for slug in compass.songs("lyric"):
        tp = SONGS / "library" / "songs" / f"timing-{slug}.json"
        if not tp.exists():
            print(f"  skip {slug}: no timing (run ops/lyric_align.py {slug})")
            continue
        try:
            out = render(slug, None, None, tp)
        except SystemExit as exc:
            print(f"  skip {slug}: {exc}")
            continue
        print(f"  {slug}: {out} ({out.stat().st_size // 1024} KB)")
        n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("slug", nargs="?")
    ap.add_argument("--all", action="store_true",
                    help="every publishable song that has a timing file")
    ap.add_argument("--start", type=float, default=None)
    ap.add_argument("--end", type=float, default=None)
    ap.add_argument("--timing")
    a = ap.parse_args()
    if a.all:
        n = render_all()
        print(f"rendered {n} lyric reel(s)")
        return 0
    if not a.slug:
        ap.error("give a slug or --all")
    out = render(a.slug, a.start, a.end,
                 Path(a.timing) if a.timing else None)
    print(f"{a.slug}: {out} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
