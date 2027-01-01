#!/usr/bin/env python3
"""Release music938-1 songs to the ห้องเพลงของเรา channel (ch3), on a plan.

Two hard limits decide the shape of this:

1. **YouTube Data API quota.** A project gets 10,000 units/day for most
   endpoints, and `videos.insert` is *not* one of them — it has its own default
   bucket of **100 calls/day** (verified against Google's quota docs,
   2026-11-05). So the 6/day cadence below is a choice for the creative test,
   not a ceiling. `--plan` shows the schedule before anything is sent.
2. **Publishing is autonomous after the gates.** There is no K pre-review
   (K, 2026-12-16). The default is still private for safety; pass `--public`
   when the mechanical gates pass and `ops/PUBLISH-HOLD` is absent.

Each song is released as two videos, which doubles the catalogue for one set of
songs:
  * the **song** (vocal + backing) — the main release
  * the **karaoke** (backing only) — the sing-along version

    python3 scripts/release.py --plan                 # what would be released, when
    python3 scripts/release.py --plan --days 4
    python3 scripts/release.py --next --ch ch3        # upload the next one, private
    python3 scripts/release.py --next --public        # ... and make it public
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import genres
import media_store
import monetize
from branding import HASHTAG, HASHTAGS, LABEL, FOLLOW_ASK, FOLLOW_PROMISE

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT.parent / "ops"
sys.path.insert(0, str(OPS))
import yt_quota  # noqa: E402
LYRICS = ROOT / "lyrics"
SONGS = ROOT / "library" / "songs"
KARAOKE = ROOT / "library" / "karaoke"
# A real music video, built by make_film_video.py / make_music_video.py. When one
# exists for a song it replaces the lyric render as the long-form release: the
# whole point of the rail is that a still-with-lyrics clip is what a viewer
# scrolls past (K, 2026-11-13). Absent one, the lyric render is still the fallback.
MUSICVIDEO = ROOT / "library" / "musicvideo"
COVERS = ROOT / "library" / "covers"
AFF_DIR = ROOT / "library" / "affiliate"
THUMBS = ROOT / "library" / "thumbs"
AFF_PRODUCTS = ROOT / "work" / "affiliate-products.json"
STATE = ROOT / "work" / "release-state.json"
PRIORITY = ROOT / "work" / "release-priority.json"

# The affiliate disclosure is mandatory on every card (COMPLIANCE.md).
AFF_DISCLOSURE = "ลิงก์พันธมิตร Shopee — เราอาจได้ค่าคอมมิชชัน"

# A Short offers the full song only when the channel actually has it.
# `yt_no_repeat` is song-level (K 2026-12-01), so a Short uploaded before its
# long-form blocks that long-form forever — the promise would then point at
# nothing. On 2026-12-20 thirteen masters were live only as a Short whose copy
# said "ฟังเวอร์ชันเต็มได้ในช่อง" with no full version to find. The line is now
# conditional on `_long_form_live()`; when it is not live the Short makes an
# honest channel invitation instead of a promise it cannot keep.
SHORT_FULL_LINE = "🎧 ฟังเวอร์ชันเต็มได้ในช่อง"
SHORT_NO_FULL_LINE = "🎧 ฟังเพลงอื่น ๆ ของเราได้ในช่อง"

# Six uploads a day is a *cadence choice*, not a quota wall. Google's default
# allocation gives `videos.insert` its own bucket of 100 calls/day, separate from
# the 10,000-unit pool — verified against the official quota docs on 2026-11-05.
# The old "10,000 / 1,600 = 6" rule was simply wrong, and the 2026-11-05 advisor
# panel (3/3) said the same: the ceiling is 100, so pick a cadence for the
# creative test, not for a limit that does not exist.
#
# 6 -> 2 on 2026-11-13. The measured result that forced the publishing HOLD: the
# posting rate went UP (4 -> 10 clips/day) while daily views fell (847 -> 0-19),
# 14 of 72 uploads sat at 0 views, and the whole channel earned 1 comment in 13
# days. The 2026-11-13 advisor panel (duck + pollinations, quorum PASS) named the
# same fix first: stop clearing the backlog, cap the pilot, and learn from a
# small batch instead of burning quota on output nobody watches. Volume was never
# the constraint -- retention is.
UPLOADS_PER_DAY = 2

# The wrong-render backlog must not eat the whole day. Product clips are the only
# content with a reason to buy, and nothing else on the channel produces a click
# on the Shopee link, so at least this many slots a day are held for them. The
# 2026-11-05 advisor panel (all five agreed) and Duck's caveat — a Short's
# description link may not be tappable — both say: publish the product clips
# first, and never let the replacement queue consume their slots. The backlog is
# a quality fix; it can wait one more day. The product test cannot.
#
# Lowered 2 -> 1 with the cadence cut (2026-11-13). With UPLOADS_PER_DAY = 2 a
# reserve of 2 would spend the *whole* day on product clips and publish no song
# at all, which starves the retention test this pilot exists to run. One slot
# still guarantees the funnel gets a clip every day while a song Short goes out
# beside it. The invariant that matters is `AFFILIATE_RESERVE < UPLOADS_PER_DAY`,
# and the test suite pins it.
AFFILIATE_RESERVE = 1

# Media is gitignored and a recycled pod has an empty library/, so the files a
# batch needs are fetched from the `media-938` release on demand. Downloading
# only the next batch's media (not the whole 500 MB) is what keeps an unattended
# run inside its sandbox budget.
MEDIA_REPO = "aerismusic8-alt/aeris-drive-automation"
MEDIA_RELEASE = "media-938"
_ASSET_CACHE: dict | None = None

# A song's release blurb is written from its own header, so the 20 descriptions
# stay consistent without being hand-copied 20 times.
TAGLINE = {
    "sad": "เพลงเศร้า ที่เข้าใจความเสียใจ",
    "warm": "เพลงอบอุ่น ฟังแล้วใจนุ่ม",
    "hopeful": "เพลงให้กำลังใจ เริ่มวันใหม่อีกครั้ง",
    "calm": "เพลงผ่อนคลาย ฟังสบายทุกเวลา",
    "mystic": "เพลงลึกลับ ชวนคิด ชวนฝัน",
    "epic": "เพลงทรงพลัง ปลุกใจให้ลุกขึ้นสู้อีกครั้ง",
}
# HASHTAGS comes from `branding.py`; the tail below is the channel-agnostic genre
# block appended after the brand tag.

# The search-intent title tail, keyed by mood. The 2026-11-08 competitor scan
# (10 real Thai channels, no API quota): the winning music titles lead with *when*
# and *why* the listener wants the song — "ฟังเพลงไทยเพราะๆ ขับรถ ทำงาน อ่านหนังสือ
# คาเฟ่" — not an abstract mood word, because a searcher types their moment. This
# tail carries both the genre keyword and the occasion, so it replaces the mood
# tagline in the *title* (the tagline still opens the description). It is shorter
# than the tagline, which leaves room under the ~60-char truncation instead of
# spending it on a value line the title does not need.
TITLE_INTENT = {
    "sad": "เพลงเศร้าอกหัก ฟังตอนดึก",
    "warm": "เพลงอบอุ่น ฟังอยู่บ้าน",
    "hopeful": "เพลงให้กำลังใจ เริ่มวันใหม่",
    "calm": "เพลงฟังสบาย ขับรถ ทำงาน",
    "mystic": "เพลงชิลล์ ฟังยามค่ำคืน",
    "epic": "เพลงปลุกใจ ออกกำลังกาย",
}


def song_title(title_th: str, tagline: str, mood: str) -> str:
    """`<song> — <search intent>`, falling back to the tagline if it is too long.

    The intent tail is preferred because it names the genre and the moment a
    viewer searches for. A song whose title plus intent still runs past 60
    characters keeps the tagline instead, so nothing is ever truncated.
    """
    intent = TITLE_INTENT.get(mood, "")
    if intent and len(f"{title_th} — {intent}") <= 60:
        return f"{title_th} — {intent}"
    return f"{title_th} — {tagline}"


def mv_title(title_th: str, tagline: str, mood: str) -> str:
    """`<emotion/situation> | <song>`, emotion first (K, 2026-12-29).

    A single-song MV at 0 views sold the *song* first, so a viewer scrolling a
    feed of song names had no reason to stop. Leading with the moment — the same
    intent tail a searcher types ("เพลงเศร้าอกหัก ฟังตอนดึก") — answers "is this
    for me?" before the title. When the pair runs past YouTube's ~60-char
    truncation it falls back to the plain song title, so nothing is cut.
    """
    intent = TITLE_INTENT.get(mood, "")
    if intent:
        lead = f"{intent} | {title_th}"
        if len(lead) <= 60:
            return lead
    return song_title(title_th, tagline, mood)


# One song yields three Shorts, one per chorus. The 2026-11-05 advisor panel
# (3/3) on the growth stall: a numbered "(ท่อนที่ 2)" label reads as "part 2 of
# the same clip" and gives a viewer no reason to watch this one — but so does
# dropping the number and repeating one caption three times. Each chorus instead
# gets a *different answerable prompt*, which is what the panel asked for and
# what keeps the three captions distinct.
HOOK_ANGLES = {
    1: "ท่อนนี้เตือนถึงใคร? คอมเมนต์บอกกันได้เลย",
    2: "ท่อนนี้ทำให้คิดถึงใคร? พิมพ์ชื่อไว้ได้เลย",
    3: "ถ้าให้ร้องต่อ ท่อนต่อไปควรพูดว่าอะไร? คอมเมนต์บอกได้เลย",
}
# The short form of the same prompt, for the title. Three choruses of one song
# would otherwise share one title and read as three copies of a clip.
HOOK_TITLES = {
    1: "ร้องต่อไหม?",
    2: "ท่อนนี้คิดถึงใคร?",
    3: "ร้องต่อท่อนต่อไป",
}


def hook_angle(hook: int) -> str:
    return HOOK_ANGLES.get(hook, HOOK_ANGLES[1])


def hook_title(hook: int) -> str:
    return HOOK_TITLES.get(hook, HOOK_TITLES[1])


# The one honest sentence every description carries. K (2026-11-04): the channel
# is an AI music label and must say so plainly. The old copy claimed the songs
# were "ร้องด้วยเสียงจริง" (sung by a real voice), which is false — the vocals are
# generated — and a viewer who noticed would be right to feel misled.
# LABEL, FOLLOW_ASK, FOLLOW_PROMISE and HASHTAGS come from `branding.py` (the
# single source of truth for the channel identity); see the import above.


def parse_lyrics(slug: str) -> dict:
    """Read the `# KEY: value` header block off a lyric file."""
    hdr: dict[str, str] = {}
    text = (LYRICS / f"{slug}.txt").read_text(encoding="utf-8")
    for line in text.splitlines():
        m = re.match(r"#\s*(TITLE|SUBTITLE|KEY|MOOD|TEMPO|VOICE)\s*:\s*(.+)", line)
        if m:
            hdr[m.group(1)] = m.group(2).strip()
            continue
        if line.strip() and not line.startswith("#"):
            break
    return hdr


def lyric_block(slug: str) -> str:
    """The song's lyric, for the description — the one searchable thing a song has.

    Search is the only discovery surface still at 0% (studio read 2026-11-13:
    browse 53%, suggested 33%, channel page 7%, search 0%). A title carries about
    six words; the lyric carries the whole song, so a viewer who remembers a line
    and types it can find the upload. YouTube indexes the full description text,
    not only the visible part, so the block sits below the fold without losing
    that.

    Section tags (`[chorus]`) and the `# KEY:` header are dropped — nobody
    searches for those — and a repeated stanza (the chorus is identical every
    time) is kept once, so the block reads as a lyric rather than a wall.
    """
    path = LYRICS / f"{slug}.txt"
    if not path.exists():
        return ""
    stanzas: list[list[str]] = []
    cur: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            if cur:
                stanzas.append(cur)
                cur = []
            continue
        if s.startswith("#") or (s.startswith("[") and s.endswith("]")):
            continue
        cur.append(s)
    if cur:
        stanzas.append(cur)
    seen: set[str] = set()
    out: list[str] = []
    for st in stanzas:
        key = "\n".join(st)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return "\n\n".join(out)


def all_slugs() -> list[str]:
    return sorted(f.stem for f in LYRICS.glob("*.txt"))


def slug_for_title(title: str) -> str:
    """The slug whose lyric TITLE prefixes `title`, longest match, or "".

    An upload's title is `<TITLE> — <tail>` or `<tail> | <TITLE>`, so match the
    song title as a substring and take the longest one: "รักที่มากกว่า" and
    "รักที่" are different songs and the shorter would shadow the longer.
    """
    best, slug = "", ""
    for s in all_slugs():
        t = parse_lyrics(s).get("TITLE", "")
        if t and t in title and len(t) > len(best):
            best, slug = t, s
    return slug


def _release_asset_names() -> set:
    """Names of the media on the release, or empty if it cannot be read.

    The diagnostic goes to **stderr**, never stdout. `ax-music-mv.yml` builds its
    song plan with `SLUGS=$(python3 ...)`, so a line on stdout becomes a "song":
    on 2026-12-16 the unauthenticated listing hit GitHub's rate limit, this note
    became the first slug, and the rail tried to render `lyrics/release.txt`.
    """
    try:
        return set(_media_assets().keys())
    except Exception as exc:  # offline, bad token: fall back to what is on disk
        print(f"release listing unavailable ({type(exc).__name__}); using disk only",
              file=sys.stderr)
        return set()


def _have(name: str, disk: Path) -> bool:
    return disk.exists() or name in _release_asset_names()


def has_song(slug: str) -> bool:
    return _have(f"song-{slug}.mp3", SONGS / f"song-{slug}.mp3")


def is_retired(slug: str) -> bool:
    """True when the on-disk song came from the rejected Piper engine.

    A song rebuilt by `make_song.py` is a TTS voice reshaped to a melody, which
    K ordered destroyed; it must never reach an upload. The signature is checked
    on the local file only — a song whose audio is not on disk is judged by the
    release asset list, where it can only be a Flow render (the Piper engine
    never published there).
    """
    song = SONGS / f"song-{slug}.mp3"
    if not song.exists():
        return False
    try:
        import provenance
        return provenance.verdict(song) == "retired"
    except Exception as exc:  # ffmpeg missing: fail closed, not open
        print(f"provenance check unavailable for {slug} ({type(exc).__name__}); "
              f"skipping the song rather than risk the retired engine", file=sys.stderr)
        return True


def is_bed(slug: str) -> bool:
    """True when the on-disk file is our offline real-instrument bed, not a song.

    The produce lane's keyless master is a 44.1 kHz instrumental; a Flow render
    is 48 kHz. Releasing a bed would put an instrumental on the channel under a
    song title, which is the bug K caught on 2026-11-07. A file not on disk is
    judged as "not a bed": the release asset list only ever holds Flow renders.

    The measured ledger comes first, because the sample rate stops discriminating
    once `remaster_songs.py` re-encodes the bed at 48 kHz: song-82 is an
    instrumental and `provenance.is_bed` calls it a song (measured 2026-12-21).
    `ops/vocal_gate.py` records what the produce lane knows, and this is the
    publish chokepoint, so it refuses on that record too.
    """
    try:
        import vocal_gate
        if slug in vocal_gate.quarantined():
            return True
    except Exception:  # noqa: BLE001 — an unreadable ledger must not stop the rail
        pass
    song = SONGS / f"song-{slug}.mp3"
    if not song.exists():
        return False
    try:
        import provenance
        return provenance.is_bed(song)
    except Exception:  # ffmpeg missing: fail closed, do not risk a bed release
        return True


SHORTS = ROOT / "library" / "shorts"

# At most this many Shorts per song reach the plan. One song yields three chorus
# cuts, but in the current catalogue all three choruses carry the *same* lyric
# lines (verified on `01-khon-di-thi-chak-pai`: three `[chorus]` blocks, identical
# text), so the three cuts are the same clip with a different caption -- exactly
# what the 2026-11-13 advisor panel (duck) warned against: "don't publish three
# cuts that are essentially the same excerpt with minor changes". Publishing one
# is a creative choice; publishing three is volume for its own sake, and volume
# was measured to hurt (see UPLOADS_PER_DAY). Raise this only when a song's
# choruses actually differ.
SHORTS_PER_SONG = 1


def short_files(slug: str, mix: str = "song") -> list[Path]:
    """Every Short for a song: the -h1/-h2 hook cuts, or the plain name alone.

    The plain `short-<mix>-<slug>.mp4` is the single-hook render. A song with
    hook cuts also has that file from an older single-hook run, and it is the
    same first chorus under a different name — so it is dropped whenever a hook
    cut exists, or the rail uploads the first chorus twice.

    A name may come from the release rather than disk; the path is returned
    either way and downloaded when it is actually uploaded.
    """
    hooks = sorted(
        n for n in _release_asset_names()
        if n.startswith(f"short-{mix}-h") and n.endswith(f"-{slug}.mp4"))
    plain = f"short-{mix}-{slug}.mp4"
    names = hooks if hooks else [plain]
    seen: list[str] = []
    for n in names:
        if n not in seen and _have(n, SHORTS / n):
            seen.append(n)
    return [SHORTS / n for n in seen[:SHORTS_PER_SONG]]


def has_short(slug: str, mix: str = "song") -> bool:
    return bool(short_files(slug, mix))


def has_video(slug: str, mix: str) -> bool:
    return _have(f"{mix}-{slug}.mp4", KARAOKE / f"{mix}-{slug}.mp4")


def mv_files(slug: str) -> list[Path]:
    """Music videos for a song, newest first: `film-<slug>[-full].mp4` then `mv-<slug>[-full].mp4`.

    A film MV (`make_film_video.py`) and a generated MV (`make_music_video.py`)
    may both exist. The film one wins: real footage reads as more alive than
    animated cover art, and it is the rail K asked for. A `-hook` / `-vertical`
    variant is skipped — those are the Short cuts, not the long-form release.
    """
    def matches(n: str) -> bool:
        if not n.endswith(".mp4") or "-hook" in n or "-vertical" in n:
            return False
        stem = n[:-4]
        if stem.endswith("-full"):
            stem = stem[:-5]
        return stem in (f"film-{slug}", f"mv-{slug}")

    names = [n for n in _release_asset_names() if matches(n)]
    if not names:
        names = [p.name for p in MUSICVIDEO.glob("*.mp4") if matches(p.name)]
    out = [MUSICVIDEO / n for n in sorted(set(names))]
    out.sort(key=lambda p: (0 if p.name.startswith("film-") else 1))
    return out


def channel_has_song(slug: str, state: dict | None = None) -> bool:
    """Does any release row name this song? A Short counts — the channel has it.

    `plan()` drops every item of a song whose title is already live on ch3, so an
    MV for a song that is live as a Short is refused by the no-repeat gate just
    as firmly as one for a song that is live long-form.
    """
    state = state if state is not None else load_state()
    return any(r.get("slug") == slug for r in (state.get("released") or []))


def _is_long_form_title(title: str) -> bool:
    """A live row that is the full sung song.

    Not a #Shorts, not a karaoke cut (no vocals), not a compilation. Those are
    the only rows that satisfy a Short's "full version" promise.
    """
    t = title.lower()
    return "#short" not in t and "คาราโอเกะ" not in title and "เลือกเพลงฟังได้" not in title


def _long_form_live(slug: str, ch: str = "ch3") -> bool:
    """Is this song's long-form already live on the channel?

    The Short copy promises "ฟังเวอร์ชันเต็มได้ในช่อง" only when this is True.
    Reads the same cached upload list `yt_no_repeat` uses, with the release
    ledger as a fallback when the channel cannot be read. Fails closed: no
    confirmation means the copy makes no claim it cannot back.
    """
    try:
        import yt_no_repeat  # noqa: PLC0415 — lazy, so an offline import still works
    except Exception:  # noqa: BLE001
        yt_no_repeat = None
    try:
        key = yt_no_repeat.song_key(parse_lyrics(slug).get("TITLE", slug)) \
            if yt_no_repeat else None
    except Exception:  # noqa: BLE001 — a missing lyric is not a reason to promise
        key = None
    if key is not None:
        try:
            for r in yt_no_repeat.uploads(ch):
                if yt_no_repeat.song_key(r["title"]) == key and \
                        _is_long_form_title(r["title"]):
                    return True
        except Exception:  # noqa: BLE001 — unreadable channel falls through to the ledger
            pass
    try:
        state = load_state()
    except Exception:  # noqa: BLE001
        return False
    return any(r.get("slug") == slug and r.get("kind") == "song"
               for r in (state.get("released") or []))


def has_mv(slug: str) -> bool:
    """Does this song already have its long-form video — or is it already out?

    An MV on the release counts, and so does any release row for the song: an MV
    rendered for a song the channel already carries can never be published. On
    2026-12-18 the lane rendered 17 and 18, both on ch3 since 11-11, and both
    posts were refused; 29 of the 42 MVs on the release are for songs that were
    already live, so the lane spent its daily 4K render on output no gate would
    let out. On 2026-12-19 the same trap was still open for the seven songs live
    only as *Shorts* (47, 71-74, 77-78): `plan()` filters a song by its title,
    not by its kind, so their long-form was refused too — which is why the
    release rail had nothing to plan at all (run 50410928751).
    """
    if mv_files(slug):
        return True
    return channel_has_song(slug)


def load_state() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"released": [], "playlists": {}}


def _live_ledger() -> dict | None:
    """The ledger on `main`, which is the only record of what is on YouTube.

    The scheduled release runs in a different sandbox and writes its ledger back
    to `main` through the Contents API. A build pod's local `work/` copy can be
    hours stale, and planning from it re-uploads videos that are already live.
    Union against this before planning; `None` (offline) falls back to local.
    """
    tok = os.environ.get("AX_GH_TOKEN")
    if not tok:
        f = Path(os.environ.get("AX_GH_TOKEN_FILE",
                                "/workspace/ax-tools/ar-identity/gh-token"))
        if f.exists():
            tok = f.read_text().strip()
    if not tok:
        return None
    url = (f"https://api.github.com/repos/{MEDIA_REPO}/contents/"
           f"music938-1/work/release-state.json?ref=main")
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": f"token {tok}", "User-Agent": "ax-release",
            "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(base64.b64decode(json.load(r)["content"]))
    except Exception as exc:  # noqa: BLE001 - offline must not stop a release
        print(f"[warn] could not read the live ledger ({exc}); using local only",
              file=sys.stderr)
        return None


def merge_ledger(state: dict) -> dict:
    """Fold the live ledger into the local one, keyed by (slug, kind, variant).

    A local record wins on ties because it carries the `at`/`video_id` the local
    run just wrote; the live ledger adds anything another sandbox released.
    """
    live = _live_ledger()
    if not live:
        return state
    key = lambda r: (r.get("slug"), r.get("kind"), r.get("variant", ""))
    seen = {key(r) for r in state.get("released", [])}
    added = 0
    for r in live.get("released", []):
        if key(r) not in seen:
            state.setdefault("released", []).append(r)
            seen.add(key(r))
            added += 1
    if added:
        print(f"[i] merged {added} release(s) from the live ledger on main",
              file=sys.stderr)
    for k, v in (live.get("playlists") or {}).items():
        state.setdefault("playlists", {}).setdefault(k, v)
    return state


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# The Data API quota resets at midnight Pacific, not midnight UTC. A day that
# starts at UTC midnight would overcount by 7 hours and refuse a legal upload.
QUOTA_TZ_OFFSET_HOURS = -7


def _quota_day(ts: datetime) -> str:
    return (ts.astimezone(timezone.utc)
            + timedelta(hours=QUOTA_TZ_OFFSET_HOURS)).strftime("%Y-%m-%d")


def uploads_today(state: dict) -> int:
    """Uploads already spent in the current Pacific quota day."""
    day = _quota_day(datetime.now(timezone.utc))
    used = 0
    for r in state.get("released", []):
        try:
            if _quota_day(datetime.fromisoformat(r["at"])) == day:
                used += 1
        except (KeyError, ValueError):
            continue
    return used


def affiliate_cards() -> list[dict]:
    """The product cards, read from the tracked work file (may be empty)."""
    if not AFF_PRODUCTS.exists():
        return []
    try:
        return json.loads(AFF_PRODUCTS.read_text(encoding="utf-8")).get("products", [])
    except ValueError:
        return []


def affiliate_file(card: dict) -> Path:
    """The rendered card clip. A fresh pod has no library/, so the path is
    returned even when absent and `fetch_media` pulls it from the release."""
    return AFF_DIR / f"short-aff-{card['id']}.mp4"


def affiliate_pending(state: dict | None = None) -> int:
    """Product cards still to publish. Zero once every card is live, so the
    reserve stops holding slots for work that is already done."""
    done = {(r.get("slug"), r.get("kind"))
            for r in (state or load_state()).get("released", [])}
    return sum(1 for c in affiliate_cards()
               if (c["id"], "affiliate") not in done)


def describe_affiliate(card: dict) -> tuple[str, str, list[str]]:
    """Title, description and tags for one product card on YouTube.

    Layout from the 2026-11-05 advisor panel (3/3, `consult-brief-affiliate-link-fold`):
    a URL in a Short's description — or a pinned comment — is **not tappable**,
    so the clickable route is the channel profile link. The first two lines, the
    only ones above "Show more", therefore carry the mandatory disclosure and a
    CTA pointing at the profile, with the tracked short URL kept as a copyable
    fallback and for attribution. The hook and bullets follow below the fold;
    the video already shows them on screen.
    """
    hookline = card.get("hookline") or card["title"]
    bullets = "\n".join(f"• {b}" for b in card.get("bullets", [])[:3])
    link = monetize.product_link(card.get("search", ""), "youtube")
    # Search-first packaging (2026-11-09). A Google Suggest pull showed
    # `ของน่าซื้อ` is a souvenir/gift term, not a headphone-buying term, so the
    # old tag reached nobody who was shopping. The title and the hashtags now
    # carry the card's real query (`card["search"]`), because on a zero-follower
    # channel search is the only free discovery path.
    ad = card.get("style") == "shopee-ad"
    title = f"{card['title']} | {'Shopee | ' if ad else ''}#Shorts"
    search = card.get("search", "หูฟังบลูทูธ")
    desc = (
        f"⚠️ {AFF_DISCLOSURE}\n"
        f"🛒 ดูสินค้า/สั่งซื้อ 👉 {link}\n"
        + ("🛒 Shopee โปรสินค้า — กดลิงก์ด้านล่าง\n" if ad else "")
        + "\n"
        f"🎬 {hookline}\n"
        f"{bullets}\n"
        f"🎵 เพลงจาก ห้องเพลงของเรา — ค่ายเพลง AI\n\n"
        f"#{search.replace(' ', '')} "
        + " ".join("#" + x.replace(" ", "") for x in card.get("hashtags", []))
        + " #Shopee #ห้องเพลงของเรา #Shorts"
    )
    tags = [search, *card.get("hashtags", []), "Shopee", "ห้องเพลงของเรา", "shorts"]
    return title[:100], desc[:4900], tags[:30]


def desc_hashtags(slug: str, short: bool = False) -> str:
    """The description's hashtag line: this song's genre, not every genre.

    The blanket `#เพลงป็อป #เพลงแดนซ์ #เพลงร็อก` tail told YouTube the channel
    had no genre at all (K, 2026-12-29). The brand tag leads, two generic music
    tags follow, and the song's own genre adds up to two more, so the line stays
    inside 3-6 tags (`metadata_guard.HASHTAG_RANGE`).
    """
    genre_tags = [t for t in genres.hashtags_for(slug) if t.startswith("#")]
    line = [HASHTAG] + HASHTAGS.split()[1:3] + genre_tags[:2]
    if short:
        line.append("#Shorts")
    return " ".join(dict.fromkeys(line))


def describe(slug: str, kind: str, variant: str = "") -> tuple[str, str, list[str]]:
    """Return (title, description, tags) for one release.

    `variant` distinguishes the hook cuts of one song, so three Shorts from the
    same song are three different uploads rather than a duplicate.

    Title shape is set from the competitor scan (2026-10-30, `work/competitors.json`):
    of 1,546 videos, the ones past 100k views averaged 47.9 characters and used
    `|` in only 8% of titles, while the sub-1k videos averaged 60.7 characters and
    used `|` in 38.9%. YouTube truncates past ~60 characters, so the tail is what
    gets cut first. The old titles appended `| ห้องเพลงของเรา` to every single
    release, which is the losing shape; the brand is already the channel name, so
    it is dropped from the Shorts and karaoke titles and the words are spent on
    searchable Thai instead.
    """
    h = parse_lyrics(slug)
    title_th = h.get("TITLE", slug)
    mood = h.get("MOOD", "calm")
    # A genre owns the tagline when the lyric declares one; a song without a
    # `# GENRE:` header keeps the mood tagline, so the first 20 are unchanged.
    tagline = genres.tagline_for(slug, mood, TAGLINE) or TAGLINE["calm"]
    extra_tags = genres.hashtags_for(slug)
    n = slug.split("-")[0]

    # The affiliate line sits near the top of the description, before YouTube's
    # "Show more" fold, so it is actually seen. See monetize.cta().
    CTA = monetize.cta("youtube")
    # The affiliate line belongs above the fold, and only once. It used to sit
    # in the footer, below the lyric block (char 702 of a song description), so
    # a viewer had to press "Show more" to find it — the 2026-11-03 zero-click
    # shape. K's 2026-12-29 "ลบลิงก์ซ้ำซ้อน" removed the duplicate from the CTA,
    # which left the deep copy alone; this keeps the one copy high, and `block`
    # is told not to repeat it.
    shopee_link = monetize.link("youtube")
    SHOPEE = (f"🛒 สนับสนุนช่องผ่าน Shopee (ลิงก์พันธมิตร) 👉 {shopee_link}"
              if shopee_link and kind in ("song", "karaoke", "compilation") else "")

    if kind == "short":
        # The 2026-11-05 advisor panel (3/3) on the growth stall: the old
        # "(ท่อนที่ N)" title made each upload read as "part N of 3" of the same
        # song, which gave a viewer no reason to watch *this* clip or follow.
        # The series label replaces it, and the sing-along prompt below gives the
        # comment box something answerable to ask for.
        hm = re.search(r"-h(\d+)-", variant)
        hk = int(hm.group(1)) if hm else 1
        # AX_TITLE_ARM=numbered swaps the hook prompt for the series label. The
        # title A/B (`ops/title_ab.py`) needs both shapes from the same renderer,
        # and a renderer that can only say one of them makes the test impossible.
        label = (f"ท่อนที่ {hk}" if os.environ.get("AX_TITLE_ARM") == "numbered"
                 else hook_title(hk))
        title = f"{title_th} | {label} #Shorts"
        angle = hook_angle(hk)
        full_line = SHORT_FULL_LINE if _long_form_live(slug) else SHORT_NO_FULL_LINE
        desc = (
            f"🎵 {title_th} — {hook_title(hk)}\n"
            f"{tagline}\n\n"
            f"{angle} 👇\n\n"
            f"{LABEL}\n"
            f"{CTA}\n"
            f"{full_line}\n\n"
            f"{desc_hashtags(slug, short=True)}"
        )
    elif kind == "karaoke":
        title = f"{title_th} (คาราโอเกะ) ร้องตามได้"
        desc = (
            f"🎤 {title_th} — เวอร์ชันคาราโอเกะ (ไม่มีเสียงร้อง)\n\n"
            f"ร้องตามได้เลย! {tagline}\n"
            f"{LABEL}\n"
            f"{CTA}\n\n"
            f"🎵 เพลงที่ {int(n)} ในชุดเพลงไทยของ ห้องเพลงของเรา\n"
            f"🎧 ฟังเวอร์ชันเต็ม (มีเสียงร้อง) ได้ในช่อง\n\n"
            f"{desc_hashtags(slug)}"
        )
    else:
        # A song with a real music video is labelled as one: the whole reason the
        # MV rail exists is that a viewer scrolls past a still cover, so the title
        # has to say there is something to watch. Everything else keeps the
        # search-shaped song title. The test is the MV file itself: `has_mv` also
        # answers "already out", which is not a claim about the picture.
        if mv_files(slug):
            title = mv_title(title_th, tagline, mood)
            mv_line = "🎬 มิวสิควีดีโอเต็มเพลง — ภาพเคลื่อนไหวตัดตามจังหวะเพลง\n"
        else:
            title = song_title(title_th, tagline, mood)
            mv_line = ""
        desc = (
            f"🎵 {title_th}\n\n"
            f"{tagline}\n"
            f"{mv_line}"
            f"{LABEL}\n"
            f"{CTA}\n"
            f"{SHOPEE}\n\n"
            f"เพลงที่ {int(n)} ในชุดเพลงไทยของ ห้องเพลงของเรา — เนื้อร้องและทำนองใหม่\n\n"
            f"🎧 ฟังเพลิน ฟังได้ทุกวัน\n\n"
            f"{desc_hashtags(slug)}"
        )
    # The lyric is the only large searchable body a song upload has, and search
    # was the one discovery surface still at 0%. Append it for the long-form song
    # and the karaoke cut (a sing-along is looked up by its lyric); a Short is too
    # small to carry a stanza block without burying the ask.
    if kind in ("song", "karaoke"):
        ly = lyric_block(slug)
        if ly:
            desc = f"{desc}\n\n📝 เนื้อเพลง\n\n{ly}"
    tags = ["เพลงไทย", "เพลงใหม่", "ศิลปินไทย", "ห้องเพลงของเรา", "เพลงเพราะ",
            "เพลงฟังสบาย", "ค่ายเพลง AI", "AI music", title_th, tagline,
            "thai music", "thai song"]
    tags += [t for t in extra_tags if t not in tags]
    # Every description carries the outbound links from channel/monetization.json.
    desc = desc.rstrip() + "\n" + monetize.block(kind, shopee=not SHOPEE)
    # The paid offer sits above the socials footer, on songs and compilations
    # only — a Short is too small to sell a commission in and it would push the
    # product link below the fold.
    if kind in ("song", "compilation"):
        desc = desc.rstrip() + monetize.commission_block()
    import metadata_guard  # noqa: PLC0415 - the floor lives beside the writer
    metadata_guard.assert_ok(title[:100], desc[:4900], kind)
    return title[:100], desc[:4900], tags[:30]


def playlist_for(kind: str) -> tuple[str, str]:
    """(title, description) of the playlist this kind of release belongs in."""
    if kind == "short":
        return ("ท่อนฮุก — เพลงไทยสั้น ๆ",
                "รวมท่อนฮุกของทุกเพลงในชุด ฟังสั้น ๆ ได้ใจความ\n\n"
                "ห้องเพลงของเรา · ค่ายเพลง AI")
    if kind == "karaoke":
        return ("คาราโอเกะ — ร้องตามได้ทุกเพลง",
                "รวมทุกเพลงในชุดเป็นเวอร์ชันคาราโอเกะ ไม่มีเสียงร้อง ร้องตามได้เลย\n\n"
                "ห้องเพลงของเรา · ค่ายเพลง AI")
    if kind == "affiliate":
        return ("รีวิว/ก่อนซื้อ — หูฟัง & ลำโพง (คลิปพร้อมลิงก์)",
                "รวมคลิปให้ความรู้ก่อนซื้อหูฟังและลำโพง พร้อมลิงก์พันธมิตร Shopee — "
                "ดูราคา/สั่งซื้อได้จากลิงก์ในคำอธิบาย\n\n"
                "ห้องเพลงของเรา · ค่ายเพลง AI")
    return ("เพลงไทย — รวมทุกเพลง",
            "รวมทุกเพลงไทยของ ห้องเพลงของเรา ป็อป แดนซ์ ร็อก เนื้อร้องและทำนองใหม่\n\n"
            "ห้องเพลงของเรา · ค่ายเพลง AI")


def playlist_id_by_title(ch: str, title: str) -> str | None:
    """The id of an existing playlist with this exact title, or None.

    A compilation is uploaded by `upload_compilation.py`, which never called
    `ensure_playlist` — so every long-form Volume went live outside
    "รวมเพลงยาว" and only a desktop-only batch (`fill_playlists.py`) could put it
    back. That batch last ran before Vol.26, so the watch-hour engine's own
    chain (autoplay next volume) was broken for three volumes (2026-12-28).
    Lookup is by title so this reuses the playlist the channel already has
    instead of creating a second one.
    """
    sys.path.insert(0, str(OPS))
    import urllib.parse  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415
    import yt_auth  # noqa: PLC0415

    tok = yt_auth.access_token(ch)
    q = urllib.parse.urlencode({"part": "snippet", "mine": "true", "maxResults": 50})
    req = urllib.request.Request(
        f"https://www.googleapis.com/youtube/v3/playlists?{q}",
        headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            items = json.loads(r.read()).get("items", [])
    except Exception as exc:  # noqa: BLE001 - a lookup miss must not lose the upload
        print(f"playlist lookup failed: {exc}", file=sys.stderr)
        return None
    for it in items:
        if (it.get("snippet") or {}).get("title", "").strip() == title.strip():
            return it["id"]
    return None


def add_to_named_playlist(video_id: str, title: str, ch: str) -> bool:
    """Put a video in the playlist with this title, creating it only if absent."""
    pid = playlist_id_by_title(ch, title)
    if not pid:
        return False
    return add_to_playlist(pid, video_id, ch)


def ensure_playlist(state: dict, kind: str, ch: str) -> str | None:
    """Create the playlist once and remember its id in the state file."""
    title, desc = playlist_for(kind)
    key = f"{ch}:{kind}"
    if state.get("playlists", {}).get(key):
        return state["playlists"][key]

    sys.path.insert(0, str(OPS))
    import yt_auth  # noqa: E402
    import urllib.request  # noqa: E402
    import urllib.error  # noqa: E402
    tok = yt_auth.access_token(ch)
    body = json.dumps({
        "snippet": {"title": title[:150], "description": desc[:5000],
                    "defaultLanguage": "th"},
        "status": {"privacyStatus": "public"},
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
        data=body, method="POST",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            pid = json.loads(r.read())["id"]
    except urllib.error.HTTPError as e:
        print(f"playlist create failed: HTTP {e.code} {e.read()[:200]}", file=sys.stderr)
        return None
    state.setdefault("playlists", {})[key] = pid
    print(f"created playlist {pid}: {title}")
    return pid


def add_to_playlist(playlist_id: str, video_id: str, ch: str) -> bool:
    sys.path.insert(0, str(OPS))
    import yt_auth  # noqa: E402
    import time  # noqa: E402
    import urllib.request  # noqa: E402
    import urllib.error  # noqa: E402
    tok = yt_auth.access_token(ch)
    body = json.dumps({
        "snippet": {"playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id}},
    }).encode("utf-8")
    # A 409 SERVICE_UNAVAILABLE / 5xx here is transient — the video is already
    # uploaded, so losing the playlist row costs a discovery slot on a video that
    # is otherwise live. Retry those; a real 403 (quota) still returns at once so
    # the caller's reservation logic is not stalled.
    for attempt in range(3):
        req = urllib.request.Request(
            "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
            data=body, method="POST",
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                r.read()
            return True
        except urllib.error.HTTPError as e:
            detail = e.read()[:200]
            transient = e.code in (409, 500, 502, 503, 504)
            print(f"playlist insert failed: HTTP {e.code} {detail}", file=sys.stderr)
            if not transient or attempt == 2:
                return False
            time.sleep(2 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001 - a socket blip must not lose the row
            print(f"playlist insert error: {exc}", file=sys.stderr)
            if attempt == 2:
                return False
            time.sleep(2 * (attempt + 1))
    return False


def pinned_songs() -> list[str]:
    """Songs K asked to publish next, in order (work/release-priority.json).

    A normal release is a rotation: one chorus per song per round, so a new song
    waits behind the whole catalogue. When K hands over one finished song and
    says "post it now", that rotation would delay it days. The pin moves the
    named song's items to the front of the *pending* queue only — it reorders,
    it does not add or skip anything, so the cadence and the ledger are
    untouched and the file can be emptied once the song is live.
    """
    try:
        data = json.loads(PRIORITY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    songs = data.get("songs", data) if isinstance(data, dict) else data
    return [s for s in songs if isinstance(s, str)]


def _pin_front(todo: list[dict], pins: list[str]) -> list[dict]:
    """Move the pinned songs' items to the front of the pending queue.

    The rotation interleaves one Short per song per round, so a brand-new song
    waits behind the whole catalogue; K's "post it now" needs it ahead of that.
    The pin promotes the song's main release and its first Short, and leaves its
    remaining Shorts in their rotation slots — promoting all of them would put
    three takes of one song back to back, which the 2026-11-05 panel called a
    repost. It only reorders; nothing is added or skipped.
    """
    if not pins:
        return todo
    rank = {s: i for i, s in enumerate(pins)}
    front: list[dict] = []
    rest: list[dict] = []
    took_short: set[str] = set()
    for it in todo:
        s = it["slug"]
        if s in rank:
            if it["kind"] == "short" and s in took_short:
                rest.append(it)
                continue
            if it["kind"] == "short":
                took_short.add(s)
            front.append(it)
        else:
            rest.append(it)
    front.sort(key=lambda it: (rank[it["slug"]], 0 if it["kind"] == "song" else 1))
    return front + rest


def plan(days: int, shorts: bool = False, spread: float = 0,
         kind: str | None = None, slug: str | None = None,
         ch: str | None = None) -> list[dict]:
    """Pair each built song with its karaoke into a dated release list.

    Shorts are discovery, not catalogue: a zero-subscriber channel gets no
    long-form impressions (ห้องเพลงของเรา's own numbers: 382 of 449 lifetime views
    came from Shorts, ~33 from long-form). They are planned first, so the
    audience exists before the watch-hour videos need one.

    `ch` names the channel to plan against: with it, an item whose song the
    channel already carries is not offered. Without it the plan is the pure
    ledger view, which is what the tests pin.
    """
    state = merge_ledger(load_state())
    done = {(r["slug"], r["kind"], r.get("variant", "")) for r in state["released"]}
    items: list[dict] = []
    # Product cards lead the queue. Every Short on the channel so far is a song,
    # and a song gives nobody a reason to buy, so the affiliate funnel had no
    # content of its own. One card per product goes out first, before the song
    # Shorts, so the purchase-intent clips are not buried behind the catalogue.
    for card in affiliate_cards():
        variant = f"short-aff-{card['id']}"
        if (card["id"], "affiliate", variant) in done:
            continue
        items.append({"slug": card["id"], "kind": "affiliate",
                      "video": affiliate_file(card), "variant": variant,
                      "card": card})
    # Build one group per song: its Shorts, then its long-form release. The
    # groups are then interleaved round-robin, so consecutive uploads are
    # *different* songs. The 2026-11-05 advisor panel (3/3) on the growth stall:
    # three numbered parts of one song back to back read as one clip reposted
    # and gave a viewer no reason to follow. With 10 songs pending, a round of
    # h1 is ten distinct songs on ten days, not one song three times a day.
    groups: list[list[dict]] = []
    # `song`, not `slug`: the function also takes a `slug` argument to select one
    # song, and a loop variable of the same name clobbered it, so --slug silently
    # filtered on the last song in the list and matched nothing.
    for song in all_slugs():
        if not has_song(song):
            continue
        if is_retired(song):
            # A rebuilt song is the rejected engine; it must not be uploaded.
            print(f"skip {song}: rebuilt by the retired Piper engine "
                  f"(see scripts/provenance.py)", file=sys.stderr)
            continue
        if is_bed(song):
            # An offline bed is a real-instrument instrumental, not a song. The
            # produce lane labels it `synth-bed` and it exists as raw material for
            # clips; releasing it would put an instrumental on the channel under a
            # song title — the "bed shipped as a song" bug K caught (2026-11-07).
            print(f"skip {song}: offline bed, not a sung song "
                  f"(see scripts/provenance.py)", file=sys.stderr)
            continue
        group = [{"slug": song, "kind": "short", "video": v, "variant": v.stem}
                 for v in short_files(song, "song")]
        # The main release only. The sing-along (karaoke) variant is retired
        # (K, 2026-11-03): its lyric sweep was estimated, not measured, and
        # drifted off the sung line, so it was ordered dropped. Already-live
        # karaoke videos stay up; nothing new is planned.
        # A real music video is the long-form release when one exists — it is
        # what makes a viewer stop scrolling (K, 2026-11-13). The lyric render
        # (`karaoke/song-<slug>.mp4`) is the fallback for songs that have none.
        if not shorts:
            mv = mv_files(song)
            if mv:
                group.append({"slug": song, "kind": "song",
                              "video": mv[0], "variant": ""})
            elif has_video(song, "song"):
                group.append({"slug": song, "kind": "song",
                              "video": KARAOKE / f"song-{song}.mp4", "variant": ""})
        if group:
            groups.append(group)
    depth = max((len(g) for g in groups), default=0)
    for i in range(depth):
        for group in groups:
            if i < len(group):
                items.append(group[i])
    todo = [i for i in items if (i["slug"], i["kind"], i.get("variant", "")) not in done]
    if ch:
        # The ledger is not the only record of what the channel has. The MV rail
        # posts its own renders, and the bank/clip lanes publish song clips, so a
        # song can be live with no row here. Planning it anyway spends the run on
        # a download the upload gate then refuses — on 2026-12-18 the batch pulled
        # the 579 MB MV for song 81, which the MV rail had already posted on 12-17,
        # and the whole run ended red with nothing shipped. Ask the channel
        # itself, through the same cached read `yt_no_repeat` uses.
        try:
            sys.path.insert(0, str(OPS))
            import yt_no_repeat  # noqa: PLC0415
            live = {yt_no_repeat.song_key(r["title"])
                    for r in yt_no_repeat.uploads(ch)}
        except Exception as exc:  # noqa: BLE001 — an unreadable channel is not fatal
            print(f"channel list unavailable ({type(exc).__name__}); planning "
                  f"from the ledger only", file=sys.stderr)
            live = set()
        if live:
            before = len(todo)
            todo = [i for i in todo if i["kind"] == "affiliate"
                    or yt_no_repeat.song_key(
                        parse_lyrics(i["slug"]).get("TITLE", i["slug"])) not in live]
            if len(todo) < before:
                print(f"plan: {before - len(todo)} item(s) are already on {ch} "
                      f"— not offered", file=sys.stderr)
    if kind:
        # The queue interleaves affiliate cards and Shorts, so without this the
        # long-form clip is several uploads deep. Filtering keeps the cadence
        # intact and just chooses which pending item goes next.
        todo = [i for i in todo if i["kind"] == kind]
    if slug:
        todo = [i for i in todo if i["slug"] == slug]
    # A pin is live while the song still has anything pending — its long-form
    # release *or* a Short. Once every item is uploaded the pin is inert, so the
    # file cannot lead the queue forever. A Short-only song (no lyrics render
    # yet) is exactly the case K pins most often: the Short is all there is.
    pending_songs = {i["slug"] for i in todo}
    todo = _pin_front(todo, [s for s in pinned_songs() if s in pending_songs])
    start = datetime.now(timezone.utc)
    for i, item in enumerate(todo):
        if spread:
            # A 24h spread: consecutive items go out `spread` hours apart, so the
            # channel is active around the clock instead of bursting then going
            # quiet. YouTube publishes each on its own publishAt.
            item["when"] = start + timedelta(hours=i * spread)
            item["schedule"] = item["when"].strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            item["when"] = start + timedelta(days=i // UPLOADS_PER_DAY)
    return todo[: days * UPLOADS_PER_DAY] if days else todo


def progress(path: str | None, line: str) -> None:
    """Append one progress line, so an unattended run can report where it is."""
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {line}\n")
    except OSError:
        pass


def _gh_headers(accept: str = "application/vnd.github+json") -> dict:
    tok = os.environ.get("AX_GH_TOKEN") or ""
    if not tok:
        f = Path(os.environ.get("AX_GH_TOKEN_FILE", "/workspace/ax-tools/ar-identity/gh-token"))
        if f.exists():
            tok = f.read_text().strip()
    h = {"User-Agent": "ax-release", "Accept": accept}
    if tok:
        h["Authorization"] = f"token {tok}"
    return h


def _poster_ok(path) -> bool:
    """True when `path` passes ops/thumb_standard.py; unmeasurable counts as ok."""
    if str(OPS) not in sys.path:
        sys.path.insert(0, str(OPS))
    try:
        import thumb_standard  # noqa: PLC0415 - the floor lives in ops
        return all(ok for _name, ok, _detail in thumb_standard.check(str(path)))
    except Exception:  # noqa: BLE001 - a measurement error must not block a release
        return True


def _media_assets() -> dict:
    """Name -> (download URL, size, asset id) for the media release.

    Fetched once per process. The asset id is kept because the release's
    `browser_download_url` 302-redirects to a separate CDN host that returns
    transient 504s under load — that is what killed the 2026-11-08 batch. The
    API's own `releases/assets/<id>` endpoint streams the same bytes with no
    redirect and measured ~35x faster (0.3s vs 10.9s), so `fetch_media`
    prefers it and keeps the browser URL as a fallback.
    """
    global _ASSET_CACHE
    if _ASSET_CACHE is not None:
        return _ASSET_CACHE
    import urllib.request
    hdrs = _gh_headers()
    listing = f"https://api.github.com/repos/{MEDIA_REPO}/releases?per_page=100"
    with urllib.request.urlopen(urllib.request.Request(listing, headers=hdrs), timeout=60) as r:
        by_tag = {rel["tag_name"]: rel["id"] for rel in json.load(r)}
    listings: list[tuple[str, list[dict]]] = []
    for tag in media_store.discover(list(by_tag)):
        rid = by_tag[tag]
        rows: list[dict] = []
        page = 1
        while True:
            url = f"https://api.github.com/repos/{MEDIA_REPO}/releases/{rid}/assets?per_page=100&page={page}"
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=60) as r:
                rows.extend(json.load(r))
            if len(rows) < page * 100:
                break
            page += 1
        listings.append((tag, rows))
    out = {name: (rec["browser_download_url"], rec["size"], rec["id"])
           for name, rec in media_store.merge(listings).items()}
    _ASSET_CACHE = out
    return out


def fetch_media(path: Path) -> Path:
    """Download one media file from the release if it is not on disk yet.

    The API asset endpoint is tried first, then the browser URL, and each is
    retried. A transient 504 from the media CDN used to escape as a traceback
    and abort the whole daily batch — the 2026-11-08 run uploaded nothing for
    exactly that reason. After the retries the file is left missing, which
    `release_one` turns into a clean rc 2 that the batch loop skips.
    """
    if path is None or path.exists():
        return path
    import time
    import urllib.request
    info = _media_assets().get(path.name)
    if not info:
        return path
    browser_url, size, asset_id = info
    api_url = (f"https://api.github.com/repos/{MEDIA_REPO}/releases/assets/{asset_id}")
    path.parent.mkdir(parents=True, exist_ok=True)
    attempts = [(api_url, _gh_headers("application/octet-stream")),
                (browser_url, {"User-Agent": "ax-release"})]
    last: Exception | None = None
    for attempt in range(3):
        url, hdrs = attempts[min(attempt, len(attempts) - 1)]
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    url, headers=hdrs), timeout=300) as r:
                data = r.read()
            path.write_bytes(data)
            print(f"  fetched {path.name} ({size / 1e6:.1f} MB)")
            return path
        except Exception as exc:  # noqa: BLE001 - a CDN blip must not abort the batch
            last = exc
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
    print(f"  could not fetch {path.name} after 3 tries ({last}); skipping",
          file=sys.stderr)
    return path


def release_one(item: dict, args) -> int:
    """Upload one planned item, schedule it if asked, and record it."""
    slug, kind = item["slug"], item["kind"]
    state = load_state()
    used = uploads_today(state)
    if used >= UPLOADS_PER_DAY:
        print(f"today's uploads are done: {used}/{UPLOADS_PER_DAY} already "
              f"made this Pacific day. This is the {UPLOADS_PER_DAY}/day cadence, "
              f"not a quota wall — videos.insert has its own 100/day bucket. Try "
              f"after 09:00 UTC.",
              file=sys.stderr)
        return 3
    if kind == "affiliate":
        title, desc, tags = describe_affiliate(item["card"])
    else:
        title, desc, tags = describe(slug, kind, item.get("variant", ""))
    video = item["video"]
    if not video or not video.exists():
        video = fetch_media(video)
    if not video or not video.exists():
        print(f"missing {kind} video for {slug}; render it with "
              f"make_karaoke.py {slug} --mix {kind}", file=sys.stderr)
        return 2

    desc_file = ROOT / "work" / f"release-{slug}-{kind}.txt"
    tags_file = ROOT / "work" / f"release-{slug}-{kind}.tags"
    desc_file.write_text(desc, encoding="utf-8")
    tags_file.write_text(",".join(tags), encoding="utf-8")
    # A 16:9 thumbnail, not the square cover: YouTube renders at 16:9 and would
    # pillarbox the cover. A Short's own frame is 9:16 and is used as-is, since
    # Shorts thumbnails are vertical.
    release_names = _release_asset_names()
    thumb = ROOT / "library" / "thumbs" / f"thumb-{kind}-{slug}.png"
    if item.get("variant"):
        vt = ROOT / "library" / "thumbs" / f"thumb-{item['variant']}.png"
        # The variant thumb may exist only on the release (a fresh pod has an
        # empty library/), so check the release list too before falling back to
        # the square cover, which is the wrong shape for a Short.
        if vt.exists() or vt.name in release_names:
            thumb = vt
    jpg = thumb.with_suffix(".jpg")
    if jpg.exists() and (not thumb.exists() or thumb.stat().st_size > 2_000_000):
        thumb = jpg
    if not thumb.exists():
        jpg = thumb.with_suffix(".jpg")
        if jpg.exists():
            thumb = jpg
    if not thumb.exists():
        thumb = fetch_media(thumb)
    if not thumb.exists():
        thumb = COVERS / f"cover-{slug}.jpg"
        if not thumb.exists():
            thumb = fetch_media(thumb)

    # `yt_publish` refuses a poster below the floor, but by then the whole batch
    # has set up and the earlier uploads are already on the channel. Measure the
    # fallback here and name the file that fixes it.
    if thumb.exists() and not _poster_ok(thumb):
        print(f"{kind} {slug}: no poster meets the thumbnail floor "
              f"({thumb.name}); commit library/thumbs/thumb-{kind}-{slug}.jpg "
              f"or rebuild the cover with covers.settle_poster", file=sys.stderr)
        return 2

    cmd = [sys.executable, str(OPS / "yt_publish.py"), "--ch", args.ch,
           "--video", str(video), "--title", title,
           "--desc-file", str(desc_file), "--tags-file", str(tags_file),
           "--category", "22" if kind == "affiliate" else "10",
           "--privacy", "public" if args.public else "private"]
    # A product card is not a song: its slug is a card id, so the genre gate
    # must receive the explicit non-song declaration instead of a lyric lookup.
    if kind == "affiliate":
        cmd += ["--not-a-song", "affiliate product card"]
    else:
        cmd += ["--song", slug]
    # A scheduled publish is how the channel stays active around the clock:
    # YouTube flips it to public at the given time without anything running here.
    when = args.schedule_at or item.get("schedule")
    if when:
        cmd += ["--schedule", when]
    if thumb.exists():
        cmd += ["--thumb", str(thumb)]
    print(" ".join(cmd))
    if args.dry_run:
        return 0

    import subprocess
    proc = subprocess.run(cmd, text=True, capture_output=True)
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode == 6 or "ALREADY_PUBLISHED" in proc.stdout:
        # The channel already has this song. Record it as done — otherwise the
        # plan offers it again every day — and let the caller move on to the
        # next item instead of ending the batch.
        # The reason is kept: `skipped` alone is trusted by the planner and by
        # the board, and on 2026-12-31 a no-repeat false positive ("song already
        # on ch3: <id> ... song 97") was recorded as a plain skip for song 98,
        # which was then never uploaded and never counted as missing. Naming the
        # reason makes that one grep instead of a channel read.
        reason = next((ln.strip() for ln in (proc.stderr or "").splitlines()
                       if ln.strip()), "")
        state = load_state()
        state["released"].append({
            "slug": slug, "kind": kind, "variant": item.get("variant", ""),
            "video_id": None,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "public": False, "thumb_ok": None, "playlist_ok": None,
            "skipped": "already-on-channel",
            "skip_reason": reason[:200],
        })
        save_state(state)
        return 6
    if proc.returncode != 0:
        # A channel-level cap, distinct from the API's 100/day insert bucket:
        # YouTube throttles how many videos an account may upload in a day and
        # returns `uploadLimitExceeded`. This is a real failure, not a spent
        # cadence. The daily batch is deliberately small (UPLOADS_PER_DAY) and
        # every other uploader to this channel is a once-a-week job, so a batch
        # that cannot upload means the account's own cap is below the cadence —
        # a signal the rail must surface, not swallow. Treating it as "day done"
        # (rc 3, green) is how the channel shipped 0 videos on 2026-11-13 and
        # 2026-11-15 while every run reported success. Return a distinct code
        # (4) so `daily_release.py` can fail the workflow and alert.
        if "uploadLimitExceeded" in proc.stdout or "uploadLimitExceeded" in proc.stderr:
            print("UPLOAD_LIMIT_EXCEEDED: YouTube refused the upload "
                  "(account daily cap), not a spent cadence", file=sys.stderr)
            return 4
        return proc.returncode
    m = re.search(r"video id (\S+)", proc.stdout)
    vid = m.group(1) if m else None
    # videos.insert has its own 100/day bucket, but thumbnails.set draws on the
    # shared 10,000-unit pool. On a spent day the video uploads (HTTP 200) and the
    # thumbnail returns 403, so the video goes live with YouTube's auto frame and
    # nothing retried it — a silent quality loss on every late-in-the-day upload.
    # Record the outcome so `fix_thumbnails.py` can repair it once quota is fresh.
    tm = re.search(r"thumbnail HTTP (\d+)", proc.stdout)
    thumb_ok = (tm.group(1) == "200") if tm else None
    if thumb_ok is not None:
        # Price the call whether it worked or not: a 403 still burned nothing,
        # but the ledger must reflect the *attempt* so the next worker's
        # pre-flight sees the pool as the API does.
        yt_quota.record("thumbnails.set")
    state = load_state()
    # A new release belongs in the right playlist, or the channel looks like a
    # pile of loose videos rather than a catalogue. Created lazily on first use.
    # playlistItems.insert draws on the same 10,000-unit pool as thumbnails.set,
    # so it fails for the same reason and is repaired by the same script.
    playlist_ok = None
    if vid:
        pid = ensure_playlist(state, kind, args.ch)
        playlist_ok = bool(pid) and add_to_playlist(pid, vid, args.ch)
        yt_quota.record("playlistItems.insert")
    state["released"].append({
        "slug": slug, "kind": kind, "variant": item.get("variant", ""),
        "video_id": vid,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "public": bool(args.public),
        "thumb_ok": thumb_ok,
        "playlist_ok": playlist_ok,
    })
    save_state(state)
    print(f"recorded in {STATE.relative_to(ROOT)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", action="store_true", help="show the schedule, send nothing")
    ap.add_argument("--days", type=int, default=0, help="limit the plan to N days")
    ap.add_argument("--next", action="store_true", help="release the first item in the plan")
    ap.add_argument("--count", type=int, default=1,
                    help="release this many items in one run (each scheduled in turn)")
    ap.add_argument("--shorts", action="store_true",
                    help="plan Shorts only (the discovery-first queue)")
    ap.add_argument("--kind", choices=("song", "short", "affiliate"),
                    help="release only this kind (e.g. the long-form song clips)")
    ap.add_argument("--slug", help="release only this song (one specific upload)")
    ap.add_argument("--ch", default="ch3")
    ap.add_argument("--public", action="store_true",
                    help="publish publicly; without it the upload stays private for K")
    ap.add_argument("--schedule-at", help="ISO8601 UTC to publish, e.g. 2026-10-31T15:00:00Z")
    ap.add_argument("--spread", type=float, default=0,
                    help="hours between the items of one batch (a 24h activity spread)")
    ap.add_argument("--progress-file",
                    help="append one line per action, so an unattended run can report progress")
    ap.add_argument("--quota-ok", action="store_true",
                    help="skip the shared-pool pre-flight (manual override; the "
                         "upload may then go live without its thumbnail)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    todo = plan(args.days, shorts=args.shorts, spread=args.spread, kind=args.kind,
                slug=args.slug, ch=args.ch)
    progress(args.progress_file, f"plan: {len(todo)} pending")
    if args.plan or not args.next:
        if not todo:
            print("nothing to release yet — no built songs found")
            print("(generation is window-gated; see scripts/watch.sh)")
            return 0
        print(f"{len(todo)} releases pending, {UPLOADS_PER_DAY}/day "
              f"(cadence choice; videos.insert bucket is 100/day):\n")
        for item in todo[:24]:
            kind = {"karaoke": "KARAOKE", "short": "SHORT  ",
                    "affiliate": "AFF    "}.get(item["kind"], "SONG   ")
            print(f"  {item['when']:%Y-%m-%d %H:%M}  {kind}  {item['slug']}")
        if len(todo) > 24:
            print(f"  ... and {len(todo) - 24} more")
        return 0

    # A batch is what keeps the channel active around the clock: each item is
    # scheduled `spread` hours after the previous, so the uploads cover the day
    # instead of landing together. Without --spread they all go out now.
    #
    # The live channel description is part of the brand, so a rename leaves it
    # stale. Apply it here — idempotent, and it skips the PUT when the live text
    # already matches — so the daily rail heals it without a workflow-file change.
    # Never fatal: a description that cannot be written must not stop the uploads.
    if args.ch == "ch3" and not args.dry_run:
        try:
            import update_channel_branding
            update_channel_branding.apply()
        except Exception as e:  # noqa: BLE001
            print(f"channel description update skipped: {type(e).__name__}: {e}",
                  file=sys.stderr)

    # Reserve the shared pool BEFORE the first upload. `videos.insert` has its own
    # bucket, so an upload always succeeds — which is exactly the trap: on a spent
    # pool the video goes live with no thumbnail and no playlist row. Refusing to
    # start is the only outcome that does not leave a half-finished video behind.
    batch = todo[: args.count]
    need = len(batch) * yt_quota.UNITS_PER_RELEASE
    if not args.quota_ok and not yt_quota.reserve(
            need, purpose=f"release {len(batch)} item(s)", commit_it=not args.dry_run):
        left = yt_quota.remaining()
        print(f"shared quota pool too low: need {need} units for {len(batch)} "
              f"release(s), {left} left today. Holding the batch until the pool "
              f"resets at midnight Pacific — a video that cannot get its "
              f"thumbnail is a video nobody clicks.", file=sys.stderr)
        return 3

    rc = 0
    uploaded = 0
    for i, item in enumerate(batch):
        if i:
            print(f"--- release {i + 1}/{args.count} ---")
        progress(args.progress_file,
                 f"release {i + 1}/{args.count} {item['kind']} {item['slug']}")
        rc = release_one(item, args)
        progress(args.progress_file, f"  -> rc {rc}")
        # rc 2 is one item whose media could not be fetched — a missing asset,
        # not a spent day. Skip it and try the next, or one bad thumbnail ends
        # the whole batch (the 2026-11-08 run uploaded nothing for exactly this
        # reason). rc 3 means the day's slots are gone, so the batch is over.
        if rc == 2:
            print(f"skipping {item['kind']} {item['slug']} (no media); "
                  f"continuing the batch", file=sys.stderr)
            rc = 0
            continue
        # rc 6 is a song the channel already has: the no-repeat guard did its
        # job, the item is recorded as done, and the rest of the batch still
        # ships. Breaking here is what left 25-thai-5bcb50c5's neighbour
        # unuploaded and the rail red every day.
        if rc == 6:
            print(f"skipping {item['kind']} {item['slug']} (already on the "
                  f"channel); continuing the batch", file=sys.stderr)
            rc = 0
            continue
        # rc 4 is the account's own daily upload cap. If something already
        # uploaded this run, the cap is simply reached — the same "day done" as
        # rc 3, and the workflow stays green. If NOTHING uploaded, the cap is
        # below our cadence: a real failure the rail must surface, so keep rc 4.
        if rc == 4:
            rc = 3 if uploaded else 4
            break
        if rc != 0:
            break
        uploaded += 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
