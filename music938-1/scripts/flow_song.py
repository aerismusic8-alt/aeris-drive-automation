#!/usr/bin/env python3
"""Generate one music938 song through Google Flow Music (the signed-in web app).

The first attempt at this pack synthesised the vocal with a Piper TTS voice
pitch-shifted onto a melody. K rejected it outright: that is not singing. Flow
Music is a real singing model and it is free with a Google account, so it is the
only source this pack may use.

Flow Music is login-only, so this drives the already-authenticated Chromium on
the cloud desktop. The operator signs in once through noVNC; nothing here types
or stores a credential.

A generated song is served from a public GCS bucket
(`producer-app-public/clips/<id>.m4a`), and the session's clip metadata (with
`audio_url` and the real duration) comes from `POST /__api/clips`. The driver
watches that endpoint, waits for the new clip to finish rendering, then pulls
the audio. No download button needs to be clicked.

    python3 scripts/flow_song.py 01-khon-di-thi-chak-pai
    python3 scripts/flow_song.py --list
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent / "aeris938-1" / "scripts"))

try:
    from playwright.sync_api import sync_playwright  # noqa: E402
    import browser as B  # noqa: E402
except ImportError:  # a bare pod (desktop down) can still rebuild karaoke
    sync_playwright = None
    B = None
import common  # noqa: E402
import genres  # noqa: E402
# The song master (make_song) owns the loudness contract. Reusing its two-pass
# helpers keeps the karaoke on the same contract; the inline single-pass
# `loudnorm` this used before overshot its target (asked -16, delivered -14.4),
# so the karaoke sat at the song's level and could out-shout a quiet song.
from make_song import (  # noqa: E402
    KARAOKE_OFFSET_DB, TARGET_LUFS, _apply_loudnorm, _measure_loudnorm,
)

SESSION_URL = "https://www.flowmusic.app/session?t=true"
OUT_DIR = ROOT / "library" / "songs"
COVER_DIR = ROOT / "library" / "covers"
LYRICS_DIR = ROOT / "lyrics"

# A full verse/chorus form with a real vocal settles near 3.5-4.5 min, inside
# the 3.5-5 min target.
STYLE = {
    # K, 2026-11-23: "ขอป๊อปช้า ซอนฟร็อก" — and before that, "ลูกทุ่งไม่ได้ขอ".
    # Every style that named khaen, phin or mor-lam is gone, including the ones
    # used by the older pack: a song headed "sad" or "warm" came back as
    # luk-thung no matter what the lyric said, because the style asked for it.
    "slowpop": "Thai slow pop ballad, grand piano and clean electric guitar, "
               "soft strings and brushed drums, slow heartbeat pulse, intimate "
               "emotive lead vocal singing in Thai, no khaen, no phin, "
               "no folk instruments",
    "sad": "Thai slow pop ballad, piano and strings, sparse clean electric "
           "guitar, slow heartbeat drums, heartbroken lead vocal singing in "
           "Thai, no khaen, no phin, no folk instruments",
    "warm": "Thai pop, warm clean electric guitar and soft piano, mid-tempo, "
            "warm lead vocal singing in Thai, no khaen, no phin, "
            "no folk instruments",
    "hopeful": "Thai pop ballad, piano and strings, uplifting, clear lead vocal "
               "singing in Thai, no khaen, no phin, no folk instruments",
    "fun": "Thai dance-pop, four-on-the-floor drums, bright synths and clean "
           "guitar, cheerful lead vocal singing in Thai, no khaen, no phin, "
           "no folk instruments",
    "calm": "Thai acoustic pop, gentle fingerpicked acoustic guitar, soft "
            "piano, slow and unhurried, tender lead vocal singing in Thai, "
            "no khaen, no phin, no folk instruments",
    "epic": "Thai cinematic pop, big drums and strings, soaring build, powerful "
            "lead vocal singing in Thai, no khaen, no phin, no folk instruments",
    "mystic": "Thai dream-pop, reverb-drenched guitar, sparse piano, atmospheric "
              "and nocturnal, airy lead vocal singing in Thai, no khaen, "
              "no phin, no folk instruments",
    "rock": "Thai rock, distorted electric guitars, driving live drums and bass, "
            "gritty powerful lead vocal singing in Thai, anthemic chorus, "
            "no khaen, no phin, no folk instruments",
    "pop": "Thai pop, bright synth pads and clean electric guitar, punchy modern "
           "drums and bass, catchy melodic lead vocal singing in Thai, "
           "radio-ready chorus, no khaen, no phin, no folk instruments",
}


def parse_lyric(path: Path) -> dict:
    """Split a lyric file into its header block and the sectioned body."""
    meta, lines, in_body = {}, [], False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if line.startswith("#"):
            m = re.match(r"#\s*([A-Z]+):\s*(.+)", line)
            if m:
                meta[m.group(1).lower()] = m.group(2).strip()
            continue
        if line.startswith("["):
            in_body = True
        if in_body:
            lines.append(line)
    body = "\n".join(lines).strip()
    # Flow Music reads [Verse] / [Chorus]; the files use lowercase tags.
    body = re.sub(r"\[(\w+)\]", lambda m: f"[{m.group(1).capitalize()}]", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return {"meta": meta, "lyrics": body}


def _dedupe_clauses(text: str) -> str:
    """Drop a clause that is repeated verbatim.

    A genre style and an arrangement both name the drum groove, so the joined
    prompt can say "driving straight eighth-note drums" twice. Flow reads it
    fine, but a duplicated clause is noise, so keep the first.
    """
    seen: set[str] = set()
    out: list[str] = []
    for part in text.split(", "):
        k = part.strip().lower().rstrip(".")
        if k and k not in seen:
            seen.add(k)
            out.append(part.strip())
    return ", ".join(out)


def style_for(meta: dict, slug: str = "") -> str:
    """The Flow Music style prompt for a song.

    A `# GENRE:` header wins, so the catalogue can grow past the original Thai
    moods without adding a branch here; a song without one uses its mood, which
    keeps the first 20 unchanged.

    Two of K's rules (2026-11-06) are appended here so no song can miss them:
    a pentatonic melody ("ใช้เพนทาโทนิค") and this song's own arrangement
    ("ดนตรีห้ามซ้ำกัน"), both from `scripts/arrangement.py`.
    """
    mood = (meta.get("mood") or "").lower()
    # A lyric that names a mood says how it must sound; the genre still decides
    # the lane, the palette and the hashtags. Without this, song 55 (GENRE pop,
    # MOOD slowpop, TEMPO 72) took the genre's bright piano-pop sound and K heard
    # it as luk-thung at double time.
    explicit = STYLE.get(mood)
    base = genres.style_for(slug, mood, explicit or STYLE["sad"],
                            tempo=meta_bpm(meta)) if not explicit else \
        f"{explicit}, {meta_bpm(meta) or genres.tempo_for(slug) or ''} bpm, {genres.EXCLUDE}"
    if slug:
        try:
            import arrangement  # noqa: PLC0415
            base = f"{base}, {arrangement.suffix(slug, meta)}"
        except Exception:  # noqa: BLE001 — a missing plan must not block a render
            pass
    base = _dedupe_clauses(base)
    key = meta.get("key")
    return f"{base}. Key of {key}." if key else base


def _moods_in_use() -> set[str]:
    """Every MOOD value the lyric files declare."""
    moods = set()
    for f in sorted(LYRICS_DIR.glob("*.txt")):
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"#\s*MOOD\s*:\s*(\S+)", line)
            if m:
                moods.add(m.group(1).lower())
                break
    return moods


def _sung_line_count(path: Path) -> int:
    """Lines the model is asked to sing (no headers, no section tags)."""
    n = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or (s.startswith("[") and s.endswith("]")):
            continue
        n += 1
    return n


# The create pass is capped near 180s. A lyric of ~22 lines fills only part of
# that and leaves the take under the 3.5-minute floor even when Extend succeeds,
# so every song needs the full verse/chorus form the first song has.
MIN_SUNG_LINES = 30


def meta_bpm(meta: dict) -> str | None:
    tempo = (meta.get("tempo") or "").strip()
    return tempo if tempo.isdigit() else None


# Asked of the Lyria model. Every take recorded so far came back at 160-184s
# even with this set to "3:00", and the app folds the value into the lyrics as
# `[End - m:ss]`, so the Length field is a *seed* the model aims at rather than a
# hard cap. Ask for the floor outright and let Extend close the rest of the gap.
# Override with FLOW_CREATE_LENGTH to experiment without an edit.
CREATE_LENGTH = os.environ.get("FLOW_CREATE_LENGTH", "4:30")
# 3.5 min, the same floor report.py enforces, so a take that passes
# here cannot fail the brief later.
MIN_SECONDS = 210.0
# A create lands near 3:00 and one Extend adds a fixed step, so a take under the
# floor is extended until it clears the brief.
MAX_EXTENDS = 3
# An extend issued seconds after its own create lands in the same per-minute rate
# bucket and 429s. Resting first steps out of the bucket; measured 2026-10-31,
# the extend then returns `200` and a complete clip. Keep the rest.
EXTEND_REST_S = 150


def _dismiss_overlays(page):
    """Close the first-run modals that sit over the composer and eat clicks.

    A freshly signed-in Flow account shows a cookie notice, a Privacy Notice
    dialog and a Google One "Grant access" banner. They are `<div data-state=open>`
    overlays with `pointer-events-none`, so a normal Playwright click times out
    with "…intercepts pointer events" — the click never lands. Clicking through
    `element.click()` in JS bypasses the hit test, which is what unsticks it.
    """
    labels = {"OK, got it", "Got it", "Accept all", "Close", "Dismiss", "Agree"}
    page.evaluate(
        """(labels) => {
            document.querySelectorAll('button').forEach(b => {
                const t = (b.textContent || '').trim();
                if (labels.includes(t)) { try { b.click(); } catch (e) {} }
            });
            // The Privacy Notice has no labelled button; drop the dialog node.
            document.querySelectorAll('[role=dialog]').forEach(d => {
                if ((d.textContent || '').includes('Privacy Notice')) d.remove();
            });
            // Google's consent bar ignores its own OK button and keeps
            // intercepting the Send click on a fresh profile ("subtree
            // intercepts pointer events"), so the node is dropped instead.
            document.querySelectorAll('.glue-cookie-notification-bar')
                .forEach(n => n.remove());
        }""", list(labels))
    page.wait_for_timeout(1200)


def _open_compose(page):
    """The compose panel starts collapsed: its textareas have zero width until
    the panel is toggled open, so fill() would time out on a hidden element."""
    _dismiss_overlays(page)
    ta = page.locator('textarea[aria-label="Lyrics"]').first
    if ta.count() and ta.evaluate("e => e.getBoundingClientRect().width") == 0:
        btn = page.locator('button[aria-label="Toggle compose panel"]').first
        if btn.count():
            btn.click()
            page.wait_for_timeout(2500)


def _expand(page, section: str):
    """Lyrics and Sound start collapsed; their textareas exist but are hidden."""
    btn = page.locator(f'button[aria-label="Expand {section} section"]')
    if btn.count():
        btn.first.click()
        page.wait_for_timeout(400)


def _set_advanced(page, length: str, bpm: str | None):
    """Advanced mode exposes BPM and Length for the Lyria model.

    Length is mm:ss and is a *seed*, not a cap: the app clamps the create pass to
    3:00 and folds the value into the lyrics as `[End - m:ss]`. The 3.5-5 min
    brief is reached by Extend, not by asking for a longer create.
    The fields are addressed by their <label> sibling: the inputs share a
    placeholder ("Auto"), so index-based selectors hit the wrong one.
    """
    sw = page.locator('button[aria-label="Toggle advanced sound mode"]').first
    if sw.count() and sw.get_attribute("aria-checked") == "false":
        sw.click()
        page.wait_for_timeout(1500)

    def field(name: str):
        return page.locator(
            f"xpath=//label[normalize-space()='{name}']/following-sibling::input[1]")

    for name, val in (("BPM", bpm), ("Length", length)):
        if not val:
            continue
        el = field(name)
        if not el.count():
            raise RuntimeError(f"advanced {name} field not found")
        el.first.click()
        el.first.press("Control+a")
        el.first.press("Backspace")
        page.keyboard.insert_text(str(val))
        page.wait_for_timeout(500)


def _out_of_credits(page) -> bool:
    """Flow disables Generate and shows this banner once the free credits run out.

    Without this the click retries for 30 s and then fails with an opaque
    Playwright timeout, once per song. Free credits are the whole budget, so the
    honest outcome is a clean "rate limited, come back tomorrow".
    """
    try:
        return "out of credits" in page.inner_text("body").lower()
    except Exception:
        return False


def _wait_composer(page, timeout=90_000):
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        if _out_of_credits(page):
            raise B.RateLimited("Flow Music credits exhausted")
        if page.locator('textarea[aria-label="Lyrics"]').count():
            return "lyrics"
        # Flow's 2026-12 redesign replaced the form with a Producer chat. The
        # composer is the chat box; the old Lyrics field no longer exists.
        if page.locator('textarea[aria-label="Chat message"]').count():
            return "chat"
        # A fresh session opens on the producer chat; a login wall must be
        # reported rather than waited out.
        if "Free to start with a Google Account" in page.inner_text("body"):
            raise B.LoginRequired(B.login_instructions("Google Flow Music"))
        page.wait_for_timeout(1500)
    return None


def _chat_create(page, clips, since: str, prompt: str, timeout: float, flags: dict):
    """Generate one song through Flow's Producer chat (the 2026-12 UI)."""
    ta = page.locator('textarea[aria-label="Chat message"]').first
    ta.fill(prompt, timeout=15_000)
    page.wait_for_timeout(500)
    _dismiss_overlays(page)
    page.locator('button[aria-label="Send message"]').first.click(timeout=15_000)
    clip = _wait_new_clip(page, clips, since, exclude=set(), timeout=timeout,
                          kinds=("lyria__generate_song",), flags=flags)
    if not clip:
        if flags.get("rate_limited"):
            raise B.RateLimited("Flow Music credits exhausted")
        raise TimeoutError("Flow chat produced no completed song")
    return clip


def _drop_consent_bar(page) -> None:
    """Remove Google's cookie-consent bar, which intercepts every click.

    A fresh Chrome profile has no consent cookie, so the bar is on every page
    load and Playwright refuses the click with "subtree intercepts pointer
    events". Its own OK button does not always clear it (measured 2026-12-27),
    so the node goes. It has no other job, so removing it costs nothing.
    """
    try:
        page.evaluate("""() => {
            document.querySelectorAll('.glue-cookie-notification-bar')
                .forEach(n => n.remove());
        }""")
    except Exception:  # noqa: BLE001 — a missing bar must never stop a render
        pass


def _chat_extend(page, base: dict, clips, timeout: float, flags: dict):
    """Extend a short Lyria take to the pack floor — by the editor, else the chat.

    Both routes produce the same artifact (a new `lyria__generate_song` take the
    UI labels `Extended <from> to <to>`). The editor is more precise, so it is
    tried first; it is also the route that can disappear. Measured 2026-12-27: the
    song's card menu no longer offers `Open in editor` at all (it now lists
    Remix / New side chat / Trim), so a helper that only knew the editor spent a
    create, staged an extend it could not send, and threw the take away. A UI
    change must cost a fallback, not a song.
    """
    try:
        ext = _editor_extend(page, base, clips, timeout, flags)
        if ext:
            return ext
        print("[warn] the editor produced no extension; asking the chat",
              file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 — any editor failure falls through
        print(f"[warn] the editor route failed ({type(exc).__name__}: "
              f"{str(exc)[:90]}); asking the chat", file=sys.stderr)
    return _chat_extend_by_prompt(page, base, clips, timeout, flags)


def _editor_extend(page, base: dict, clips, timeout: float, flags: dict):
    """Card menu -> Open in editor -> Extend -> Send (the 2026-11 UI)."""
    page.goto(f"https://www.flowmusic.app/song/{base['id']}",
              wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(4000)
    page.locator('button[aria-label="More options"]').first.click(timeout=10_000)
    page.wait_for_timeout(800)
    page.get_by_text("Open in editor", exact=True).first.click(timeout=10_000)
    page.wait_for_timeout(5000)
    print(f"[info] Flow editor opened for {base['id']}: {page.url}", file=sys.stderr)
    _drop_consent_bar(page)
    try:
        got = page.get_by_text("Got it", exact=True).first
        if got.count() and got.is_visible():
            got.click(timeout=3000)
    except Exception:
        pass
    page.get_by_text("Extend", exact=True).first.click(timeout=10_000)
    page.wait_for_timeout(1500)
    current = float(((base.get("duration") or {}).get("value") or 0))
    clicks = max(2, min(8, int((MIN_SECONDS + 25 - current) // 15) + 1))
    for _ in range(clicks):
        plus = page.locator('button[aria-label="Extend 15 seconds more"]').first
        if not plus.count():
            break
        plus.click(timeout=5000)
        page.wait_for_timeout(500)
    # The editor's Send is disabled until the extend has an instruction, so a
    # staged +75s chip alone sends nothing (measured 2026-12-27).
    box = page.locator('textarea[placeholder^="Describe how"]').first
    if box.count():
        box.fill("Continue with a final chorus and a gentle outro, same singer "
                 "and same key")
        page.wait_for_timeout(500)
    _drop_consent_bar(page)
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print(f"[info] Flow extend {clicks} steps from {current:.0f}s; sending",
          file=sys.stderr)
    page.locator('button[aria-label="Send message"]').first.click(timeout=10_000)
    ext = _wait_new_clip(page, clips, since, exclude={base["id"]},
                         timeout=timeout, kinds=("lyria__generate_song",),
                         flags=flags)
    return ext


def _chat_extend_by_prompt(page, base: dict, clips, timeout: float, flags: dict):
    """Ask the Producer for a longer take of the song it just made.

    Measured 2026-12-27: the chat answers "extend by about 60 seconds" with a new
    take the UI labels `Extended <from> to <to>` — the same artifact the editor
    produced, and how the channel's earlier extended takes were made.
    """
    page.goto(SESSION_URL, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(4000)
    _drop_consent_bar(page)
    ta = page.locator('textarea[aria-label="Chat message"]').first
    ta.fill("Extend the song you just made by about 60 seconds — same singer, "
            "same key, same arrangement. Add a final chorus and a gentle outro "
            "so the whole take runs about 4 minutes 30 seconds.", timeout=15_000)
    page.wait_for_timeout(500)
    _drop_consent_bar(page)
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print("[info] asking the Producer chat for a longer take", file=sys.stderr)
    page.locator('button[aria-label="Send message"]').first.click(timeout=15_000)
    ext = _wait_new_clip(page, clips, since, exclude={base["id"]},
                         timeout=timeout, kinds=("lyria__generate_song",),
                         flags=flags)
    if not ext:
        page.screenshot(path=str(ROOT / "work" / "flow-extend-fail.png"))
        if flags.get("rate_limited"):
            raise B.RateLimited("Flow Music credits exhausted")
        raise TimeoutError("the Producer chat produced no longer take")
    return ext


def _attach_clips(page, clips: dict, flags: dict):
    def on_response(resp):
        if "/__api/clips" in resp.url:
            try:
                for cid, c in (resp.json().get("clips") or {}).items():
                    clips[cid] = c
            except Exception:
                pass
        elif "/__api/producer/tool-call" in resp.url and resp.status == 429:
            flags["rate_limited"] = True
    page.on("response", on_response)


def _sweep_tabs(ctx, keep: int = 2):
    """Close stale tabs left by a killed run. A dozen orphaned tabs makes the
    next run's CDP calls time out."""
    pages = list(ctx.pages)
    for pg in pages[:-keep] if len(pages) > keep else []:
        try:
            pg.close()
        except Exception:
            pass


def _wait_new_clip(page, clips, since: str, exclude: set, timeout: float,
                   kinds=("audio__create_song", "audio__extend_song"),
                   flags: dict | None = None):
    deadline = time.time() + timeout
    started = time.time()
    while time.time() < deadline:
        page.wait_for_timeout(5000)
        fresh = [c for c in clips.values()
                 if c.get("op_type") in kinds and c.get("audio_url")
                 and c.get("id") not in exclude
                 and c.get("created_at", "") >= since]
        if fresh:
            cand = max(fresh, key=lambda c: c.get("created_at", ""))
            if (cand.get("duration") or {}).get("status") == "completed":
                return cand
        # A 429 on the producer means the request was dropped. Bail out now
        # rather than sit out the full timeout: the batch runner backs off.
        if flags is not None and flags.get("rate_limited") and time.time() - started > 25:
            return None
    return None


def _download(page, clip, dest: Path):
    dest.write_bytes(page.request.get(clip["audio_url"]).body())


def _seconds(path: Path) -> float:
    return float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True).stdout.strip())


SEAM_CROSSFADE = 0.25
SEAM_SILENCE_DB = -45


def _seam_filter(seconds: float = SEAM_CROSSFADE) -> str:
    """Trim each part's own silence at the join, then crossfade the two.

    A base take ends with its own fade to near-silence, so a plain `concat`
    puts a hole in the middle of the song instead of continuing it: song 100
    measured 2.06 s below -40 dB at 137.6 s of 280.5 s (2027-01-01), which is
    audible on the channel and inside every MV rendered from the master.
    """
    return (
        f"[0:a]areverse,silenceremove=start_periods=1:start_silence=0.05:"
        f"start_threshold={SEAM_SILENCE_DB}dB,areverse[h];"
        f"[1:a]silenceremove=start_periods=1:start_silence=0.05:"
        f"start_threshold={SEAM_SILENCE_DB}dB[t];"
        f"[h][t]acrossfade=d={seconds}:c1=tri:c2=tri[out]")


def _join(head: Path, tail: Path, dest: Path):
    """Append the extended segment to the base take.

    Extend sometimes returns only the new part, which is useless on its own.
    Re-encoding is required: both parts are AAC, and a stream copy of two AAC
    segments leaves the decoder with a corrupt first frame.
    """
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(head), "-i", str(tail),
         "-filter_complex", _seam_filter(),
         "-map", "[out]", "-c:a", "aac", "-b:a", "192k", str(dest)],
        check=True,
    )


def _cover(page, clip, dest: Path) -> bool:
    """The model's own cover art, saved beside the audio.

    A take that carries no artwork (or whose fetch fails) gets the deterministic
    PIL cover instead, so the pack always has one image per track. This used to
    promise that placeholder and never write it, so songs 84 and 85 reached the
    release with no cover at all and only the suite noticed (2026-12-22).
    """
    import covers  # noqa: PLC0415 — PIL is needed only on this path

    url = clip.get("image_url")
    if url:
        try:
            dest.write_bytes(page.request.get(url).body())
            if covers.settle_poster(dest):
                return True
            print(f"[warn] artwork for {dest.name} cannot meet the poster floor "
                  f"(shape/brightness); using the drawn cover", file=sys.stderr)
        except Exception:
            pass
    try:
        covers.write_cover(dest.stem.removeprefix("cover-"), dest)
        return dest.exists()
    except Exception as exc:  # noqa: BLE001 — artwork must never kill a render
        print(f"[warn] cover fallback failed for {dest.name}: {exc}", file=sys.stderr)
        return False


def _save_clip_meta(clip: dict, dest: Path) -> None:
    """Persist the master clip's own lyrics and timing next to the audio.

    The clip carries the lyrics the model actually sang plus a `lyrics_timing`
    field. Timing is `not_requested` until a producer call fills it, and that
    call is throttled, so it is saved as-is: when a later run requests it, the
    karaoke can become word-accurate without regenerating the song. The sung
    text is worth keeping regardless, since it is what the vocal really says.
    """
    keep = {k: clip.get(k) for k in
            ("id", "title", "duration", "op_type", "created_at",
             "lyrics", "lyrics_timing", "has_vocals")}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")


def _stems(page, clip_id: str, dest: Path) -> dict | None:
    """Fetch the model's own 4-stem split for a clip.

    `GET /__api/stems/clip/<id>` returns vocals/drums/bass/other as base64 M4A.
    It is a plain read (no producer tool-call), so it is not subject to the
    generation throttle, and it gives a true instrumental: the vocal stem is
    simply left out rather than guessed at with a center-cancel.

    The endpoint needs the app's Supabase bearer token, which a bare `fetch`
    from the page does not carry, so the token is captured off a real app
    request first.
    """
    tok: dict = {}
    page.on("request", lambda r: tok.setdefault("v", r.headers["authorization"])
            if "/__api/" in r.url and "authorization" in r.headers else None)
    try:
        page.goto(SESSION_URL, wait_until="domcontentloaded", timeout=60_000)
        for _ in range(30):
            if "v" in tok:
                break
            page.wait_for_timeout(1000)
    except Exception:
        pass
    if "v" not in tok:
        return None
    try:
        d = page.evaluate(
            """async ([id, t]) => {
                 const r = await fetch('/__api/stems/clip/' + id,
                                       {headers: {'Authorization': t}});
                 if (!r.ok) return null;
                 return await r.json();
               }""", [clip_id, tok["v"]])
    except Exception:
        return None
    stems = (d or {}).get("stems") or {}
    if not stems:
        return None
    dest.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, b64 in stems.items():
        p = dest / f"{name}.m4a"
        p.write_bytes(base64.b64decode(b64))
        out[name] = p
    return out


def _karaoke(src: Path, dest: Path, stems: dict | None = None):
    """Make the karaoke mix, on the same loudness contract as the song.

    Preferred path: the model's own stems. Dropping the `vocals` stem and
    summing drums+bass+other is a clean instrumental with no vocal bleed.
    Fallback (no stems available): a channel-subtraction center-cancel. A
    centered lead vocal cancels and the sides survive, but the centered bass
    and kick go with it, so a low-passed mono sum is mixed back in.

    Either way the mix is mastered with make_song's two-pass loudnorm to
    `TARGET_LUFS - KARAOKE_OFFSET_DB`. The inline single-pass `loudnorm` this
    used before overshot its target (asked -16, delivered -14.4), so the karaoke
    sat at the song's level and could be the louder of the two.
    """
    slug = dest.stem.removeprefix("karaoke-")
    work = common.WORK / slug
    work.mkdir(parents=True, exist_ok=True)
    raw = work / "karaoke-raw.wav"

    if stems and {"drums", "bass", "other"} <= stems.keys():
        ins = [str(stems[k]) for k in ("drums", "bass", "other")]
        graph = "".join(f"[{i}:a]" for i in range(len(ins)))
        graph += f"amix=inputs={len(ins)}:normalize=0[out]"
        common.ffmpeg([*[a for p in ins for a in ("-i", p)],
                       "-filter_complex", graph, "-map", "[out]",
                       "-ar", str(common.SR), "-ac", "2", "-c:a", "pcm_s16le", str(raw)])
    else:
        common.ffmpeg(["-i", str(src), "-filter_complex",
                       "[0:a]pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c1-0.5*c0[cc];"
                       "[0:a]lowpass=f=160,pan=mono|c0=0.5*c0+0.5*c1,volume=1.4[bass];"
                       "[cc][bass]amix=inputs=2:weights=1 1:normalize=0[out]",
                       "-map", "[out]", "-ar", str(common.SR), "-ac", "2",
                       "-c:a", "pcm_s16le", str(raw)])

    target = TARGET_LUFS - KARAOKE_OFFSET_DB
    measured = _measure_loudnorm(raw, target=target)
    out_wav = work / "karaoke.wav"
    _apply_loudnorm(raw, out_wav, measured, target=target)
    common.ffmpeg(["-i", str(out_wav), "-c:a", "libmp3lame", "-b:a", "192k", str(dest)])


def _open_extend(page):
    """Open Remix -> Extend and return True when the panel is up.

    The panel is flaky: the Remix menu can open before Extend is mounted, so
    this retries the whole open sequence. Success is the panel's own
    "Extend <from>-<to>" label, not a text field: the length is a drag range,
    so there is nothing to type.
    """
    for _ in range(3):
        btn = page.locator('button[aria-label="Remix"]').first
        btn.wait_for(state="visible", timeout=30_000)
        btn.click(timeout=15_000)
        page.wait_for_timeout(3500)
        page.evaluate("""() => {
          const els=[...document.querySelectorAll('button,div,span,a,li')]
            .filter(e=>(e.innerText||'').trim()==='Extend');
          if (els.length) els[els.length-1].click();
        }""")
        page.wait_for_timeout(4500)
        if page.locator('textarea[aria-label="Instruction"]').count():
            return True
    return False


def _extend(page, clip_id: str, clips: dict, since: str, exclude: set,
            timeout: float = 420.0, flags: dict | None = None):
    """Open Remix -> Extend and render the song out longer.

    This is the step that reaches the 3.5-5 min brief: the create pass is clamped
    to 3:00, so a seed take is always short. The panel extends by a default step;
    the instruction is what keeps the singer and key the same.
    """
    page.goto(f"https://www.flowmusic.app/song/{clip_id}",
              wait_until="networkidle", timeout=60_000)
    page.wait_for_timeout(5000)

    if not _open_extend(page):
        raise RuntimeError("extend panel did not open")

    instr = page.locator('textarea[aria-label="Instruction"]').first
    instr.click()
    page.keyboard.insert_text(
        "Continue with a final chorus and a gentle outro, same singer and same key")
    page.wait_for_timeout(500)

    page.evaluate("""() => {
      const bs=[...document.querySelectorAll('button,div,a')]
        .filter(e=>(e.innerText||'').trim()==='Generate');
      if (bs.length) bs[bs.length-1].click();
    }""")
    # An extend comes back as an `audio__render_edit` clip, not
    # `audio__extend_song`: Flow re-renders the whole take with the appended
    # section. Waiting only for `audio__extend_song` therefore never saw it, so
    # every extend looked like a failure (the old "16 creates, 0 extends" note)
    # while the clip was in fact produced, complete, and over the floor.
    return _wait_new_clip(page, clips, since, exclude, timeout,
                          kinds=("audio__extend_song", "audio__render_edit"),
                          flags=flags)


def generate(slug: str, *, timeout: float = 480.0, force: bool = False,
             keep_tabs: bool = False) -> dict:
    lyric_path = LYRICS_DIR / f"{slug}.txt"
    if not lyric_path.exists():
        raise SystemExit(f"no lyric file: {lyric_path}")
    out = OUT_DIR / f"song-{slug}.mp3"
    kar = OUT_DIR / f"karaoke-{slug}.mp3"
    if out.exists() and kar.exists() and not force:
        # Existence is not enough: a take from before the floor was enforced can
        # be under 3.5 min and still sit on disk. Rebuild those.
        #
        # An offline bed is not a song either. The keyless lane writes the bed to
        # this exact path, so without this check the bed counts as "already done"
        # and Flow never renders the real take — the song is silently stranded on
        # the instrumental forever (measured 2026-11-14).
        if _seconds(out) >= MIN_SECONDS and not _is_bed(out):
            return {"status": "EXISTS", "file": str(out), "karaoke": str(kar)}
        if _is_bed(out):
            print(f"[warn] {slug}: on-disk master is an offline bed, not a sung "
                  f"song; rendering with Flow", file=sys.stderr)
        else:
            print(f"[warn] {slug}: existing take is {_seconds(out):.1f}s, rebuilding",
                  file=sys.stderr)

    song = parse_lyric(lyric_path)
    if len(song["lyrics"]) > 3000:
        raise SystemExit(f"{slug}: lyrics {len(song['lyrics'])} chars > 3000 limit")

    clips: dict = {}
    flags: dict = {}
    before = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    raw = OUT_DIR / f"song-{slug}.m4a"

    with sync_playwright() as p:
        br, ctx = B.connect(p)
        if not keep_tabs:
            # Only safe when this is the sole worker: sweeping would close a
            # sibling worker's tab mid-generation.
            _sweep_tabs(ctx)
        page = ctx.new_page()
        try:
            _attach_clips(page, clips, flags)

            page.goto(SESSION_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(4000)
            ui = _wait_composer(page)
            if not ui:
                raise B.LoginRequired(B.login_instructions("Google Flow Music"))

            has_lyrics = ui == "lyrics"
            if has_lyrics:
                # Instrumental must be off: this pack needs a sung vocal.
                sw = page.locator('button[aria-label="Toggle instrumental mode"]').first
                if sw.count() and sw.get_attribute("aria-checked") == "true":
                    sw.click()
                    page.wait_for_timeout(500)

                _open_compose(page)
                _expand(page, "Lyrics")
                _expand(page, "Sound")
                page.fill('textarea[aria-label="Sound description"]', style_for(song["meta"], slug))
                page.fill('textarea[aria-label="Lyrics"]', song["lyrics"])
                _set_advanced(page, length=CREATE_LENGTH, bpm=meta_bpm(song["meta"]))
                page.wait_for_timeout(800)

                page.get_by_role("button", name="Generate", exact=True).click()
                base = _wait_new_clip(page, clips, before, exclude=set(), timeout=timeout,
                                      flags=flags)
            else:
                prompt = (
                    f"Create a complete Thai song titled "
                    f"'{song['meta'].get('TITLE', slug)}'. "
                    f"Style: {style_for(song['meta'], slug)}. "
                    "Use these lyrics exactly, keep every section tag, and make "
                    f"the chorus a strong hook:\n\n{song['lyrics']}"
                )
                base = _chat_create(page, clips, before, prompt, timeout, flags)
                if float(((base.get("duration") or {}).get("value") or 0)) < MIN_SECONDS:
                    base = _chat_extend(page, base, clips, timeout, flags)

            if not base:
                page.screenshot(path=str(ROOT / "work" / f"fail-{slug}.png"))
                if flags.get("rate_limited"):
                    raise B.RateLimited(slug)
                raise TimeoutError(f"{slug}: no completed create clip in {timeout:.0f}s")
            _download(page, base, raw)
            _cover(page, base, COVER_DIR / f"cover-{slug}.jpg")

            source = raw
            current = _seconds(raw)
            junk = []
            master = base
            extended = False
            # Create is clamped near 3:00 and one Extend adds a fixed ~60s
            # step, so a single extend lands under the floor. Extend again,
            # each time on the newest clip, until the running take clears
            # the brief. Both composers need this: the chat one (the 2026-12
            # UI) creates ~153 s and its single extend returns ~194 s, so
            # gating the loop on `has_lyrics` threw away every chat take and
            # production stopped (2026-12-31, song 98: TOO_SHORT 194.3 s).
            for attempt in range(MAX_EXTENDS):
                if current >= MIN_SECONDS:
                    break
                if attempt == 0:
                    # Step out of the create's own rate bucket before asking
                    # for an extend; see EXTEND_REST_S.
                    print(f"[info] {slug}: resting {EXTEND_REST_S}s before extend",
                          file=sys.stderr)
                    time.sleep(EXTEND_REST_S)
                since2 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                flags["rate_limited"] = False
                try:
                    if has_lyrics:
                        ext = _extend(page, master["id"], clips, since2,
                                      {master["id"]}, flags=flags)
                    else:
                        ext = _chat_extend(page, master, clips, timeout, flags)
                except Exception as exc:  # the panel is flaky; keep what we have
                    print(f"[warn] {slug}: extend {attempt + 1} failed: {exc}",
                          file=sys.stderr)
                    ext = None
                if not ext:
                    if flags.get("rate_limited"):
                        raise B.RateLimited(slug)
                    page.screenshot(path=str(ROOT / "work" / f"extfail-{slug}.png"))
                    break
                part = raw.with_name(f"{slug}-ext{attempt + 1}.m4a")
                _download(page, ext, part)
                _cover(page, ext, COVER_DIR / f"cover-{slug}.jpg")
                junk.append(part)
                pd = _seconds(part)
                if pd > current + 5:
                    # A full re-render, already longer: use it whole.
                    source, current = part, pd
                else:
                    # Only the appended tail came back: splice it on.
                    merged = part.with_name(part.stem + "-merged.m4a")
                    _join(source, part, merged)
                    junk.append(merged)
                    source, current = merged, _seconds(merged)
                master = ext
                extended = True
        finally:
            # A failed run must not leave its tab behind: a dozen orphaned tabs
            # makes the next run's CDP calls time out.
            page.close()

    if not raw.exists() or raw.stat().st_size == 0:
        raise RuntimeError(f"{slug}: empty download")

    # `source` is already the longest form the extends produced (a re-render or a
    # spliced tail), built inside the loop above.
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
         "-codec:a", "libmp3lame", "-qscale:a", "2", str(out)],
        check=True,
    )
    for part in junk:
        part.unlink(missing_ok=True)
    raw.unlink(missing_ok=True)

    # A take below the floor is not a song for this pack. Writing it would make
    # the batch skip the slug forever (it resumes on "song-*.mp3 exists"), so a
    # short take is discarded and reported as retryable instead.
    dur = _seconds(out)
    if dur < MIN_SECONDS:
        out.unlink(missing_ok=True)
        if flags.get("rate_limited"):
            raise B.RateLimited(slug)
        raise B.TooShort(slug, dur)

    # The clip id that ends up being the master is the one to split. This is a
    # plain read, so a throttle on generation does not affect it.
    master_id = master["id"]
    _save_clip_meta(master, OUT_DIR / f"clipmeta-{slug}.json")
    stem_dir = OUT_DIR / f"stems-{slug}"
    with sync_playwright() as p2:
        br2, ctx2 = B.connect(p2)
        pg2 = ctx2.new_page()
        try:
            stems = _stems(pg2, master_id, stem_dir)
        finally:
            pg2.close()
    _karaoke(out, kar, stems=stems)
    _require_voice(out, kar, slug, stems)
    return {"status": "CREATED", "file": str(out), "karaoke": str(kar),
            "seconds": round(dur, 1), "bytes": out.stat().st_size,
            "clip_id": base["id"], "extended": extended}


def _stem_rms(path: Path) -> float:
    """RMS of one stem, for asking whether the vocal stem actually sings."""
    import numpy as np  # noqa: PLC0415

    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "22050",
         "-f", "f32le", "-"], capture_output=True, check=False)
    if out.returncode != 0 or not out.stdout:
        return 0.0
    x = np.frombuffer(out.stdout, dtype=np.float32)
    return float(np.sqrt((x.astype(np.float64) ** 2).mean())) if x.size else 0.0


def _require_voice(song: Path, kara: Path, slug: str, stems: dict | None) -> None:
    """Refuse a take that carries no voice, and leave nothing behind.

    Flow returns an instrumental often enough to matter even with Instrumental
    mode switched off, and the karaoke is built from the same stems — so a
    vocal-less take has a karaoke identical to itself. Nine masters were written
    that way and six reached a compilation album before anyone heard it (K,
    2026-12-03: "เพลงที่มีแต่ดนตรีเอาไปใส่อัลบั้มรวมนี่หลุดอัพได้ยังไง").

    Two questions, cheapest first: does the vocal stem carry energy, and does
    the finished master differ from its karaoke at all.
    """
    import sys as _sys  # noqa: PLC0415
    _sys.path.insert(0, str(ROOT.parent / "ops"))
    import vocal_gate  # noqa: PLC0415

    if stems and stems.get("vocals"):
        rms = _stem_rms(stems["vocals"])
        if rms < 1e-4:
            for f in (song, kara):
                f.unlink(missing_ok=True)
            print(json.dumps({"status": "NO_VOCAL", "slug": slug,
                              "why": f"vocal stem is silent (rms {rms:.2e})"}))
            raise SystemExit(6)
    r = vocal_gate.twin_correlation(song)
    if r is not None and r > vocal_gate.LIMITS["twin_max"]:
        for f in (song, kara):
            f.unlink(missing_ok=True)
        print(json.dumps({"status": "NO_VOCAL", "slug": slug,
                          "why": f"master matches its karaoke (r={r:.3f})"}))
        raise SystemExit(6)


def _karaoke_only(slug: str) -> int:
    """Rebuild one karaoke mp3 from what is already on disk. No Flow, no credits.

    A karaoke fix (a loudness-contract change, say) should not cost a generation,
    so this reuses the saved stems when they exist and the song mix otherwise.
    """
    song = OUT_DIR / f"song-{slug}.mp3"
    if not song.exists():
        print(f"no song on disk for {slug}", file=sys.stderr)
        return 1
    want = {"drums", "bass", "other"}
    stem_dir = OUT_DIR / f"stems-{slug}"
    found = {p.stem: p for p in stem_dir.iterdir()} if stem_dir.is_dir() else {}
    stems = found if want <= found.keys() else None
    dest = OUT_DIR / f"karaoke-{slug}.mp3"
    _karaoke(song, dest, stems=stems)
    print(json.dumps({"status": "KARAOKE_REBUILT", "slug": slug, "file": str(dest),
                      "stems": bool(stems), "lufs": common.integrated_lufs(dest)},
                     ensure_ascii=False))
    return 0


def _is_bed(path: Path) -> bool:
    """True when `path` is our offline real-instrument bed, not a Flow render.

    The keyless lane writes its bed to the same `song-<slug>.mp3` path a Flow
    render uses, so without this the bed is mistaken for a finished song and
    blocks the real render. Delegates to `provenance.is_bed`, which keys off the
    sample rate (a Flow master is 48 kHz, a rendered bed is `common.SR`).
    """
    try:
        import provenance  # noqa: PLC0415
        return provenance.is_bed(path)
    except Exception:  # noqa: BLE001 - a bed check must never block a render
        return False


def _bed_seed(slug: str) -> int:
    """A stable per-song seed for the offline bed.

    Keyed off the song's own arrangement id, so two songs in one mood get
    different melodies and re-rendering the same song reproduces its bed.
    """
    import hashlib  # noqa: PLC0415

    import arrangement  # noqa: PLC0415

    try:
        sig = arrangement.signature_for(slug)
        basis = f"{sig.get('id', '')}-{slug}"
    except Exception:  # noqa: BLE001 - a seed must never block a render
        basis = slug
    return int(hashlib.sha256(basis.encode("utf-8")).hexdigest()[:8], 16)


def _offline_bed(slug: str, force: bool = False) -> dict:
    """A keyless song master: lyrics + a real-instrument bed, no Flow Music.

    Flow Music has no API and its browser session expires, so on a fresh pod the
    release rail stops at "sign in" — a K-dependency in the song engine itself.
    This is the Rule #1 fallback: `aeris938-1/scripts/make_music.py` renders a
    mood bed offline with `soundfont` (a SoundFont of recorded instruments
    through fluidsynth — deterministic, royalty-free, no login), and the existing
    karaoke path still burns the lyrics onto it. It is deliberately opt-in
    (`--offline`) so a normal run never silently downgrades a real Flow render to
    a bed; a release that *has* to happen, however, no longer has to wait for K.
    """
    import make_music  # noqa: PLC0415

    lyric = LYRICS_DIR / f"{slug}.txt"
    if not lyric.exists():
        raise SystemExit(f"no lyric: {lyric}")
    meta = parse_lyric(lyric)["meta"]
    mood = (meta.get("mood") or "calm").strip().lower()
    if mood not in make_music.MOODS:
        mood = "calm"
    key = (meta.get("key") or "C").strip() or "C"
    # A bed is keyed by (mood, key) in the library, so two songs in one mood used
    # to share one file: the offline lane shipped five songs that were two files,
    # which is K's "ดนตรีห้ามซ้ำกัน" violation (measured 2026-11-14). The bed id
    # carries the slug and a seed derived from the song's own arrangement, so each
    # song gets its own music.
    bed_key = f"{key}-{slug}"
    seed = _bed_seed(slug)
    # 240, not 210: the real-instrument renderer returns ~11 s less than it is
    # asked for (fluidsynth fills fewer frames than the nominal bar count), so a
    # 210 s request lands at ~199 s — under the pack's 3.5-minute floor and red in
    # the duration test. Measured 2026-11-14: 240 s in, 228.6 s out.
    bed = make_music.make(mood, bed_key, duration=240.0, force=force, seed=seed)
    src = Path(make_music.__file__).resolve().parent.parent / bed["entry"]["file"]
    # The `song-` prefix is not decoration: the catalogue, the share pack, the
    # media release and release.py all key off `song-<slug>.mp3`. A bare
    # `<slug>.mp3` is invisible to every one of them, so the keyless lane looked
    # like it worked and produced nothing the rest of the pipeline could see.
    out = OUT_DIR / f"song-{slug}.mp3"
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out)
    # The bed has no vocal, so it is also the instrumental bed a clip with
    # narration wants.
    shutil.copyfile(src, OUT_DIR / f"karaoke-{slug}.mp3")
    rec = {"slug": slug, "status": "OFFLINE_BED",
           "source": bed["entry"].get("source", "soundfont-sampler"),
           "mood": mood, "file": str(out)}
    print(json.dumps(rec, ensure_ascii=False))
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("slug", nargs="?")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--offline", action="store_true",
                    help="make a keyless real-instrument master (no Flow Music, no login)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--karaoke-only", action="store_true",
                    help="rebuild the karaoke mix from local stems/song; no Flow, no credits")
    ap.add_argument("--keep-tabs", action="store_true",
                    help="do not sweep other tabs; set when workers run in parallel")
    ap.add_argument("--check", action="store_true",
                    help="verify every lyric MOOD has a style, then exit")
    args = ap.parse_args()
    if args.check:
        used = _moods_in_use()
        missing = {m for m in used if m not in STYLE}
        for mood in sorted(used):
            mark = "ok " if mood in STYLE else "MISSING"
            print(f"  {mark:8} {mood}")
        if missing:
            print(f"\n{len(missing)} mood(s) would fall back to 'sad': "
                  f"{', '.join(sorted(missing))}", file=sys.stderr)
            return 1
        print(f"\nall {len(used)} moods have their own style")

        short = []
        for f in sorted(LYRICS_DIR.glob("*.txt")):
            n = _sung_line_count(f)
            if n < MIN_SUNG_LINES:
                short.append((f.stem, n))
        if short:
            print(f"\n{len(short)} lyric(s) are too short to fill the brief "
                  f"(need {MIN_SUNG_LINES}+ sung lines):", file=sys.stderr)
            for slug, n in short:
                print(f"  {n:3} lines  {slug}", file=sys.stderr)
            return 1
        print(f"all lyrics have {MIN_SUNG_LINES}+ sung lines")
        # K, 2026-11-23: "เพอร์เฟกต์" came back with the wrong stress — the model
        # reads a Latin word as English and bends the Thai line around it. A sung
        # line must be Thai only; the loanword goes, not the note.
        latin = []
        for f in sorted(LYRICS_DIR.glob("*.txt")):
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                t = line.strip()
                if not t or t.startswith("#") or (t.startswith("[") and t.endswith("]")):
                    continue
                if re.search(r"[A-Za-z]", t):
                    latin.append((f.stem, n, t))
        if latin:
            print(f"\n{len(latin)} sung line(s) carry a Latin word the model will "
                  f"sing as English:", file=sys.stderr)
            for slug, n, t in latin[:10]:
                print(f"  {slug}:{n}  {t}", file=sys.stderr)
            return 1
        print("every sung line is Thai only")
        return 0
    if args.list:
        for f in sorted(LYRICS_DIR.glob("*.txt")):
            print(f.stem)
        return 0
    if not args.slug:
        ap.error("need a slug (or --list)")
    if args.offline:
        return 0 if _offline_bed(args.slug, force=args.force) else 1
    if args.karaoke_only:
        return _karaoke_only(args.slug)
    try:
        r = generate(args.slug, force=args.force, keep_tabs=args.keep_tabs)
    except B.LoginRequired as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except B.RateLimited:
        print(json.dumps({"status": "RATE_LIMITED", "slug": args.slug}))
        return 4
    except B.TooShort as exc:
        print(json.dumps({"status": "TOO_SHORT", "slug": args.slug,
                          "seconds": round(exc.seconds, 1)}))
        return 5
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
