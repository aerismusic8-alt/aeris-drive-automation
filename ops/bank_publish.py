#!/usr/bin/env python3
"""Ship a rendered bank clip to every channel that is ready for it.

A bank clip is a song plus stills (see `clip_lane.py`). This is its publishing
half, and it is deliberately the *only* way a bank clip reaches an audience, so
the QC gate cannot be bypassed by picking a different script.

The order is fixed and it matters:

1. `genre_verdict` — the song must be in a publishable genre.
2. `clip_standard.assert_ok` — the technical floor (loudness, codec, motion).
3. `thumb_standard.assert_ok` — the thumbnail floor.
4. Upload.

Steps 2-4 are re-checked inside the uploaders themselves, so running this twice
is not what keeps the gate honest; the gate lives on the upload path.

Channels that have no credentials are reported as `skipped`, never as done. A
missing TikTok token must not read as "posted".
"""
from __future__ import annotations

import argparse
import re
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))
sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))

BANK = ROOT / "music938-1" / "library" / "bank"
STATE = ROOT / "music938-1" / "work" / "bank-publish-state.json"
VOLUMES = ROOT / "music938-1" / "work" / "volume-series-state.json"


def _branding():
    import branding  # noqa: PLC0415  (music938-1/scripts)

    return branding


SONG_SLUGS = None


def _song_slug(clip: Path) -> str | None:
    """The song slug inside a bank file name, e.g. `19-lom-nao-...`.

    Longest match wins, because one slug can be a prefix of another. Matching the
    song library beats splitting the file name: the slug maps to a real Thai
    title and a calibrated set of tags, while a split only yields transliteration.
    """
    import release  # noqa: PLC0415

    global SONG_SLUGS
    if SONG_SLUGS is None:
        SONG_SLUGS = sorted(release.all_slugs(), key=len, reverse=True)
    body = clip.stem[5:] if clip.stem.startswith("bank-") else clip.stem
    # The file name puts the kind before the number ("song-19-...", "karaoke-06-...")
    # while the slug leads with it ("19-...", "06-..."), so compare on the song
    # words with the number moved to the front.
    for slug in SONG_SLUGS:
        number, _, words = slug.partition("-")
        if not words:
            continue
        for kind in ("song", "karaoke", "music", "short", "mv"):
            if body.startswith(f"{kind}-{number}-{words}"):
                return slug
        if body.startswith(slug):
            return slug
    return None


def clip_title(clip: Path, kind: str = "short") -> str:
    import release  # noqa: PLC0415

    slug = _song_slug(clip)
    if slug:
        return release.describe(slug, kind)[0]
    return clip.stem.replace("-", " ").title()


CHORUS_LEDGER = Path(__file__).resolve().parent.parent / "music938-1" / "work" / "published-choruses.json"


def _write_flat_json(path: Path, obj, *, sort_keys: bool = False) -> None:
    """Write the one-space-per-line shape the existing ledgers already use.

    `json.dumps(indent=1)` deepens nested lines, which rewrites the whole file
    on every post. Keeping one leading space at every depth keeps the diff to the
    row that actually changed.
    """
    lines = json.dumps(obj, ensure_ascii=False, indent=1,
                       sort_keys=sort_keys).splitlines()
    if len(lines) > 2:
        lines = [lines[0]] + [" " + line.lstrip() for line in lines[1:-1]] + [lines[-1]]
    path.write_text("\n".join(lines), encoding="utf-8")


def chorus_key(clip: Path) -> str | None:
    """`<slug>#h<n>` — the identity of the audio inside a clip.

    A re-render of the same chorus with a new picture is a new file name but the
    same audio, so the file-name ledger cannot see it. Eight (song, chorus) pairs
    were published twice or three times that way before this existed.
    """
    slug = _song_slug(clip)
    if not slug:
        return None
    m = re.search(r"-h(\d+)-", clip.name)
    return f"{slug}#h{int(m.group(1)) if m else 1}"


def load_choruses(path: Path | None = None) -> dict:
    p = path or CHORUS_LEDGER
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def chorus_channels(hit: dict) -> list[str]:
    """Which channels a ledger entry has already been posted to.

    An entry written before the channel was recorded is read from its `first`
    text ("... on youtube"); an entry with no readable channel is treated as
    posted everywhere, because refusing a post is recoverable and a duplicate is
    not.
    """
    if isinstance(hit.get("channels"), list):
        return [c for c in hit["channels"] if isinstance(c, str)]
    first = str(hit.get("first", ""))
    for ch in ("youtube", "facebook", "tiktok"):
        if f" on {ch}" in first:
            return [ch]
    return ["youtube", "facebook", "tiktok"]


def chorus_blocked(clip: Path, ledger: dict, channel: str | None = None) -> str:
    """Why this clip may not be published again, or "" when it may.

    `channel` scopes the question: one chorus reaches several audiences, so a
    YouTube post must not stop the Facebook one. Without a channel the question
    is "has this chorus been used at all", which is what a planner asks.
    """
    key = chorus_key(clip)
    if not key:
        return ""
    hit = ledger.get(key)
    if not hit:
        return ""
    used = chorus_channels(hit)
    if channel and channel not in used:
        return ""
    where = ", ".join(used)
    return (f"{key} is already on {where} ({hit.get('first', '?')}); "
            f"a second upload of the same chorus is a repeat")


def clip_tags(clip: Path, kind: str = "short") -> list[str]:
    import release  # noqa: PLC0415

    slug = _song_slug(clip)
    return release.describe(slug, kind)[2] if slug else []


def long_form_line(state: Path | None = None) -> str:
    """A pointer from a clip to the newest long-form volume, or "".

    Clips and the volume series were publishing into separate worlds: a viewer
    who liked a 58-second clip had no route to the hour of music behind it. Only
    YouTube descriptions can carry a clickable link, so the line is added there
    and nowhere else.
    """
    path = state or VOLUMES
    try:
        s = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    vols = s.get("volumes") or {}
    if not vols:
        return ""
    n = max(vols, key=lambda k: int(k))
    vid = (vols[n] or {}).get("video_id")
    if not vid:
        return ""
    return f"🎧 ฟังเวอร์ชันยาวทั้งชุด — Vol.{n}: https://youtu.be/{vid}"


def build_caption(clip: Path, kind: str = "short", long_form: str = "") -> str:
    """Description for every channel: the calibrated text plus the follow ask.

    K's metric is followers, so the ask closes every post — a view without a
    follow is the failure case.
    """
    import release  # noqa: PLC0415

    b = _branding()
    slug = _song_slug(clip)
    body = release.describe(slug, kind)[1] if slug else b.DESCRIPTION
    return "\n".join([
        body,
        "",
        f"{b.FOLLOW_ASK} — {b.FOLLOW_PROMISE}",
        b.CHANNEL_URL,
        *(["", long_form] if long_form else []),
        "",
        b.HASHTAGS,
        "",
        b.LABEL,
    ])


def make_thumb(clip: Path, out: Path) -> Path:
    """A 1280x720 cover from a frame of the clip itself.

    Picking a frame from the clip guarantees the thumbnail matches the video,
    and it avoids a second image source that could drift from what was reviewed.
    """
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-ss", "1.5", "-i", str(clip), "-frames:v", "1",
         "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
         str(out)],
        check=True)
    return out


def youtube(clip: Path, *, when: str | None, privacy: str | None,
            kind: str = "short") -> dict:
    """Upload through `yt_publish`, which enforces both gates itself."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        thumb = make_thumb(clip, td / "thumb.jpg")
        desc = td / "desc.txt"
        desc.write_text(build_caption(clip, kind, long_form_line()),
                        encoding="utf-8")
        tags = td / "tags.txt"
        tags.write_text(",".join(clip_tags(clip, kind)), encoding="utf-8")
        cmd = [sys.executable, str(ROOT / "ops" / "yt_publish.py"),
               "--ch", "ch3", "--video", str(clip), "--thumb", str(thumb),
               "--title", clip_title(clip, kind), "--desc-file", str(desc),
               "--tags-file", str(tags), "--category", "10"]  # 10 = Music
        if when:
            cmd += ["--schedule", when]
        elif privacy:
            cmd += ["--privacy", privacy]
        else:
            cmd += ["--now"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        out = (r.stdout or "") + (r.stderr or "")
        m = re.search(r"video id ([A-Za-z0-9_-]{6,})", out)
        if m:
            vid = m.group(1)
            return {"ok": True, "id": vid, "detail": [f"https://youtu.be/{vid}"]}
        if "ALREADY_PUBLISHED" in out:
            # The no-repeat guard found this song on the channel. That is the
            # desired end state, not a failed upload; treating it as failure
            # makes `--limit` retry the same clip forever.
            return {"ok": True, "already": True, "detail": ["already on channel"]}
        tail = [line for line in out.splitlines() if line.strip()][-8:]
        return {"ok": False, "detail": tail or [""]}


def facebook(clip: Path, kind: str = "short") -> dict:
    """Post the reel to the Page through the Graph API.

    Browser posting is off (K, 2026-11-15: the automation is detectable), so the
    API is the only Facebook route and `available()` says whether it can run.
    """
    import fb_graph  # noqa: PLC0415

    if not fb_graph.available():
        return {"ok": False, "skipped": "no Page token"}
    caption = build_caption(clip, kind)
    if kind == "short":
        vid = fb_graph.post_reel(clip, caption)
    else:
        # A full MV is minutes long: a reel would truncate it, so it goes up as
        # a Page video with the same caption.
        vid = fb_graph.post_video(clip, caption, title=clip_title(clip, kind))
    return {"ok": bool(vid), "id": vid}


def tiktok(clip: Path, kind: str = "short") -> dict:
    import tiktok_api  # noqa: PLC0415

    if not getattr(tiktok_api, "available", lambda: True)():
        return {"ok": False, "skipped": "no TikTok token"}
    res = tiktok_api.post_video(clip, build_caption(clip, kind))
    return {"ok": bool(res), "id": res}


def genre_verdict(clip: Path) -> tuple[bool, str]:
    """May this clip's song be published at all? (K's genre direction.)

    Checked before the content and technical gates, because a clip in the wrong
    lane should never reach an audience no matter how good it looks. On
    2026-11-19 two เพื่อชีวิต clips were published here: the bank held only the
    original 20 songs, the gate below did not exist, and nothing else looked.

    The rule itself lives in `ops/compass.py`; asking it here rather than calling
    `genres` directly is what keeps one answer for the whole account.

    The gate needs the master on disk, because `compass.is_publishable` fails
    closed without it: it cannot prove a song is not a synthesised bed from the
    file name alone. A fresh runner has no masters (gitignored), so the one this
    clip needs is restored from the release first. Pulling all 79 audio assets
    (695 MB) to publish one clip is not an option.
    """
    import compass  # noqa: PLC0415

    slug = _song_slug(clip)
    if not slug:
        return False, "no song slug in the file name — cannot check its genre"
    _ensure_master(slug)
    return compass.is_publishable(slug)


def _ensure_master(slug: str) -> None:
    """Restore `song-<slug>.mp3` from the durable release when it is missing."""
    path = ROOT / "music938-1" / "library" / "songs" / f"song-{slug}.mp3"
    if path.exists():
        return
    try:
        import pull_media  # noqa: PLC0415  (music938-1/scripts)

        if pull_media.fetch(path.name, pull_media.token()):
            print(f"  restored {path.name} from {pull_media.REPO}")
    except Exception as exc:  # noqa: BLE001 - the gate reports the absence
        print(f"  could not restore {path.name}: {type(exc).__name__}: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("clip", nargs="?", help="clip to publish; default: every passed clip")
    ap.add_argument("--channels", default="youtube,facebook,tiktok")
    ap.add_argument("--schedule", help="ISO8601 UTC for YouTube")
    ap.add_argument("--privacy", help="explicit YouTube privacy instead of --now")
    ap.add_argument("--dry-run", action="store_true", help="gate and build, upload nothing")
    ap.add_argument("--kind", default="short",
                    help="metadata shape: short (default), karaoke, or full for a full MV")
    ap.add_argument("--limit", type=int, default=1,
                    help="clips to publish this run (the pilot caps: small batches)")
    a = ap.parse_args()

    # The hold blocks uploads, so it is checked here — before any clip is gated
    # or any channel is contacted — for a real run. A `--dry-run` uploads nothing
    # and is the one way to inspect the pipeline while the hold is on, so it is
    # deliberately allowed through. Every uploader called below (`yt_publish`,
    # `fb_graph`, `tiktok_api`) raises `PublishHeld` on its own, so this is the
    # same rule stated earlier, not a second mechanism.
    if not a.dry_run:
        import hold_gate  # noqa: PLC0415
        hold_gate.assert_open("bank_publish")

    clips = [Path(a.clip)] if a.clip else sorted(BANK.glob("*.mp4"))
    if not clips:
        raise SystemExit("no clips in the bank")

    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    choruses = load_choruses()
    wanted = [c.strip() for c in a.channels.split(",") if c.strip()]

    # A channel that cannot post right now (no credential) must not hold a clip
    # in "pending" forever, or `--limit` re-picks the same clip every tick and the
    # rest of the bank never advances. Drop it from *this run's* want-list; when a
    # token appears it is retried on its own, because the other channels are
    # already recorded `ok` and get skipped.
    def can_post(ch: str) -> bool:
        if ch == "youtube":
            return True
        if ch == "facebook":
            import fb_graph  # noqa: PLC0415
            return fb_graph.available()
        if ch == "tiktok":
            import tiktok_api  # noqa: PLC0415
            if not getattr(tiktok_api, "available", lambda: True)():
                return False
            checker = getattr(tiktok_api, "can_publish_public", None)
            return bool(checker()) if checker else True
        return False

    live = [ch for ch in wanted if can_post(ch)]
    for ch in wanted:
        if ch not in live:
            print(f"channel {ch}: no credential or not publishable, not counted for 'done' this run")
    if not live:
        raise SystemExit("no channel can post: nothing to do")
    rc = 0

    # A small batch must advance, not retry the same clip forever. A clip is
    # "done" only when every *reachable* channel has posted it, so a clip that
    # reached YouTube but not TikTok is still picked up once TikTok works.
    def finished(c: Path) -> bool:
        rec = state.get(c.name, {})
        if all(rec.get(ch, {}).get("ok") for ch in live):
            return True
        # A chorus already used on every live channel must not be re-picked
        # merely because no state row was written for the skipped upload.
        return bool(live) and all(chorus_blocked(c, choruses, ch) for ch in live)

    if a.limit and not a.clip:
        pending = [c for c in clips if not finished(c)]
        clips = pending[:a.limit]
        if not clips:
            print(f"nothing pending: all {len(pending)} bank clips are published")
            return 0
        print(f"batch: {len(clips)} of {len(pending)} pending clips")

    for clip in clips:
        if not clip.exists():
            print(f"missing: {clip}")
            rc = 1
            continue
        # The gate is checked here for a clear message, and again inside every
        # uploader. Belt and braces on purpose: the message differs, the rule not.
        ok, why = genre_verdict(clip)
        if not ok:
            print(f"BLOCKED  {clip.name}: {why}")
            rc = 1
            continue
        print(f"GENRE OK {clip.name}  ({why})")
        blocked_by = {ch: chorus_blocked(clip, choruses, ch) for ch in live}
        if blocked_by and all(blocked_by.values()):
            print(f"SKIP     {clip.name}: {next(iter(blocked_by.values()))}")
            continue
        if a.dry_run:
            print(f"  title: {clip_title(clip, a.kind)}")
            continue

        done = state.setdefault(clip.name, {})
        for ch in live:
            if blocked_by.get(ch):
                print(f"  {ch:<9} skipped: {blocked_by[ch]}")
                continue
            if done.get(ch, {}).get("ok"):
                print(f"  {ch:<9} already done ({done[ch].get('id')})")
                continue
            try:
                if ch == "youtube":
                    res = youtube(clip, when=a.schedule, privacy=a.privacy,
                                  kind=a.kind)
                elif ch == "facebook":
                    res = facebook(clip, a.kind)
                elif ch == "tiktok":
                    res = tiktok(clip, a.kind)
                else:
                    res = {"ok": False, "skipped": f"unknown channel {ch}"}
            except SystemExit as e:
                res = {"ok": False, "detail": str(e)}
            except Exception as e:  # noqa: BLE001 - report, never crash the batch
                res = {"ok": False, "detail": f"{type(e).__name__}: {e}"}
            done[ch] = res
            if res.get("already"):
                tag = "already published"
            elif res.get("ok"):
                tag = "posted"
            else:
                tag = (f"skipped: {res['skipped']}" if res.get("skipped")
                       else "FAILED")
            print(f"  {ch:<9} {tag} {res.get('id') or res.get('detail') or ''}")
            if not res.get("ok") and not res.get("skipped"):
                rc = 1
            STATE.parent.mkdir(parents=True, exist_ok=True)
            _write_flat_json(STATE, state)
            if res.get("ok"):
                key = chorus_key(clip)
                if key:
                    entry = choruses.setdefault(key, {
                        "first": f"{clip.name} on {ch}",
                        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                    })
                    used = chorus_channels(entry)
                    if ch not in used:
                        entry["channels"] = used + [ch]
                    CHORUS_LEDGER.parent.mkdir(parents=True, exist_ok=True)
                    _write_flat_json(CHORUS_LEDGER, choruses, sort_keys=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
