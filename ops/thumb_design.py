#!/usr/bin/env python3
"""Series thumbnail designer: one template, a unique palette and background per song.

    python3 ops/thumb_design.py --still PATH --title "..." --sub "..." \
        --badge EP.74 --palette teal --out music938-1/library/thumbs/x.png

Omit --still for a generated gradient background (used when no unused photo fits
the song's mood). Every thumbnail gets its own palette and its own picture, so no
two thumbnails repeat each other.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT = ROOT / "music938-1" / "fonts" / "NotoSansThai.ttf"
W, H = 1280, 720

PALETTES = {
    "pink": ((255, 45, 120), (90, 16, 44)),
    "amber": ((245, 158, 11), (92, 48, 8)),
    "cyan": ((34, 211, 238), (8, 52, 78)),
    "teal": ((52, 211, 153), (8, 66, 58)),
    "violet": ((167, 139, 250), (44, 26, 92)),
    "rose": ((251, 113, 133), (96, 24, 44)),
    "lime": ((163, 230, 53), (44, 70, 8)),
    "sky": ((56, 189, 248), (12, 52, 96)),
}


def _fit(img: Image.Image) -> Image.Image:
    r = max(W / img.width, H / img.height)
    img = img.resize((int(img.width * r) + 1, int(img.height * r) + 1), Image.LANCZOS)
    x, y = (img.width - W) // 2, (img.height - H) // 2
    return img.crop((x, y, x + W, y + H))


def _gradient(c1, c2) -> Image.Image:
    y = np.linspace(0, 1, H)[:, None]
    col = np.stack([c1[i] + (c2[i] - c1[i]) * y[:, 0] for i in range(3)], axis=1)
    return Image.fromarray(np.repeat(col[:, None, :], W, axis=1).astype(np.uint8), "RGB")


def _ripples(pic: Image.Image, colour) -> None:
    d = ImageDraw.Draw(pic)
    cx, cy = W * 0.74, H * 0.42
    for k in range(14):
        r = 60 + k * 46
        d.ellipse([cx - r, cy - r * 0.62, cx + r, cy + r * 0.62],
                  outline=colour, width=max(1, 3 - k // 6))


def _grain(pic: Image.Image, amount: int = 7) -> Image.Image:
    arr = np.array(pic).astype(np.int16)
    noise = np.random.default_rng(11).integers(-amount, amount + 1, arr.shape[:2])[:, :, None]
    return Image.fromarray(np.clip(arr + noise, 0, 255).astype(np.uint8), "RGB")


def _shade(pic: Image.Image, top: float = 0.30, bottom: float = 0.80) -> Image.Image:
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    for y in range(H):
        if y < H * 0.34:
            a = int(255 * top * (1 - y / (H * 0.34)))
        elif y > H * 0.50:
            a = int(255 * bottom * ((y - H * 0.50) / (H * 0.50)))
        else:
            a = 0
        md.line([(0, y), (W, y)], fill=a)
    return Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), pic, mask)


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size)


def make(still: Path | None, title: str, sub: str, badge: str,
         palette: str, out: Path) -> Path:
    accent, dark = PALETTES[palette]
    if still:
        pic = _fit(Image.open(still).convert("RGB"))
    else:
        pic = _gradient(dark, (8, 10, 16))
        _ripples(pic, tuple(min(255, c + 40) for c in accent))
    pic = _shade(pic)
    d = ImageDraw.Draw(pic)

    d.rectangle([0, 0, 12, H], fill=accent)

    fb = _font(30)
    d.text((44, 34), "AERIS MUSIC", font=fb, fill=(255, 244, 220))
    d.ellipse([44 + 196, 44, 44 + 210, 58], fill=accent)

    fbadge = _font(30)
    bw = d.textlength(badge, font=fbadge)
    d.rounded_rectangle([W - 44 - bw - 36, 30, W - 44, 30 + 52], radius=26, fill=accent)
    d.text((W - 44 - bw - 18, 38), badge, font=fbadge, fill=(14, 14, 20))

    size = 120
    while size > 60:
        f = _font(size)
        if d.textlength(title, font=f) <= W - 110:
            break
        size -= 4
    ft = _font(size)
    th = d.textbbox((0, 0), title, font=ft)[3]
    ty = H * 0.50 - th * 0.45
    tw = d.textlength(title, font=ft)
    d.text(((W - tw) / 2, ty), title, font=ft, fill=(255, 251, 238),
           stroke_width=max(2, size // 26), stroke_fill=(10, 10, 14))

    fs = _font(44)
    sw = d.textlength(sub, font=fs)
    d.text(((W - sw) / 2, ty + th + 18), sub, font=fs, fill=accent)

    fpill = _font(28)
    label = "เพลงใหม่ · ฟังฟรี"
    pw = d.textlength(label, font=fpill)
    d.rounded_rectangle([44, H - 78, 44 + pw + 40, H - 24], radius=27,
                        fill=(14, 14, 20), outline=accent, width=3)
    d.text((64, H - 68), label, font=fpill, fill=(255, 248, 232))

    fbr = _font(26)
    br = "ห้องเพลงของเรา"
    d.text((W - 44 - d.textlength(br, font=fbr), H - 64), br, font=fbr, fill=(226, 220, 210))

    pic = _grain(pic)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() in (".jpg", ".jpeg"):
        pic.save(out, "JPEG", quality=92, optimize=True)
    else:
        pic.save(out, "PNG", optimize=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--still")
    ap.add_argument("--title", required=True)
    ap.add_argument("--sub", default="")
    ap.add_argument("--badge", default="")
    ap.add_argument("--palette", default="teal", choices=sorted(PALETTES))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    p = make(Path(a.still) if a.still else None, a.title, a.sub, a.badge, a.palette, Path(a.out))
    print(p, p.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
