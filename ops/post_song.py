#!/usr/bin/env python3
"""Post one finished song to YouTube and Facebook, and say where it landed.

  python3 ops/post_song.py 59-khon-thi-yang-wai [--video PATH] [--hook] [--yt-only]

The copy comes from the song's own lyric file (title, words) plus the brand's
follow ask, so a post cannot drift from the channel identity. Both uploads go
through their own chokepoints (`yt_publish.py`, `fb_graph`) — this tool only
decides the words and reports the ids.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SONGS = ROOT / "music938-1"
FINISHED = Path("/workspace/ax-tools/media-library/finished")
LOG = ROOT / "work" / "posted-songs.json"

sys.path.insert(0, str(ROOT / "ops"))
sys.path.insert(0, str(SONGS / "scripts"))


def meta(slug: str) -> tuple[str, list[str]]:
    import make_song  # noqa: PLC0415
    m = make_song.parse_lyrics(SONGS / "lyrics" / f"{slug}.txt")
    lines = [ln for s in m["sections"] for ln in s["lines"]]
    return m.get("title", slug), lines


def copy_for(slug: str, hook: bool) -> tuple[str, str, str]:
    import branding  # noqa: PLC0415
    title, lines = meta(slug)
    if hook:
        head = f"{title} 💔 #shorts"
        words = "\n".join(lines[:6])
    else:
        head = f"{title} 💔 | MV เต็มเพลง"
        words = "\n".join(lines)
    desc = f"""{title} 💔
เพลงอกหักเพราะ ๆ ที่ร้องออกมาจากใจ

──── เนื้อเพลง ────
{words}

────
🎧 {branding.FOLLOW_ASK} — {branding.FOLLOW_PROMISE}
{branding.LABEL}

{branding.HASHTAGS} #เพลงอกหัก #เพลงเศร้า"""
    tags = "เพลงไทย,เพลงอกหัก,เพลงเศร้า,เพลงใหม่,เพลงป็อป,ศิลปินไทย,เพลงส้นทีนไรเนี่ย,Thai pop,heartbreak"
    return head, desc, tags


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--video", help="default: finished/mv-<slug>-full.mp4")
    ap.add_argument("--hook", action="store_true", help="the 58s cut instead of the full MV")
    ap.add_argument("--yt-only", action="store_true")
    ap.add_argument("--no-yt", action="store_true")
    a = ap.parse_args()

    slug = a.slug
    video = Path(a.video) if a.video else FINISHED / (
        f"mv-{slug}-hook.mp4" if a.hook else f"mv-{slug}-full.mp4")
    if not video.exists():
        raise SystemExit(f"no such video: {video}")
    title, desc, tags = copy_for(slug, a.hook)
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    (work / f"desc-{slug}.txt").write_text(desc, encoding="utf-8")
    (work / f"tags-{slug}.txt").write_text(tags, encoding="utf-8")
    thumb = SONGS / "library" / "thumbs" / f"thumb-song-{slug}.png"

    out: dict[str, str] = {"slug": slug, "video": str(video)}
    if not a.no_yt:
        cmd = [sys.executable, str(ROOT / "ops" / "yt_publish.py"), "--ch", "ch3",
               "--video", str(video), "--title", title,
               "--desc-file", str(work / f"desc-{slug}.txt"),
               "--tags-file", str(work / f"tags-{slug}.txt"),
               "--song", slug, "--now"]
        if thumb.exists():
            cmd += ["--thumb", str(thumb)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        link = [ln.strip() for ln in r.stdout.splitlines() if "youtu.be" in ln]
        print(r.stdout.strip().splitlines()[-1] if r.stdout else "")
        if r.returncode != 0:
            print(r.stderr[-600:], file=sys.stderr)
            return r.returncode
        out["youtube"] = link[-1] if link else ""

    if not a.yt_only:
        import fb_graph  # noqa: PLC0415
        cap = desc.split("──── เนื้อเพลง ────")[0] + branding_follow()
        rid = fb_graph.post_video(video, cap, title=title)
        out["facebook"] = f"https://www.facebook.com/videos/{rid}" if rid else ""
        print("facebook:", out["facebook"] or "FAILED")

    log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else []
    log.append(out)
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    return 0


def branding_follow() -> str:
    import branding  # noqa: PLC0415
    return f"\n\n🎧 {branding.FOLLOW_ASK} — {branding.FOLLOW_PROMISE}\n{branding.HASHTAGS}"


if __name__ == "__main__":
    raise SystemExit(main())
