#!/usr/bin/env python3
"""Build a real music video for a song — many moving shots, cut on the beat.

K (2026-11-13): "ช่องทำเพลง ai จะใช้ภาพนิ่งแล้วใช้เทคนิค เป็นหน้าฉากแบบการเล่น
วีดีโอเคลื่อนไหว ทำภาพเหมือนดีเจคุมเครื่องเสียง แต่ไม่ค่อยมีทำมิวสิควีดีโอ ถ้าเราทำได้
น่าจะมีคนสนใจ."

Every other AI music channel ships one still cover on a slow fake zoom, dressed up
as "the DJ at the console". Nobody ships an actual music video. This rail does:
several scenes, each with real camera movement, cut on the song's own beat, with
an audio-reactive VJ bar. That is the differentiator, and it is the thing a viewer
scrolls past a still to watch.

Why the movement is real, measured. On this ffmpeg a slow zoom over a whole clip
gives ~1.9 mean abs frame diff (barely alive). A *short* shot with a strong pan
gives 7.2, a push+rotate 4.2 — close to a free AI image-to-video model (8.3) but
with no quota and no wait. So the motion here is built from many short, strongly
moving shots, not one long gentle zoom.

Rule #1: the scenes come from Pollinations (free, key-less), the camera moves are
ffmpeg, the audio is the song we already own. Nothing is paid for.

    python3 scripts/make_music_video.py --list
    python3 scripts/make_music_video.py 01-khon-di-thi-chak-pai
    python3 scripts/make_music_video.py 01-khon-di-thi-chak-pai --full
    python3 scripts/make_music_video.py --all --seconds 40
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ai_covers  # noqa: E402  (reuse the free, paced Pollinations fetch)
import release  # noqa: E402
from covers import THAI_FONT, _font  # noqa: E402
from make_short import _duration, chorus_span, load_lyrics  # noqa: E402

SONGS = ROOT / "library" / "songs"
COVERS = ROOT / "library" / "covers"
STORIES = ROOT / "library" / "stories"
SCENES = ROOT / "library" / "mv"          # AI-generated video scenes (cached)
WORK = ROOT / "work" / "mv"
OUT_DIR = ROOT / "library" / "musicvideo"

W, H, FPS = 1080, 1920, 30

# K, 2026-11-21: "รูปคลื่นตามจังหวะเพลงทำให้ใหญ่เพิ่มขึ้นอีก". The audio-reactive
# bar is the one element that answers the song, and at 220 px it read as a thin
# ribbon along the foot. Height, opacity and the gap under it are one decision,
# so they are kept together rather than scattered through the filter string.
WAVE_H = 520        # px at a 1920-tall frame, scaled by _k()
WAVE_ALPHA = 0.55
WAVE_MARGIN = 40
EQ_H = 620          # the drawn equalizer, same units; see ops/eq_overlay.py


def _k() -> float:
    """Overlay scale: every pixel size below was drawn for a 1920-tall frame.

    K asked for 4K MVs (2026-11-21). The camera moves are already parametric, but
    the cards and the VJ bar are absolute pixels, so at 2160x3840 an unscaled 96 px
    title reads as a caption. Everything that is a size is multiplied by this.
    """
    return H / 1920.0

# The AI scenes. These are the "not just a still" content: a console shot for the
# channel's signature, then places a lyric can live in. Kept text-free — Thai
# titles are composited by Pillow, because an image model misspells Thai.
SCENE_PROMPTS: list[tuple[str, str]] = [
    ("console", "a DJ seen from behind at a glowing mixing console, hands on the "
                "decks, neon nightclub, atmospheric haze, cinematic wide shot"),
    ("crowd", "a sea of raised hands in a dark neon club, silhouettes, sweeping "
              "stage light beams, confetti, cinematic"),
    ("city", "a rain-soaked neon city street at night, wet reflections, a lone "
             "figure walking away under a streetlight, cinematic"),
    ("sky", "a vast dramatic dusk sky over a dark silhouette landscape, "
            "volumetric clouds, warm horizon light, cinematic"),
]

# Camera moves over a still. Each returns an ffmpeg -vf fragment for a shot of
# `n` frames at FPS. The oversize factor leaves room to pan without black edges.
# A shot is short (2-4 s) so a strong move reads as energy, not as a drift.
MOVES: dict[str, str] = {
    # Push in: the classic, but over a SHORT shot it actually reads as motion.
    "push": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
             "crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})/2',"
             "zoompan=z='min(1+{zr}*on/{n},{zmax})':d=1:"
             "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"),
    # A card (cover art, story poster) has its title baked into the pixels, so it
    # must never be cropped: a 16:9 card cropped into a 9:16 frame loses both ends
    # of the title — seen on mv-01, where "คนดีที่จากไป" was cut at the edges. Fit
    # it whole over a blurred fill of itself, with the same slow zoom as the rest
    # so the shot is not a frozen still.
    "fit": ("split[a][b];"
            "[a]scale={w}:{h}:force_original_aspect_ratio=increase,"
            "crop={w}:{h},gblur=sigma=30,eq=brightness=-0.12[bg];"
            "[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,"
            "zoompan=z='min(1+{zr}*on/{n},{zmax})':d=1:"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"),
    "pull": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
             "crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})/2',"
             "zoompan=z='max({zmax}-{zr}*on/{n},1.0)':d=1:"
             "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"),
    # Pan right/left across the oversize: the strongest cheap move (7.2 measured).
    "pan_r": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
              "crop={w}:{h}:x='(iw-{w})*min(t/{d},1)':y='(ih-{h})/2'"),
    "pan_l": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
              "crop={w}:{h}:x='(iw-{w})*(1-min(t/{d},1))':y='(ih-{h})/2'"),
    # Tilt up/down, for the sky and the console.
    "tilt_u": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
               "crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})*(1-min(t/{d},1))'"),
    "tilt_d": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
               "crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})*min(t/{d},1)'"),
    # Diagonal drift: pan and push at once, the most "shot on a gimbal" of them.
    "drift": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
              "crop={w}:{h}:x='(iw-{w})*min(t/{d},1)':y='(ih-{h})*(1-min(t/{d},1))',"
              "zoompan=z='min(1+{zr}*on/{n},{zdmax})':d=1:"
              "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"),
    # Push with a slow sway, for the emotional chorus. It starts already zoomed
    # (Z_MIN) because `rotate` runs after the crop: at z=1.0 there is no overscan
    # for the rotation to eat, and the frame's corners go black.
    "push_rotate": ("scale={ow}:{oh}:force_original_aspect_ratio=increase,"
                    "crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})/2',"
                    "zoompan=z='min({zmin}+{zr}*on/{n},{zmax})':d=1:"
                    "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps},"
                    "rotate='0.012*sin(2*PI*t/{d})':fillcolor=black"),
}

# One move per shot, chosen so no two neighbours repeat and the song's arc rises:
# open wide, travel, and land on a push for the hook.
MOVE_ORDER = ("pan_r", "push", "drift", "tilt_u", "pull", "pan_l",
              "push_rotate", "tilt_d")

# How much bigger than the frame the pan source is. This is also the distance a
# pan travels in one shot, so it sets how fast the picture slides: 1.45 moved 45%
# of the frame width inside a 1.6 s shot, which reads as a whip pan rather than a
# camera. 1.20 halves that travel and the longer shot below quarters the speed.
OVERSIZE = 1.20

# Zoom travel per shot. The old 0.16-0.34 range was a lunge; a push that grows
# ~10% over three seconds reads as a deliberate move.
ZOOM_RATE = 0.10
ZOOM_MAX = 1.18
ZOOM_DRIFT_MAX = 1.08
# `push_rotate` rotates after the crop, so it needs overscan to rotate into or
# the corners swing black. Start it already inside the zoom range.
ZOOM_MIN_ROTATE = 1.10

# K, 2026-11-20: "ภาพเลื่อนเร็วเกิน" — the picture moved too fast. At two beats
# per cut a 120 bpm song changed shot every 1.6 s (140 shots in 222 s), and each
# shot slid 45% of the frame. The cut now lands on the beat but only where a shot
# is long enough to read: three to four seconds.
SHOT_MIN, SHOT_MAX = 2.8, 5.5


def shot_seconds(bpm: float) -> float:
    """Per-shot length for a song at `bpm`: a whole number of beats, 2.8-5.5 s.

    The multiple is chosen rather than fixed, so a cut still lands on the beat at
    any tempo while the shot itself stays long enough to watch: 68 bpm gives four
    beats (3.5 s), 120 bpm six (3.0 s), 180 bpm eight (2.7 s).
    """
    beat = 60.0 / max(bpm, 40.0)
    for beats in (2, 3, 4, 6, 8, 10, 12, 16):
        length = beat * beats
        if length >= SHOT_MIN:
            return min(SHOT_MAX, length)
    return SHOT_MAX


def distinct_sources(paths: list[Path]) -> list[Path]:
    """The pictures, each one once, in order (K, 2026-11-21).

    "ภาพ mv ห้ามซ้ำกันในแต่ละ mv" — a still may appear only once in a video.
    Two entries can resolve to the same file (a cover that is also in the
    library), and a caller may hand the same path twice, so dedupe on the
    resolved path rather than on the string.
    """
    seen: set[Path] = set()
    out: list[Path] = []
    for p in paths:
        key = p.resolve()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def plan_shots(length: float, bpm: float) -> tuple[int, float]:
    """How many shots the video has, and the evened-out length of each.

    Evened out so the last shot is not a stub and every shot gets the same
    camera move budget.
    """
    n = max(3, int(math.ceil(length / shot_seconds(bpm))))
    return n, length / n


def _scene(slug: str, name: str) -> Path:
    return SCENES / f"scene-{slug}-{name}.jpg"


def scene_prompt(name: str) -> str:
    return next(p for n, p in SCENE_PROMPTS if n == name)


# Song mood -> picture-library theme. The library holds real 4K photographs, and
# a 4K source is what lets a pan or push stay sharp; Pollinations answers at
# 1024x576, which softens the moment the camera moves. So the library is tried
# first and the AI route is only a gap-filler.
MOOD_THEMES: dict[str, str] = {
    "sad": "lesson", "hopeful": "nature", "warm": "city", "mystic": "horror",
    "calm": "nature", "epic": "temple",
}


def library_scenes(slug: str, want: int, log=print) -> list[Path]:
    """4K stills from the picture library, chosen by the song's mood."""
    try:
        sys.path.insert(0, str(ROOT.parent / "ops"))
        import media_home  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return []
    meta, _ = load_lyrics(slug)
    theme = MOOD_THEMES.get((meta.get("mood") or "").lower(), "city")
    try:
        lib = media_home.pictures()
    except SystemExit:
        return []
    idx = lib / "index.json"
    if not idx.exists():
        return []
    try:
        rows = json.loads(idx.read_text(encoding="utf-8")).get("images", [])
    except (OSError, ValueError):
        return []
    # Keep the whole catalogue in `rows`; the theme filter is a view of it. Saving
    # the filtered list back deleted every other theme's pictures from the index,
    # so each MV build shrank the library it drew from (measured 2026-11-22: the
    # slow song could only find 15 stills for 78 shots).
    present = [r for r in rows if (lib / r["file"]).exists()]
    # Drop what another MV already used *before* choosing, otherwise the picker
    # hands back spent pictures and the no-repeat gate can only refuse the build.
    try:
        import no_repeat  # noqa: PLC0415
        spent = no_repeat.spent(slug)
        present = [r for r in present if no_repeat.sha(lib / r["file"], "sha1") not in spent]
    except Exception:  # noqa: BLE001
        pass
    mine = sorted((r for r in present if r.get("theme") == theme),
                  key=lambda r: (r.get("uses") or 0, r.get("id") or ""))
    if len(mine) < want:
        # The mood's shelf is finite and other MVs spend it too. Falling back to
        # the other themes keeps the "no picture twice, ever" rule intact when
        # the preferred theme runs dry, instead of failing the render.
        others = sorted((r for r in present if r.get("theme") != theme),
                        key=lambda r: (r.get("uses") or 0, r.get("id") or ""))
        mine = mine + others
    picked = [lib / r["file"] for r in mine[:want]]
    for r in mine[:want]:
        r["uses"] = (r.get("uses") or 0) + 1
    if picked:
        # `present` is the spent-filtered view, so writing it back would drop
        # every picture another MV has used from the catalogue for good
        # (measured 2026-12-05: 104 stills on disk, 84 in the index).
        try:
            idx.write_text(json.dumps({"images": rows}, ensure_ascii=False, indent=1))
        except OSError:
            pass
        log(f"  [mv] {len(picked)} scene(s) from the 4K library ({theme})")
    return picked


def make_scene(slug: str, name: str, *, force: bool = False) -> Path:
    """Generate (or reuse) one AI scene at 16:9, via the free Pollinations route."""
    out = _scene(slug, name)
    if out.exists() and not force:
        return out
    SCENES.mkdir(parents=True, exist_ok=True)
    meta, _ = load_lyrics(slug)
    prompt = (scene_prompt(name)
              + f" | mood: {meta.get('mood', 'cinematic')}, "
              + "style: cinematic film still, moody, rich colour grading, "
                "high dynamic range, anamorphic, subtle grain, "
                "absolutely no text, no letters, no words, no watermark")
    seed = abs(hash((slug, name))) % 100000
    data = ai_covers._fetch_pollinations(prompt, seed)
    out.write_bytes(data)
    return out


def _shot_filter(move: str, frames: int, dur: float) -> str:
    ow, oh = int(W * OVERSIZE), int(H * OVERSIZE)
    # A zoom that moves less than one output pixel per frame rounds to the same
    # pixel twice, and the picture freezes for a frame or two (measured: 3
    # duplicates in a 420-frame sample). Rendering the move oversized and scaling
    # down keeps every frame different without speeding the move up.
    if "zoompan" in MOVES[move]:
        ss = 1.5
        return (MOVES[move].format(w=int(W * ss), h=int(H * ss),
                                   ow=int(ow * ss), oh=int(oh * ss),
                                   n=frames, d=f"{dur:.3f}", fps=FPS,
                                   zr=ZOOM_RATE, zmax=ZOOM_MAX,
                                   zdmax=ZOOM_DRIFT_MAX,
                                   zmin=ZOOM_MIN_ROTATE)
                + f",scale={W}:{H}:flags=lanczos")
    return MOVES[move].format(w=W, h=H, ow=ow, oh=oh, n=frames, d=f"{dur:.3f}",
                              fps=FPS, zr=ZOOM_RATE, zmax=ZOOM_MAX,
                              zdmax=ZOOM_DRIFT_MAX, zmin=ZOOM_MIN_ROTATE)


def render_shot(src: Path, move: str, dur: float, out: Path,
                ffmpeg: str = "ffmpeg") -> None:
    """Render one still into a moving shot of `dur` seconds."""
    frames = max(1, int(round(dur * FPS)))
    vf = _shot_filter(move, frames, dur) + ",setsar=1,format=yuv420p"
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-loop", "1", "-framerate", str(FPS),
         "-i", str(src), "-frames:v", str(frames), "-vf", vf, "-r", str(FPS),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(out)],
        check=True)


def _cut_card(text: str, sub: str, out: Path, *, fade: bool = True) -> None:
    """A Thai title/end card on a dark field, so the video opens and closes right."""
    from PIL import Image, ImageDraw, ImageFilter

    k = _k()
    img = Image.new("RGB", (W, H), (10, 10, 14))
    d = ImageDraw.Draw(img)
    for i in range(60):  # a soft vertical glow, no photo needed
        c = int(10 + 40 * (1 - abs(i - 30) / 30))
        d.rectangle([0, i * H // 60, W, (i + 1) * H // 60], fill=(c // 3, c // 4, c))
    img = img.filter(ImageFilter.GaussianBlur(max(2.0, 8 * k)))
    d = ImageDraw.Draw(img)
    f1 = _font(THAI_FONT, int(96 * k), bold=True)
    f2 = _font(THAI_FONT, int(52 * k))
    tw = d.textlength(text, font=f1)
    d.text(((W - tw) / 2, H / 2 - int(140 * k)), text, font=f1,
           fill=(255, 255, 255))
    sw = d.textlength(sub, font=f2)
    d.text(((W - sw) / 2, H / 2 + int(10 * k)), sub, font=f2,
           fill=(180, 200, 255))
    img.save(out)


def shelve(clip: str, title: str, theme: str) -> str:
    """Move a QC-passed MV onto the finished shelf and index it (K 2026-11-20)."""
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import media_home  # noqa: PLC0415

    dest_dir = media_home.finished()
    dest = dest_dir / Path(clip).name
    if Path(clip).resolve() != dest.resolve():
        Path(clip).replace(dest)
    idx = dest_dir / "index.json"
    try:
        data = json.loads(idx.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"clips": []}
    clips = [c for c in data.get("clips", []) if c.get("file") != dest.name]
    clips.append({
        "file": dest.name, "title": title, "theme": theme,
        "bytes": dest.stat().st_size,
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="seconds"),
        "uploaded": False,
    })
    idx.write_text(json.dumps({"clips": clips}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    return str(dest)


PALETTE_LEDGER = WORK / "palette-ledger.json"
PALETTE_ROTATION = ["candy", "tide", "ember", "orchid", "moss", "brass", "neon", "dusk"]


def palette_for(slug: str) -> str:
    """The MV's own colour, fixed for the life of that MV.

    K, 2026-11-21: "เปลี่ยนสีไม่ให้ซ้ำกันนะ". A rotation rather than a hash, so
    two MVs in a row never share a palette and the channel keeps moving through
    the whole set before it comes back round.
    """
    import json  # noqa: PLC0415
    ledger = {}
    if PALETTE_LEDGER.exists():
        try:
            ledger = json.loads(PALETTE_LEDGER.read_text(encoding="utf-8"))
        except ValueError:
            ledger = {}
    if slug in ledger and ledger[slug] in PALETTE_ROTATION:
        return ledger[slug]
    used = set(ledger.values())
    pick = next((p for p in PALETTE_ROTATION if p not in used), PALETTE_ROTATION[0])
    ledger[slug] = pick
    PALETTE_LEDGER.parent.mkdir(parents=True, exist_ok=True)
    PALETTE_LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=1, sort_keys=True),
                              encoding="utf-8")
    return pick


def ge_scenes(slug: str) -> list[Path]:
    """Pictures generated for this song by `ops/ge_song_visuals.py`.

    K (2027-01-02): the songs take their pictures from Gemini Enterprise, not
    from the shared library. The folder is per song, so one song's pictures are
    never another song's.
    """
    d = ROOT.parent / "work" / "ge-songs" / slug
    return sorted(d.glob("img*.png")) if d.is_dir() else []


def build(slug: str, *, seconds: float | None = None, full: bool = False,
          ffmpeg: str = "ffmpeg", force_scenes: bool = False,
          equalizer: bool = False, palette: str | None = None,
          start: float | None = None) -> dict:
    # The lossless master when the renderer left one behind: an MV muxed from a
    # 192 kbps MP3 inherits its 16 kHz ceiling, which is exactly the "4K sound"
    # K ruled out. Fall back to the MP3 only when no WAV exists.
    song = SONGS / f"song-{slug}.wav"
    if not song.exists():
        song = SONGS / f"song-{slug}.mp3"
    if not song.exists():
        raise SystemExit(f"no song: {SONGS}/song-{slug}.[wav|mp3]")
    # An MV is a publish, so the genre rule applies. It is asked of the
    # compass, which is the one place that answers it.
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import compass  # noqa: PLC0415
    gate_ok, gate_why = compass.is_publishable(slug)
    if not gate_ok:
        raise SystemExit(f"genre gate refuses {slug}: {gate_why}")
    meta, _ = load_lyrics(slug)

    total = _duration(song)
    if full:
        start, length = 0.0, total
    elif start is None:
        sf, lf = chorus_span(slug)
        start, length = sf * total, lf * total
        if seconds:
            length = min(length, seconds)
        length = max(length, 8.0)
    else:
        # A named start asks for a window, not for the chorus: the chorus length
        # would otherwise cut the window back to one chorus (~21 s here).
        start = max(0.0, min(float(start), total - 8.0))
        length = max(8.0, min(total - start, seconds or total - start))

    # The beat. TEMPO is the song's own BPM; cut every 2 beats so a slow ballad
    # still changes picture often enough to hold a scrolling viewer.
    try:
        bpm = float(meta.get("tempo", 80))
    except ValueError:
        bpm = 80.0
    n_shots, shot = plan_shots(length, bpm)

    WORK.mkdir(parents=True, exist_ok=True)
    shots: list[Path] = []
    # The 4K library first: it is the only source that stays sharp under a pan.
    # The AI scenes only fill what the library cannot cover for this mood, and
    # they are never mixed in when the library already has enough pictures —
    # a 1024 px scene next to a 3840 px one reads as a soft shot.
    # Ask for several times what the MV needs: the no-repeat gate below drops
    # every picture another MV already used, and a theme has a finite shelf.
    sources: list[Path] = list(ge_scenes(slug))
    if not sources:
        sources = list(library_scenes(slug, want=max(n_shots * 4, 24)))
    if len(sources) < 4:
        for name, _ in SCENE_PROMPTS:
            try:
                sources.append(make_scene(slug, name, force=force_scenes))
            except Exception as e:  # noqa: BLE001 - a missing scene must not kill the video
                print(f"  scene {name} unavailable: {type(e).__name__}: {str(e)[:100]}",
                      file=sys.stderr)
    cards: set[Path] = set()
    for p in (COVERS / f"cover-{slug}.jpg", STORIES / f"story-{slug}.jpg"):
        if p.exists():
            sources.append(p)
            cards.add(p)
    if not sources:
        raise SystemExit(f"no art at all for {slug}")

    # No picture twice in one video: dedupe, then hold each shot longer rather
    # than repeat a picture. Repeating it was the old behaviour (`i % len`), and
    # with 8 sources it showed the same 8 stills eight times in a 3-minute MV.
    sources = distinct_sources(sources)
    # A picture already stamped on another MV goes last, so a fresh build spends
    # the unused part of a growing library before it repeats anything (K,
    # 2026-11-22: stamp which picture went into which MV).
    import picture_ledger  # noqa: PLC0415
    import no_repeat  # noqa: PLC0415
    # K, 2026-11-21: no picture, sound or lyric may repeat in any MV, and a
    # renamed file must not slip past. Only pictures no other MV has used are
    # eligible; if that runs out the render stops instead of recycling one.
    fresh, spent = no_repeat.fresh_pictures(sources, slug)
    if spent:
        print(f"  [mv] {len(spent)} picture(s) already used by another MV — dropped",
              file=sys.stderr)
    sources = fresh
    if len(sources) < 8:
        raise SystemExit(
            f"only {len(sources)} unused picture(s) left; an MV needs at least 8. "
            "Fill the library first: python3 ops/picture_library.py")
    sources = picture_ledger.rank(sources)
    if len(sources) < n_shots:
        print(f"  [mv] {len(sources)} distinct picture(s) for {n_shots} shots — "
              f"holding each longer instead of repeating one", file=sys.stderr)
        n_shots = len(sources)
        shot = length / n_shots

    repeats = no_repeat.check(slug, sources[:n_shots])
    if repeats:
        raise SystemExit("no-repeat gate refuses this MV: " + "; ".join(repeats))

    for i in range(n_shots):
        src = sources[i]
        move = "fit" if src in cards else MOVE_ORDER[i % len(MOVE_ORDER)]
        out = WORK / f"shot-{slug}-{i:02d}.mp4"
        render_shot(src, move, shot, out, ffmpeg=ffmpeg)
        shots.append(out)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / (f"mv-{slug}-full.mp4" if full else f"mv-{slug}-hook.mp4")

    # Title at the top, end card at the tail, both as stills laid over the cut.
    title = WORK / f"card-title-{slug}.png"
    endc = WORK / f"card-end-{slug}.png"
    _cut_card(meta.get("title", slug), release.FOLLOW_ASK, title)
    _cut_card(meta.get("title", slug), release.FOLLOW_PROMISE, endc)

    eq_dir = None
    if equalizer:
        eq_dir = WORK / f"eq-{slug}"
        for stale in eq_dir.glob("frame-*.png") if eq_dir.exists() else []:
            stale.unlink()
        subprocess.run([sys.executable, str(ROOT.parent / "ops" / "eq_overlay.py"), str(song),
                        "--out", str(eq_dir), "--start", f"{start:.3f}",
                        "--seconds", f"{length:.3f}", "--fps", str(FPS),
                        "--width", str(W), "--height", str(int(EQ_H * _k())),
                        "--bars", "72", "--palette", palette or palette_for(slug)],
                       check=True)

    listfile = WORK / f"concat-{slug}.txt"
    listfile.write_text("".join(f"file '{p.resolve()}'\n" for p in shots),
                        encoding="utf-8")

    # Concat the shots, overlay the two cards, lay an audio-reactive VJ bar at the
    # foot (showwaves reacts to the real song, so the picture answers the music),
    # and mux the chorus.
    t_fade = 1.5
    if equalizer:
        overlay_fc = (f"[4:v]format=rgba[eq];"
                      f"[b2][eq]overlay=0:H-{int((EQ_H + WAVE_MARGIN) * _k())}[b3];")
    else:
        overlay_fc = (f"[3:a]showwaves=s={W}x{int(WAVE_H * _k())}:mode=cline:scale=sqrt:"
                      f"colors=0x8affc1|0xff8ad8:"
                      f"rate={FPS},format=rgba,colorchannelmixer=aa={WAVE_ALPHA}[wave];"
                      f"[b2][wave]overlay=0:H-{int((WAVE_H + WAVE_MARGIN) * _k())}[b3];")

    t_fade = 1.5
    fc = (
        f"[0:v]fps={FPS},format=yuv420p[base];"
        f"[1:v]format=rgba,fade=t=in:st=0:d={t_fade}:alpha=1,"
        f"fade=t=out:st={t_fade}:d={t_fade}:alpha=1[tc];"
        f"[2:v]format=rgba,fade=t=in:st=0:d=1.2:alpha=1[ec];"
        f"[base][tc]overlay=0:0:enable='lt(t,{t_fade*2})'[b1];"
        f"[b1][ec]overlay=0:0:enable='gt(t,{length-3.0})'[b2];"
        + overlay_fc +
        f"[b3]setsar=1,format=yuv420p[out];"
        # Normalise at the mux, as the film lane does, so every MV meets the
        # channel floor regardless of the source master's level.
        f"[3:a]loudnorm=I=-14:TP=-2.0:LRA=11,alimiter=limit=0.7:level=0[aout]"
    )
    subprocess.run(
        [ffmpeg, "-y", "-v", "error",
         "-f", "concat", "-safe", "0", "-i", str(listfile),
         "-loop", "1", "-i", str(title),
         "-loop", "1", "-i", str(endc),
         "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(song),
         *(["-framerate", str(FPS), "-i", str(eq_dir / "frame-%05d.png")] if eq_dir else []),
         "-filter_complex", fc, "-map", "[out]", "-map", "[aout]",
         "-t", f"{length:.3f}", "-c:v", "libx264", "-preset", "medium",
         "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
         "-c:a", "aac", "-ar", "48000", "-b:a", "192k", "-shortest", str(out)],
        check=True)

    # The floor gate. K: "คลิปวีดีโอที่ต่ำกว่าเกณฑ์มาตรฐาน ห้ามอัพขึ้นเด็ดขาด", so an
    # MV below the floor is deleted here rather than left on disk looking shippable.
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_standard as cs  # noqa: PLC0415
    problems = cs.check(str(out), "vertical")
    for name, ok, detail in problems:
        print(f"  [qc] {'ok  ' if ok else 'FAIL'} {name}: {detail}")
    if not all(ok for _, ok, _ in problems):
        out.unlink(missing_ok=True)
        raise SystemExit("MV below the clip floor, deleted")

    dest = shelve(str(out), meta.get("title", slug), "mv")
    # Stamp after the floor gate: a rejected MV used nothing.
    stamped = picture_ledger.stamp(f"mv-{slug}", sources[:n_shots])
    reused = picture_ledger.reused_by_others(stamped["pictures"], f"mv-{slug}")
    if reused:
        print(f"  [mv] {len(reused)} picture(s) reused from an earlier MV — "
              f"add pictures to the library to stop that", file=sys.stderr)
    return {"slug": slug, "path": str(dest), "shots": n_shots, "stamped": len(stamped["pictures"]),
            "seconds": round(length, 1), "bpm": bpm,
            "bytes": Path(dest).stat().st_size}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug", nargs="?")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--full", action="store_true", help="the whole song, not the hook")
    ap.add_argument("--seconds", type=float, help="cap the length")
    ap.add_argument("--start", type=float,
                    help="start at this second and take a --seconds window, "
                         "instead of the first chorus")
    ap.add_argument("--force-scenes", action="store_true", help="regenerate AI scenes")
    ap.add_argument("--palette", help="equalizer palette; default is this MV's own")
    ap.add_argument("--eq", action="store_true",
                    help="draw the equalizer from the song instead of the wave bar")
    ap.add_argument("--height", type=int, default=3840,
                    help="output height; 3840 is the 4K floor K set (2026-12-05)")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    global W, H
    if args.height and args.height != H:
        H = args.height + (args.height % 2)
        W = int(H * 9 / 16)
        W += W % 2
        print(f"[mv] {W}x{H} ({H / 1920:.2f}x overlays)")

    if args.list:
        print("scenes:")
        for n, p in SCENE_PROMPTS:
            print(f"  {n:9s} {p[:70]}")
        print("camera moves:", ", ".join(MOVES))
        return 0

    if args.all:
        # `ops/compass.py` decides which songs a lane may render; globbing
        # here rendered parked-genre clips that could never be uploaded.
        sys.path.insert(0, str(ROOT.parent / "ops"))
        import compass  # noqa: PLC0415
        slugs = compass.songs("mv")
    elif args.slug:
        slugs = [args.slug]
    else:
        ap.error("give a slug or --all")

    for slug in slugs:
        try:
            info = build(slug, seconds=args.seconds, full=args.full,
                         force_scenes=args.force_scenes, equalizer=args.eq,
                         palette=args.palette, start=args.start)
            print(f"{slug}: {info['path']} "
                  f"({info['shots']} shots, {info['seconds']}s, {info['bpm']:.0f} bpm)")
        except Exception as e:  # noqa: BLE001
            print(f"{slug}: FAILED {type(e).__name__}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
