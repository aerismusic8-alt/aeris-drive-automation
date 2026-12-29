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
import shutil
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

# Where `make_thumb` samples a clip, as fractions of its length. The first and
# last tenths hold the title and follow cards, so they are skipped.
THUMB_FRACTIONS = (0.08, 0.18, 0.28, 0.38, 0.48, 0.58, 0.68, 0.78, 0.88)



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


def _volumes_state(state: Path | None = None) -> dict:
    path = state or VOLUMES
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _tracklist(volume: int) -> list[str]:
    p = ROOT / "music938-1" / "library" / "compilations" / f"volume-{int(volume):03d}.songs"
    try:
        return [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []


def compilation_for_slug(slug: str, state: Path | None = None,
                         tracks: dict | None = None) -> tuple[int, str] | None:
    """`(volume, video_id)` of the newest volume carrying `slug`, or None.

    A Short should point at the *compilation that contains its song*, not the
    newest volume: a viewer who liked "คนที่ยังไหว" wants the hour that starts
    with it. `tracks` lets a caller pass tracklists it already read; the default
    reads the committed `volume-00N.songs` sidecars and skips any that are gone.
    """
    vols = _volumes_state(state).get("volumes") or {}
    for k in sorted(vols, key=lambda k: int(k), reverse=True):
        tl = tracks[k] if tracks is not None and k in tracks else _tracklist(k)
        if tl and slug in tl:
            vid = (vols[k] or {}).get("video_id")
            if vid:
                return int(k), vid
    return None


def long_form_line(state: Path | None = None, slug: str = "") -> str:
    """A pointer from a clip to a long-form volume, or "".

    Clips and the volume series were publishing into separate worlds: a viewer
    who liked a 58-second clip had no route to the hour of music behind it. Only
    YouTube descriptions can carry a clickable link, so the line is added there
    and nowhere else. With `slug`, it points at the compilation that carries that
    song (K, 2026-12-29); without it, at the newest volume.
    """
    vols = _volumes_state(state).get("volumes") or {}
    if not vols:
        return ""
    hit = compilation_for_slug(slug, state) if slug else None
    if hit:
        n, vid = hit
    else:
        n = max(vols, key=lambda k: int(k))
        vid = (vols[n] or {}).get("video_id")
        n = int(n)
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


def _clip_seconds(clip: Path) -> float:
    """The clip's length in seconds; 0.0 when ffprobe cannot say."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(clip)],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def make_thumb(clip: Path, out: Path) -> Path:
    """A 1280x720 cover from the most detailed frame of the clip itself.

    Picking a frame from the clip guarantees the thumbnail matches the video,
    and it avoids a second image source that could drift from what was reviewed.

    The frame is chosen, not fixed. The opening carries the title card, and on a
    dark night still the 1.5 s frame measured 0.08 % edges, so the thumbnail
    floor refused the poster while the clip itself was fine (run 49674872684,
    2026-12-15: YouTube FAILED "has real detail" and the run went red). Sample
    the body of the clip and keep the frame the floor likes best; a clip with no
    passable frame still fails the gate, with that frame as the evidence.
    """
    import thumb_standard  # noqa: PLC0415

    seconds = _clip_seconds(clip)
    # Without a duration, walk a fixed ladder instead: a seek past the end
    # simply yields no frame and is skipped.
    stamps = ([seconds * f for f in THUMB_FRACTIONS] if seconds > 1
              else [1.5, 5.0, 10.0, 15.0, 20.0, 30.0])

    def grab(ts: float, path: Path) -> bool:
        return subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-ss", f"{ts:.3f}", "-i", str(clip), "-frames:v", "1",
             "-vf", "scale=1280:720:force_original_aspect_ratio=increase,"
                    "crop=1280:720",
             str(path)],
            check=False).returncode == 0

    best_score: tuple[int, float] | None = None
    best: Path | None = None
    with tempfile.TemporaryDirectory() as td:
        for i, ts in enumerate(stamps):
            cand = Path(td) / f"thumb-{i}.jpg"
            if not grab(ts, cand):
                continue
            fails = sum(1 for _, ok, _ in thumb_standard.check(str(cand)) if not ok)
            score = (-fails, thumb_standard.measure(str(cand))["detail_pct"])
            if best_score is None or score > best_score:
                best_score, best = score, cand
        if best is None:
            raise SystemExit(f"no frame could be read from {clip.name}")
        shutil.copyfile(best, out)
    return out


def _yt_result(rc: int, out: str) -> dict:
    """Read `yt_publish`'s exit code and output into a channel result."""
    m = re.search(r"video id ([A-Za-z0-9_-]{6,})", out)
    if m:
        vid = m.group(1)
        return {"ok": True, "id": vid, "detail": [f"https://youtu.be/{vid}"]}
    # rc 6 is `yt_no_repeat` refusing a clip the channel already has. That is
    # the guard doing its job and the goal state for this channel, not a
    # failure: read as FAILED it kept the clip pending and the rail red on every
    # tick (run 49376927065, 2026-12-14).
    if rc == 6 or "ALREADY_PUBLISHED" in out:
        return {"ok": True, "already": True, "detail": "already on the channel"}
    # A platform cap is a retry, not a red run (this rail's own rule, stated in
    # the workflow header): the clip stays pending and the next tick tries it
    # again. It is neither `ok` (nothing was posted) nor `skipped` (a skip counts
    # as done for that channel and would lose the clip), so `clip_finished` keeps
    # it pending.
    if "uploadLimitExceeded" in out or "quotaExceeded" in out:
        return {"ok": False, "capped": "youtube daily upload cap"}
    return {"ok": False, "detail": out.strip().splitlines()[-1:] or [""]}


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
        return _yt_result(r.returncode, (r.stdout or "") + (r.stderr or ""))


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


def _tt_result(res: str | None) -> dict:
    """Read `tiktok_api.post_video`'s answer into a channel result."""
    if res:
        return {"ok": True, "id": res}
    # `post_video` returns None when it will not post at all: no usable token,
    # or an unaudited app that TikTok refuses (SELF_ONLY only). That is the
    # channel being unreachable, not this clip failing, and it does not change
    # until the app review passes — so it is a skip, never a red run
    # (run 49376927065, 2026-12-14).
    return {"ok": False,
            "skipped": "tiktok cannot post (unaudited app or browser route)"}


def tiktok(clip: Path, kind: str = "short") -> dict:
    import tiktok_api  # noqa: PLC0415

    if not getattr(tiktok_api, "available", lambda: True)():
        return {"ok": False, "skipped": "no TikTok token"}
    return _tt_result(tiktok_api.post_video(clip, build_caption(clip, kind)))


def clip_finished(rec: dict, live: list[str]) -> bool:
    """Is this clip done on every channel that can post right now?

    A channel-level skip ("no token", "an unaudited app") counts as done: it is
    the same answer for every clip, so treating it as pending pins `--limit` to
    one clip forever. The skip stays in the record, so a clip can still be
    retried by name once that channel works.
    """
    return all(rec.get(ch, {}).get("ok") or rec.get(ch, {}).get("skipped")
               for ch in live)


def _permanently_dead(why: str) -> bool:
    """Is a gate refusal permanent for THIS clip (its own audio is instrumental)?

    A parked genre is temporary — unpark it and the same clip may post. A missing
    master is temporary — restore it. But a clip cut from a bed or from a master
    whose vocal never rendered carries that instrumental in its own audio: even a
    re-rendered song cannot fix the file, only a fresh cut can. Such a clip can
    never ship, so a bank holding only these must not paint the rail red.
    """
    return "no voice measured" in why or "synthesised bed" in why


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
            # `available()` only says a token exists. CI cannot rotate the
            # refresh token, so it can never post; asking `can_publish` keeps a
            # channel that is unreachable here from being counted as a channel
            # that refused the clip.
            probe = getattr(tiktok_api, "can_publish_public", None) \
                or getattr(tiktok_api, "can_publish", None) \
                or getattr(tiktok_api, "available", lambda: True)
            return bool(probe())
        return False

    live = [ch for ch in wanted if can_post(ch)]
    for ch in wanted:
        if ch not in live:
            print(f"channel {ch}: cannot post right now, not counted for 'done' this run")
    if not live:
        raise SystemExit("no channel can post: nothing to do")
    rc = 0

    def blocked_channels(c: Path) -> dict[str, str]:
        """Why each channel that can post may not take this clip (empty = free)."""
        return {ch: why for ch in live
                if (why := chorus_blocked(c, choruses, ch))}

    def record_skips(c: Path, blocked: dict[str, str]) -> None:
        rec = state.setdefault(c.name, {})
        for ch, why in blocked.items():
            rec.setdefault(ch, {"ok": False, "skipped": why})
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                         encoding="utf-8")

    if a.limit and not a.clip:
        total = len(clips)

        pending = []
        nowhere = 0
        gated = 0
        dead = 0
        for c in clips:
            if clip_finished(state.get(c.name, {}), live):
                continue
            # A gate refusal is the gate working, not a rail failure, and the
            # clip cannot be posted until its song is re-rendered or unparked.
            # Left in the batch it went red on the first one every tick and the
            # other clips never shipped (run 49497149244, 2026-12-15: the first
            # pending clip was cut from a master whose vocal never rendered).
            ok, why = genre_verdict(c)
            if not ok:
                gated += 1
                # A clip cut from a bed or from a master whose vocal never
                # rendered carries that instrumental in its own audio: only a
                # fresh cut can fix it, so it counts as permanently dead and, on
                # its own, must not paint the rail red (run 51035528855,
                # 2026-12-22: 8 of 68 clips were instrumentals and the whole rail
                # exited 1 every tick).
                if _permanently_dead(why):
                    dead += 1
                print(f"BLOCKED  {c.name}: {why}")
                continue
            why = blocked_channels(c)
            # The chorus ledger is history: a chorus every channel already
            # carries can never be posted again. Left pending it cost one tick
            # each -- measured 2026-12-15, 21 of 38 pending clips were in this
            # state, three weeks of publishing nothing before a free one.
            if why and len(why) == len(live):
                nowhere += 1
                if not a.dry_run:
                    record_skips(c, why)
                continue
            pending.append(c)
        clips = pending[:a.limit]
        if nowhere:
            print(f"{nowhere} clip(s) can never be posted: every channel already "
                  f"has that chorus")
        if gated:
            print(f"{gated} clip(s) blocked at the gate: re-render the song, "
                  f"not a rail failure")
        if not clips:
            if gated and gated > dead:
                # A parked genre or a missing master is temporary and is a real
                # "nothing publishable" until it is fixed: that is a red signal.
                print(f"nothing publishable: {gated} of {total} clip(s) blocked at "
                      f"the gate")
                return 1
            if dead:
                # Only instrumentals remain. The gate is working; the cure is a
                # re-cut after the song is re-rendered, not a red rail every tick.
                print(f"nothing publishable: {dead} of {total} clip(s) are "
                      f"instrumentals — re-cut them after the song is re-rendered "
                      f"(not a rail failure)")
                return 0
            print(f"nothing pending: all {total} bank clips are published")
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
            # Only an explicit `--clip` reaches here: the planner already dropped
            # the gated ones. A request that published nothing exits non-zero.
            rc = 1
            continue
        print(f"GENRE OK {clip.name}  ({why})")
        blocked = blocked_channels(clip)
        if blocked:
            print(f"SKIP     {clip.name}: {next(iter(blocked.values()))}")
            if len(blocked) == len(live):
                if not a.dry_run:
                    record_skips(clip, blocked)
                continue
            # Some channel can still take it: a chorus on YouTube must not stop
            # the Facebook post. Only the channels in `blocked` are refused.
        if a.dry_run:
            print(f"  title: {clip_title(clip, a.kind)}")
            continue

        done = state.setdefault(clip.name, {})
        for ch in wanted:
            if done.get(ch, {}).get("ok"):
                print(f"  {ch:<9} already done ({done[ch].get('id')})")
                continue
            try:
                if ch in blocked:
                    res = {"ok": False, "skipped": blocked[ch]}
                elif ch == "youtube":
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
            if res.get("ok"):
                tag = "already on the channel" if res.get("already") else "posted"
            elif res.get("capped"):
                tag = f"capped: {res['capped']} (retry next tick)"
            elif res.get("skipped"):
                tag = f"skipped: {res['skipped']}"
            else:
                tag = "FAILED"
            note = "" if res.get("already") else (res.get("id") or res.get("detail") or "")
            print(f"  {ch:<9} {tag} {note}")
            if not res.get("ok") and not res.get("skipped") and not res.get("capped"):
                rc = 1
            STATE.parent.mkdir(parents=True, exist_ok=True)
            STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                             encoding="utf-8")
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
                    CHORUS_LEDGER.write_text(
                        json.dumps(choruses, ensure_ascii=False, indent=1, sort_keys=True),
                        encoding="utf-8")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
