#!/usr/bin/env python3
"""Turn the song backlog into "ร้องต่อไหม?" Shorts, a few a day, without repeats.

Gemini's 2026-12-29 preflight ranked the Shorts funnel first for reach and named
two failure modes worth code: the same metadata on every clip reads as a bot,
and a format that already works should carry most of the quota. So this runner

- never posts a song twice (state file, keyed by slug),
- rotates three title shapes and two description shapes,
- caps the batch, because the Data API allows about six uploads a day,
- pushes every clip through `ops/yt_publish.py`, which keeps the clip floor.

    python3 ops/shorts_batch.py --dry-run --count 5
    python3 ops/shorts_batch.py --count 5 --now
"""
from __future__ import annotations

import argparse
import os
import json
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import shorts_song  # noqa: E402

STATE = ROOT / "music938-1" / "work" / "shorts-batch-state.json"
SONGS = ROOT / "music938-1" / "library" / "songs"
LYRICS = ROOT / "music938-1" / "lyrics"
RELEASE = "https://github.com/aerismusic8-alt/aeris-drive-automation/releases/download/media-938"
PLAYLIST = "PLKlARHtRpKkI"
LONG_MIX = "https://youtu.be/buaIaPp2cjw"
UPS = 1600  # quota units one upload costs
DAILY_UNITS = 10000

TITLE_SHAPES = [
    "{title} 🎤 ร้องต่อไหม? #Shorts",
    "{title} 🎶 ฟัง 30 วิ แล้วร้องต่อได้ไหม #Shorts",
    "{title} 💔 ท่อนนี้ใครเคยร้องไห้ #Shorts",
]
DESC_SHAPES = [
    ("🎤 {title} — ท่อนฮุก 30 วินาที จากห้องเพลงของเรา",
     "ฟังเพลงเต็ม (รวมเพลงเพราะๆ ต่อเนื่อง ชั่วโมงกว่า ไม่มีสะดุด):",
     "ถ้าร้องต่อได้ พิมพ์ท่อนต่อไปในคอมเมนต์ 👇",
     "#เพลงไทย #เพลงเศร้า #เพลงเพราะ #ร้องต่อไหม #Shorts"),
    ("เพลงนี้ชื่อ “{title}” — ฟังท่อนฮุกแล้วบอกว่าเพราะไหม",
     "เวอร์ชันเต็มรวมอยู่ในมิกซ์ 1 ชั่วโมงนี้:",
     "อยากฟังเพลงแนวไหนต่อ คอมเมนต์บอกได้เลย 👇",
     "#เพลงไทย #เพลงเพราะ #ฟังเพลง #เพลงใหม่ #Shorts"),
]
TAGS = ["เพลงไทย", "เพลงเพราะ", "เพลงเศร้า", "เพลงใหม่", "ร้องต่อไหม",
        "ห้องเพลงของเรา", "thai music", "thai song", "shorts"]


def load() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"posted": {}}


def save(doc: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


def candidates() -> list[str]:
    """Every song we could post: a lyric and a master on the media release.

    Only a handful of masters are kept locally, so the universe is read from the
    release listing (cached) rather than from the local library — otherwise the
    batch thinks the channel is out of songs after six.
    """
    slugs = sorted(p.stem.replace("song-", "") for p in SONGS.glob("song-*.mp3"))
    for slug in release_slugs():
        if slug not in slugs:
            slugs.append(slug)
    return [s for s in slugs if (LYRICS / f"{s}.txt").exists()]


def release_slugs() -> list[str]:
    cache = ROOT / "work" / "release-songs.json"
    if cache.exists():
        return json.loads(cache.read_text())
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/aerismusic8-alt/aeris-drive-automation/releases/tags/media-938",
            headers={"Accept": "application/vnd.github+json",
                     "Authorization": "token " + os.environ.get("GITHUB_TOKEN", "")})
        d = json.load(urllib.request.urlopen(req, timeout=30))
        names = [a["name"] for a in d.get("assets", []) if a["name"].startswith("song-")]
        slugs = sorted(n[len("song-"):-len(".mp3")] for n in names if n.endswith(".mp3"))
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(slugs, ensure_ascii=False, indent=1) + "\n")
        return slugs
    except Exception:  # noqa: BLE001
        return []


def ensure_master(slug: str) -> bool:
    p = SONGS / f"song-{slug}.mp3"
    if p.exists():
        return True
    try:
        urllib.request.urlretrieve(f"{RELEASE}/song-{slug}.mp3", p)
        return p.stat().st_size > 500_000
    except Exception:  # noqa: BLE001
        return False


def ensure_art(slug: str) -> bool:
    if shorts_song.art_for(slug):
        return True
    d = shorts_song.GE / slug
    d.mkdir(parents=True, exist_ok=True)
    try:
        urllib.request.urlretrieve(f"{RELEASE}/cover-{slug}.jpg", d / "cover.jpg")
        return True
    except Exception:  # noqa: BLE001
        return False


def units_spent_today() -> int:
    n = 0
    for p in (ROOT / "music938-1" / "work").glob("release-daily.json"):
        try:
            doc = json.loads(p.read_text())
            n += int(doc.get("uploads_today", 0))
        except Exception:  # noqa: BLE001
            pass
    return n * UPS


def seed(doc: dict) -> dict:
    """Mark every song the channel already carries, so a batch cannot repeat it.

    2027-01-02 shipped six Shorts for six songs that were already on ch3: the
    no-repeat gate keyed off `|`, and the titles used an emoji instead. The gate
    is fixed, and this seed keeps the local state honest from the live channel
    rather than from memory.
    """
    import urllib.parse  # noqa: PLC0415
    import os  # noqa: PLC0415
    import monetize_watch as mw  # noqa: PLC0415
    import re  # noqa: PLC0415
    tok = mw._token(os.environ["YT_CH3_REFRESH_TOKEN"])
    ch = mw._get("https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true", tok)["items"][0]
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    titles, page = [], None
    while True:
        q = {"part": "snippet", "playlistId": pl, "maxResults": "50"}
        if page:
            q["pageToken"] = page
        d = mw._get("https://www.googleapis.com/youtube/v3/playlistItems?" + urllib.parse.urlencode(q), tok)
        titles += [(i["snippet"]["resourceId"]["videoId"], i["snippet"]["title"]) for i in d["items"]]
        page = d.get("nextPageToken")
        if not page:
            break
    hits = 0
    for slug in candidates():
        p = LYRICS / f"{slug}.txt"
        name = ""
        for line in p.read_text().splitlines()[:6]:
            m = re.match(r"#\s*TITLE:\s*(.+)", line)
            if m:
                name = m.group(1).strip()
                break
        if not name:
            continue
        video = next((v for v, t in titles if name in t), None)
        if video:
            doc["posted"].setdefault(slug, {"at": "", "seeded_from": video})
            hits += 1
    print(f"seeded {hits} songs already on the channel ({len(titles)} uploads read)")
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--count", type=int, default=5, help="clips this run (quota: 6/day)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now", action="store_true", help="publish public instead of private")
    ap.add_argument("--slug", action="append", default=[])
    ap.add_argument("--seed", action="store_true", help="mark songs the channel already has")
    a = ap.parse_args(argv)
    doc = load()
    if a.seed:
        save(seed(doc))
        return 0
    todo = a.slug or [s for s in candidates() if s not in doc["posted"]]
    if len(todo) * UPS > DAILY_UNITS - units_spent_today():
        print(f"quota guard: {len(todo)} clips requested, budget short — trimming")
        todo = todo[: max(0, (DAILY_UNITS - units_spent_today()) // UPS - 1)]
    todo = todo[: a.count]
    if not todo:
        print("nothing to post — every song with a lyric already has a Short")
        return 0
    print(f"{len(todo)} of {len(candidates())} songs still unused")
    for i, slug in enumerate(todo):
        if not ensure_master(slug) or not ensure_art(slug):
            print(f"skip {slug}: master or artwork unavailable")
            continue
        shape = (len(doc["posted"]) + i) % len(TITLE_SHAPES)
        dshape = DESC_SHAPES[(len(doc["posted"]) + i) % len(DESC_SHAPES)]
        info = shorts_song.meta(slug)
        title = TITLE_SHAPES[shape].format(title=info["title"])
        desc = "\n\n".join([dshape[0].format(title=info["title"]), f"{dshape[1]}\n{LONG_MIX}",
                            f"เพลย์ลิสต์ท่อนฮุก:\nhttps://www.youtube.com/playlist?list={PLAYLIST}",
                            dshape[2], dshape[3]]) + "\n"
        out = shorts_song.GE / slug / f"short-{slug}.mp4"
        print(f"[{i + 1}/{len(todo)}] {slug}: {title}")
        if a.dry_run:
            continue
        shorts_song.render(slug, None, 30.0, out)
        dfile = Path("/tmp") / f"desc-{slug}.txt"
        dfile.write_text(desc)
        tfile = Path("/tmp") / "shorts-tags.txt"
        tfile.write_text("\n".join(TAGS) + "\n")
        cmd = [sys.executable, str(ROOT / "ops" / "yt_publish.py"), "--ch", "ch3",
               "--video", str(out), "--title", title, "--desc-file", str(dfile),
               "--tags-file", str(tfile), "--category", "10",
               "--privacy", "public" if a.now else "private", "--song", slug]
        cmd.append("--now" if a.now else "--schedule")
        if not a.now:
            cmd.append((datetime.now(timezone.utc).isoformat(timespec="seconds")))
        r = subprocess.run(cmd, capture_output=True, text=True)
        print((r.stdout or r.stderr).strip().splitlines()[-1][:120])
        if r.returncode != 0:
            print("upload failed; stopping so the state file stays honest")
            break
        doc["posted"][slug] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "title_shape": shape}
        save(doc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
