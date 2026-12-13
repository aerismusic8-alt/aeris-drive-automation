#!/usr/bin/env python3
"""Draw the ห้องเพลงของเรา avatar and banners, deterministically.

One design, three crops: YouTube wants 2560x1440 with the brand inside a
1546x423 safe area, Facebook wants 1640x624, and an avatar has to read at 40 px.
Warm amber on charcoal — a lit room at night, which is when these songs play.

    python3 ops/make_brand_art.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "music938-1" / "channel"
FONT = ROOT / "music938-1" / "fonts" / "NotoSansThai.ttf"

NAME = "ห้องเพลงของเรา"
TAGLINE = "เพลงไทยออริจินอล · ให้กำลังใจ · ผ่อนคลาย"
NOTE = "เพลงใหม่ทุกวัน · เพื่อความสุขของผู้ฟัง"

INK_TOP = (18, 13, 11)
INK_BOTTOM = (32, 22, 17)
AMBER = (222, 168, 78)
CREAM = (247, 238, 224)
DIM = (198, 176, 148)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size)


def backdrop(w: int, h: int) -> Image.Image:
    y = np.linspace(0, 1, h)[:, None]
    grad = np.stack(
        [INK_TOP[i] + (INK_BOTTOM[i] - INK_TOP[i]) * y[:, 0] for i in range(3)], axis=1
    )
    img = np.repeat(grad[:, None, :], w, axis=1).astype(np.uint8)
    pic = Image.fromarray(img, "RGB")
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse([w * 0.18, h * 0.05, w * 0.86, h * 1.15], fill=64)
    glow = glow.filter(ImageFilter.GaussianBlur(w // 7)).point(lambda v: v // 2)
    return Image.composite(Image.new("RGB", (w, h), (128, 78, 34)), pic, glow)


def vinyl(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float) -> None:
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(20, 15, 13))
    for k in range(3, 9):
        rr = r * (k / 9.0)
        draw.ellipse(
            [cx - rr, cy - rr, cx + rr, cy + rr],
            outline=(58, 45, 37),
            width=max(1, int(r / 90)),
        )
    draw.ellipse([cx - r * 0.30, cy - r * 0.30, cx + r * 0.30, cy + r * 0.30], fill=AMBER)
    draw.ellipse([cx - r * 0.055, cy - r * 0.055, cx + r * 0.055, cy + r * 0.055], fill=(18, 13, 11))


def note(draw: ImageDraw.ImageDraw, x: float, y: float, s: float, colour=AMBER) -> None:
    draw.ellipse([x, y + s * 0.62, x + s * 0.46, y + s * 0.96], fill=colour)
    draw.rectangle([x + s * 0.40, y, x + s * 0.48, y + s * 0.80], fill=colour)
    draw.polygon(
        [(x + s * 0.40, y), (x + s * 0.86, y + s * 0.12),
         (x + s * 0.86, y + s * 0.34), (x + s * 0.48, y + s * 0.22)],
        fill=colour,
    )


def centre_text(pic: Image.Image, title_px: int, tag_px: int, note_px: int, y_shift: int = 0) -> None:
    draw = ImageDraw.Draw(pic)
    w, h = pic.size
    f1, f2, f3 = font(title_px), font(tag_px), font(note_px)
    t1 = draw.textbbox((0, 0), NAME, font=f1)
    t2 = draw.textbbox((0, 0), TAGLINE, font=f2)
    t3 = draw.textbbox((0, 0), NOTE, font=f3)
    h1, h2, h3 = t1[3] - t1[1], t2[3] - t2[1], t3[3] - t3[1]
    gap1, gap2 = title_px * 0.30, tag_px * 0.95
    y = h / 2 + y_shift - (h1 + gap1 + h2 + gap2 + h3) / 2
    draw.text(((w - (t1[2] - t1[0])) / 2, y - t1[1]), NAME, font=f1, fill=CREAM,
              stroke_width=max(1, title_px // 40), stroke_fill=(28, 19, 14))
    y += h1 + gap1
    draw.text(((w - (t2[2] - t2[0])) / 2, y - t2[1]), TAGLINE, font=f2, fill=DIM)
    y += h2 + gap2
    x3 = (w - (t3[2] - t3[0])) / 2
    draw.text((x3, y - t3[1]), NOTE, font=f3, fill=AMBER)
    note(draw, x3 - note_px * 1.35, y - t3[1] + note_px * 0.05, note_px * 0.95)
    rule = (t1[2] - t1[0]) * 0.28
    ry = y + h3 + note_px * 0.85
    draw.rounded_rectangle(
        [(w - rule) / 2, ry, (w + rule) / 2, ry + max(3, note_px // 9)], radius=4, fill=AMBER
    )


def grain(pic: Image.Image, amount: int = 6) -> Image.Image:
    arr = np.array(pic).astype(np.int16)
    noise = np.random.default_rng(7).integers(-amount, amount + 1, arr.shape[:2])[:, :, None]
    return Image.fromarray(np.clip(arr + noise, 0, 255).astype(np.uint8), "RGB")


def youtube_banner() -> Image.Image:
    pic = backdrop(2560, 1440)
    d = ImageDraw.Draw(pic)
    vinyl(d, 400, 1010, 320)
    vinyl(d, 2190, 420, 180)
    note(d, 2140, 990, 110, (150, 108, 54))
    note(d, 330, 320, 86, (150, 108, 54))
    centre_text(pic, 128, 44, 36)
    return grain(pic)


def facebook_banner() -> Image.Image:
    pic = backdrop(1640, 624)
    d = ImageDraw.Draw(pic)
    vinyl(d, 120, 480, 175)
    vinyl(d, 1530, 140, 110)
    centre_text(pic, 86, 32, 26, y_shift=4)
    return grain(pic)


def avatar() -> Image.Image:
    """The avatar has to work at 40 px: one ring, one record, one note."""
    size = 1024
    pic = Image.new("RGB", (size, size), INK_TOP)
    glow = Image.new("L", (size, size), 0)
    ImageDraw.Draw(glow).ellipse([80, 80, size - 80, size - 80], fill=120)
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    pic = Image.composite(Image.new("RGB", (size, size), (124, 76, 33)), pic, glow)
    d = ImageDraw.Draw(pic)
    c = size / 2
    d.ellipse([48, 48, size - 48, size - 48], outline=AMBER, width=18)
    r = 372
    d.ellipse([c - r, c - r, c + r, c + r], fill=(23, 17, 14))
    for k in range(2, 9):
        rr = r * (k / 9.0)
        d.ellipse([c - rr, c - rr, c + rr, c + rr], outline=(62, 48, 39), width=3)
    d.ellipse([c - 124, c - 124, c + 124, c + 124], fill=AMBER)
    d.ellipse([c - 18, c - 18, c + 18, c + 18], fill=(23, 17, 14))
    s_ = 168
    note(d, c - 0.43 * s_, c - 0.50 * s_, s_, (30, 21, 16))
    return grain(pic, 4)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = {
        "banner-pro-2560x1440.png": youtube_banner(),
        "banner-fb-1640x624.png": facebook_banner(),
        "avatar-1024.png": avatar(),
    }
    for name, pic in jobs.items():
        path = OUT / name
        pic.save(path, optimize=True)
        print(f"{name:28s} {pic.size[0]}x{pic.size[1]}  {path.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
