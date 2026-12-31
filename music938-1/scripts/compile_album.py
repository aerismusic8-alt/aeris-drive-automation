#!/usr/bin/env python3
"""Build a long-form album compilation from the songs already on disk.

Why this is the main lever for monetization. The watch-hour bar is 4,000 hours
in 12 months. A 3-minute song watched once earns 0.05 of an hour, so clearing the
bar on songs alone needs ~80,000 song views. One 60-minute compilation watched
once earns a whole hour, so it needs ~4,000 views. Same songs, same generation
cost, 20x less audience required. Music channels live on this.

A compilation reuses the songs already built, so it costs no Flow Music
generation and no extra quota beyond one upload.

    python3 scripts/compile_album.py --list                 # what would go in
    python3 scripts/compile_album.py --name "รวมเพลงไทยป็อป" --max 60
    python3 scripts/compile_album.py --name ... --max 60 --render
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
SONGS = ROOT / "library" / "songs"
COVERS = ROOT / "library" / "covers"
COMPILED = ROOT / "library" / "compilations"
LYRICS = ROOT / "lyrics"

W, H, FPS = 1920, 1080, 25
CROSSFADE = 4.0  # seconds of overlap between tracks
# Below this the `N เพลง` in the title is not credible. The scan's winning
# compilations carry 32-110 songs; 12 is a floor for a "รวมเพลง" to feel real.
MIN_TRACKS = 12

# A themed compilation is a real album at a lower count than the full-catalogue
# dump. The winning "รวมเพลงเศร้า" channels ship 30-100 songs, but 8 Thai songs
# at ~3.5 minutes each is already ~28 minutes of continuous listening, and the
# title's "N เพลง" stays honest. The full dump keeps the higher floor so it
# never ships half-empty.
MIN_THEME_TRACKS = 8

# Themed compilations, keyed off the `# MOOD:` the lyric already carries.
#
# Why more than one. The 2026-11-08 competitor scan (10 real Thai channels, no
# API quota) found the winning channels publish *many* long-form compilations,
# each titled for a search intent — "เพลงเศร้าไทย", "ฟังเพลงไทยเพราะๆ ขับรถ
# ทำงาน อ่านหนังสือ คาเฟ่". A single generic compilation leaves the watch-hour
# lever unused; one video per intent gives a searcher a video that names their
# moment. The mood sets are disjoint, so no song lands in two themes: the
# compilations are genuinely different, not one tracklist re-titled, which is
# what the advisor panel warned YouTube's originality review would punish.
THEMES: dict[str, dict] = {
    "sad": {"name": "รวมเพลงเศร้าไทย", "use_case": "อกหัก คิดถึงคนเก่า ฟังตอนดึก",
            "moods": ("sad", "mystic")},
    "chill": {"name": "เพลงไทยฟังสบาย", "use_case": "ขับรถ ทำงาน อ่านหนังสือ คาเฟ่",
              "moods": ("calm", "warm")},
    "power": {"name": "เพลงไทยให้กำลังใจ", "use_case": "เริ่มวันใหม่ สู้ต่อ ไม่ยอมแพ้",
              "moods": ("hopeful", "epic")},
}


def parse_lyrics(slug: str) -> dict:
    hdr: dict[str, str] = {}
    for line in (LYRICS / f"{slug}.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"#\s*(TITLE|MOOD|KEY|VOICE)\s*:\s*(.+)", line)
        if m:
            hdr[m.group(1)] = m.group(2).strip()
            continue
        if line.strip() and not line.startswith("#"):
            break
    return hdr


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def available_songs() -> list[str]:
    """Songs a compilation may carry: publishable genre, and a cover to paint.

    A compilation is a new upload of every song it carries, so a parked genre
    must not reach it by the back door (K parked lukthung/morlam 2026-11-13).
    The genre answer comes from `ops/compass.py`, the one place that decides it.
    """
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import compass  # noqa: PLC0415

    return [s for s in compass.songs("compilation")
            if (COVERS / f"cover-{s}.jpg").exists()]


def pick(max_minutes: float, theme: str | None = None) -> list[str]:
    """Fill up to max_minutes with songs, in catalogue order.

    With a `theme`, only songs whose `# MOOD:` is in that theme are eligible.
    The theme sets are disjoint, so two themed compilations never share a song
    and the result is a genuinely different album rather than one tracklist
    re-titled.
    """
    moods = set(THEMES[theme]["moods"]) if theme else None
    chosen, total = [], 0.0
    for slug in available_songs():
        if moods is not None and parse_lyrics(slug).get("MOOD") not in moods:
            continue
        d = duration(SONGS / f"song-{slug}.mp3")
        if not d:
            continue
        # Each added track overlaps the previous by CROSSFADE, so the real cost
        # is d - CROSSFADE once something is already in the list.
        cost = d if not chosen else max(0.0, d - CROSSFADE)
        if total + cost > max_minutes * 60:
            break
        chosen.append(slug)
        total += cost
    return chosen


def build_tracklist(slugs: list[str]) -> str:
    lines = []
    for i, slug in enumerate(slugs, 1):
        h = parse_lyrics(slug)
        lines.append(f"{i:02d}. {h.get('TITLE', slug)}")
    return "\n".join(lines)


def build_chapters(slugs: list[str]) -> str:
    """A YouTube chapter list, so a viewer can jump to the song they want.

    This is the part that makes the `(เลือกเพลงฟังได้)` promise in the title real.
    The competitor scan found it is the single strongest signal in the whole
    dataset: 37 of the videos past 100k views carry that phrase and **none** of
    the sub-1k videos do. It only works if the timestamps are in the description,
    so the chapters are built from the same durations the render uses.
    """
    lines, t = [], 0.0
    for i, slug in enumerate(slugs, 1):
        h = parse_lyrics(slug)
        total = int(round(t))
        lines.append(f"{total // 60:02d}:{total % 60:02d} {i:02d}. {h.get('TITLE', slug)}")
        t += duration(SONGS / f"song-{slug}.mp3") - CROSSFADE
    return "\n".join(lines)


def compilation_title(name: str, n_tracks: int, use_case: str = "") -> str:
    """The title shape the scan says wins: `<theme> <n> เพลง (เลือกเพลงฟังได้)`.

    The three highest-viewed videos in the dataset are all this shape and all run
    past 2 hours. Keep it under 60 characters so nothing is truncated.

    A themed compilation prepends the listening occasion ("ขับรถ ทำงาน อ่านหนังสือ
    คาเฟ่"), which is what the winning titles lead with — a searcher types a
    moment, not a mood word. It is dropped from the tail when the 60-char budget
    runs out, so the honest `(เลือกเพลงฟังได้)` promise always survives.
    """
    head = f"{use_case} | " if use_case else ""
    title = f"{head}{name} {n_tracks} เพลง (เลือกเพลงฟังได้)"
    if len(title) > 100:
        title = f"{name} {n_tracks} เพลง (เลือกเพลงฟังได้)"
    return title[:100]


def compilation_description(name: str, slugs: list[str],
                            use_case: str = "") -> str:
    """Description with the chapter list, which is what enables song skipping."""
    lead = f"🎧 {use_case}\n\n" if use_case else ""
    # The compilation is the channel's most-watched video (268 views vs a 24
    # median, 2026-11-09) yet its description carried no subscribe or affiliate
    # ask at all — the only revenue surface that pays without a follower gate is
    # Shopee Affiliate, and the card Shorts that carry it are below the fold and
    # unclickable in-feed. The advisor panel (2026-11-09, duck+pollinations) put
    # the CTA on the existing top video first, because it is free, fast and tests
    # whether the bottleneck is audience-product *fit* rather than card count.
    # `monetize.cta` leads with the subscribe (the actual 1,000-sub gate) then
    # the Shopee link; it degrades to "" so a description never breaks.
    try:
        import monetize
        cta = monetize.cta("youtube")
    except Exception:
        cta = ""
    cta_block = f"{cta}\n\n" if cta else ""
    return (
        f"🎵 {name} — รวม {len(slugs)} เพลงไทย\n\n"
        f"{lead}"
        f"🤖 ห้องเพลงของเรา — ค่ายเพลง AI สร้างเพลงและเสียงร้องด้วย AI\n\n"
        f"{cta_block}"
        f"👉 กดเลือกเพลงที่อยากฟังได้จากรายการด้านล่าง\n\n"
        f"⏱️ รายการเพลง\n{build_chapters(slugs)}\n\n"
        f"🎧 ฟังเพลิน ๆ ได้ทั้งวัน ไม่ต้องกดเปลี่ยน\n"
        f"✨ ห้องเพลงของเรา — ค่ายเพลง AI\n\n"
        f"#เพลงไทย #รวมเพลงไทย #เพลงป็อป #เพลงแดนซ์ #เพลงร็อก "
        f"#ค่ายเพลงAI #AIMusic #ห้องเพลงของเรา #เพลงฟังสบาย\n"
    )


def cover_for(slugs: list[str]) -> Path:
    """The one still held under the whole album.

    The first song's cover is a preference, not a requirement. `--only` (the
    ten-new-songs album) skips the cover filter `available_songs()` applies, so a
    song whose cover never reached the media store used to hand ffmpeg a path
    that does not exist and the rail went red for the whole album (run
    53011251217, 2026-12-31: songs 86-99 had masters and no covers). Fall through
    the album's own songs, then draw the same deterministic poster every song
    gets, so a missing cover costs a picture rather than the run.
    """
    for slug in slugs:
        art = COVERS / f"cover-{slug}.jpg"
        if art.exists():
            if slug != slugs[0]:
                print(f"no cover for {slugs[0]} — using {art.name}", file=sys.stderr)
            return art
    import covers  # noqa: PLC0415 - only on the miss path (needs Pillow)
    print(f"no cover on disk for any of {len(slugs)} song(s) — drawing one for "
          f"{slugs[0]}", file=sys.stderr)
    return covers.write_cover(slugs[0])


def render(name: str, slugs: list[str], *, out_name: str | None = None,
           use_case: str = "") -> Path:
    if not slugs:
        raise SystemExit("no songs to compile — nothing built yet")
    COMPILED.mkdir(parents=True, exist_ok=True)

    inputs: list[str] = []
    for slug in slugs:
        inputs += ["-i", str(SONGS / f"song-{slug}.mp3")]

    # Acrossfade the whole chain, then hold one still under all of it.
    parts, prev = [], "[0:a]"
    for i in range(1, len(slugs)):
        label = f"[a{i}]"
        parts.append(f"{prev}[{i}:a]acrossfade=d={CROSSFADE}:c1=tri:c2=tri{label}")
        prev = label
    # A single track needs no filter, and `-map [0:a]` would fail: brackets name
    # a filter output, not an input stream. Map the stream directly instead.
    src = prev if parts else "[0:a]"
    # The masters are normalised one by one, but joining them and encoding to AAC
    # pushes inter-sample peaks back over the ceiling: the built album measured
    # -0.7 dBTP and the clip gate refused the upload (2026-11-30), so K's album
    # lane could not ship at all. Normalise the joined chain and aim the true peak
    # at -2.0 dBTP, which leaves room for the ~0.3-0.5 dB an AAC encode adds.
    # One-pass loudnorm does not hold that target on a long, wide-LRA join: Vol.22
    # (23 tracks, 75 min) came out at -0.6 dBTP and the gate refused it again
    # (2026-12-20). Every other lane (MV, Short, film, karaoke) pairs loudnorm
    # with this limiter, which is what caps the peak after the encode; measured
    # on that same join, loudnorm alone -0.6 dBTP, with the limiter -1.5 dBTP.
    parts.append(f"{src}loudnorm=I=-14:TP=-2.0:LRA=11,"
                 f"alimiter=limit=0.7:level=0,aresample=48000[aout]")
    audio_map = "[aout]"

    # The still is the last input, after all the audio.
    still_idx = len(slugs)
    cover = cover_for(slugs)
    inputs += ["-loop", "1", "-i", str(cover)]
    fc = ";".join(parts + [
        f"[{still_idx}:v]scale={W}:{H},"
        f"zoompan=z='min(zoom+0.00012,1.10)':d=1:x='iw/2-(iw/zoom/2)':"
        f"y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},format=yuv420p[v]"
    ])

    out = COMPILED / f"{out_name or 'compilation'}.mp4"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs,
           "-filter_complex", fc, "-map", "[v]", "-map", audio_map,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-pix_fmt", "yuv420p", "-r", str(FPS),
           # Masters are 96 kHz, and ffmpeg keeps the highest input rate for the
           # joined stream, so the build came out at 96 kHz and the clip floor
           # refused it ("aac 96000Hz", 2026-12-02). The floor asks for 48 kHz.
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest",
           "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)

    # Write the chaptered description, not the bare tracklist: `main()` writes it
    # first and this used to overwrite it, which silently dropped the timestamps
    # that the `(เลือกเพลงฟังได้)` title promises. Chapters are the point.
    (COMPILED / f"{out_name or 'compilation'}.txt").write_text(
        compilation_description(name, slugs, use_case), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", default="รวมเพลงไทยป็อป")
    ap.add_argument("--theme", choices=sorted(THEMES),
                    help="build a themed album from one mood set (sad/chill/power)")
    ap.add_argument("--max", type=float, default=60.0, help="target minutes")
    ap.add_argument("--list", action="store_true", help="show the tracklist, render nothing")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--only", metavar="FILE",
                    help="one song slug per line; overrides --theme/--max")
    ap.add_argument("--min-tracks", type=int, default=None,
                    help="override the track floor (the ten-new-songs album is ten)")
    args = ap.parse_args()

    theme = args.theme
    if theme:
        args.name = THEMES[theme]["name"]
    use_case = THEMES[theme]["use_case"] if theme else ""
    # A theme's stem keys the state file, so `upload_compilation.py` can tell a
    # published sad album from a chill one and never re-upload the same theme.
    stem = args.out or (f"compilation-{theme}" if theme else "compilation")

    if args.only:
        wanted = [l.strip() for l in Path(args.only).read_text(encoding="utf-8").splitlines() if l.strip()]
        have = {p.name[5:-4] for p in SONGS.glob("song-*.mp3")}
        slugs = [s for s in wanted if s in have]
        missing = [s for s in wanted if s not in have]
        if missing:
            print(f"no master on disk for: {', '.join(missing)}")
    else:
        slugs = pick(args.max, theme)
    if not slugs:
        print("nothing built yet — no song-*.mp3 with a cover on disk")
        return 0
    # A compilation of one or two songs is not a compilation: the title says
    # "N เพลง" and a viewer who opens it for 3 minutes feels misled. The scan's
    # winning compilations carry 32-110 songs. Hold the shape until the
    # catalogue can support it rather than shipping a thin one under a big title.
    floor = args.min_tracks if args.min_tracks is not None else (MIN_THEME_TRACKS if theme else MIN_TRACKS)
    if len(slugs) < floor:
        print(f"only {len(slugs)} song(s) eligible; a compilation needs at least "
              f"{floor} for the title to be honest. Nothing written.")
        return 0
    total = sum(duration(SONGS / f"song-{s}.mp3") for s in slugs) - CROSSFADE * (len(slugs) - 1)
    title = compilation_title(args.name, len(slugs), use_case)
    print(f"{title}\n{len(slugs)} tracks, ~{total/60:.1f} min\n")
    print(build_tracklist(slugs))
    # The description and the chapter list are what let a viewer skip to a song,
    # so they are written next to the render and handed to yt_publish.py.
    desc_file = COMPILED / f"{stem}.txt"
    desc_file.parent.mkdir(parents=True, exist_ok=True)
    desc_file.write_text(compilation_description(args.name, slugs, use_case),
                         encoding="utf-8")
    (COMPILED / f"{stem}.title").write_text(title, encoding="utf-8")
    # The uploader has to name every song it carries so the genre gate can run
    # on each one; the chaptered description is for viewers, this is for the gate.
    (COMPILED / f"{stem}.songs").write_text("\n".join(slugs) + "\n", encoding="utf-8")
    print(f"\ntitle: {title}\ndesc -> {desc_file}")
    if args.list or not args.render:
        print("\n(pass --render to build it)")
        return 0
    out = render(args.name, slugs, out_name=stem, use_case=use_case)
    print(f"\n{out}  ({out.stat().st_size/1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
