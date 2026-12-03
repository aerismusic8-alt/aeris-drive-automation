#!/usr/bin/env python3
"""Watch a clip: the frames, one per shot, on a single sheet I can look at.

I cannot play a video, but I can look at pictures. This samples the clip at every
cut it detects plus an even spread, measures each frame, and lays them out with
their timestamps — so "does this look like a music video or a slide show" becomes
something I can answer by looking, not by inferring from a motion number.

Per frame: luma, contrast, sharpness (Laplacian variance), crushed-black share,
and colourfulness. The sheet is written to <out>/sheet.png; look at it, then read
the table.

Usage:
  python3 ops/watch_clip.py clip.mp4 --frames 12 --out /tmp/watch
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

CELL_W, CELL_H = 300, 380     # picture + caption


def probe_seconds(path: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip() or 0)


def cuts(path: str, threshold: float = 0.30) -> list[float]:
    """Timestamps of hard cuts, from ffmpeg's scene score."""
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "info", "-i", path, "-filter:v",
         f"select='gt(scene,{threshold})',metadata=print:file=-",
         "-an", "-f", "null", "-"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return [float(m) for m in re.findall(r"pts_time:([\d.]+)", proc.stdout + proc.stderr)]


def grab(path: str, t: float, w: int = CELL_W) -> Image.Image | None:
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as fh:
        tmp = fh.name
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", path,
                    "-frames:v", "1", "-vf", f"scale={w}:-2", "-q:v", "3", tmp],
                   capture_output=True, stdin=subprocess.DEVNULL)
    try:
        img = Image.open(tmp).convert("RGB")
        return img
    except Exception:
        return None
    finally:
        Path(tmp).unlink(missing_ok=True)


def changes(path: str, fps: float = 1.0) -> int:
    """How many times the picture actually changes — crossfades included.

    ffmpeg's `scene` score only fires on a hard cut, so a render that crossfades
    between stills scores 0 and reads as one frozen shot (measured on
    short-song-29, 2026-12-03: 0 at every threshold from 0.30 down to 0.06, while
    the sampled frames were plainly different pictures). This compares 1 fps
    frames instead, so a dissolve counts.
    """
    import numpy as np  # noqa: PLC0415
    w, h = 64, 114
    raw = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-vf", f"fps={fps},scale={w}:{h}",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, stdin=subprocess.DEVNULL, check=False).stdout
    n = len(raw) // (w * h)
    if n < 3:
        return 0
    frames = np.frombuffer(raw[:n * w * h], dtype=np.uint8).reshape(n, h, w).astype(np.float32)
    diff = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    base = float(np.median(diff))
    peaks = 0
    for i in range(1, len(diff) - 1):
        if diff[i] > max(2.0, base * 4) and diff[i] >= diff[i - 1] and diff[i] >= diff[i + 1]:
            peaks += 1
    return peaks


def sharpness_blocks(img: Image.Image, block: int = 24) -> tuple[float, float]:
    """(median block sharpness, share of blocks far below it).

    Calibrated on two real clips on 2026-12-03: our one-still Short measures a
    median of 1.7 with a p90 of 10.6, and a rendered MV measures 16.9 with a p90
    of 35.5. So the absolute median separates "a sharp picture" from "a blurred
    fill", and the relative share says how much of the frame is the fill.
    """
    g = np.asarray(img.convert("L").resize((270, 480)), dtype=np.float32)
    vals = []
    for y in range(0, g.shape[0] - block, block):
        for x in range(0, g.shape[1] - block, block):
            b = g[y:y + block, x:x + block]
            lap = np.abs(4 * b[1:-1, 1:-1] - b[:-2, 1:-1] - b[2:, 1:-1]
                         - b[1:-1, :-2] - b[1:-1, 2:])
            vals.append(float(lap.mean()))
    v = np.array(vals) if vals else np.zeros(1)
    p90 = float(np.percentile(v, 90))
    dull = float((v < max(3.0, 0.3 * p90)).mean())
    return round(float(np.median(v)), 1), round(dull, 2)


def stats(img: Image.Image) -> dict:
    a = np.asarray(img.convert("RGB"), dtype=np.float32)
    luma = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    g = luma[::2, ::2]
    lap = (np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1]
                  - g[1:-1, :-2] - g[1:-1, 2:]))
    colour = float(np.mean(np.abs(a - a.mean(axis=(0, 1)))))
    return {
        "luma": round(float(luma.mean()), 1),
        "contrast": round(float(luma.std()), 1),
        "sharpness": round(float(lap.mean()), 1),
        "crushed_pct": round(float((luma < 16).mean() * 100), 1),
        "colour": round(colour, 1),
        "sharp_med": sharpness_blocks(img)[0],
        "dull_share": sharpness_blocks(img)[1],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--frames", type=int, default=12)
    ap.add_argument("--out", default="/tmp/watch")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

    dur = probe_seconds(a.clip)
    cut_ts = cuts(a.clip)
    times = sorted(set(cut_ts[: max(1, a.frames - 4)] +
                       [dur * i / max(1, a.frames - 1) for i in range(a.frames)]))
    times = [t for t in times if 0 <= t < dur][: a.frames + 4]

    frames = []
    for t in times:
        img = grab(a.clip, t)
        if img is not None:
            frames.append((t, img, stats(img)))
    if not frames:
        print("no frame could be decoded")
        return 1

    cols = min(4, len(frames))
    rows = (len(frames) + cols - 1) // cols
    # The cell must fit the whole frame. A fixed height cropped 9:16 pictures to
    # their top third and hid the caption band entirely.
    cell_h = max(img.height for _, img, _ in frames) + 40
    sheet = Image.new("RGB", (cols * CELL_W, rows * cell_h), (12, 12, 12))
    d = ImageDraw.Draw(sheet)
    for i, (t, img, st) in enumerate(frames):
        x, y = (i % cols) * CELL_W, (i // cols) * cell_h
        sheet.paste(img, (x + (CELL_W - img.width) // 2, y))
        d.text((x + 6, y + img.height + 4),
               f"{t:6.2f}s  luma {st['luma']:3.0f}  contrast {st['contrast']:3.0f}",
               fill=(230, 230, 230))
        d.text((x + 6, y + img.height + 18),
               f"sharp {st['sharpness']:5.1f}  black {st['crushed_pct']:4.1f}%  "
               f"sharp_med {st['sharp_med']:4.1f}  dull {st['dull_share']*100:.0f}%",
               fill=(170, 170, 170))
    sheet_path = out / "sheet.png"
    sheet.save(sheet_path)

    report = {"clip": str(a.clip), "seconds": round(dur, 2),
              "cuts": [round(c, 2) for c in cut_ts],
              "cuts_per_min": round(len(cut_ts) / max(0.01, dur / 60), 1),
              "frames": [{"t": round(t, 2), **st} for t, _, st in frames]}
    (out / "watch.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")

    print(f"{dur:.1f}s  {len(cut_ts)} cuts ({report['cuts_per_min']}/min)  "
          f"{len(frames)} frames sampled")
    print(f"{'t':>7} {'luma':>5} {'contrast':>9} {'sharp':>6} {'black%':>7} "
          f"{'sharpmed':>9} {'dull%':>6}")
    for t, _, st in frames:
        print(f"{t:7.2f} {st['luma']:5.0f} {st['contrast']:9.0f} "
              f"{st['sharpness']:6.1f} {st['crushed_pct']:7.1f} "
              f"{st['sharp_med']:9.1f} {st['dull_share']*100:6.0f}")
    print(f"  -> {sheet_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
