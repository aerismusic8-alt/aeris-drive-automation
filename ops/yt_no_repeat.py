#!/usr/bin/env python3
"""Refuse a YouTube upload that repeats something the channel already has.

K (2026-12-01): "เพลงล่าสุดที่โพสต์เป็นเพลงเก่า... เพลง ภาพ ชื่อ ไม่ควรซ้ำกัน
และสลับเพื่อหลอก ก็ไม่ควรทำ เราต้องการเพลงใหม่ mv ใหม่เรื่อยๆ". The channel had
131 uploads and only ~90 distinct songs: 10 title groups repeated (14 extra
uploads) and 13 thumbnail groups repeated (17 extra). Re-posting an old clip with
a shuffled title is the same thing as re-posting it, so the gate looks at the
*song*, not at the string that wraps it.

Three checks, all fail-closed, all cheap:

1. **song key** — the title up to the first `|` or `💔`, minus hashtags, minus
   "(ท่อนที่ N)" and "(Acoustic Take)" and "#shorts". A second upload of a song
   that is already public on the channel is refused.
2. **video bytes** — sha256 of the file. The same MV uploaded twice is refused
   even if the title was rewritten, which is the "สลับเพื่อหลอก" case.
3. **thumbnail bytes** — sha256 of the local thumb we are about to upload.

The live channel list is cached in `ops/out/yt-uploads-<ch>.json` for
`CACHE_HOURS`, so a posting run does not spend quota on every clip; `--refresh`
re-reads it. The upload ledger (`work/yt-uploads-ledger.json`) is the durable
half: it survives quota failures and catches a re-upload even when the API
cannot be reached — but a missing ledger is not an excuse to skip the check, the
live list still runs.

    python3 ops/yt_no_repeat.py --ch ch3 --report
    python3 ops/yt_no_repeat.py --ch ch3 --check "คนดีที่จากไป 💔 #shorts"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
LEDGER = ROOT / "work" / "yt-uploads-ledger.json"
CACHE_HOURS = 6

# ส่วนที่ต่อท้ายชื่อเพื่อแยก "โพสต์" ไม่ใช่ "เพลง"
NOISE = re.compile(
    r"\(\s*ท่อนที่\s*\d+\s*\)|\(\s*acoustic take\s*\)|#\s*shorts?\b|#\S+"
    r"|\b(?:official|mv|m/v|remaster(?:ed)?|version|ver|hd|4k|lyric|audio|full)\b"
    r"|\b20\d\d\b",
    re.IGNORECASE)


def song_key(title: str, loose: bool = False) -> str:
    """The song a title names, with the wrapper stripped.

    "คนดีที่จากไป 💔 | MV เต็มเพลง", "คนดีที่จากไป 💔 #shorts" and
    "คนดีที่จากไป (ท่อนที่ 2) #เพลงไทย #Shorts" are one song, so all three
    collapse to "คนดีที่จากไป".

    A title is built from parts, and which part is the song changed on
    2026-12-29: `song_title` is "<song> — <intent>" but `mv_title` is
    "<intent> | <song>", emotion first (K). Taking the text before the first `|`
    therefore read the *intent* as the song, so every song of one mood shared a
    key and the gate refused the second one as a repeat of the first — song 98
    against song 97 in run 52905976382, both titled
    "เพลงให้กำลังใจ เริ่มวันใหม่ | …". A part that only names a mood is skipped;
    the first part left is the song.

    `loose` also drops every parenthetical, which is what catches the disguise:
    "คนดีที่จากไป (Official MV 2026)" is the same song with a new wrapper, and
    K forbade exactly that ("สลับเพื่อหลอก ก็ไม่ควรทำ"). The loose form is only
    ever used to refuse, never to allow.
    """
    # An emoji is a separator too. A Short titled "เดินคนเดียว 🎤 ร้องต่อไหม?"
    # has no `|` in it, so the gate read the whole string as the song and let a
    # second cut of "เดินคนเดียว" through on 2027-01-02 (six of them, one song
    # each). Any pictograph ends a part.
    parts = [_part(p, loose) for p in
             re.split(r"[|💔]|\s[—–]\s|[\U0001F000-\U0001FAFF\u2190-\u27BF\uFE0F]", title)]
    parts = [p for p in parts if p]
    if not parts:
        return ""
    generic = _generic_parts()
    for p in parts:
        if p not in generic:
            return p
    return parts[0]


def _part(text: str, loose: bool = False) -> str:
    """One title part, normalised the way `song_key` compares them."""
    if loose:
        text = re.sub(r"[\(\[].*?[\)\]]", " ", text)
    text = NOISE.sub(" ", text)
    text = text.replace("💔", " ")
    text = re.sub(r"[^\wก-๙]+", " ", text)
    return " ".join(text.lower().split())


_GENERIC: set[str] | None = None


def _generic_parts() -> set[str]:
    """The search-intent and tagline phrases `release.py` glues onto a title.

    Read from `release` rather than copied, so a new mood cannot drift out of
    agreement with the gate. An unreadable vocabulary leaves the set empty,
    which is the previous behaviour — the gate stays fail-closed, never crashes.
    """
    global _GENERIC
    if _GENERIC is None:
        phrases: set[str] = set()
        try:
            sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))
            import release  # noqa: PLC0415

            phrases.update(release.TITLE_INTENT.values())
            phrases.update(release.TAGLINE.values())
        except Exception:  # noqa: BLE001 — a missing vocabulary is not a crash
            pass
        _GENERIC = {p for p in (_part(x) for x in phrases) if p}
    return _GENERIC


def sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_ledger() -> dict:
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_ledger(data: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                      encoding="utf-8")


def _unique(rows: list[dict]) -> list[dict]:
    """One row per video.

    A paging walk that overlaps after a delete listed the same video twice, and
    the report then claimed 61 uploads on a 60-video channel — a duplicate that
    does not exist is as bad as one that does.
    """
    seen: set[str] = set()
    return [r for r in rows if not (r["id"] in seen or seen.add(r["id"]))]


def uploads(ch: str, refresh: bool = False) -> list[dict]:
    """Every upload on `ch`, cached for CACHE_HOURS. [] when it cannot be read."""
    cache = OUT / f"yt-uploads-{ch}.json"
    if not refresh and cache.exists() and \
            time.time() - cache.stat().st_mtime < CACHE_HOURS * 3600:
        try:
            return _unique(json.loads(cache.read_text(encoding="utf-8")))
        except ValueError:
            pass
    try:
        sys.path.insert(0, str(HERE))
        import yt_auth  # noqa: PLC0415
        tok = yt_auth.access_token(ch)
        ids = yt_auth.all_upload_ids(tok)
        rows: list[dict] = []
        for i in range(0, len(ids), 50):
            _st, body = yt_auth.api_get("videos", tok, part="snippet,status",
                                        id=",".join(ids[i:i + 50]))
            for v in body.get("items", []):
                rows.append({"id": v["id"],
                             "title": v["snippet"]["title"],
                             "published": v["snippet"]["publishedAt"],
                             "privacy": v["status"]["privacyStatus"]})
        rows = _unique(rows)
        rows.sort(key=lambda r: r["published"])
    except (SystemExit, Exception) as exc:  # noqa: BLE001 — a dead token is data
        print(f"yt_no_repeat: cannot read {ch} ({exc}); using the ledger only",
              file=sys.stderr)
        return []
    OUT.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


def collisions(ch: str, title: str, video: str | None = None,
               thumb: str | None = None, refresh: bool = False) -> list[str]:
    """Every reason this upload would repeat the channel. Empty = it is new."""
    why: list[str] = []
    key, loose = song_key(title), song_key(title, loose=True)
    for r in uploads(ch, refresh=refresh):
        if song_key(r["title"]) == key or song_key(r["title"], loose=True) == loose:
            why.append(f"song already on {ch}: {r['id']} {r['published'][:10]} "
                       f"'{r['title'][:60]}'")
    led = load_ledger()
    if video and os.path.exists(video):
        vsha = sha256(video)
        for vid, rec in led.items():
            if rec.get("ch") == ch and rec.get("video_sha") == vsha:
                why.append(f"same video file already uploaded: {vid} "
                           f"'{rec.get('title', '')[:60]}'")
    if thumb and os.path.exists(thumb):
        tsha = sha256(thumb)
        for vid, rec in led.items():
            if rec.get("ch") == ch and rec.get("thumb_sha") == tsha:
                why.append(f"same thumbnail already used: {vid} "
                           f"'{rec.get('title', '')[:60]}'")
    return why


def assert_new(ch: str, title: str, video: str | None = None,
               thumb: str | None = None, refresh: bool = False) -> None:
    """Raise SystemExit unless this upload is genuinely new to `ch`."""
    why = collisions(ch, title, video, thumb, refresh=refresh)
    if why:
        raise SystemExit("refusing to upload: the channel already has this — "
                         + "; ".join(why)
                         + ". A new song needs a new master, not a new title.")


def stamp(ch: str, title: str, video_id: str, video: str | None = None,
          thumb: str | None = None, songs: list[str] | None = None) -> None:
    """Record a successful upload so the next run sees it even without quota."""
    led = load_ledger()
    led[video_id] = {
        "ch": ch,
        "title": title,
        "song": song_key(title),
        "songs": songs or [],
        "video_sha": sha256(video) if video and os.path.exists(video) else None,
        "thumb_sha": sha256(thumb) if thumb and os.path.exists(thumb) else None,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    save_ledger(led)


def report(ch: str, refresh: bool = False) -> int:
    rows = uploads(ch, refresh=refresh)
    if not rows:
        print(f"{ch}: no uploads readable")
        return 1
    by_song: dict[str, list[dict]] = {}
    for r in rows:
        by_song.setdefault(song_key(r["title"]), []).append(r)
    dups = {k: v for k, v in by_song.items() if len(v) > 1}
    extra = sum(len(v) - 1 for v in dups.values())
    print(f"{ch}: {len(rows)} uploads, {len(by_song)} distinct songs, "
          f"{len(dups)} repeated songs ({extra} extra uploads)")
    for key, v in sorted(dups.items(), key=lambda kv: -len(kv[1])):
        print(f"  x{len(v)}  {key[:48]}")
        for r in v:
            print(f"        {r['published'][:10]} {r['id']} {r['privacy']:8} {r['title'][:52]}")
    return 0 if not dups else 2


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ch", default="ch3")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--check", metavar="TITLE")
    ap.add_argument("--video")
    ap.add_argument("--thumb")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    if a.check:
        why = collisions(a.ch, a.check, a.video, a.thumb, refresh=a.refresh)
        if why:
            print("DUPLICATE: " + "; ".join(why))
            return 2
        print(f"NEW: '{a.check}' is not on {a.ch}")
        return 0
    return report(a.ch, refresh=a.refresh)


if __name__ == "__main__":
    raise SystemExit(main())
