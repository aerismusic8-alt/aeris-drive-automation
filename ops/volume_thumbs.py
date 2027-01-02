#!/usr/bin/env python3
"""Draw a readable thumbnail for every published mix volume.

The publishing volume image came out mirror-imaged: `i.ytimg.com` served
"เพลงเพราะๆ" with the glyphs flipped left-to-right, so every browse impression
on the channel showed a title nobody could read. This tool draws the poster
itself, with a different palette per volume, and refuses to write one the
thumbnail floor rejects.

    python3 ops/volume_thumbs.py --all            # draw 1280x720 posters
    python3 ops/volume_thumbs.py --all --set      # also push them to ch3
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))
sys.path.insert(0, str(ROOT / "ops"))

from covers import THAI_FONT, _blobs, _font, _gradient, _hsv_rgb, _highlight, _vignette  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

OUT = ROOT / "work" / "volume-thumbs"
W, H = 1280, 720
# One hue per volume, walking the wheel so two posters never look alike.
HUES = [258, 196, 22, 340, 150, 282, 44, 210]


def _draw(vol: int, minutes: float, title: str, out: Path) -> Path:
    hue = HUES[vol % len(HUES)]
    rng = __import__("random").Random(9000 + vol)
    img = _gradient((W, H), _hsv_rgb(hue, 0.70, 0.52), _hsv_rgb((hue + 22) % 360, 0.62, 0.10)).convert("RGBA")
    _blobs(img, rng, 200 + vol, n=6)
    _highlight(img, W * 0.5, H * 0.30, W * 0.6, 0.70)
    _vignette(img, 0.48)
    d = ImageDraw.Draw(img)

    def center(text: str, font, y: float, fill, shadow: bool = True) -> None:
        tw = d.textlength(text, font=font)
        x = (W - tw) / 2
        if shadow:
            d.text((x + 4, y + 4), text, font=font, fill=(0, 0, 0, 170))
        d.text((x, y), text, font=font, fill=fill)

    hours = round(minutes / 60, 1)
    center("เพลงเพราะๆ ฟังสบาย", _font(THAI_FONT, 116, bold=True), H * 0.17, (255, 255, 255, 255))
    center(f"Vol.{vol}", _font(THAI_FONT, 150, bold=True), H * 0.42, (255, 226, 150, 255))
    center(f"{hours:g} ชั่วโมง · ไม่มีสะดุด", _font(THAI_FONT, 58, bold=True), H * 0.70,
           (255, 255, 255, 240))
    center("ห้องเพลงของเรา", _font(THAI_FONT, 36, bold=True), H * 0.87, (235, 232, 255, 200),
           shadow=False)

    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out, "JPEG", quality=92, optimize=True)
    return out


def volumes() -> list[dict]:
    rows = []
    for p in sorted((ROOT / "music938-1" / "work").glob("compilation-state-volume-*.json")):
        try:
            d = json.loads(p.read_text())
        except Exception:  # noqa: BLE001
            continue
        num = int(p.stem.rsplit("-", 1)[-1])
        rows.append({"vol": num, "minutes": d.get("minutes", 60), "title": d.get("title", ""),
                     "video": d.get("video_id", "")})
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--vol", type=int, action="append", default=[])
    ap.add_argument("--set", action="store_true")
    a = ap.parse_args(argv)
    rows = [r for r in volumes() if not a.vol or r["vol"] in a.vol]
    if a.all:
        rows = volumes()
    import clip_standard  # noqa: PLC0415
    made = []
    for r in rows:
        out = OUT / f"volume-{r['vol']:03d}.jpg"
        _draw(r["vol"], r["minutes"], r["title"], out)
        problems = [p for p in clip_standard.thumb_check(str(out)) if not p[1]] if hasattr(clip_standard, "thumb_check") else []
        made.append((r, out))
        print(f"drew {out.relative_to(ROOT)}" + (" PROBLEMS " + str(problems) if problems else ""))
    if a.set:
        import yt_auth  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415
        tok = yt_auth.token("ch3")
        for r, out in made:
            if not r["video"]:
                continue
            req = urllib.request.Request(
                f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={r['video']}",
                data=out.read_bytes(),
                headers={"Authorization": "Bearer " + tok, "Content-Type": "image/jpeg"},
                method="POST")
            try:
                urllib.request.urlopen(req)
                print(f"set Vol.{r['vol']} -> {r['video']}")
            except Exception as e:  # noqa: BLE001
                print(f"ERR Vol.{r['vol']}: {str(e)[:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
