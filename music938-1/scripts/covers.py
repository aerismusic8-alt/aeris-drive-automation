"""Generate cover art for a song with PIL.

A cover is deterministic: the same slug and mood always produce the same image,
so a re-render can be compared against the recorded hash. The palette is chosen
from the song's mood, and the title is set in Noto Sans Thai.
"""
from __future__ import annotations

import colorsys
import math
import random
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from common import LIBRARY
import genres
from branding import NAME as BRAND, HANDLE

# The sandbox ships no Thai font, and the path these constants used to point at
# does not exist on it: covers.py fell through to Pillow's bitmap default, which
# has no Thai glyphs, so every cover title drew as tofu boxes. The font is
# bundled instead (fetch with scripts/install-thai-font.sh). Noto Sans Thai is a
# variable font, so the weight axis is selected rather than needing a second file.
FONTS_DIR = Path(__file__).resolve().parent.parent / "fonts"
THAI_FONT = str(FONTS_DIR / "NotoSansThai.ttf")
LATIN_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# Mood -> (hue, saturation, value) anchors for the background gradient.
# The values were picked when the frame was judged on a bright monitor; on a
# phone the covers came out near-black (luminance ~47/255) and the art read as
# "no background at all". They are raised so the gradient is visibly coloured.
PALETTES = {
    "sad":     ((222, 0.62, 0.58), (268, 0.52, 0.34)),
    "calm":    ((200, 0.58, 0.60), (232, 0.48, 0.38)),
    "warm":    ((24, 0.68, 0.70), (344, 0.55, 0.44)),
    "hopeful": ((46, 0.64, 0.72), (168, 0.50, 0.46)),
    "mystic":  ((276, 0.62, 0.58), (196, 0.56, 0.36)),
    "epic":    ((12, 0.66, 0.64), (300, 0.56, 0.40)),
}


def _font(path: str, size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load a font, failing loudly rather than silently drawing tofu.

    The old version fell back to Pillow's bitmap default, which has no Thai
    glyphs: the cover still rendered, so a broken title looked like a design
    choice instead of an error. Missing font is now an error.
    """
    try:
        font = ImageFont.truetype(path, size)
    except OSError as exc:
        raise FileNotFoundError(
            f"cannot load font {path}: {exc}. Run scripts/install-thai-font.sh."
        ) from exc
    if bold:
        # Noto Sans Thai ships one variable file; ask it for the heavy weight.
        try:
            font.set_variation_by_name("Bold")
        except (OSError, ValueError):
            pass
    return font


def _hsv_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360.0, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


def _gradient(size: tuple[int, int], c1: tuple[int, int, int],
              c2: tuple[int, int, int]) -> Image.Image:
    w, h = size
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        # Ease the blend so the light stays near the top.
        t = t * t
        row = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
        for x in range(w):
            px[x, y] = row
    return img


def _blobs(img: Image.Image, rng: random.Random, hue: float, n: int = 7) -> None:
    """Soft coloured circles, blurred, for depth behind the text."""
    w, h = img.size
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(n):
        cx = rng.uniform(0, w)
        cy = rng.uniform(0, h)
        r = rng.uniform(w * 0.10, w * 0.30)
        hh = (hue + rng.uniform(-40, 40)) % 360
        col = _hsv_rgb(hh, 0.55, rng.uniform(0.5, 0.85))
        a = rng.randint(30, 80)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col + (a,))
    layer = layer.filter(ImageFilter.GaussianBlur(radius=w * 0.05))
    img.alpha_composite(layer)


def _vignette(img: Image.Image, strength: float = 0.55) -> None:
    w, h = img.size
    mask = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([-w * 0.2, -h * 0.3, w * 1.2, h * 1.3], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=w * 0.12))
    dark = Image.new("RGBA", img.size, (0, 0, 0, int(255 * strength)))
    dark.putalpha(Image.composite(
        Image.new("L", img.size, 0), Image.new("L", img.size, int(255 * strength)),
        mask))
    img.alpha_composite(dark)


def _highlight(img: Image.Image, cx: float, cy: float, r: float,
               strength: float = 0.8, color: tuple[int, int, int] = (255, 248, 235)) -> None:
    """A warm light source, so the frame has a bright point and a dark side.

    Measured 2026-10-30 against 12 top competitor thumbnails: their luminance
    standard deviation is 21.7-80.1, while every one of ours sat at 13.4-23.9.
    Raising the palette's brightness alone did not move that number - the frame
    stayed flat, just lighter. A bright focal point against a darkened surround
    is what raises the spread, and the spread is what makes a thumbnail stand out
    in a feed of twenty.
    """
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    steps = 16
    for i in range(steps, 0, -1):
        rr = r * i / steps
        alpha = int(strength * 255 * (1 - i / steps) ** 1.8)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=color + (alpha,))
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(r * 0.18)))


def _text_band(img: Image.Image, y0: float, y1: float,
               alpha: int = 190, color: tuple[int, int, int] = (6, 8, 20)) -> None:
    """A darkened band behind the title so white type never sits on light art."""
    w, h = img.size
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle([0, y0, w, y1], fill=color + (alpha,))
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(h * 0.03)))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    """Wrap Thai text on spaces, falling back to a hard break for long runs."""
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    out: list[str] = []
    for ln in lines:
        while draw.textlength(ln, font=font) > max_w and len(ln) > 1:
            cut = len(ln)
            while cut > 1 and draw.textlength(ln[:cut], font=font) > max_w:
                cut -= 1
            out.append(ln[:cut])
            ln = ln[cut:]
        out.append(ln)
    return out


def make_thumbnail(slug: str, title: str, mood: str, *, kind: str = "song",
                   size: tuple[int, int] = (1280, 720)) -> Path:
    """A 16:9 thumbnail for a video.

    YouTube renders thumbnails at 16:9, so the square cover gets pillarboxed and
    loses the sides of the frame. This lays the title out for that frame, adds
    the artist mark, and badges a karaoke cut so the two videos are told apart at
    a glance in the grid.
    """
    mood = genres.palette_key(slug, mood)
    mood = mood if mood in PALETTES else "calm"
    rng = random.Random(int.from_bytes(slug.encode("utf-8")[:8].ljust(8, b"\0"), "big"))
    (h1, s1, v1), (h2, s2, v2) = PALETTES[mood]

    img = _gradient(size, _hsv_rgb(h1, s1, v1), _hsv_rgb(h2, s2, v2)).convert("RGBA")
    _blobs(img, rng, h1)

    w, h = size
    ring = Image.new("RGBA", size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    cx, cy = w * rng.uniform(0.60, 0.80), h * 0.42
    for i, rr in enumerate((0.62, 0.50, 0.38)):
        r = h * rr
        rd.ellipse([cx - r, cy - r, cx + r, cy + r],
                   outline=(255, 255, 255, 30 - i * 7), width=max(2, int(h * 0.006)))
    img.alpha_composite(ring.filter(ImageFilter.GaussianBlur(1.5)))
    # Light from the upper right, then a deep vignette and a dark title band: the
    # three together are what lift the frame's luminance spread off the flat 17
    # it measured at, and toward the 21.7-80.1 range the winning thumbnails sit in.
    _highlight(img, w * 0.70, h * 0.30, w * 0.46, 0.80)
    _vignette(img, 0.50)
    _text_band(img, h * 0.34, h * 0.86, 190)

    draw = ImageDraw.Draw(img)
    title_font = _font(THAI_FONT, int(h * 0.135), bold=True)
    sub_font = _font(THAI_FONT, int(h * 0.058))
    mark_font = _font(LATIN_FONT, int(h * 0.048))
    badge_font = _font(THAI_FONT, int(h * 0.050), bold=True)

    # Artist mark, top-left, inside the safe area.
    draw.text((w * 0.055, h * 0.075), BRAND, font=mark_font,
              fill=(255, 255, 255, 190))

    lines = _wrap(draw, title, title_font, int(w * 0.86))
    lh = int(h * 0.165)
    y = int(h * 0.40)
    for ln in lines[:3]:
        tw = draw.textlength(ln, font=title_font)
        x = (w - tw) / 2
        draw.text((x + 3, y + 3), ln, font=title_font, fill=(0, 0, 0, 160))
        draw.text((x, y), ln, font=title_font, fill=(255, 255, 255, 255))
        y += lh

    if kind == "karaoke":
        label = "คาราโอเกะ"
        tw = draw.textlength(label, font=badge_font)
        pad = h * 0.030
        bx, by = w - tw - pad * 3, h * 0.065
        draw.rounded_rectangle([bx, by, bx + tw + pad * 2, by + h * 0.105],
                               radius=int(h * 0.030), fill=(255, 255, 255, 220))
        draw.text((bx + pad, by + pad * 0.45), label, font=badge_font,
                  fill=(20, 20, 30, 255))

    draw.line([(w * 0.30, h * 0.855), (w * 0.70, h * 0.855)],
              fill=(255, 255, 255, 95), width=2)
    out = LIBRARY / "thumbs" / f"thumb-{kind}-{slug}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out


# The four situations a long mix is opened for (K, 2026-12-29). A compilation
# cover leads with *when* the viewer listens, on a tone that reads as that mood
# at thumbnail size. The tone must differ per situation or the grid looks like
# one video posted four times.
COMPILATION_MOODS: tuple[tuple[str, str, float, float], ...] = (
    # (key, 3-4 word Thai headline, warm hue A, warm hue B)
    ("driving", "ขับรถทางไกล", 28, 8),      # sunset amber -> ember
    ("work", "ทำงานทั้งวัน", 42, 196),       # warm gold -> calm teal
    ("sleep", "ฟังก่อนนอน", 300, 264),      # warm plum -> indigo
    ("holiday", "วันหยุดพักผ่อน", 96, 46),  # warm leaf -> gold
)

# YouTube stamps the duration on a thumbnail's bottom-right; a 220x100 px corner
# must stay clear or the text collides with it.
SAFE_ZONE = (220, 100)
COMPILATION_BADGE = "ฟังยาวไม่มีสะดุด"


def make_compilation_cover(situation: int = 0, *,
                           size: tuple[int, int] = (1280, 720)) -> Path:
    """A 1280x720 compilation cover for one of the four situations.

    Warm atmosphere on the right, a dark gradient on the left for the headline,
    a top-left "ฟังยาวไม่มีสะดุด" badge, and the bottom-right 220x100 px left
    empty for YouTube's duration stamp. Deterministic: the same situation always
    draws the same image.
    """
    key, label, h1, h2 = COMPILATION_MOODS[situation % len(COMPILATION_MOODS)]
    w, h = size
    rng = random.Random(f"comp-{key}")

    panel_w = int(w * 0.62)
    panel = _gradient((panel_w, h), _hsv_rgb(h1, 0.62, 0.74),
                      _hsv_rgb(h2, 0.58, 0.40)).convert("RGBA")
    _blobs(panel, rng, h1, n=6)
    _highlight(panel, panel_w * 0.55, h * 0.38, panel_w * 0.6, 0.72)

    img = Image.new("RGBA", size, (10, 9, 14, 255))
    img.paste(panel, (w - panel_w, 0))

    # Darken the left so the headline sits on near-black and the warm panel
    # stays bright on the right.
    shade = Image.new("RGBA", size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    span = int(w * 0.66)
    for x in range(span):
        a = int(238 * (1 - x / span))
        sd.line([(x, 0), (x, h)], fill=(8, 7, 12, a))
    img.alpha_composite(shade)

    draw = ImageDraw.Draw(img)
    badge_font = _font(THAI_FONT, int(h * 0.050), bold=True)
    pad = int(h * 0.028)
    bw = draw.textlength(COMPILATION_BADGE, font=badge_font)
    bx, by = int(w * 0.045), int(h * 0.065)
    draw.rounded_rectangle([bx, by, bx + bw + pad * 2, by + int(h * 0.105)],
                           radius=int(h * 0.028), fill=(255, 201, 94, 238))
    draw.text((bx + pad, by + int(h * 0.022)), COMPILATION_BADGE,
              font=badge_font, fill=(28, 18, 8, 255))

    head_font = _font(THAI_FONT, int(h * 0.155), bold=True)
    lines = _wrap(draw, label, head_font, int(w * 0.50))
    lh = int(h * 0.185)
    y = int(h * 0.36)
    for ln in lines[:3]:
        draw.text((int(w * 0.045) + 3, y + 3), ln, font=head_font, fill=(0, 0, 0, 170))
        draw.text((int(w * 0.045), y), ln, font=head_font, fill=(255, 255, 255, 255))
        y += lh

    mark_font = _font(LATIN_FONT, int(h * 0.045))
    draw.text((int(w * 0.045), int(h * 0.86)), HANDLE, font=mark_font,
              fill=(255, 255, 255, 170))

    out = LIBRARY / "thumbs" / f"compilation-{key}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out


def header_of(slug: str) -> dict[str, str]:
    """The TITLE/SUBTITLE/MOOD lines at the top of a song's lyric file."""
    path = Path(__file__).resolve().parent.parent / "lyrics" / f"{slug}.txt"
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"#\s*(TITLE|SUBTITLE|MOOD)\s*:\s*(.+)", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
            continue
        if line.strip() and not line.startswith("#"):
            break
    return out


POSTER = (1920, 1080)  # 16:9: the shape YouTube renders and the thumb floor accepts


def _floor():
    import sys as _sys
    root = Path(__file__).resolve().parents[2]
    if str(root / "ops") not in _sys.path:
        _sys.path.insert(0, str(root / "ops"))
    import thumb_standard  # noqa: PLC0415 - measured on the file, never guessed
    return thumb_standard


def poster_ok(path: Path | str) -> bool:
    """True when `path` passes every rule in `ops/thumb_standard.py`."""
    try:
        return all(ok for _name, ok, _detail in _floor().check(str(path)))
    except Exception:  # noqa: BLE001 - an unmeasurable file never passes
        return False


def settle_poster(path: Path, size: tuple[int, int] = POSTER) -> bool:
    """Re-shape `path` to `size` and darken it until the thumbnail floor passes.

    Model artwork arrives at whatever shape and brightness the vendor chose, and
    `yt_publish` refuses it only after the rail has spent its setup. 2026-12-29:
    the release copy of cover-82 failed the aspect rule (the refusal named only
    "16:9 or 9:16"), while the local 1376x768 copy of the same song failed the
    flood-fill cap at 69.31% bright against 45. Both are cured here — the shape
    by an exact 16:9 fit, the brightness by stepping down until the floor passes.
    Returns True when the file on disk now passes; False leaves the caller to
    fall back to the drawn cover.
    """
    from PIL import ImageEnhance, ImageOps
    img = ImageOps.fit(Image.open(path).convert("RGB"), size,
                       method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    for factor in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5):
        out = img if factor == 1.0 else ImageEnhance.Brightness(img).enhance(factor)
        out.save(path, "JPEG", quality=92, optimize=True)
        if poster_ok(path):
            return True
    return False


def write_cover(slug: str, dest: Path | None = None) -> Path:
    """Draw and save `cover-<slug>.jpg` from the lyric header; return its path.

    The one writer for a cover, so a lane that had no model artwork (Flow Music
    returns none for some takes) still gets the same deterministic image every
    other song has. `dest` lets that lane drop it beside its own take.
    """
    hdr = header_of(slug)
    png = make_cover(slug, hdr.get("TITLE", slug), hdr.get("SUBTITLE", ""),
                     hdr.get("MOOD", "calm"), size=POSTER)
    dest = dest or png.with_suffix(".jpg")
    dest.parent.mkdir(parents=True, exist_ok=True)
    Image.open(png).convert("RGB").save(dest, "JPEG", quality=92, optimize=True)
    png.unlink()
    settle_poster(dest)
    return dest


def main() -> int:
    """Build a cover and both thumbnails for every lyric file."""
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", default="", help="comma-separated slugs")
    ap.add_argument("--compilation", default="",
                    help="'all' or a situation index 0-3: draw compilation covers")
    args = ap.parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()}

    if args.compilation:
        picks = range(len(COMPILATION_MOODS)) if args.compilation == "all" \
            else [int(args.compilation)]
        for i in picks:
            p = make_compilation_cover(i)
            print(f"  {COMPILATION_MOODS[i % len(COMPILATION_MOODS)][0]}: {p}")
        return 0

    lyrics = Path(__file__).resolve().parent.parent / "lyrics"
    made = 0
    for f in sorted(lyrics.glob("*.txt")):
        slug = f.stem
        if only and slug not in only:
            continue
        hdr = header_of(slug)
        write_cover(slug)
        title, mood = hdr.get("TITLE", slug), hdr.get("MOOD", "calm")
        make_thumbnail(slug, title, mood, kind="song")
        make_thumbnail(slug, title, mood, kind="karaoke")
        made += 1
        print(f"  {slug}: {title}")
    print(f"built covers + thumbnails for {made} song(s)")
    return 0


def make_cover(slug: str, title: str, subtitle: str, mood: str,
               size: tuple[int, int] = (1280, 1280)) -> Path:
    # A genre picks the closest mood palette, so a new genre needs no new art.
    mood = genres.palette_key(slug, mood)
    mood = mood if mood in PALETTES else "calm"
    rng = random.Random(int.from_bytes(slug.encode("utf-8")[:8].ljust(8, b"\0"), "big"))
    (h1, s1, v1), (h2, s2, v2) = PALETTES[mood]

    img = _gradient(size, _hsv_rgb(h1, s1, v1), _hsv_rgb(h2, s2, v2)).convert("RGBA")
    _blobs(img, rng, h1)

    # A ring motif, offset by the seed, ties the covers into a set.
    w, h = size
    ring = Image.new("RGBA", size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    cx = w * rng.uniform(0.30, 0.70)
    cy = h * rng.uniform(0.28, 0.44)
    for i, rr in enumerate((0.42, 0.34, 0.26)):
        r = w * rr
        rd.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255, 26 - i * 6),
                   width=max(2, int(w * 0.004)))
    img.alpha_composite(ring.filter(ImageFilter.GaussianBlur(1.2)))

    # Same three-part treatment as the thumbnail: a light source, a deep vignette
    # and a dark band under the title. The cover measured a luminance spread of
    # 13.4 - the flattest of any of our frames - so it needs this most.
    _highlight(img, w * 0.66, h * 0.26, w * 0.52, 0.80)
    _vignette(img, 0.48)
    _text_band(img, h * 0.54, h * 0.95, 185)

    draw = ImageDraw.Draw(img)
    title_font = _font(THAI_FONT, int(w * 0.088), bold=True)
    sub_font = _font(THAI_FONT, int(w * 0.030))
    tag_font = _font(LATIN_FONT, int(w * 0.022))

    lines = _wrap(draw, title, title_font, int(w * 0.84))
    lh = int(w * 0.108)
    y = int(h * 0.60)
    for ln in lines[:3]:
        tw = draw.textlength(ln, font=title_font)
        x = (w - tw) / 2
        draw.text((x + 3, y + 3), ln, font=title_font, fill=(0, 0, 0, 150))
        draw.text((x, y), ln, font=title_font, fill=(255, 255, 255, 255))
        y += lh

    if subtitle:
        y += int(h * 0.012)
        sw = draw.textlength(subtitle, font=sub_font)
        draw.text(((w - sw) / 2, y), subtitle, font=sub_font, fill=(255, 255, 255, 210))

    # A thin rule and a small label, kept away from the safe edges.
    draw.line([(w * 0.18, h * 0.86), (w * 0.82, h * 0.86)], fill=(255, 255, 255, 90), width=2)
    tag = "MUSIC938 · THAI SONG"
    tw = draw.textlength(tag, font=tag_font)
    draw.text(((w - tw) / 2, h * 0.885), tag, font=tag_font, fill=(255, 255, 255, 150))

    out = LIBRARY / "covers" / f"cover-{slug}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out


if __name__ == "__main__":
    raise SystemExit(main())
