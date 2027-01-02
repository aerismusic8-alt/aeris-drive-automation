"""Per-song visuals from Gemini Enterprise images.

Every song gets its own freshly generated set. An image is never used by a
second song: the picture is keyed by the SHA-256 of its bytes in
`work/ge-picture-ledger.json`, so a rename cannot defeat the rule.

    python3 ops/ge_song_visuals.py generate --slug 01-khon-di-thi-chak-pai --n 4
    python3 ops/ge_song_visuals.py build --slug 01-khon-di-thi-chak-pai
    python3 ops/ge_song_visuals.py report
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work" / "ge-songs"
LEDGER = ROOT / "work" / "ge-picture-ledger.json"
LYRICS = ROOT / "music938-1" / "lyrics"
FONT_B = ROOT / "work" / "prapian" / "fonts" / "Kanit-Bold.ttf"
FONT_S = ROOT / "work" / "prapian" / "fonts" / "Kanit-SemiBold.ttf"
CDP = "http://127.0.0.1:9222"
GE_URL = "https://de.aipass.net/ge/open"

MOOD_STYLE = {
    "sad": "melancholic, soft rain, muted teal and grey, lone figure, empty street at dusk",
    "warm": "warm golden romance, soft sunset light, cozy Thai home garden, gentle smile, film grain",
    "love": "warm golden romance, sunset glow, soft bokeh, two lovers in a Thai garden",
    "hopeful": "sunrise light, open sky, wildflowers, hopeful warm tones",
    "fun": "bright playful colours, city night neon, energetic",
    "city": "Bangkok night street, neon reflections, cinematic",
    "nature": "Thai countryside, rice fields, misty morning, warm light",
    "temple": "Thai temple, gold leaf, incense smoke, warm light",
}

JS_IMGS = """()=>{const out=[];function walk(n){if(!n)return;
if(n.tagName==='IMG'&&n.src&&n.naturalWidth>200)out.push({src:n.src,w:n.naturalWidth,h:n.naturalHeight});
if(n.shadowRoot){for(const c of n.shadowRoot.childNodes)walk(c);}
if(n.childNodes){for(const c of n.childNodes)walk(c);}}walk(document.body);return out;}"""


def _ledger() -> dict:
    if LEDGER.exists():
        return json.loads(LEDGER.read_text())
    return {"images": {}}


def _save_ledger(doc: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def claim(slug: str, data: bytes, path: Path) -> None:
    """Record the picture for this song, refusing a picture another song owns."""
    doc = _ledger()
    h = sha256(data)
    owner = doc["images"].get(h, {}).get("slug")
    if owner and owner != slug:
        raise SystemExit(f"picture already used by {owner} - refusing to reuse it")
    doc["images"][h] = {"slug": slug, "path": str(path.relative_to(ROOT)),
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _save_ledger(doc)


def meta(slug: str) -> dict:
    p = LYRICS / f"{slug}.txt"
    out = {"title": slug, "mood": "cinematic", "subtitle": ""}
    if not p.exists():
        return out
    for line in p.read_text().splitlines()[:10]:
        m = re.match(r"#\s*(TITLE|MOOD|SUBTITLE):\s*(.+)", line)
        if m:
            out[m.group(1).lower()] = m.group(2).strip()
    return out


def prompt_for(mood: str, i: int, slug: str = "") -> str:
    style = MOOD_STYLE.get(mood.lower(), "cinematic, moody, rich colour grading")
    shots = [
        "wide establishing shot",
        "medium shot of a lone figure",
        "close-up detail with shallow depth of field",
        "low-angle dramatic shot",
        "top-down detail shot",
        "silhouette against the light",
    ]
    settings = [
        "rain-soaked alley at night", "wooden house veranda in the rain", "empty bus stop",
        "riverside pier at dusk", "bedroom window with rain", "temple courtyard in the mist",
        "old train station", "flooded street reflections", "night market in the rain",
        "lonely country road", "balcony with city lights", "wet market at dawn",
    ]
    off = int(hashlib.sha256(slug.encode()).hexdigest()[:4], 16) if slug else 0
    shot = shots[i % len(shots)]
    place = settings[(off + i) % len(settings)]
    return (f"Photorealistic cinematic film still, vertical 9:16, {shot} of {place}, "
            f"Thai music video mood: {style}. "
            "Rich colour grading, film grain, high detail, no text, no watermark.")


def _send(pg, prompt: str, seen: set[str], timeout_s: int) -> bytes:
    pg.goto(GE_URL, wait_until="domcontentloaded", timeout=60000)
    pg.wait_for_timeout(8000)
    for i in range(pg.locator("ucs-welcome-dialog").count() - 1, -1, -1):
        try:
            pg.locator("ucs-welcome-dialog").nth(i).evaluate("e=>e.remove()")
        except Exception:
            pass
    try:
        pg.get_by_role("button", name="Get started").first.click(timeout=3000)
    except Exception:
        pass
    pg.wait_for_timeout(1200)
    ed = pg.locator('[contenteditable="true"]').first
    ed.fill(prompt)
    pg.wait_for_timeout(600)
    ed.press("Enter")
    deadline = time.time() + timeout_s
    failed = False
    while time.time() < deadline:
        pg.wait_for_timeout(5000)
        tail = pg.evaluate("()=>document.body.innerText.slice(-160)")
        if "incomplete because of an error" in tail:
            failed = True
            break
        blobs = [i for i in pg.evaluate(JS_IMGS) if i["src"].startswith("blob:")]
        new = [i for i in blobs if i["src"] not in seen]
        if new:
            src = new[-1]["src"]
            b64 = pg.evaluate("""async(u)=>{const r=await fetch(u);const ab=await r.arrayBuffer();
                let s='';const b=new Uint8Array(ab);for(let i=0;i<b.length;i++)s+=String.fromCharCode(b[i]);
                return btoa(s);}""", src)
            seen.add(src)
            return base64.b64decode(b64)
    raise RuntimeError("error response" if failed else "timeout")


def _generate_one(pg, prompt: str, seen: set[str], timeout_s: int = 150) -> bytes:
    try:
        return _send(pg, prompt, seen, timeout_s)
    except RuntimeError:
        # GE rejects some phrasings ("silhouette"-heavy prompts came back as
        # "This response is incomplete because of an error"). Ask again plainly.
        plain = ("Photorealistic cinematic film still, vertical 9:16, moody Thai street scene "
                 "at night in the rain, rich colour grading, film grain, no text.")
        return _send(pg, plain, seen, timeout_s)


def cmd_generate(args: argparse.Namespace) -> int:
    from playwright.sync_api import sync_playwright

    info = meta(args.slug)
    dest = OUT / args.slug
    dest.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp(CDP)
        pg = b.contexts[0].pages[0]
        seen = set(i["src"] for i in pg.evaluate(JS_IMGS) if i["src"].startswith("blob:"))
        for i in range(args.n):
            path = dest / f"img{i + 1}.png"
            if path.exists():
                print(f"skip {path.name}")
                continue
            data = _generate_one(pg, prompt_for(info["mood"], i, args.slug), seen)
            claim(args.slug, data, path)
            path.write_bytes(data)
            print(f"saved {path.relative_to(ROOT)} ({len(data)} bytes)")
    return 0


def _ffmpeg(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


def _text(text: str, size: int, y: str, alpha: str = "1") -> str:
    return (f"drawtext=fontfile={FONT_B}:text='{text}':fontsize={size}:fontcolor=white:"
            f"shadowcolor=black@0.65:shadowx=3:shadowy=4:x=(w-text_w)/2:y={y}:"
            f"alpha='{alpha}':text_shaping=1")


def cmd_build(args: argparse.Namespace) -> int:
    slug = args.slug
    info = meta(slug)
    title = args.title or info["title"]
    sub = args.subtitle or info.get("subtitle", "")
    src = OUT / slug
    imgs = sorted(src.glob("img*.png"))
    if not imgs:
        raise SystemExit("no generated images; run generate first")
    first = imgs[0]
    # cover: square 1080
    cover = src / f"cover-{slug}.jpg"
    vf = f"crop='min(iw,ih)':'min(iw,ih)',scale=1080:1080,setsar=1,"
    vf += _text(title, 92, "h*0.72") + "," + _text(sub, 40, "h*0.72+118") if sub else _text(title, 92, "h*0.72")
    _ffmpeg(["-i", str(first), "-vf", vf, "-q:v", "2", str(cover)])
    print("cover", cover.relative_to(ROOT))
    # thumbnail: 16:9 1280x720, must pass thumb_standard
    thumb = src / f"thumb-{slug}.jpg"
    vf2 = "crop='min(iw,ih*16/9)':'min(ih,iw*9/16)',scale=1280:720,setsar=1,"
    vf2 += _text(title, 68, "h*0.70")
    _ffmpeg(["-i", str(first), "-vf", vf2, "-q:v", "2", str(thumb)])
    sys.path.insert(0, str(ROOT / "ops"))
    import thumb_standard  # noqa: PLC0415
    rows = thumb_standard.check(str(thumb))
    bad = [n for n, ok, _ in rows if not ok]
    print("thumb", thumb.relative_to(ROOT), "FAIL:" + ", ".join(bad) if bad else "ok")
    # video: same technique as the promo (cinematic motion)
    mv = src / f"mv-{slug}.mp4"
    cmd = [sys.executable, str(ROOT / "ops" / "ffmpeg_cinematic.py"),
           "--images", *[str(p) for p in imgs], "--out", str(mv),
           "--shot", str(args.shot), "--fade", "0.75", "--fps", "30"]
    if args.audio:
        cmd += ["--music", args.audio]
    subprocess.run(cmd, check=True)
    print("mv", mv.relative_to(ROOT))
    return 0


def cmd_report(_args: argparse.Namespace) -> int:
    doc = _ledger()
    per: dict[str, int] = {}
    for row in doc["images"].values():
        per[row["slug"]] = per.get(row["slug"], 0) + 1
    print(f"{len(doc['images'])} pictures across {len(per)} songs")
    for slug, n in sorted(per.items()):
        print(f"  {slug}: {n}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    s = ap.add_subparsers(dest="cmd", required=True)
    g = s.add_parser("generate")
    g.add_argument("--slug", required=True)
    g.add_argument("--n", type=int, default=4)
    g.set_defaults(func=cmd_generate)
    b = s.add_parser("build")
    b.add_argument("--slug", required=True)
    b.add_argument("--title")
    b.add_argument("--subtitle")
    b.add_argument("--audio")
    b.add_argument("--shot", type=float, default=5.0)
    b.set_defaults(func=cmd_build)
    r = s.add_parser("report")
    r.set_defaults(func=cmd_report)
    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    raise SystemExit(main())
