#!/usr/bin/env python3
"""Assemble real image-to-video shots into a vertical AI music showcase.

The input shots are silent 480x832 clips from `make_motion.py`; this tool does
the delivery work: 1080x1920/30 fps, a chorus excerpt, colour grade, grain,
brand cards and the two-pass loudness normalisation the vertical gate expects.

    python3 ops/showcase_motion.py --clips a.mp4 b.mp4 --audio song.mp3 \
        --start 38.09 --seconds 7 --out work/showcase/neon-rain.mp4
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))
import branding  # noqa: E402

W, H, FPS = 1080, 1920, 30
THAI = str(ROOT / "music938-1" / "fonts" / "NotoSansThai.ttf")
LATIN = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FF = "/workspace/ax-tools/bin/ffmpeg"
FP = "/workspace/ax-tools/bin/ffprobe"


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _center(draw, text, font, y, fill=(255, 255, 255, 255), shadow=True):
    box = draw.textbbox((0, 0), text, font=font)
    x = (W - (box[2] - box[0])) / 2
    if shadow:
        draw.text((x + 3, y + 3), text, font=font, fill=(0, 0, 0, 210))
    draw.text((x, y), text, font=font, fill=fill)


def _card(title: str, subtitle: str, *, end: bool) -> Path:
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if end:
        _center(d, branding.FOLLOW_ASK, _font(THAI, 64), 700)
        _center(d, branding.FOLLOW_PROMISE, _font(THAI, 44), 800)
    else:
        _center(d, "AERIS MUSIC", _font(LATIN, 46), 230)
        _center(d, title, _font(LATIN, 126), 300)
        _center(d, subtitle, _font(LATIN, 38), 460)
        _center(d, "AI-GENERATED MUSIC & VISUALS", _font(LATIN, 28), 520)
    out = Path(tempfile.mkdtemp()) / ("end.png" if end else "title.png")
    im.save(out)
    return out


def _bar() -> Path:
    im = Image.new("RGBA", (W, 110), (5, 7, 12, 255))
    d = ImageDraw.Draw(im)
    d.text((44, 22), "AERIS MUSIC · NEON RAIN", font=_font(LATIN, 27),
           fill=(255, 255, 255, 235))
    d.text((44, 60), "AI-GENERATED VISUALS", font=_font(LATIN, 20),
           fill=(190, 225, 255, 230))
    out = Path(tempfile.mkdtemp()) / "bar.png"
    im.save(out)
    return out


def _probe(path: Path) -> float:
    p = subprocess.run([FP, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True, check=True)
    return float(p.stdout.strip())


def _measure(audio: Path, start: float, seconds: float) -> dict:
    p = subprocess.run([FF, "-hide_banner", "-nostats", "-ss", f"{start:.3f}",
                        "-t", f"{seconds:.3f}", "-i", str(audio), "-af",
                        "loudnorm=I=-15:TP=-2.5:LRA=11:print_format=json",
                        "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r'\{[^{}]*"input_i"[^{}]*\}', p.stderr, re.S)
    if not m:
        raise RuntimeError("could not measure loudness")
    return json.loads(m.group(0))


def build(clips: list[Path], audio: Path, start: float, seconds: float,
          out: Path, title: str, subtitle: str, slow: float = 1.0) -> Path:
    if len(clips) < 1:
        raise SystemExit("need at least one motion clip")
    if slow < 0.5 or slow > 3.0:
        raise SystemExit("--slow must be between 0.5 and 3.0")
    card = _card(title, subtitle, end=False)
    end = _card(title, subtitle, end=True)
    bar = _bar()
    total = sum(_probe(c) * slow for c in clips) - (len(clips) - 1) * 0.55
    total = min(seconds, total)
    if total < 5:
        raise SystemExit(f"assembled clip would be {total:.2f}s; need >= 5s")
    meas = _measure(audio, start, total)
    ln = (f"loudnorm=I=-15:TP=-2.5:LRA=11:measured_I={meas['input_i']}:"
          f"measured_TP={meas['input_tp']}:measured_LRA={meas['input_lra']}:"
          f"measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}:"
          f"linear=true")

    args = [FF, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-t", f"{total:.3f}", "-i", str(audio)]
    for c in clips:
        args += ["-i", str(c)]
    args += ["-loop", "1", "-t", "3", "-i", str(card),
             "-loop", "1", "-t", "3", "-i", str(end),
             "-loop", "1", "-t", "3", "-i", str(bar)]

    parts = []
    for i, c in enumerate(clips):
        d = _probe(c) * slow
        parts.append(
            f"[{i + 1}:v]scale={W}:{H}:force_original_aspect_ratio=increase:"
            f"flags=lanczos,crop={W}:{H},setsar=1,setpts={slow:.3f}*PTS,"
            f"fps={FPS},"
            f"eq=contrast=1.08:saturation=1.18:brightness=-0.015,"
            f"vignette=PI/5,noise=alls=5:allf=t+u,"
            f"trim=duration={d:.3f},setpts=PTS-STARTPTS[v{i}]")
    cur = "v0"
    offset = 0.0
    for i in range(1, len(clips)):
        nxt = f"x{i}"
        offset += _probe(clips[i - 1]) * slow - 0.55
        parts.append(f"[{cur}][v{i}]xfade=transition=fade:duration=0.55:"
                     f"offset={offset:.3f}[{nxt}]")
        cur = nxt
    n = len(clips)
    parts.append(f"[{cur}]trim=duration={total:.3f},setpts=PTS-STARTPTS[base]")
    parts.append(f"[base][{n + 1}:v]overlay=0:0:enable='lt(t,2.6)'[t1]")
    parts.append(f"[t1][{n + 2}:v]overlay=0:0:enable='gt(t,{total - 2.6:.3f})'[t2]")
    parts.append(f"[t2][{n + 3}:v]overlay=0:{H - 110}:enable='gte(t,0)'[vout]")
    parts.append(f"[0:a]afade=t=in:st=0:d=0.02,{ln},aresample=48000,"
                 f"afade=t=out:st={max(0, total - 0.06):.3f}:d=0.06[aout]")
    out.parent.mkdir(parents=True, exist_ok=True)
    args += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
             "-t", f"{total:.3f}", "-r", str(FPS), "-c:v", "libx264",
             "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", "-c:a", "aac", "-b:a", "192k", str(out)]
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-2500:])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", nargs="+", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--seconds", type=float, default=12.0)
    ap.add_argument("--slow", type=float, default=1.0,
                    help="stretch the shots (1.5 = 50%% longer, still real motion)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="NEON RAIN")
    ap.add_argument("--subtitle", default="AI MUSIC VIDEO")
    a = ap.parse_args()
    out = build([Path(x) for x in a.clips], Path(a.audio), a.start,
                a.seconds, Path(a.out), a.title, a.subtitle, a.slow)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
