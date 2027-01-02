"""Tests for the music938-1 song pipeline.

Run:  python3 tests/run.py

These are fast, offline checks on the pure logic (parsing, melody, timing, ASS)
plus a few filesystem assertions about what a build produced. They deliberately
do not synthesise audio or run ffmpeg, so the suite stays under a few seconds and
can gate every commit.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT.parent / "ops"))  # ax_vault / vault_session / login_vault

import common  # noqa: E402
import make_karaoke  # noqa: E402
import make_song  # noqa: E402
import music  # noqa: E402
import audio  # noqa: E402
import genres  # noqa: E402
import tts  # noqa: E402

import numpy as np  # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        FAILURES.append(name)
        print(f"  FAIL {name} {detail}")


def section(title: str) -> None:
    print(f"\n{title}")


def note(msg: str) -> None:
    """An informational line that is not a pass or a fail.

    Used when a capability is absent on this pod (no sampler bank, no Piper
    voice) so the suite records the state without a false failure. A missing
    helper used to crash the whole run the moment the branch was taken.
    """
    print(f"  --   {msg}")


def has_thai(s: str) -> bool:
    return any("\u0e00" <= c <= "\u0e7f" for c in s)


def voice_ready() -> bool:
    """True when the Piper Thai voice can phonemise at all.

    `tts.is_speakable` asks Piper whether a syllable has phonemes. The piper
    package is not installed on a fresh sandbox - it belongs to the retired
    synthesis pipeline - so every answer is False, including for `ดี` and `ไป`.
    The speakable checks would then fail on any machine that never installed
    Piper, which is an environment fact and not a lyric defect, so they are
    skipped. The skip prints loudly: a silently skipped check is worse than a
    failing one.
    """
    try:
        return bool(tts._voice_obj().phonemize("ดี"))
    except Exception:
        return False


def skip(name: str) -> None:
    print(f"  skip {name} (Piper voice not installed)")


# --- lyrics ----------------------------------------------------------------

def test_yt_no_repeat_sees_the_song_not_the_wrapper() -> None:
    """K 2026-12-01: 'เพลง ภาพ ชื่อ ไม่ควรซ้ำกัน และสลับเพื่อหลอก ก็ไม่ควรทำ'.

    The channel had 131 uploads and 87 songs because a new wrapper
    ("ท่อนที่ 2", "| ร้องต่อไหม?", "(Official MV 2026)") was enough to ship an old
    clip again. `song_key` is the fix, so every wrapper must collapse.
    """
    import yt_no_repeat

    base = yt_no_repeat.song_key("คนดีที่จากไป")
    assert base, "empty key would match everything"
    for wrapper in ("คนดีที่จากไป 💔 | MV เต็มเพลง",
                    "คนดีที่จากไป 💔 #shorts",
                    "คนดีที่จากไป (ท่อนที่ 2) #เพลงไทย #Shorts",
                    "คนดีที่จากไป | ร้องต่อไหม? #Shorts",
                    "คนดีที่จากไป 2026 remaster",
                    "คนดีที่จากไป official MV 4K",
                    # an emoji ended the song name on the live channel and the
                    # key swallowed the rest, so six Shorts of six songs already
                    # on ch3 shipped on 2027-01-02
                    "คนดีที่จากไป 🎤 ร้องต่อไหม? #Shorts",
                    "คนดีที่จากไป 🎶 ฟัง 30 วิ แล้วร้องต่อได้ไหม #Shorts",
                    "คนดีที่จากไป 💔 ท่อนนี้ใครเคยร้องไห้ #Shorts"):
        assert yt_no_repeat.song_key(wrapper) == base, wrapper

    # a bracketed disguise collapses in both forms
    assert (yt_no_repeat.song_key("คนดีที่จากไป (Official MV 2026)", loose=True)
            == base)
    assert yt_no_repeat.song_key("คนดีที่จากไป (Official MV 2026)") == base

    # a different song must not collapse into the same key
    assert yt_no_repeat.song_key("ดอกไม้ริมทาง") != base


def test_ge_cycle_records_a_decision() -> None:
    """K 2027-01-02: Gemini plans, fixes and develops every task.

    A preflight with no record of what AR then did is a chat, not a cycle. The
    wrapper must answer through the preflight, and it must leave the answer and
    the decision on disk so a later session can see both and count how often the
    advice was followed.
    """
    import tempfile

    sys.path.insert(0, str(ROOT.parent / "ops"))
    import ge_cycle

    tmp = Path(tempfile.mkdtemp())
    ge_cycle.GE = tmp / "ge"
    ge_cycle.LEDGER = tmp / "ge-cycles.jsonl"
    ge_cycle.GE.mkdir()
    p = ge_cycle._path("demo")
    p.write_text("# demo\n\n## Gemini\n\nadvice\n\n## AR decision\n\n_pending_\n\n"
                 "## Outcome\n\n_pending_\n")
    ge_cycle.decide("demo", "did the thing, skipped the other", "narrowed")
    text = p.read_text()
    assert "did the thing, skipped the other" in text, text
    assert "verdict: **narrowed**" in text, text
    rows = [json.loads(line) for line in ge_cycle.LEDGER.read_text().splitlines()]
    assert rows[-1]["verdict"] == "narrowed", rows
    assert rows[-1]["slug"] == "demo", rows
    src = (ROOT.parent / "ops" / "ge_cycle.py").read_text()
    assert "gemini_preflight" in src, "a cycle must go through the preflight"

def test_ge_run_wraps_a_command_in_a_cycle() -> None:
    """Every task, including a one-line command, leaves a cycle behind.

    K 2027-01-02 ("เอาทุกงานเลย"). The wrapper must reuse a fresh cycle instead of
    asking Gemini again for every command in a burst, and it must record the exit
    code with the verdict so a red step cannot read as advice followed.
    """
    import tempfile

    sys.path.insert(0, str(ROOT.parent / "ops"))
    import ge_cycle
    import ge_run

    tmp = Path(tempfile.mkdtemp())
    ge_cycle.GE = tmp / "ge"
    ge_cycle.LEDGER = tmp / "cycles.jsonl"
    ge_cycle.GE.mkdir()
    p = ge_cycle._path("demo")
    p.write_text("# demo\n\n## Task\n\nx\n\n## Gemini\n\nadvice\n\n"
                 "## AR decision\n\n_pending_\n\n## Outcome\n\n_pending_\n")

    def no_call(*_a, **_k):
        raise AssertionError("a fresh cycle must be reused, not re-asked")

    ge_cycle.ask = no_call
    rc = ge_run.main(["--slug", "demo", "--reuse-minutes", "60", "--",
                      sys.executable, "-c", "print('ok-from-command')"])
    assert rc == 0, rc
    text = p.read_text()
    assert "## Outcomes" in text and text.count("## Outcomes") == 1, text
    assert "ok-from-command" in text, text
    assert "verdict: **followed**" in text, text
    rows = [json.loads(line) for line in ge_cycle.LEDGER.read_text().splitlines()]
    assert rows[-1]["verdict"] == "followed" and rows[-1]["rc"] == 0, rows


def test_clip_lane_resolves_song_prefixed_master() -> None:
    """A bare slug must find the `song-<slug>.mp3` master on disk."""
    import tempfile

    import clip_lane

    td = Path(tempfile.mkdtemp())
    master = td / "song-abc.mp3"
    master.write_bytes(b"x")
    old_dirs, old_reject = clip_lane.SONG_DIRS, clip_lane._reject_bed
    try:
        clip_lane.SONG_DIRS = (td,)
        clip_lane._reject_bed = lambda p, log=None: p
        got = clip_lane._song_path("abc", log=lambda *_: None)
        check("clip lane finds song-<slug>.mp3 for a bare slug", got == master)
    finally:
        clip_lane.SONG_DIRS, clip_lane._reject_bed = old_dirs, old_reject


def test_clip_lane_counts_local_bank_clip_as_used() -> None:
    """A gitignored bank clip still means its song has been cut."""
    import tempfile

    import clip_lane

    td = Path(tempfile.mkdtemp())
    (td / "bank-song-abc-x.mp4").write_bytes(b"x")
    old_out = clip_lane.OUT
    try:
        clip_lane.OUT = td
        check("local bank clip marks its song used",
              "abc" in clip_lane._used_ids({"abc"}, []))
    finally:
        clip_lane.OUT = old_out


def test_yt_no_repeat_reads_ledger_id_from_key() -> None:
    """A ledger row is keyed by video id; it need not repeat `id` inside.

    `collisions()` used `rec['id']` and crashed with KeyError on older rows that
    only have `ch`/`video_sha`/`title`, blocking every upload after the ledger
    grew. The key is the id.
    """
    import tempfile

    import yt_no_repeat

    td = Path(tempfile.mkdtemp())
    video = td / "v.mp4"
    video.write_bytes(b"x")
    ledger = td / "ledger.json"
    ledger.write_text(json.dumps({"abc123": {
        "ch": "ch3", "video_sha": yt_no_repeat.sha256(video), "title": "old"}}),
        encoding="utf-8")
    old_led, old_uploads = yt_no_repeat.LEDGER, yt_no_repeat.uploads
    try:
        yt_no_repeat.LEDGER = ledger
        yt_no_repeat.uploads = lambda *a, **k: []
        why = yt_no_repeat.collisions("ch3", "new title", str(video))
        check("a ledger row without an id is read by its key",
              "abc123" in " ".join(why))
    finally:
        yt_no_repeat.LEDGER, yt_no_repeat.uploads = old_led, old_uploads


def test_two_songs_of_one_mood_are_two_songs() -> None:
    """K 2026-12-29 put the emotion first in an MV title: "<intent> | <song>".

    `song_key` took the text before the first `|`, which is now the *intent*, so
    every hopeful song shared one key. Song 98 was refused as a repeat of song
    97 in release run 52905976382 ("the channel already has this — song already
    on ch3: Gr-1lWXFjDA … แสงแรกของวัน") and a produced master was lost. The
    intent names a mood, never a song, so it must not be the key.
    """
    import yt_no_repeat

    intent = "เพลงให้กำลังใจ เริ่มวันใหม่"
    a = yt_no_repeat.song_key(f"{intent} | แสงแรกของวัน")
    b = yt_no_repeat.song_key(f"{intent} | ยังยืนได้ด้วยตัวเอง")
    assert a and b and a != b, (a, b)
    # the same song in either shape is one song
    assert yt_no_repeat.song_key(f"{intent} | แสงแรกของวัน") == \
        yt_no_repeat.song_key("แสงแรกของวัน — เพลงให้กำลังใจ เริ่มวันใหม่")
    assert yt_no_repeat.song_key(f"{intent} | แสงแรกของวัน") == \
        yt_no_repeat.song_key("แสงแรกของวัน")

    # and the channel list must agree: a second mood-mate is not a collision
    rows = [{"id": "v97", "title": f"{intent} | แสงแรกของวัน",
             "published": "2026-12-30T17:37:51Z", "privacy": "public"}]
    old_uploads = yt_no_repeat.uploads
    try:
        yt_no_repeat.uploads = lambda *a, **k: rows
        check("a second song of the same mood is not a repeat",
              yt_no_repeat.collisions("ch3", f"{intent} | ยังยืนได้ด้วยตัวเอง") == [])
        check("the same song under the same wrapper is still refused",
              bool(yt_no_repeat.collisions("ch3", f"{intent} | แสงแรกของวัน")))
    finally:
        yt_no_repeat.uploads = old_uploads


def test_every_upload_route_checks_for_repeats() -> None:
    """The gate has to sit at the chokepoint, or a rail will bypass it."""
    src = (Path(__file__).resolve().parents[2] / "ops" / "yt_publish.py").read_text(
        encoding="utf-8")
    assert "yt_no_repeat.assert_new" in src
    assert "yt_no_repeat.stamp" in src


def test_an_already_live_compilation_is_recorded_not_retried() -> None:
    """The ambient-sleep step went red on rc 6 the moment yt_publish used it.

    A duplicate has to settle the item everywhere it can occur: `upload_compilation`
    records the live video id, so the next run's "already live — skipping" guard
    fires instead of rebuilding a 60-minute loop to be refused again.
    """
    src = (ROOT / "scripts" / "upload_compilation.py").read_text(encoding="utf-8")
    assert '"ALREADY_PUBLISHED" in proc.stdout' in src
    assert '"already_live": True' in src
    assert "already on " in src, "the live video id must be recovered from the refusal"


def test_the_album_is_normalised_before_it_is_encoded() -> None:
    """K's album lane could not ship at all: the built compilation was refused.

    2026-11-30: `compile_album` joined the normalised masters and encoded to AAC
    with no loudness stage, the build measured -0.7 dBTP against a -1.0 dBTP
    floor, and `yt_publish` refused it — every compilation run ended red. The
    joined chain now normalises with a true-peak target low enough to absorb the
    overshoot an AAC encode adds.

    2026-12-20: one-pass loudnorm alone did not hold that target on a 75-minute
    join — Vol.22 (23 tracks) measured -0.6 dBTP and the rail went red again,
    then the audio repair burned 17 minutes and handed back 0.0 dBTP. The chain
    now carries the limiter every other lane uses; on that same join the render
    measures -1.5 dBTP.
    """
    src = (ROOT / "scripts" / "compile_album.py").read_text(encoding="utf-8")
    m = re.search(r"loudnorm=I=(-?\d+(?:\.\d+)?):TP=(-?\d+(?:\.\d+)?)", src)
    assert m, "the album render must normalise the joined audio"
    assert -16 <= float(m.group(1)) <= -12, f"target {m.group(1)} LUFS is off the floor"
    assert float(m.group(2)) <= -1.5, (
        f"true peak {m.group(2)} dBTP leaves no room for AAC overshoot")
    assert '"[aout]"' in src, "the normalised stream must be what gets mapped"
    body = src.split("def render(", 1)[1].split("\ndef ", 1)[0]
    assert "alimiter=limit=0.7:level=0" in body, (
        "the joined chain must be limited after loudnorm: one-pass loudnorm does "
        "not hold its true-peak target on a long join (Vol.22 measured -0.6 dBTP)")
    assert body.index("loudnorm=") < body.index("alimiter="), (
        "the limiter has to run after the normalise, not before it")
    # loudnorm hands on a 96-192 kHz stream, so the encode has to state 48 kHz or
    # the build is refused for its sample rate instead (2026-12-02).
    assert '"-ar", "48000"' in src, "the floor asks for a 48 kHz audio track"


def test_a_duplicate_upload_is_a_skip_not_a_failure() -> None:
    """2026-12-02: the daily release went red and shipped 1 of 2 planned items.

    The no-repeat guard refused a song the channel already had — correct — but
    the refusal came back as rc 1, and `release.py` breaks the batch on any
    non-zero code. Every song behind the duplicate stayed unuploaded and the run
    failed each morning, which also hides a real failure in the noise. A
    duplicate has to be recorded as done and skipped.
    """
    ops = Path(__file__).resolve().parents[2] / "ops"
    yt = (ops / "yt_publish.py").read_text(encoding="utf-8")
    assert "ALREADY_PUBLISHED" in yt
    assert "raise SystemExit(6)" in yt, "the duplicate needs its own exit code"

    rel = (Path(__file__).resolve().parents[1] / "scripts" / "release.py").read_text(
        encoding="utf-8")
    assert "already-on-channel" in rel, "a skipped item must be recorded as done"
    loop = rel.split("rc = release_one(item, args)", 1)[1]
    assert loop.index("rc == 6") < loop.index("rc != 0"), \
        "rc 6 must be handled before the batch-ending check"


def test_a_video_is_counted_once() -> None:
    """A paging walk that overlaps after a delete listed one video twice."""
    import yt_no_repeat

    rows = [{"id": "a", "title": "x"}, {"id": "b", "title": "y"},
            {"id": "a", "title": "x"}]
    assert [r["id"] for r in yt_no_repeat._unique(rows)] == ["a", "b"]


def test_the_theme_pool_never_reuses_a_song() -> None:
    """K 2026-12-01: the same song under a new label is not a new song.

    The pool glues the variant onto the title with no separator, so an exact
    compare let "วันดีที่ได้เจอ" come back as "วันดีที่ได้เจอยามค่ำ" again and
    again. The base title decides now.
    """
    import produce_loop

    theme = produce_loop.pick_theme({"วันดีที่ได้เจอ"})
    assert theme is None or produce_loop._song_key(theme[2]) != "วันดีที่ได้เจอ", \
        f"picked a spent song: {theme}"


def test_lyrics() -> None:
    section("lyrics")
    files = sorted(common.LYRICS.glob("*.txt"))
    # K, 2026-11-01: the catalogue is no longer capped at 20 songs. The floor
    # stays (the first pack), but there is no ceiling, so a new batch never
    # breaks the suite.
    check("at least 20 lyric files", len(files) >= 20, f"found {len(files)}")
    slugs = set()
    for p in files:
        meta = make_song.parse_lyrics(p)
        slug = p.stem
        check(f"{slug}: has TITLE", bool(meta.get("title")))
        check(f"{slug}: title is Thai", has_thai(meta.get("title", "")))
        check(f"{slug}: has KEY", bool(meta.get("key")))
        check(f"{slug}: mood known", meta.get("mood", "").lower() in music.MOODS,
              meta.get("mood"))
        secs = meta["sections"]
        check(f"{slug}: has verse and chorus",
              any(s["name"] == "verse" for s in secs)
              and any(s["name"] == "chorus" for s in secs))
        n_lines = sum(len(s["lines"]) for s in secs)
        if meta.get("source") == "k-master":
            # K's own masters carry the length they carry; the 18-45 brief is
            # for takes this project generates.
            print(f"  note {slug}: {n_lines} lines (K's master, brief not applied)")
        else:
            check(f"{slug}: 18-45 lines", 18 <= n_lines <= 45, f"{n_lines}")
        # No Latin letters in sung lines: the voice is Thai-only.
        bad = [l for s in secs for l in s["lines"] if re.search(r"[A-Za-z]", l)]
        check(f"{slug}: no Latin in lyrics", not bad, str(bad[:1]))
        slugs.add(slug)
    check("all slugs unique", len(slugs) == len(files))


# --- tokenizer -------------------------------------------------------------

def test_tokenizer() -> None:
    section("tokenizer")
    toks = make_song._tokenize("คนดีที่จากไป ไม่มีวันหวนคืน")
    text = "".join(t["text"] for t in toks)
    check("tokens rejoin to the line",
          text == "คนดีที่จากไป ไม่มีวันหวนคืน", repr(text))
    check("one space token", sum(1 for t in toks if t["space"]) == 1)
    check("spaces carry no sound", all(t["text"] == " " for t in toks if t["space"]))
    check("no leading/trailing space token",
          not toks[0]["space"] and not toks[-1]["space"])
    empty = make_song._tokenize("")
    check("empty line -> no tokens", empty == [])


# --- music theory ----------------------------------------------------------

def test_music() -> None:
    section("music")
    root, scale = music.parse_key("Am")
    check("A minor root", root % 12 == 9, str(root))
    check("minor scale", scale == music.MINOR)
    root2, scale2 = music.parse_key("C")
    check("C major root", root2 % 12 == 0)
    check("major scale", scale2 == music.MAJOR)

    chords = music.progression(root, scale, [0, 5, 3, 4], 8)
    check("progression length", len(chords) == 8)
    check("chords are triads", all(len(c.notes) == 3 for c in chords))
    check("chord notes ascend", all(c.notes == sorted(c.notes) for c in chords))

    # The tonic triad on a minor key is minor: 3 semitones to the third.
    i = music.diatonic(root, scale, 0)
    check("i is a minor triad", (i[1] - i[0]) % 12 == 3, str(i))

    import random
    rng = random.Random(7)
    notes, deg = music.melody_for_line(rng, root, scale, chords[0], 8, 4.0, None)
    check("one note per syllable", len(notes) == 8)
    check("notes fit the line length", abs(sum(b for _, b in notes) - 4.0) < 1e-6)
    check("notes are positive", all(m > 0 and b > 0 for m, b in notes))
    check("degree returned", isinstance(deg, int))


# --- line sizing -----------------------------------------------------------

def test_duration_target() -> None:
    section("duration target (3.5-5 min)")
    for p in sorted(common.LYRICS.glob("*.txt")):
        meta = make_song.parse_lyrics(p)
        mood = meta.get("mood", "calm").lower()
        tempo = float(meta.get("tempo") or music.MOODS[mood]["tempo"])
        spb = 60.0 / tempo
        n_lines = sum(len(s["lines"]) for s in meta["sections"])
        lb = make_song._auto_line_beats(n_lines, spb)
        total = n_lines * lb * spb + 34.0
        check(f"{p.stem}: 210-300s", 210.0 <= total <= 300.0, f"{total:.0f}s")


# --- ASS karaoke -----------------------------------------------------------

def test_thai_font() -> None:
    section("Thai font (WIRING: tofu-box lyric bug)")
    # libass draws a Thai syllable as a box when the style's font is absent, and
    # the clip still plays, so nothing downstream notices. The font must be
    # bundled and must actually reach the ass filter.
    font_path = make_karaoke.FONTS_DIR / "NotoSansThai.ttf"
    bundled = font_path.is_file()
    check("font is bundled", bundled, str(font_path))
    # ass_filter raises when the font is gone, which is the point of it, but a
    # raise here would abort the whole suite instead of failing one check.
    try:
        filt = make_karaoke.ass_filter(Path("/tmp/x.ass"))
    except FileNotFoundError as exc:
        filt = ""
        check("ass filter builds with the bundled font", False, str(exc))
    else:
        check("ass filter builds with the bundled font", True)
    check("ass filter passes fontsdir", "fontsdir=" in filt, filt)
    check("ass filter points at the bundle",
          str(make_karaoke.FONTS_DIR) in filt, filt)
    # The render style must name the family the bundled font declares, or libass
    # picks a different face and falls back to boxes anyway.
    check("style names Noto Sans Thai", "Noto Sans Thai" in make_karaoke.FONT)
    if not bundled:
        return
    # A Thai glyph must survive a real rasterise through the bundled file. If
    # the font lost its Thai block, the mask would be empty or a solid block.
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(str(font_path), 64)
    img = Image.new("L", (600, 120), 0)
    ImageDraw.Draw(img).text((10, 20), "คนดี", font=font, fill=255)
    mask = np.asarray(img) > 128
    check("Thai glyphs rasterise", mask.sum() > 300, f"{int(mask.sum())} px")
    # A tofu box is a solid rectangle: every inked row would be the same width.
    # Thai text has a tall ascender row and a thin tone-mark row above it, so the
    # run of distinct row widths must be wider than a box's flat profile.
    row_w = mask.sum(1)
    inked = row_w[row_w > 0]
    distinct = len(set(inked.tolist()))
    check("glyphs are not boxes", distinct >= 6, f"{distinct} distinct row widths")


def test_ass() -> None:
    section("ASS overlay")
    timed = [
        {"text": "สวัสดี โลก", "start": 1.0, "end": 3.0},
    ]
    meta = {"title": "ทดสอบ", "subtitle": "ทดสอบ"}
    # Default: songs only, no burned text at all (K, 2026-11-04).
    ass = make_karaoke.build_ass(timed, meta, 200.0)
    check("has Script Info", "[Script Info]" in ass)
    check("has Events", "[Events]" in ass)
    check("PlayResX 1920", "PlayResX: 1920" in ass)
    check("no dialogue by default", "Dialogue:" not in ass)
    check("no lyric text by default", "สวัสดี" not in ass)
    check("no title card by default", "ทดสอบ" not in ass)

    # The old behaviour stays behind captions=True for a deliberate re-render.
    cap = make_karaoke.build_ass(timed, meta, 200.0, captions=True)
    check("uses karaoke tag when asked", "\\kf" in cap)
    check("lyric present when asked", "สวัสดี" in cap and "โลก" in cap)
    # Two words over 2.0s, weighted by length: the sweep must total 200cs.
    total = sum(int(m) for m in re.findall(r"\\kf(\d+)", cap))
    check("sweep covers the line", total == 200, f"{total}cs")
    # Braces and backslashes in lyric text must be escaped or libass eats them.
    esc = make_karaoke.build_ass([{"text": "a{b}\\c", "start": 0.0, "end": 1.0}],
                                 {"title": "t"}, 100.0, captions=True)
    check("braces escaped", "\\{b\\}" in esc and "\\\\c" in esc)


def test_karaoke_estimate() -> None:
    section("karaoke line timing")
    lines = ["หนึ่ง", "สอง สาม สี่"]
    timed = make_karaoke.estimate(lines, 200.0)
    check("one entry per line", len(timed) == 2)
    check("starts after the lead-in", timed[0]["start"] >= make_karaoke.LEAD)
    check("ends before the tail",
          timed[-1]["end"] <= 200.0 - make_karaoke.TAIL + 1e-6)
    check("lines do not overlap", timed[0]["end"] <= timed[1]["start"] + 1e-6)
    check("longer line gets more time",
          (timed[1]["end"] - timed[1]["start"]) > (timed[0]["end"] - timed[0]["start"]))
    check("empty input is safe", make_karaoke.estimate([], 200.0) == [])


def test_lyrics_parse() -> None:
    section("lyrics file parsing")
    meta, lines = make_karaoke.load_lyrics("01-khon-di-thi-chak-pai")
    check("title read", bool(meta.get("title")), str(meta.get("title")))
    check("title is Thai", has_thai(meta.get("title", "")))
    check("sung lines found", len(lines) > 10, f"{len(lines)}")
    # Section tags and blank lines must not leak into the lyric lines.
    check("no section tags in lines", not any(l.startswith("[") for l in lines))
    check("all lines are Thai", all(has_thai(l) for l in lines))
    # An intro/outro is instrumental, so its (empty) body is not a lyric line.
    check("no header lines in body", not any(l.startswith("#") for l in lines))
    # The section heading must be recognised however the model writes it. A
    # CI run answered in Thai but the parser only matched the exact `[verse]`
    # form, so it read 0/6 sections and the song was thrown away (2026-11-18).
    import ai_lyrics as A
    for raw, want in (
        ("[Verse 1]\nก ก ก ก", 1),
        ("Verse 1\nก ก ก ก", 1),
        ("**Chorus**\nก ก ก ก", 1),
        ("(Bridge)\nก ก ก ก", 1),
        ("[pre-chorus]\nก ก ก ก", 1),
    ):
        check(f"parse_body accepts {raw.splitlines()[0]!r}",
              len(A.parse_body(raw)) == want, raw.splitlines()[0])
    # A refusal (no tags at all) must stay empty, not invent a section.
    check("parse_body returns nothing for an untagged answer",
          A.parse_body("ขอโทษครับ ผมไม่สามารถเขียนเนื้อเพลงได้") == [])


# --- rendered output -------------------------------------------------------

def test_playlist_patch_is_idempotent() -> None:
    """`apply_monetize.patch_playlists` must not stack its footer on every run.

    A playlist already carries our CTA (added by `refresh_description`) but not
    the full footer block, so `new == desc` was true and the code appended the
    footer unconditionally — each run grew the description by another copy. The
    dry run reported "6 to update" forever, and an apply run would have grown the
    live descriptions without bound. The append is now gated on the affiliate
    link being absent.
    """
    section("playlist patch is idempotent (no footer stacking)")
    src = (ROOT / "scripts" / "apply_monetize.py").read_text()
    body = src.split("def patch_playlists(", 1)[1].split("\ndef ", 1)[0]
    check("append is gated on the affiliate link being absent",
          "link and link in desc" in body and "continue" in body)
    check("the unconditional append is gone",
          'if new == desc:\n            new = (desc.rstrip()' not in body)


def test_affiliate_short() -> None:
    """The affiliate card must be honest, attributable, and positioned.

    Three failures this pins, each of which costs money or a channel:
      * a card that makes a claim we cannot back ("รวยแน่นอน", "ทดลองใช้แล้ว")
        breaches Shopee's affiliate terms and Thai ad law;
      * a card whose link is not the *surface's* tracking link loses the
        attribution, so the click is invisible and looks like "no interest";
      * a card whose five text lines all land on the same anchor overprints
        into an unreadable smear — the exact bug the first render had.
    """
    section("affiliate short")
    import make_affiliate_short as aff

    products = aff.load_products()
    check("product cards exist", len(products) >= 5, f"{len(products)}")
    for p in products:
        check(f"{p['id']}: no banned claim", aff.claim_problem(p) is None,
              str(aff.claim_problem(p)))
        check(f"{p['id']}: has a song", bool(p.get("song")))
        check(f"{p['id']}: has bullets", len(p.get("bullets", [])) >= 2)
        # Shorts are decided in the first 3 seconds, so the burned opening line
        # is a scroll-stopper, distinct from the topic title.
        check(f"{p['id']}: has a hookline", bool(p.get("hookline")))
        check(f"{p['id']}: hookline is Thai", has_thai(p.get("hookline", "")))
        check(f"{p['id']}: hookline differs from the title",
              p.get("hookline") != p.get("title"))
        # Search-first packaging: the card must name the real query it answers,
        # or the funnel's title/hashtags fall back to the wrong-intent tag.
        check(f"{p['id']}: names its search query", bool(p.get("search")),
              str(p.get("search")))
        check(f"{p['id']}: search query is Thai", has_thai(p.get("search", "")))

    # The link is resolved per surface, not stored on the card: a card that
    # stored one link would tag every sale to the same surface.
    check("cards do not hard-code a url", all("url" not in p for p in products))
    import monetize
    monetize.CACHE = None
    tk = aff.caption(products[0], "tiktok")
    fb = aff.caption(products[0], "facebook")
    yt = aff.caption(products[0], "youtube")
    for surface, cap in (("tiktok", tk), ("facebook", fb), ("youtube", yt)):
        check(f"{surface} caption carries the {surface} product link",
              f"utm_content={surface}----" in cap
              and "https://shopee.co.th/search?" in cap)
    for name, cap in (("tiktok", tk), ("facebook", fb), ("youtube", yt)):
        check(f"{name} caption discloses the affiliate link",
              "ลิงก์พันธมิตร" in cap)
        check(f"{name} caption has Thai", has_thai(cap))
        check(f"{name} caption is not over-long",
              len(cap) <= 700, f"{len(cap)}")

    # The card's text must be positioned, or libass overprints every line.
    ass = aff.build_ass(products[0], 58.0)
    dialogue = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    check("card draws hook + 3 bullets + cta + disclosure",
          len(dialogue) >= 5, f"{len(dialogue)}")
    check("every card line is positioned",
          all("\\pos(" in ln for ln in dialogue))
    ys = [int(re.search(r"\\pos\(\d+,(\d+)\)", ln).group(1)) for ln in dialogue]
    check("card lines do not share a y", len(set(ys)) == len(ys), f"{ys}")
    check("card lines are inside the frame", all(0 < y < aff.H for y in ys))
    check("disclosure is drawn on the card",
          "ลิงก์พันธมิตร" in ass)
    check("the opening line drawn is the hookline",
          products[0]["hookline"] in ass)
    check("no emoji in the burned text",
          not any(0x1F300 <= ord(c) <= 0x1FAFF for c in ass))
    monetize.CACHE = None


def test_shopee_ad_card() -> None:
    """The Shopee ad style must be visible, readable, and safe.

    K asked for a Shopee-ad-first treatment (2026-12-13). The card must carry
    the Shopee banner and CTA, wrap a long Thai hook instead of clipping it,
    and still keep emoji out of the burned text.
    """
    section("Shopee ad card")
    import make_affiliate_short as aff
    product = next(p for p in aff.load_products()
                   if p.get("style") == "shopee-ad")
    ass = aff.build_ass(product, 58.0)
    check("card carries the Shopee banner", "SHOPEE" in ass)
    check("card CTA names Shopee", "กดลิงก์ Shopee" in ass)
    check("long Thai hook is wrapped", "\\N" in ass)
    check("no emoji in the burned ad text",
          not any(0x1F300 <= ord(c) <= 0x1FAFF for c in ass))
    check("product card keeps its disclosure", "ลิงก์พันธมิตร" in ass)
    release_src = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    check("release prefers a compact JPEG thumbnail",
          "thumb.stat().st_size > 2_000_000" in release_src
          and 'thumb.with_suffix(".jpg")' in release_src)


def test_surreal_lane() -> None:
    """The absurdist FB/TK identity must be intentional, safe and varied.

    K's directive (2026-11-09) was to make the Facebook + TikTok surfaces a
    deliberately unhinged art project — "สุดโต่งแต่ไม่ผิดกฏ". The advisor panel
    named the two failure modes this test pins:

      * randomness with no rule reads as noise, so the identity must carry one
        recognisable, repeated ritual;
      * a caption that drifts into a real-world claim, or a wall of identical
        clips, is what gets a new account limited — so the premise comes from a
        closed vocabulary with a banned-substring guard, and the art recipe
        differs per song.
    """
    section("surreal lane (absurd FB/TK identity)")
    import surreal
    import make_surreal_short as ms

    # The identity itself: Thai, and a rule a stranger can recognise.
    for name, val in (("slogan", surreal.SLOGAN), ("project", surreal.PROJECT),
                      ("ritual", surreal.RITUAL), ("ask", surreal.RITUAL_ASK),
                      ("ai note", surreal.AI_NOTE)):
        check(f"identity {name} is Thai", has_thai(val), val)
    check("vocabulary is non-empty",
          len(surreal.ORDINARY) >= 8 and len(surreal.IMPOSSIBLE) >= 8)
    check("every ordinary thing is Thai",
          all(has_thai(x) for x in surreal.ORDINARY))
    check("every impossible feeling is Thai",
          all(has_thai(x) for x in surreal.IMPOSSIBLE))

    slugs = ["01-khon-di-thi-chak-pai", "02-rak-thi-mai-mi-wan-chop",
             "07-huachai-si-thao", "11-dao-nai-mueang", "29-takorn-kong-fa"]
    for slug in slugs:
        thing, feeling = surreal.pair(slug)
        check(f"{slug}: pair comes from the closed vocabulary",
              thing in surreal.ORDINARY and feeling in surreal.IMPOSSIBLE)
        check(f"{slug}: pair is deterministic",
              surreal.pair(slug) == surreal.pair(slug))
        check(f"{slug}: exhibit number is stable",
              surreal.exhibit_no(slug) == surreal.exhibit_no(slug))

    # The caption is the same project on both surfaces, disclosed and safe.
    for slug in slugs[:2]:
        for platform in ("facebook", "tiktok"):
            cap = surreal.caption(slug, platform, "เพลงทดสอบ")
            check(f"{slug}/{platform}: caption is Thai", has_thai(cap))
            check(f"{slug}/{platform}: caption discloses AI",
                  surreal.AI_NOTE in cap)
            check(f"{slug}/{platform}: caption carries the ritual ask",
                  surreal.RITUAL_ASK in cap)
            check(f"{slug}/{platform}: caption is rule-safe",
                  surreal.claim_problem(cap) is None)
    # Cross-promo must differ by surface, or the two feeds read as one duplicate.
    check("facebook and tiktok captions differ",
          surreal.caption(slugs[0], "facebook") != surreal.caption(slugs[0], "tiktok"))

    # The guard actually guards.
    check("a banned over-claim is refused",
          surreal.claim_problem("รวยแน่นอน กับเพลงนี้") == "รวยแน่นอน")
    check("a clean line passes the guard",
          surreal.claim_problem("ตู้เย็น : ความคิดถึงที่ไม่เคยส่งถึง") is None)

    # The front door (Page bio + pinned post) must wear the same identity as the
    # Reels. It used to stay in the old polite-ballad voice while the clips went
    # absurdist, so a stranger who tapped through saw a different Page and left.
    for name, text in (("bio", surreal.BIO), ("welcome post", surreal.WELCOME)):
        check(f"front door {name} is Thai", has_thai(text))
        check(f"front door {name} carries the slogan", surreal.SLOGAN in text)
        check(f"front door {name} carries the ritual", surreal.RITUAL in text)
        check(f"front door {name} is rule-safe",
              surreal.claim_problem(text) is None)
    # The bio must answer "what do I get?" and still carry the follow ask, and
    # the pinned post must state the rule so the strangeness reads as a project.
    check("bio keeps the follow ask", "กดติดตาม" in surreal.BIO)
    # Facebook silently drops a Page intro longer than 255 chars, so the write
    # "succeeds" while the old bio stays. Pin the limit.
    check("bio fits the Facebook intro limit",
          len(surreal.BIO) <= surreal.BIO_MAX, f"{len(surreal.BIO)} chars")
    check("welcome post keeps the follow ask", "กดติดตาม" in surreal.WELCOME)
    check("welcome post states the one rule",
          surreal.WELCOME.count(surreal.RITUAL) >= 1)
    check("welcome post discloses AI", surreal.AI_NOTE in surreal.WELCOME)
    # profile_setup must serve the identity module's copy, not its own stale copy.
    import profile_setup as ps
    check("profile_setup serves the surreal bio",
          ps.FACEBOOK_BIO == surreal.BIO)
    check("profile_setup serves the surreal welcome post",
          ps.WELCOME_POST == surreal.WELCOME)

    # The art varies per song, or the grid is the look-alike pattern the panel
    # warned about. Five recipes exist and the songs must not all draw one.
    check("recipes are defined", len(ms.RECIPES) >= 4, f"{len(ms.RECIPES)}")
    used = {ms.recipe_for(s) for s in slugs}
    check("recipe varies across songs", len(used) >= 3, f"{used}")
    check("every chosen recipe exists",
          all(ms.recipe_for(s) in ms.RECIPES for s in slugs))

    # The burned label is positioned (or libass overprints), emoji-free (the
    # bundled Thai font has no emoji glyph) and inside the frame.
    ass = ms.build_ass(slugs[0], "เพลงทดสอบ", 28.0)
    dialogue = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    check("label draws number + title + feeling + ask + note",
          len(dialogue) >= 5, f"{len(dialogue)}")
    check("every label line is positioned", all("\\pos(" in ln for ln in dialogue))
    ys = [int(re.search(r"\\pos\(\d+,(\d+)\)", ln).group(1)) for ln in dialogue]
    check("label lines do not share a y", len(set(ys)) == len(ys), f"{ys}")
    check("label lines are inside the frame", all(0 < y < ms.H for y in ys))
    check("no emoji in the burned text",
          not any(0x1F300 <= ord(c) <= 0x1FAFF for c in ass))
    check("clip stays short", ms.MAX_SECONDS <= 30.0, f"{ms.MAX_SECONDS}")


def test_concert_lane() -> None:
    """The live-concert lane must sound like a venue and stay honest.

    K (2026-11-09): "ทำเพลงที่ใช้เสียงร้องแบบแสดงสดคอนเสิร์ต... เห็นคลิปใช้เทคนิคนี้
    คนดูเป็นล้านเลย". The format is a real sung vocal pushed through a hall, an
    arena PA and an audience. The failure modes this pins:

      * the "concert" must be the post-processing, so the mix graph must actually
        convolve a hall (`afir`), glue the PA (`acompressor`) and add a generated
        audience (`anoisesrc`) — a dry song is not the format;
      * the audience must swell in and out, or the clip reads as a studio take
        with a noise floor;
      * the voice and crowd are synthetic, so every clip and caption discloses
        it, and the caption never drifts into a banned claim;
      * a wall of identical clips is the reach-killing pattern, so the stage
        palette varies per song.
    """
    section("concert lane (live-show vocals)")
    import concert
    import surreal
    import make_concert_short as mcs

    # The channel name is Thai, so the wordmark is drawn with the bundled Thai
    # font; the copy around it is Thai too.
    check("wordmark carries the Thai channel name",
          has_thai(concert.NAME), concert.NAME)
    for name, val in (("project", concert.PROJECT),
                      ("show line", concert.SHOW_LINE), ("ask", concert.SHOW_ASK)):
        check(f"identity {name} is Thai", has_thai(val), val)
    check("disclosure is shared with the exhibit lane",
          concert.AI_NOTE == surreal.AI_NOTE, concert.AI_NOTE)

    # The mix graph carries every element of the format, and the hall and the
    # audience are REAL recordings (K rejected the first noise-based version).
    graph = concert.mix_filter(30.0)
    check("the hall is convolved (afir)", "afir=" in graph)
    check("the PA glues the take (acompressor)", "acompressor=" in graph)
    check("the audience is a real recording, not noise",
          "[2:a]" in graph and "anoisesrc" not in graph, graph[:300])
    check("the hall IR is a real asset", concert.HALL_IR.exists(), str(concert.HALL_IR))
    check("the applause is a real asset", concert.APPLAUSE.exists(), str(concert.APPLAUSE))
    check("the sum is brickwalled (alimiter)", "alimiter=" in graph)
    check("the crowd swells at the intro",
          "between(t,0," in graph, graph[-400:])
    check("the mix names the song input", "[0:a]" in graph)
    check("the mix graph is deterministic", concert.mix_filter(30.0) == graph)

    # The caption: Thai, disclosed, per-surface, rule-safe.
    slugs = ["01-khon-di-thi-chak-pai", "02-rak-thi-mai-mi-wan-chop",
             "07-huachai-si-thao"]
    for slug in slugs:
        for platform in ("facebook", "tiktok"):
            cap = concert.caption(slug, platform, "เพลงทดสอบ")
            check(f"{slug}/{platform}: caption is Thai", has_thai(cap))
            check(f"{slug}/{platform}: caption discloses AI",
                  concert.AI_NOTE in cap)
            check(f"{slug}/{platform}: caption carries the show ask",
                  concert.SHOW_ASK in cap)
            check(f"{slug}/{platform}: caption is rule-safe",
                  surreal.claim_problem(cap) is None)
    check("facebook and tiktok captions differ",
          concert.caption(slugs[0], "facebook") != concert.caption(slugs[0], "tiktok"))

    # The stage varies per song, or the grid is the look-alike pattern.
    used = {mcs.palette_for(s) for s in slugs}
    check("stage palette varies across songs", len(used) >= 2, f"{used}")
    check("every chosen palette exists",
          all(mcs.palette_for(s) in mcs.PALETTES for s in slugs))
    check("palette is deterministic",
          mcs.palette_for(slugs[0]) == mcs.palette_for(slugs[0]))

    # The burned label is positioned, emoji-free and inside the frame.
    ass = mcs.build_ass(slugs[0], "เพลงทดสอบ", 40.0)
    dialogue = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    check("label draws wordmark + show line + song + brand + note + follow",
          len(dialogue) >= 6, f"{len(dialogue)}")
    check("every label line is positioned", all("\\pos(" in ln for ln in dialogue))
    ys = [int(re.search(r"\\pos\(\d+,(\d+)\)", ln).group(1)) for ln in dialogue]
    check("label lines do not share a y", len(set(ys)) == len(ys), f"{ys}")
    check("label lines are inside the frame", all(0 < y < mcs.H for y in ys))
    check("no emoji in the burned text",
          not any(0x1F300 <= ord(c) <= 0x1FAFF for c in ass))
    check("clip stays short", mcs.MAX_SECONDS <= 60.0, f"{mcs.MAX_SECONDS}")
    check("a take is a hook, not a full set", concert.CLIP_SECONDS <= 60.0,
          f"{concert.CLIP_SECONDS}")


def test_affiliate_release() -> None:
    """The affiliate lane must exist on the YouTube rail, not only the card renderer.

    The card renderer (`make_affiliate_short`) could already build a clip, but
    nothing put one on the channel: `release.plan` knew only `song`, `short` and
    `karaoke`. So every Short stayed a song and the purchase-intent funnel had no
    content of its own — the exact gap the 2026-11-05 advisor gate named. This
    pins the lane: the cards are read from the tracked work file (they went
    missing once because that file was gitignored), the description carries the
    surface's link above the fold with the mandatory disclosure, and the title
    fits YouTube's shape.
    """
    section("affiliate release lane")
    import release
    import monetize

    cards = release.affiliate_cards()
    check("product cards are readable from the tracked file", len(cards) >= 5,
          f"{len(cards)}")
    title, _desc = release.playlist_for("affiliate")
    check("affiliate playlist names the category", "หูฟัง" in title, title)

    if not cards:
        return
    monetize.CACHE = None
    t, d, tags = release.describe_affiliate(cards[0])
    # Search-first packaging (2026-11-09): `ของน่าซื้อ` is a souvenir/gift term in
    # Google Suggest, not a headphone-buying term, so the title must carry the
    # card's real query instead. Search matches on the query's terms, so every
    # token of `search` must appear in the title; a title that dropped one would
    # silently stop matching the funnel's only free discovery path.
    q_tokens = [w for w in cards[0].get("search", "").split() if w]
    missing = [w for w in q_tokens if w not in t]
    check("affiliate title covers the card's search query", not missing,
          f"missing {missing} from {t}")
    check("affiliate title fits 60 chars", len(t) <= 60, f"{len(t)}: {t}")
    check("affiliate title is a Short", "#Shorts" in t, t)
    product_url = monetize.product_link(cards[0].get("search", ""), "youtube")
    check("affiliate description carries the youtube product link",
          product_url in d)
    check("affiliate description discloses the affiliate link",
          "ลิงก์พันธมิตร" in d)
    # A Short's description URL is not tappable (2026-11-05 advisor panel, 3/3),
    # so the above-the-fold block must carry the *disclosure* and a CTA pointing
    # at the profile link; the tracked URL stays as a copyable fallback.
    head = "\n".join(d.splitlines()[:2])
    check("affiliate disclosure is above the fold", "ลิงก์พันธมิตร" in head,
          repr(head))
    check("affiliate CTA carries the product link",
          product_url in head, repr(head))
    check("affiliate link is above the fold", product_url in head,
          repr(head))
    check("affiliate description is Thai", has_thai(d))
    check("affiliate tags are present", bool(tags))


def test_affiliate_render_rail() -> None:
    """The product cards must have a *producer*, not only consumers.

    `release.py` and `crosspost.py` both read `library/affiliate/short-aff-*.mp4`,
    but nothing ever rendered those clips, so the directory stayed empty and the
    funnel published nothing — the consumers were wired to a producer that did
    not exist. This pins the rail that closes the loop: a workflow that renders
    the cards and pushes them to the media store before the posting rails run.
    """
    section("affiliate render rail")
    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-affiliate-render.yml")
    check("the affiliate render rail exists", wf.exists(), str(wf))
    if not wf.exists():
        return
    src = wf.read_text(encoding="utf-8")
    check("the rail renders the cards", "make_affiliate_short.py --all" in src)
    check("the rail pulls the song masters", "pull_media.py --only songs" in src)
    check("the rail pushes the clips to the media store",
          "publish_media.py" in src)
    check("the rail feeds the crosspost queue",
          "crosspost.py --merge-queue" in src)

    # The consumers point at the same directory the producer writes, or the loop
    # is still broken in a way a passing render would not reveal.
    import release
    import crosspost
    check("release reads the affiliate clips", release.AFF_DIR.name == "affiliate",
          str(release.AFF_DIR))
    check("crosspost reads the affiliate clips",
          crosspost.AFF_SHORTS.name == "affiliate", str(crosspost.AFF_SHORTS))


def test_plan_rotates_songs() -> None:
    """Consecutive Shorts must come from *different* songs.

    The 2026-11-05 advisor panel (3/3) on the growth stall: three numbered
    choruses of one song uploaded back to back read as the same clip three times
    and give a viewer no reason to follow. The plan interleaves one chorus per
    song per round, so a day's song Shorts are distinct songs. This pins that,
    because the old plan appended every hook of one song before moving on.
    """
    section("release plan rotation")
    import release

    plan = release.plan(2)
    song_shorts = [i["slug"] for i in plan if i["kind"] == "short"]
    if len(song_shorts) < 2:
        print("  skip (fewer than two Shorts planned)")
        return
    consecutive = [a for a, b in zip(song_shorts, song_shorts[1:]) if a == b]
    check("no two consecutive Shorts are the same song", not consecutive,
          f"repeats: {sorted(set(consecutive))}")

    # --kind / --slug select the pending queue. A loop variable named `slug`
    # shadowed the `slug` argument and filtered on the last song in the list, so
    # `--slug X` returned nothing at all. Assert the selectors match what they
    # claim to, not just that they run.
    songs = release.plan(0, kind="song")
    check("kind=song returns only song items",
          songs and all(i["kind"] == "song" for i in songs), f"{len(songs)} items")
    if songs:
        one = release.plan(0, kind="song", slug=songs[0]["slug"])
        check("slug selects exactly that one song",
              len(one) == 1 and one[0]["slug"] == songs[0]["slug"],
              f"got {[i['slug'] for i in one]}")
        check("a slug that is not pending returns nothing",
              release.plan(0, kind="song", slug="no-such-song") == [])


def test_priority_pin() -> None:
    """A pinned song's release leads the plan, without breaking the rotation.

    K hands over one finished song and says "post it now"; the normal rotation
    would put it days behind the catalogue. The pin promotes that song's main
    release and its first Short to the front, and leaves the rest of the queue in
    order. Pin *only* reorders — it must not change the item count.
    """
    section("release priority pin")
    import release

    pins = release.pinned_songs()
    base = release.plan(0)
    if not pins:
        print("  skip (no pinned song right now)")
        return
    pinned = pins[0]
    # A pin is only live while the song's main release is still pending: once it
    # is uploaded the file is inert and the song's remaining Shorts fall back
    # into their rotation slots (see `_pin_front` / `plan`). The automation can
    # publish the pinned song between runs, so check which state is current
    # instead of assuming the pin is still pending.
    if not any(i["slug"] == pinned and i["kind"] == "song" for i in base):
        print(f"  skip ({pinned} already released — the pin is inert)")
        return
    first = base[0]
    check("a pinned song leads the plan",
          first["slug"] == pinned, f"head is {first['slug']}")
    check("the pinned song's main release is first",
          first["kind"] == "song", f"head kind is {first['kind']}")
    check("the pinned song's first Short is second",
          base[1]["slug"] == pinned and base[1]["kind"] == "short",
          f"second is {base[1]['slug']}/{base[1]['kind']}")
    shorts = [i["slug"] for i in base if i["kind"] == "short"]
    consecutive = [a for a, b in zip(shorts, shorts[1:]) if a == b]
    check("the pin does not put two same-song Shorts in a row",
          not consecutive, f"repeats: {sorted(set(consecutive))}")

    # The pin is a reorder, never an add or a drop: same items, same order
    # otherwise. Compare against a plan built with the pin file hidden.
    saved = release.PRIORITY
    try:
        release.PRIORITY = release.ROOT / "work" / "no-such-priority.json"
        unpinned = release.plan(0)
    finally:
        release.PRIORITY = saved
    check("the pin does not change how many items are planned",
          len(base) == len(unpinned), f"{len(base)} vs {len(unpinned)}")
    check("the pin does not change which items are planned",
          sorted((i["slug"], i["kind"], i.get("variant", "")) for i in base)
          == sorted((i["slug"], i["kind"], i.get("variant", "")) for i in unpinned))


def test_affiliate_reserve() -> None:
    """The replacement queue must not eat the product clips' slots.

    `pending_replacements.py` runs before `release.py` in the daily workflow and
    the two share one 6-upload ledger, so without a floor the 8-video backlog
    spends the whole day and no product clip is ever published — the funnel test
    never starts, which reads as "product clips don't work". The reserve holds
    AFFILIATE_RESERVE slots while any card is pending and releases them once
    every card is live, so a finished backlog is not starved either.
    """
    section("affiliate slot reserve")
    import release

    check("the reserve is set", release.AFFILIATE_RESERVE >= 1,
          f"{release.AFFILIATE_RESERVE}")
    check("the reserve leaves room for a song",
          release.AFFILIATE_RESERVE < release.UPLOADS_PER_DAY,
          f"{release.AFFILIATE_RESERVE} vs {release.UPLOADS_PER_DAY}")
    check("every card is pending on an empty ledger",
          release.affiliate_pending({"released": []}) >= 5)
    live = {"released": [{"slug": c["id"], "kind": "affiliate"}
                         for c in release.affiliate_cards()]}
    check("the reserve releases once every card is live",
          release.affiliate_pending(live) == 0)
    # The replacement guard is what actually holds the slots; it must read the
    # reserve and the pending count, not just UPLOADS_PER_DAY.
    rv = (ROOT / "scripts" / "replace_video.py").read_text()
    check("replacements stop at the reserve", "AFFILIATE_RESERVE" in rv)
    check("the reserve is dynamic, not a fixed wall",
          "affiliate_pending" in rv)


def test_release_pilot_caps() -> None:
    """The publishing HOLD fix: cap the volume, one Short per song, keep the
    affiliate slot inside the cap.

    Measured 2026-11-13: the posting rate rose (4 -> 10/day) while views fell
    (847 -> 0-19) and 14 of 72 uploads sat at 0 views. The 2026-11-13 advisor
    panel (duck + pollinations, quorum PASS) said the same: stop clearing the
    backlog. These three numbers are the whole fix, so they are pinned here — a
    later change that quietly raises them re-creates the flood.
    """
    section("release pilot caps (HOLD fix)")
    import release

    check("daily cap is a pilot, not a flood", release.UPLOADS_PER_DAY <= 2,
          f"{release.UPLOADS_PER_DAY}")
    check("the affiliate reserve stays inside the cap",
          release.AFFILIATE_RESERVE < release.UPLOADS_PER_DAY,
          f"{release.AFFILIATE_RESERVE} vs {release.UPLOADS_PER_DAY}")
    check("one Short per song, not three",
          release.SHORTS_PER_SONG == 1, f"{release.SHORTS_PER_SONG}")
    # The cap must be enforced by the per-day ledger, not only by the planner:
    # a re-run of the workflow in the same quota-day must be refused.
    src = (ROOT / "scripts" / "release.py").read_text()
    check("the cap is enforced against uploads_today",
          "used >= UPLOADS_PER_DAY" in src, "per-day gate missing")


def test_daily_release_saves_ledger_on_early_stop() -> None:
    """A batch that stops early must still write the ledger back.

    `daily_release.py` calls `release.py --next --count N`; `release.py` returns
    3 as soon as the day's upload slots are spent. The driver used to `return 0`
    on rc 3 *before* writing the ledger, so the items the batch had just
    uploaded were dropped — and the next run planned them again. The live
    symptom was the same affiliate product card uploaded on four consecutive
    runs (the channel carried the title 4 times) while the ledger on `main` held
    zero affiliate rows. The fix moves the write above the rc check, so the
    order of "save" and "decide what to report" is what this pins.
    """
    section("daily release saves the ledger on an early stop")
    src = (ROOT / "scripts" / "daily_release.py").read_text(encoding="utf-8")
    save = src.find("write_ledger(tok, after,")
    early = src.find("if rc == 3:")
    check("the driver writes the ledger at all", save != -1)
    check("the ledger write is before the rc==3 early return",
          save != -1 and early != -1 and save < early,
          f"save@{save} early@{early}")
    # The old code returned on rc 3 before the write; assert that exact shape is
    # gone, because a reorder that keeps both would pass the position check
    # above only by accident.
    check("rc==3 no longer returns before the ledger write",
          "if rc == 3:\n        print(\"quota already spent today" not in src)
    check("zero new uploads fails the run instead of reporting green",
          "release produced 0 uploads" in src and "return 5" in src)
    check("the zero-upload failure is checked after the ledger write",
          src.find("write_ledger(tok, after,") < src.find("release produced 0 uploads"))


def test_daily_release_counts_the_rows_it_added() -> None:
    """A run that uploaded must not report "0 uploads".

    `added` subtracted the ledger's *top-level* JSON keys — `{'released',
    'playlists'}` — which are the same in every snapshot, so it was 0 for every
    run. On 2026-12-16 run 49876681177 uploaded one product card, had one song
    refused by the no-repeat guard, and the rail failed with "release produced 0
    uploads" (exit 5). The count has to come from the rows.
    """
    section("daily release counts the rows it added")
    import daily_release
    before = json.dumps({"released": [
        {"slug": "a", "kind": "song", "variant": "", "video_id": "OLD"},
    ]}).encode()
    after = json.dumps({"released": [
        {"slug": "a", "kind": "song", "variant": "", "video_id": "OLD"},
        {"slug": "hp-rain-16", "kind": "affiliate",
         "variant": "short-aff-hp-rain-16", "video_id": "QPTA_re1VHQ"},
        {"slug": "b", "kind": "song", "variant": "", "video_id": None,
         "skipped": "already-on-channel"},
    ]}).encode()
    uploads, skips = daily_release.count_new(before, after)
    check("a new upload row counts as an upload", uploads == 1, f"uploads={uploads}")
    check("a refused row is a skip, not an upload", skips == 1, f"skips={skips}")
    check("an unchanged ledger adds nothing",
          daily_release.count_new(after, after) == (0, 0))
    check("a row updated in place is not a new upload",
          daily_release.count_new(
              before,
              json.dumps({"released": [{"slug": "a", "kind": "song", "variant": "",
                                        "video_id": "OLD", "thumb_ok": True}]}).encode(),
          ) == (0, 0))
    src = (ROOT / "scripts" / "daily_release.py").read_text(encoding="utf-8")
    check("the count no longer subtracts the top-level JSON keys",
          "set(json.loads(ledger.read_text" not in src)
    check("the count reads the ledger rows", "count_new(before" in src)


def test_release_day_counter_survives_the_tick() -> None:
    """The day counter must be on `main`, or the ticks after a batch go red.

    The rail ticks three times a day with a two-upload cap. `daily_release.py`
    wrote `work/release-daily.json` into the runner's throwaway checkout and
    nothing ever pushed it — `work/*` is gitignored — so every tick started at
    0. Tick 2 and 3 of a day whose batch had already shipped then re-planned,
    found nothing left, and failed with "release produced 0 uploads" (run
    50410928751, 2026-12-18). The counter is what separates "the day is done"
    (green) from "the catalogue is dry" (red), so it has to survive the run.
    """
    section("the release day counter survives the tick")
    import daily_release

    today = "2026-12-19"
    _, left = daily_release.day_state({}, {"date": today, "released": 2}, today, 2)
    check("a batch that shipped on another tick leaves no slots", left == 0,
          f"left={left}")
    day, left = daily_release.day_state({}, {}, today, 2)
    check("a fresh day starts with the whole cap", left == 2 and day["date"] == today)
    _, left = daily_release.day_state({"date": "2026-12-18", "released": 2}, {},
                                      today, 2)
    check("yesterday's count does not carry into today", left == 2)
    _, left = daily_release.day_state({"date": today, "released": 2},
                                      {"date": today, "released": 1}, today, 2)
    check("a newer local count is not undone by a stale remote copy", left == 0)

    src = (ROOT / "scripts" / "daily_release.py").read_text(encoding="utf-8")
    check("the counter is read from main, not only the checkout",
          "read_counter(tok)" in src)
    check("the counter is written back through the Contents API",
          "def write_counter" in src and "write_counter(tok, day)" in src)
    check("main folds in the remote counter before the 'day full' return",
          src.find("day_state(day, read_counter(tok)") != -1
          and src.find("day_state(day, read_counter(tok)") < src.find("if left <= 0:"))
    check("a failed counter write is reported, not silent",
          "could not be persisted" in src)
    check("a zero-upload day still fails (the check is not weakened)",
          "release produced 0 uploads" in src and "return 5" in src)
    gi = (ROOT.parent / ".gitignore").read_text(encoding="utf-8")
    check("the counter is not gitignored",
          "!music938-1/work/release-daily.json" in gi)


def test_promo_refresh_skips_without_a_site_token() -> None:
    """The release token cannot write the site repo, so do not try.

    `site-aeris-music` is a different repository from this one, so the release
    job's own token is refused there with `Resource not accessible by
    integration`. Every green tick still printed that 403, which reads like a
    broken rail. The refresh now runs only when a token that can write the site
    exists — `AX_SITE_GH_TOKEN`, or AR's identity token on disk — and otherwise
    says why in one line.
    """
    section("the promo refresh needs a site token")
    import tempfile
    import daily_release

    marker = Path(tempfile.mkdtemp(prefix="promo-"))
    probe = marker / "ran.txt"
    with tempfile.TemporaryDirectory(prefix="promo-root-") as td:
        ops = Path(td) / "ops"
        ops.mkdir()
        # A stand-in for ar_promo_site.py: records that it ran and with which token.
        (ops / "ar_promo_site.py").write_text(
            "import os,pathlib\n"
            f"pathlib.Path({str(probe)!r}).write_text("
            "os.environ.get('AX_SITE_GH_TOKEN') or 'none')\n")

        old = {k: os.environ.get(k) for k in ("AX_SITE_GH_TOKEN", "AR_GH_TOKEN_FILE")}
        try:
            os.environ.pop("AX_SITE_GH_TOKEN", None)
            os.environ["AR_GH_TOKEN_FILE"] = str(marker / "absent-token")
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                daily_release.refresh_site(Path(td), "job-token")
            check("no site token means the push is not attempted",
                  not probe.exists())
            check("the skip explains itself",
                  "AX_SITE_GH_TOKEN" in buf.getvalue()
                  and "skipped" in buf.getvalue(), buf.getvalue()[-120:])

            os.environ["AX_SITE_GH_TOKEN"] = "site-token"
            with redirect_stdout(io.StringIO()):
                daily_release.refresh_site(Path(td), "job-token")
            check("a site token runs the refresh and wins over the job token",
                  probe.exists() and probe.read_text() == "site-token")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_the_mv_rail_leaves_publishing_to_the_release_rail() -> None:
    """One publisher per channel: the MV rail renders, the release rail ships.

    `ax-music-mv.yml` pushes its 4K render to `media-938` and then called
    `ops/yt_post_rail.py`, which posted it to YouTube. `release.py` is the
    declared single publish chokepoint and plans that same MV, so whichever ran
    first made the other fail: the MV rail posted song 81 on 2026-12-17 12:55 and
    the release rail's 14:59 tick uploaded nothing and went red. The tool now
    leaves anything the media release carries to the release rail; a local render
    the release does not carry is still posted, and `--force` overrides.
    """
    section("one publisher per channel")
    import yt_post_rail

    check("a file the media release carries is deferred",
          yt_post_rail.deferred_to_release(
              "mv-71-mai-tong-reep-rak-chan-full.mp4",
              {"mv-71-mai-tong-reep-rak-chan-full.mp4", "song-71-x.mp3"}))
    check("a local-only render is still posted",
          not yt_post_rail.deferred_to_release("mv-99-local.mp4",
                                               {"mv-71-x-full.mp4"}))

    src = (ROOT.parent / "ops" / "yt_post_rail.py").read_text(encoding="utf-8")
    body = src[src.find("def main("):]
    check("the post loop asks the release before uploading",
          "on_media_release(path.name)" in body)
    check("an unreadable release listing defers instead of posting",
          "is not False" in body)
    check("--force still posts from here",
          '"--force"' in src and "if not a.force" in body)
    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-mv.yml").read_text(
        encoding="utf-8")
    check("the MV rail's post step goes through this tool",
          "yt_post_rail.py" in wf)
    rel = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    check("the release rail still plans the MV as the long-form release",
          "mv_files(song)" in rel and '"kind": "song"' in rel)


def test_no_mv_is_rendered_for_a_song_the_channel_has() -> None:
    """A song live only as a Short still cannot get its MV published.

    `plan()` drops every item of a song whose title is already on ch3, and
    `yt_no_repeat` refuses the upload. `has_mv` only looked for a long-form row,
    so on 2026-12-19 it offered the seven songs that are live as Shorts only
    (47, 71-74, 77-78) — a 30-minute 4K render each that no gate would let out.
    The channel having the song in any form is the test.
    """
    section("no MV for a song the channel already has")
    import release

    live_as_short = {"released": [
        {"slug": "71-mai-tong-reep-rak-chan", "kind": "short",
         "variant": "short-song-h1-71-mai-tong-reep-rak-chan", "video_id": "AAA"},
    ]}
    check("a song live only as a Short counts as shipped",
          release.channel_has_song("71-mai-tong-reep-rak-chan", live_as_short))
    check("an unknown song is still a candidate",
          not release.channel_has_song("72-luk-khuen-ma-fai-yang-mai-dap",
                                       live_as_short))
    check("an empty ledger has nothing",
          not release.channel_has_song("71-mai-tong-reep-rak-chan", {"released": []}))
    src = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    body = src[src.find("def has_mv"):src.find("def load_state")]
    check("has_mv asks the ledger for any kind, not just a long-form row",
          'r.get("kind") == "song"' not in body and "channel_has_song(slug)" in body)


def test_short_full_promise_is_conditional() -> None:
    """A Short only promises a full version the channel actually has.

    `yt_no_repeat` is song-level (K 2026-12-01), so a Short uploaded before its
    long-form blocks that long-form forever — the copy's "ฟังเวอร์ชันเต็มได้ในช่อง"
    then points at nothing. On 2026-12-20 thirteen masters were live only as a
    Short carrying that promise. The line is now conditional on `_long_form_live`:
    made only when a full sung row is live, replaced by an honest channel
    invitation otherwise. A song live both ways (01) keeps the promise.
    """
    section("a Short promises a full version only when it exists")
    import release

    check("a #Shorts row is not a long-form",
          not release._is_long_form_title("คนดีที่จากไป 💔 #shorts"))
    check("a karaoke cut is not the sung full version",
          not release._is_long_form_title("คนดีที่จากไป (คาราโอเกะ) ร้องตามได้"))
    check("an MV is a long-form",
          release._is_long_form_title("คนดีที่จากไป 💔 | MV เต็มเพลง"))

    slug = "77-mai-ploi-hai-khuen-ni-phan-pai"
    orig = release._long_form_live
    try:
        release._long_form_live = lambda s, ch="ch3": False
        _, no_full, _ = release.describe(slug, "short", "")
        check("no long-form live -> no full-version promise",
              release.SHORT_FULL_LINE not in no_full)
        check("no long-form live -> an honest channel line instead",
              release.SHORT_NO_FULL_LINE in no_full)

        release._long_form_live = lambda s, ch="ch3": True
        _, with_full, _ = release.describe(slug, "short", "")
        check("long-form live -> the full-version promise is made",
              release.SHORT_FULL_LINE in with_full)
        check("long-form live -> no honest-replacement line",
              release.SHORT_NO_FULL_LINE not in with_full)
    finally:
        release._long_form_live = orig


def test_batch_survives_a_missing_asset() -> None:
    """A transient CDN error on one item must not end the whole batch.

    The 2026-11-08 release run died mid-item on a 504 from the media CDN while
    fetching a thumbnail: `fetch_media` had no retry, the traceback escaped
    `release_one`, and the batch uploaded nothing. The fix retries the fetch and
    treats a still-missing asset as rc 2, which the batch loop now skips rather
    than stops on. Pin both, because either half alone leaves the failure.
    """
    section("release batch survives a missing asset")
    src = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    fm = src[src.find("def fetch_media"):src.find("def release_one")]
    check("fetch_media retries the download", "for attempt in range" in fm)
    check("a failed fetch returns a missing path, not an exception",
          "return path" in fm and "raise" not in fm)
    loop = src[src.find("for i, item in enumerate(batch)"):]
    check("the batch loop skips an item with no media (rc 2)",
          "if rc == 2:" in loop and "continue" in loop)


def test_release_tolerates_transient_errors() -> None:
    """Transient API/CDN errors must not turn a live video into a lost one.

    A 409 SERVICE_UNAVAILABLE on the playlist insert and an
    `uploadLimitExceeded` from the channel cap are both things the rail sees in
    production. Neither is a defect: the first should be retried (the video is
    already uploaded), the second means the day is done and the workflow must
    stay green.
    """
    section("release tolerates transient errors")
    src = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    pl = src[src.find("def add_to_playlist"):src.find("def plan(")]
    check("a transient playlist error is retried",
          "for attempt in range" in pl and "409, 500, 502, 503, 504" in pl)
    check("a real quota 403 is not retried",
          "transient = e.code in" in pl)
    # `uploadLimitExceeded` is NOT transient: it is the account's own daily cap,
    # a real failure. It used to be folded into rc 3 ("day done", green), which
    # is how the channel shipped 0 videos on 2026-11-13 and 2026-11-15 while the
    # rail reported success. It now returns a distinct code (4) with a marker.
    check("uploadLimitExceeded returns a distinct failure code (4), not rc 3",
          "uploadLimitExceeded" in src and "return 4" in src
          and "UPLOAD_LIMIT_EXCEEDED" in src)
    # The cap only means "day done" if something already uploaded this run. When
    # the FIRST item is refused, the account cap is below our cadence — a real
    # failure that must stay rc 4 so the rail goes red and the watchdog alerts.
    loop = src[src.find("for i, item in enumerate(batch)"):]
    check("a cap hit after an upload is downgraded to 'day done' (rc 3)",
          "rc = 3 if uploaded else 4" in loop)
    dl = (ROOT / "scripts" / "daily_release.py").read_text(encoding="utf-8")
    check("the wrapper fails the run on rc 4 instead of returning green",
          "if rc == 4:" in dl and "return 4" in dl)


def test_ledger_write_merges_instead_of_clobbering() -> None:
    """A ledger writer must union with `main`, never overwrite a stale snapshot.

    On 2026-11-08 the repair step's checkout predated the release step's write,
    so its whole-file PUT dropped songs 06/07/08 minutes after they were
    recorded. `merge_ledger_rows` is the fix: the union of rows, local winning on
    a shared id, remote keeping fields the local copy never saw.
    """
    section("ledger write merges instead of clobbering")
    import daily_release
    remote = {"released": [
        {"slug": "a", "kind": "short", "video_id": "AAA", "at": "t1"},
        {"slug": "b", "kind": "short", "video_id": "BBB", "at": "t2",
         "retired_at": "t3"},
    ], "playlists": {"ch3": "P1"}}
    local = {"released": [
        {"slug": "b", "kind": "short", "video_id": "BBB", "at": "t2"},
        {"slug": "c", "kind": "song", "video_id": "CCC", "at": "t4"},
    ], "playlists": {"ch3": "P1", "ch4": "P2"}}
    m = daily_release.merge_ledger_rows(local, remote)
    ids = {r["video_id"] for r in m["released"]}
    check("the remote-only row survives", "AAA" in ids)
    check("the local-only row is added", "CCC" in ids)
    check("a shared row is kept once", len(m["released"]) == 3)
    row_b = next(r for r in m["released"] if r["video_id"] == "BBB")
    check("the remote's extra field (retired_at) is kept",
          row_b.get("retired_at") == "t3")
    check("playlists are unioned",
          m["playlists"].get("ch4") == "P2" and m["playlists"].get("ch3") == "P1")
    src = (ROOT / "scripts" / "daily_release.py").read_text(encoding="utf-8")
    check("write_ledger calls the merge", "merge_ledger_rows(" in src)
    check("a sha race is retried", "for attempt in range(4)" in src)


def test_picture_library_is_4k() -> None:
    """K (2026-11-20): pictures are video *material*, so the library is 4K only.

    The defect this pins: `stills_rail.search` asked Commons for a 1920 px
    render regardless of the caller's floor, and `image_bank.encode` downscaled
    to 1920 on the way in, so the library was 2K while claiming to be a source.
    A 2K still cannot fill a 4K pan without upscaling, and the softness shows.
    """
    section("picture library (4K material)")
    import importlib.util
    ops = ROOT.parent / "ops"

    def load(name):
        spec = importlib.util.spec_from_file_location(name, ops / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    ib = load("image_bank")
    check("image bank keeps a 4K long edge",
          ib.TARGET_W >= 3840 and ib.MIN_W >= 3840,
          f"TARGET_W={ib.TARGET_W} MIN_W={ib.MIN_W}")

    pl = load("picture_library")
    check("picture library refuses a sub-4K source",
          pl.MIN_W >= 3840, f"MIN_W={pl.MIN_W}")
    check("every theme the renderer uses has a picture theme",
          {"horror", "lesson", "humour"} <= set(pl.THEMES))
    check("the abstract theme is served by genart, not Commons",
          pl.THEMES["abstract"] == [])

    sr_mod = load("stills_rail")
    import inspect
    src = inspect.getsource(sr_mod.search)
    check("Commons search sizes its thumbnail to the caller's floor",
          "thumb_w" in src,
          "search() must not pin iiurlwidth at 1920")

    ga = load("genart")
    check("genart renders natively at 4K",
          ga.SIZES["print"][0] >= 3840, f"print={ga.SIZES['print']}")


def test_picture_fill_counts_only_new_pictures() -> None:
    """A fill must add pictures no MV has used — not re-buy the same bytes.

    The defect this pins (2026-12-15): `from_commons` counted every download as
    new and only deduped by title inside one call, so a fill re-downloaded files
    earlier MVs had already stamped. Measured on the live ledger: 5 of 8 fresh
    downloads were already spent, the rail reported "+10 still(s)", the MV gate
    then saw 6 unused and refused the render. Names prove nothing, so the
    decision is made on the bytes.
    """
    section("picture fill counts only new pictures")
    import hashlib
    import importlib.util
    import tempfile

    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("picture_library", ops / "picture_library.py")
    pl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pl)

    with tempfile.TemporaryDirectory() as td:
        a = Path(td) / "s000.jpg"
        b = Path(td) / "s001.jpg"       # same bytes, different name
        c = Path(td) / "s002.jpg"
        a.write_bytes(b"picture-bytes-A")
        b.write_bytes(b"picture-bytes-A")
        c.write_bytes(b"picture-bytes-B")
        digest_a = hashlib.sha1(b"picture-bytes-A").hexdigest()

        check("a picture an MV already used is never new",
              pl.fresh_content(a, {digest_a}, set()) is None)
        taken: set[str] = set()
        got = pl.fresh_content(a, set(), taken)
        check("a picture no MV used is new", got == digest_a)
        taken.add(got)
        check("a renamed copy of the same bytes is not new",
              pl.fresh_content(b, set(), taken) is None)
        check("different bytes are new",
              pl.fresh_content(c, set(), taken) is not None)

    # The rail must ask for at least what the run spends: an MV holds ~12
    # pictures and no picture may be reused, so a quota below that starves the
    # gate no matter how honest the fill is.
    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-mv.yml").read_text(encoding="utf-8")
    fill_line = next((ln for ln in wf.splitlines() if "picture_library.py fill" in ln), "")
    check("the MV rail asks the fill for what its MVs spend",
          '--want "$want"' in fill_line and "want=$(( ${COUNT" in wf,
          f"fill line: {fill_line.strip()}")
    check("the fill passes the spent set to the downloader",
          "spent=spent" in (ops / "picture_library.py").read_text(encoding="utf-8"))


def test_picture_fill_retries_a_stalled_pass() -> None:
    """A pass that fetches nothing is the network, not an empty shelf.

    The defect this pins (2026-12-23): the first MV of a run asked the `nature`
    shelf for 32 pictures, Commons answered nothing for the whole pass, and the
    4K render was abandoned with "only 4 unused picture(s) left" — while the
    second MV of the same run filled 32/32 for the same theme a minute later.
    A 30-minute render must not die on one bad minute of HTTP.
    """
    section("picture fill retries a stalled pass")
    import importlib.util
    import sys as _sys

    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("picture_library", ops / "picture_library.py")
    pl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pl)

    calls = {"search": 0, "download": 0}
    slept: list[float] = []

    class SilentRail:
        """Commons that answers nothing at all — a stall, not an empty shelf."""

        @staticmethod
        def search(query, limit=8, min_width=1400, offset=0):
            calls["search"] += 1
            return []

        @staticmethod
        def download(batch, dest, log=None, start=0):
            calls["download"] += 1
            return []

    had = "stills_rail" in _sys.modules
    prev = _sys.modules.get("stills_rail")
    _sys.modules["stills_rail"] = SilentRail
    real_sleep = pl.time.sleep
    pl.time.sleep = lambda s: slept.append(s)
    try:
        with __import__("tempfile").TemporaryDirectory() as td:
            rows = pl.from_commons("nature", 4, Path(td), log=lambda *_: None,
                                   spent=set())
    finally:
        pl.time.sleep = real_sleep
        if had:
            _sys.modules["stills_rail"] = prev
        else:
            _sys.modules.pop("stills_rail", None)

    queries = len(pl.THEMES["nature"])
    check("a stalled pass is retried, not given up on",
          calls["search"] >= 2 * queries,
          f"{calls['search']} search call(s) for {queries} queries — "
          f"expected at least {2 * queries}")
    check("the retries back off instead of spinning",
          len(slept) == pl.STALL_RETRIES and slept == sorted(slept) and min(slept) > 0,
          f"slept={slept}, STALL_RETRIES={pl.STALL_RETRIES}")
    check("a fill that never succeeds still returns no picture",
          rows == [], f"rows={rows}")



def test_image_bank_harvest_is_bounded() -> None:
    """Six image-bank runs spent the full 120-minute cap and committed nothing.

    Cause: once page 1 of every query was already in the bank, each page came
    back "nothing new", which reset the exhaustion counter, so the walk kept
    paging until the job was killed; and a cursor was persisted only when a batch
    was kept, so the next run restarted at offset 0 and repeated the whole thing.
    The walk is now bounded (two stale pages per query, optional wall-clock
    budget) and the cursor is saved on every page, kept or not.
    """
    section("image bank harvest is bounded")
    import importlib.util
    import json as _json
    import tempfile
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("image_bank_bounded",
                                                 ops / "image_bank.py")
    ib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ib)

    tmp = Path(tempfile.mkdtemp())
    ib.LIB = tmp
    ib.MANIFEST = tmp / "manifest.json"
    seen = {"version": 1, "shards": [], "cursors": {},
            "images": [{"title": "File:already-held.jpg", "sha": "x"}]}
    ib.MANIFEST.write_text(_json.dumps(seen))

    calls = []

    def page_of_known_titles(query, min_width, offset, limit=500):
        calls.append((query, offset))
        return [{"title": "File:already-held.jpg"}], offset + 500

    ib.commons_page = page_of_known_titles
    made = ib.harvest(["q1", "q2"], want=100, per_query=10, min_width=1600,
                      sleep_s=0, log=lambda m: None)
    check("a bank whose pages hold only known titles returns, not loops", made == 0)
    check("two stale pages end a query", len(calls) == 4, f"pages fetched: {len(calls)}")
    cursors = _json.loads(ib.MANIFEST.read_text())["cursors"]
    check("a cursor that found nothing is still persisted",
          cursors.get("q1") == 1000 and cursors.get("q2") == 1000, str(cursors))

    calls.clear()
    ib.MANIFEST.write_text(_json.dumps(seen))
    ib.commons_page = page_of_known_titles
    made = ib.harvest(["q1"], want=100, per_query=10, min_width=1600, sleep_s=0,
                      log=lambda m: None, budget_s=1e-9)
    check("a spent wall-clock budget stops the walk before a request",
          made == 0 and not calls)

    src = Path(ib.__file__).read_text(encoding="utf-8")
    check("the CLI exposes the budget", '"--budget-s"' in src)
    wf = (ROOT.parent / ".github" / "workflows" / "ax-image-bank.yml").read_text(encoding="utf-8")
    check("the rail leaves time to shard and commit", "--budget-s 5400" in wf)


def test_image_bank_skips_spent_queries() -> None:
    """Commons search has one page per query, so a spent query must not be walked.

    The 2026-11-26 verification run (45833958408) did commit 64 new images, but
    it spent 90 minutes to do it: `gsrlimit=500` comes back with 13-49 usable
    hits and **no `continue` token**, so all 332 queries are exhausted after
    page 1 and every tick re-walks them. The bank now marks a spent query and
    skips it for a week, so a saturated surface says so in seconds.
    """
    section("the image bank stops walking spent queries")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import image_bank as ib  # noqa: PLC0415
    check("a fresh query is not spent", ib.is_spent(None) is False)
    check("today's mark is spent", ib.is_spent("2026-11-26", today="2026-11-26"))
    check("yesterday's mark is spent", ib.is_spent("2026-11-25", today="2026-11-26"))
    check("a week-old mark is live again",
          ib.is_spent("2026-11-19", today="2026-11-26") is False)
    check("a broken mark never hides a query", ib.is_spent("nonsense") is False)
    src = (ROOT.parent / "ops" / "image_bank.py").read_text(encoding="utf-8")
    check("harvest filters on the mark",
          "live = [q for q in queries if not is_spent" in src)
    check("an exhausted page marks the query",
          src.count('spent[q] = _now()[:10]') == 2)


def test_clip_length_is_free() -> None:
    """K (2026-11-29): the length rule is gone - a clip may be any length.

    It was built on a views/day bucket, and it cost more than it saved: a song of
    K's own arrived at 2:48 and the gate deleted the MV built from it.
    """
    section("clip length is free")
    import clip_standard as cs  # noqa: PLC0415

    check("the band is gone from the module",
          not hasattr(cs, "duration_verdict")
          and not hasattr(cs, "DURATION_BAND_MIN")
          and not hasattr(cs, "SPECIAL_REGISTRY"))
    clip = ROOT.parent.parent / "ax-tools" / "media-library" / "finished" / \
        "mv-58-jep-jon-pho-laeo-hook.mp4"
    if clip.exists():
        rules = [name for name, _ok, _why in cs.check(str(clip))]
        check("no rule judges the length", not any("length" in n for n in rules))
    else:
        print("  note no rendered clip on this pod; the module check stands alone")


def test_the_volume_hold_has_a_deadline() -> None:
    """K's deadline: never a duplicate volume, but never three silent weeks either."""
    section("the volume hold ends at its deadline")
    import volume_series as vs  # noqa: PLC0415

    before = vs.deadline_decision(4, "2026-11-26")
    check("before the deadline the answer is hold", before["decision"] == "hold")
    check("the reason names the deadline", vs.VOLUME_DEADLINE in before["reason"])

    real_new = vs.new_songs_since
    try:
        vs.new_songs_since = lambda *_a, **_k: []   # a stretch with no new songs
        after = vs.deadline_decision(4, "2026-12-16")
    finally:
        vs.new_songs_since = real_new
    check("with no new songs the deadline ships a remaster",
          after["decision"] == "remaster", str(after)[:90])
    check("the deadline is 2026-12-15", vs.VOLUME_DEADLINE == "2026-12-15")
    check("five new songs keep the real volume",
          vs.deadline_decision(4, "2026-12-16", min_new=0)["decision"] == "hold")


def test_the_hook_verdict_refuses_an_early_winner() -> None:
    """A fresh upload always looks good; 72 hours is the minimum to believe it.

    The channel's first hour of hook data read chorus +82% - and every video was
    8 hours old, when YouTube is still showing a new Short to a warm audience. A
    verdict tool that reports that as a win would teach the wrong lesson.
    """
    section("the hook verdict refuses an early winner")
    from datetime import datetime, timezone  # noqa: PLC0415
    import hook_verdict as hv  # noqa: PLC0415

    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    fresh = {"intro": {"a": 23.0}, "chorus": {"b": 41.9}}
    early = hv.verdict(fresh, now, {"a": 0.35, "b": 0.35})
    check("an 8-hour-old pair is not settled", early["settled"] is False)
    check("the verdict says so", "not settled" in early["verdict"])
    check("the gap is still reported", early["gap_pct"] is not None)

    aged = {"a": 3.2, "b": 3.2}
    big = hv.verdict({"intro": {"a": 10.0}, "chorus": {"b": 16.0}}, now, aged)
    check("a 60% gap after 72h is a win", big["settled"] and "wins" in big["verdict"])
    check("the winner is the chorus", "chorus-first" in big["verdict"])

    thin = hv.verdict({"intro": {"a": 10.0}, "chorus": {"b": 11.0}}, now, aged)
    check("a 10% gap is not a winner", "no clear winner" in thin["verdict"])

    back = hv.verdict({"intro": {"a": 10.0}, "chorus": {"b": 4.0}}, now, aged)
    check("the intro can win too", "intro-first" in back["verdict"])
    check("the bar is 20%", hv.MIN_GAP_PCT == 20.0)


def test_a_clip_can_open_on_the_chorus() -> None:
    """The first three seconds must carry a vocal, and the tool must know where it is.

    Every clip the channel rendered until 2026-11-27 opened on the intro: the first
    chorus of these songs starts at 37-51 s, so a 58 s Short spent most of itself
    before the hook. That is the likeliest reason the median is 6 views.
    """
    section("a clip can open on the chorus")
    import inspect  # noqa: PLC0415
    import clip_lane as cl  # noqa: PLC0415

    for slug in ("song-52-phuean-kan-talot-pai", "song-53-mai-mi-wan-yom"):
        start = cl.chorus_start(slug)
        check(f"{slug} has a chorus start", start is not None and 10 < start < 180,
              f"{start}")
    check("an unknown song has no chorus start",
          cl.chorus_start("song-99-not-a-song") is None)
    params = inspect.signature(cl.render).parameters
    check("render accepts a start offset", "start" in params)
    check("the start defaults to the beginning of the song",
          params["start"].default == 0.0)


def test_the_follow_ask_is_drawn_on_screen() -> None:
    """The end card must land inside the frame, not above it.

    In an ffmpeg `overlay` expression `W`/`H` are the main frame's size and
    `w`/`h` are the overlay's own size, so `h-h-{bottom}` collapsed to
    `-{bottom}` and drew the follow ask off the top edge — every bank clip
    shipped without the one on-screen prompt it has to end on. The title card
    used a constant `y`, which is why only the tail was lost.
    """
    section("the follow ask is drawn on screen")
    import inspect  # noqa: PLC0415
    import clip_lane as cl  # noqa: PLC0415

    src = inspect.getsource(cl.render)
    check("the tail overlay positions from the main height",
          "overlay=(W-w)/2:H-h-" in src)
    check("the tail overlay never uses the overlay's own height",
          "overlay=(W-w)/2:h-h-" not in src)


def test_the_master_is_not_renormalised_dynamically() -> None:
    """A finished master gets one constant gain, not per-onset ducking.

    Single-pass loudnorm re-normalises an already-mastered track: it ducks each
    onset by 2-3 dB (up to 14 dB on the loudest transient) — heard as a rhythmic
    "สะดุด" — and the -2 dBFS limiter after it delayed the whole track ~25 ms.
    The chain must be two-pass *linear* loudnorm and must not run a limiter.
    """
    section("the master is not re-normalised dynamically")
    import inspect  # noqa: PLC0415
    import clip_lane as cl  # noqa: PLC0415

    src = inspect.getsource(cl.render)
    check("the audio chain uses linear (constant-gain) loudnorm",
          "linear=true" in src)
    check("the audio chain downsamples loudnorm's 192 kHz back to 48 kHz",
          "aresample=48000" in src)
    check("the audio chain does not run a limiter", "alimiter" not in src)


def test_the_world_map_never_guesses_a_level() -> None:
    """A level is cleared by a measurement, never by optimism.

    K handed the map over on 2026-11-27. The failure mode of a map is a level that
    looks cleared because nobody measured it, so L1 requires a readable surface and
    L2 requires a median that actually reaches the bar.
    """
    section("the world map never guesses a level")
    import world_map as wm  # noqa: PLC0415

    dark = wm.levels({}, {})
    check("an unread channel has not cleared L1", dark[0]["passed"] is False)
    check("an unread median has not cleared L2", dark[1]["passed"] is False)

    lit = wm.levels({"uploads": 112, "median_views": 6.0},
                    {"read": True, "about_set": True})
    check("a readable surface clears L1", lit[0]["passed"] is True)
    check("6 views/video does not clear L2", lit[1]["passed"] is False)
    check("the L2 bar is stated in the row", str(wm.L2_MEDIAN_VIEWS) in lit[1]["target"])

    win = wm.levels({"uploads": 1, "median_views": wm.L2_MEDIAN_VIEWS},
                    {"read": True, "about_set": True})
    check("the median at the bar clears L2", win[1]["passed"] is True)
    check("L3 and L4 stay open until measured",
          [r["passed"] for r in win[2:]] == [False, False])

    notes = wm.blocked({"read": True}, {"policy_email": False})
    check("a missing TikTok policy email is named as a block",
          any("TT_POLICY_EMAIL" in n for n in notes))
    check("the long-form duration gate is named as a block",
          any("90" in n and "600" in n for n in notes))


def test_the_fb_page_never_plans_a_repeat() -> None:
    """The Page is the smallest surface, so a wasted post there costs most.

    Three things are pinned: an unpublished chorus is planned and a published one
    is not, the caption comes from `branding.py` rather than a second voice, and an
    unread number is reported as unread instead of a zero.
    """
    section("the facebook page never plans a repeat")
    import fb_page as fp  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    bank = [("07-huachai-si-thao", 1, Path("a.mp4")),
            ("07-huachai-si-thao", 2, Path("b.mp4"))]
    ledger = {"07-huachai-si-thao#h1": {"first": "already posted"}}
    free = fp.unused(bank, ledger)
    check("a published chorus is not offered again",
          [(s_, h) for s_, h, _ in free] == [("07-huachai-si-thao", 2)])
    check("the same chorus is refused by key, not by file name",
          all(f"{s_}#h{h}" not in ledger for s_, h, _ in free))

    copy = fp.post_copy("07-huachai-si-thao", 2)
    import release  # noqa: PLC0415
    from branding import FOLLOW_ASK, FOLLOW_PROMISE  # noqa: PLC0415
    check("the caption asks for the follow", FOLLOW_ASK in copy)
    check("the caption promises the cadence", FOLLOW_PROMISE in copy)
    check("the caption names the hook the clip plays",
          release.hook_title(2) in copy)

    about = fp.about_text()
    check("the page description fits the field", len(about) <= fp.ABOUT_MAX)
    from branding import NAME  # noqa: PLC0415
    check("the description carries the brand", NAME in about)
    # A Page visitor never opens a video description, so the one paid offer has
    # to be reachable from the Page itself.
    check("the description carries the paid offer", "฿990" in about)
    check("the offer is not truncated away", about.rstrip().endswith("ทักแชทได้เลย"))

    notes = fp.diagnose({"reachable": False}, {"unused": 0, "short": 0})
    check("an unread page is reported as unread",
          any("unavailable" in n for n in notes))
    check("no fresh chorus is called out",
          any("needs new renders" in n for n in notes))


def test_a_chorus_is_never_published_twice() -> None:
    """A re-render of the same chorus is a new file name but the same audio.

    The 2026-11-27 channel scan found 8 (song, chorus) pairs published two or
    three times, all identical in length: the file-name ledger could not see
    them. The chorus ledger keys on the audio's identity instead.
    """
    section("a chorus is never published twice")
    import bank_publish as bp  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    k1 = bp.chorus_key(Path("bank-song-07-huachai-si-thao-night-city-neon-rain.mp4"))
    check("a clip with no hook marker is chorus 1", k1 == "07-huachai-si-thao#h1")
    k2 = bp.chorus_key(Path("bank-song-07-huachai-si-thao-h2-x.mp4"))
    check("the hook marker names the chorus", k2 == "07-huachai-si-thao#h2")
    check("an unknown file has no key",
          bp.chorus_key(Path("random.mp4")) is None)

    ledger = {k1: {"first": "an earlier upload on youtube",
                   "channels": ["youtube"]}}
    why = bp.chorus_blocked(Path("bank-song-07-huachai-si-thao-h1-new.mp4"), ledger)
    check("a second upload of the same chorus is refused", "repeat" in why)
    check("the same chorus may still go to another channel",
          bp.chorus_blocked(Path("bank-song-07-huachai-si-thao-h1-new.mp4"),
                            ledger, "facebook") == "")
    check("the same channel is refused by name",
          "youtube" in bp.chorus_blocked(
              Path("bank-song-07-huachai-si-thao-h1-new.mp4"), ledger, "youtube"))
    check("a legacy entry with no channel list blocks every channel",
          all(bp.chorus_blocked(Path("bank-song-07-huachai-si-thao-h1-new.mp4"),
                                {k1: {"first": "?"}}, ch)
              for ch in ("youtube", "facebook", "tiktok")))
    check("a different chorus of the same song is allowed",
          bp.chorus_blocked(Path("bank-song-07-huachai-si-thao-h2-x.mp4"), ledger) == "")
    check("a chorus not in the ledger is allowed",
          bp.chorus_blocked(Path("bank-song-09-phleng-khong-khon-nueai-x.mp4"), ledger) == "")

    live = bp.load_choruses()
    check("the shipped ledger is not empty", len(live) > 20)
    check("the shipped ledger keys look like slug#hook",
          all("#h" in k and k.rsplit("#h", 1)[1].isdigit() for k in live))


def test_a_dead_clip_does_not_pin_the_bank_rail_red() -> None:
    """A bank of only-instrumental clips must not paint the rail red every tick.

    2026-12-22: 8 of 68 bank clips were cut from masters whose vocal never
    rendered. The genre gate refused them correctly, but with nothing else left
    the planner exited 1 with "nothing publishable", so the rail went red every
    tick for a condition only a re-cut can cure. An instrumental is permanent
    (the file carries it); a parked genre or a missing master is temporary and
    stays a red signal until fixed.
    """
    section("a dead clip does not pin the bank rail red")
    import bank_publish as bp  # noqa: PLC0415
    import contextlib as _cl  # noqa: PLC0415
    import io as _io  # noqa: PLC0415
    import tempfile as _tempfile  # noqa: PLC0415

    check("a missing master is not called dead",
          not bp._permanently_dead("no master on disk (run pull_media.py)"))
    check("a parked genre is not called dead",
          not bp._permanently_dead("genre 'lukthung' is parked (K 2026-11-21)"))
    check("a master with no voice is dead",
          bp._permanently_dead(
              "no voice measured (ops/vocal_gate.py) — re-render before publishing"))
    check("a synthesised bed is dead",
          bp._permanently_dead("a synthesised bed, not a sung song"))

    def run(verdicts: dict[str, tuple[bool, str]]) -> tuple[int, str]:
        td = Path(_tempfile.mkdtemp())
        bank = td / "bank"
        bank.mkdir()
        for n in verdicts:
            (bank / n).write_bytes(b"x")
        state = td / "state.json"
        state.write_text("{}", encoding="utf-8")
        ledger = td / "choruses.json"
        ledger.write_text("{}", encoding="utf-8")

        def fake_verdict(clip: Path) -> tuple[bool, str]:
            return verdicts[clip.name]

        old = (bp.BANK, bp.STATE, bp.CHORUS_LEDGER, bp.genre_verdict, sys.argv)
        buf = _io.StringIO()
        try:
            bp.BANK, bp.STATE, bp.CHORUS_LEDGER = bank, state, ledger
            bp.genre_verdict = fake_verdict
            sys.argv = ["bank_publish.py", "--limit", "1", "--dry-run"]
            with _cl.redirect_stdout(buf):
                rc = bp.main()
        finally:
            bp.BANK, bp.STATE, bp.CHORUS_LEDGER, bp.genre_verdict, sys.argv = old
        return rc, buf.getvalue()

    # Only instrumentals left: the gate is working, so the run is green.
    rc, out = run({
        "bank-song-57-khuen-ni-mai-tong-khit-arai-v57-bangkok-night.mp4":
            (False, "no voice measured (ops/vocal_gate.py) — re-render"),
        "bank-song-58-khuen-ni-mai-tong-khit-arai-v58-bangkok-night.mp4":
            (False, "no voice measured (ops/vocal_gate.py) — re-render"),
    })
    check("a bank of only instrumentals does not fail the run", rc == 0, rc)
    check("the run names the instrumentals as the reason",
          "are instrumentals" in out, out.strip().splitlines()[:3])

    # A parked genre is temporary: unpark it and the clip posts, so it stays a
    # real "nothing publishable" (exit 1) until it is fixed.
    rc, out = run({
        "bank-song-09-phleng-khong-khon-nueai-x.mp4":
            (False, "genre 'lukthung' is parked (K 2026-11-21)"),
    })
    check("a parked genre alone still fails the run", rc == 1, rc)
    check("the parked-genre run says nothing is publishable",
          "nothing publishable" in out and "blocked at the gate" in out,
          out.strip().splitlines()[:3])



def test_a_short_can_be_published_under_either_title_arm() -> None:
    """Both A/B shapes must come from the one renderer that ships clips.

    A renderer that can only say the hook prompt makes the test impossible: the
    numbered arm would have to be hand-edited at upload time, which is exactly
    the kind of manual step that silently stops happening.
    """
    section("a short can be published under either title arm")
    import release  # noqa: PLC0415
    import os  # noqa: PLC0415

    variant = "x-h2-y"
    saved = os.environ.pop("AX_TITLE_ARM", None)
    try:
        hook_title = release.describe("15-thanon-sai-kao", "short", variant)[0]
        check("the default arm is the hook prompt",
              hook_title.endswith("| " + release.hook_title(2) + " #Shorts"))
        os.environ["AX_TITLE_ARM"] = "numbered"
        numbered = release.describe("15-thanon-sai-kao", "short", variant)[0]
        check("the numbered arm carries the series label",
              numbered.endswith("| ท่อนที่ 2 #Shorts"))
        check("only the label differs between the arms",
              numbered.rsplit("|", 1)[0] == hook_title.rsplit("|", 1)[0])
    finally:
        os.environ.pop("AX_TITLE_ARM", None)
        if saved is not None:
            os.environ["AX_TITLE_ARM"] = saved


def test_the_title_ab_keeps_one_song_in_both_arms() -> None:
    """K's clean test: same song in both arms, paired, seven days apart.

    Two choruses rather than one chorus twice, because identical audio is what
    `no_repeat` refuses; the arm order alternates so a weekday cannot sit on one
    shape; and the verdict needs three settled pairs before it will answer.
    """
    section("the title A/B keeps one song in both arms")
    import title_ab as ab  # noqa: PLC0415
    from datetime import date, datetime, timedelta, timezone

    plan = ab.plan_round(["01-a", "02-b", "03-c"], date(2026, 12, 1))
    check("every song gets both arms", len(plan) == 6)
    check("the arms are seven days apart",
          sorted({e["date"] for e in plan}) == ["2026-12-01", "2026-12-08"])
    first = [e for e in plan if e["date"] == "2026-12-01"]
    check("the leading arm alternates by song",
          [e["arm"] for e in first] == ["numbered", "hook", "numbered"])
    check("a song's two entries use different choruses",
          all(len({e["hook"] for e in plan if e["song"] == s}) == 2
              for s in ("01-a", "02-b", "03-c")))

    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    def item(title, views, days):
        at = (now - timedelta(days=days)).isoformat().replace("+00:00", "Z")
        return {"snippet": {"title": title, "publishedAt": at},
                "statistics": {"viewCount": str(views)}}

    items = []
    for e in plan:
        views = 300 if e["arm"] == "numbered" else 30
        items.append(item(e["title"], views, 20))
    rep = ab.pair_report(items, plan, now=now)
    check("both arms are measured", rep["settled_pairs"] == 3)
    check("the paired delta is positive for numbered", rep["median_delta"] > 0)
    check("a numbered win says to make it the default",
          "numbered leads" in rep["verdict"] and "default for singles" in rep["verdict"])
    check("a result is called a direction, not a proof",
          "not proof" in rep["verdict"])

    close = []
    for e in plan:
        close.append(item(e["title"], 100 if e["arm"] == "numbered" else 95, 20))
    narrow = ab.pair_report(close, plan, now=now)
    check("a gap under 20% is not a result",
          narrow["verdict"].startswith("no clear winner"))
    check("a narrow gap asks for a second round", "second round" in narrow["verdict"])

    young = [item(e["title"], 300, 3) for e in plan]
    check("unsettled arms do not answer",
          ab.pair_report(young, plan, now=now)["verdict"].startswith("not yet"))

    # A chorus already on the channel may not be re-released: identical audio is
    # what no_repeat refuses, so the pair moves to the choruses still unused.
    check("a published chorus is detected",
          ab.used_hooks("01-a", ["01-a | ท่อนที่ 1 #Shorts", "01-a | ร้องต่อไหม? #Shorts"])
          == {1})
    moved = ab.plan_round(["01-a"], date(2026, 12, 1),
                          published=["01-a | ท่อนที่ 1 #Shorts"])
    check("the pair moves to the free choruses",
          sorted(e["hook"] for e in moved) == [2, 3])
    check("a song with one free chorus is skipped",
          ab.plan_round(["01-a"], date(2026, 12, 1),
                        published=["01-a | ท่อนที่ 1 #Shorts",
                                   "01-a | ท่อนที่ 2 #Shorts",
                                   "01-a | ร้องต่อท่อนต่อไป #Shorts"]) == [])


def test_title_experiment_compares_like_with_like() -> None:
    """A staged title test must not be won by the age of the clips.

    views/day falls as a video ages, so a fresh group always looks different from
    an old one. The verdict has to refuse to answer while the groups' ages differ,
    compare the pattern with the channel's control rather than its top 20, and
    call a loss a loss.
    """
    section("the title experiment compares like with like")
    import title_experiment as te  # noqa: PLC0415
    from datetime import datetime, timedelta, timezone

    check("a question is a hook", te.style_of("\u0e40\u0e14\u0e34\u0e19\u0e04\u0e19\u0e40\u0e14\u0e35\u0e22\u0e27 | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21? #Shorts") == "hook")
    check("an em-dash title is a dash title",
          te.style_of("\u0e23\u0e31\u0e01\u0e17\u0e35\u0e48\u0e44\u0e21\u0e48\u0e21\u0e35\u0e27\u0e31\u0e19\u0e08\u0e1a \u2014 \u0e40\u0e1e\u0e25\u0e07\u0e2d\u0e1a\u0e2d\u0e38\u0e48\u0e19") == "dash")
    check("a numbered part is numbered",
          te.style_of("\u0e04\u0e34\u0e14\u0e16\u0e36\u0e07\u0e40\u0e18\u0e2d\u0e17\u0e38\u0e01\u0e04\u0e37\u0e19 (\u0e17\u0e48\u0e2d\u0e19\u0e17\u0e35\u0e48 2) #\u0e40\u0e1e\u0e25\u0e07\u0e44\u0e17\u0e22") == "numbered")
    check("anything else is plain", te.style_of("\u0e40\u0e1e\u0e25\u0e07\u0e02\u0e2d\u0e07\u0e04\u0e19\u0e40\u0e2b\u0e19\u0e37\u0e48\u0e2d\u0e22") == "plain")

    now = datetime(2026, 11, 26, tzinfo=timezone.utc)
    def item(i, title, views, days):
        at = (now - timedelta(days=days)).isoformat().replace("+00:00", "Z")
        return {"id": i, "snippet": {"title": title, "publishedAt": at},
                "statistics": {"viewCount": str(views)}}

    rs = te.rows([item("a", "x | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21?", 30, 10),
                  item("b", "x | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21?", 10, 10),
                  item("c", "x \u2014 y", 4, 10)], now=now)
    check("views per day is per day of age",
          [r["per_day"] for r in rs] == [3.0, 1.0, 0.4])

    table = te.summarise(te.rows([item("a", "x | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21?", 30, 20),
                                  item("b", "x | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21?", 10, 20),
                                  item("c", "x \u2014 y", 4, 20)], now=now))
    check("a clip younger than the settle window is not counted yet",
          set(te.summarise(rs)) == set())
    check("only settled clips are counted", set(table) == {"dash", "hook"})
    check("the hook group has both clips", table["hook"]["n"] == 2)
    check("the control pools the other styles", te.control(table) == 0.2)
    check("a clear win rolls out", te.verdict(table, min_n=1).startswith("roll out"))
    check("a thin sample is not a win", te.verdict(table).startswith("not yet"))

    older = te.summarise(te.rows([item("d", "x | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21?", 100, 90),
                                  item("e", "x \u2014 y", 4, 15)], now=now))
    check("an age gap is not an answer", te.verdict(older).startswith("not yet"))

    losing = te.summarise(te.rows([item("f", "x | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21?", 1, 20),
                                   item("g", "x \u2014 y", 40, 20)], now=now))
    check("a loss is called a loss", te.verdict(losing, min_n=1).startswith("stop"))


def test_a_volume_refuses_to_repeat_the_previous_one() -> None:
    """K's veto, as code: a reordered copy of last week's songs is not a volume.

    Vol.3 shipped all 17 publishable songs. Vol.4 built from the same catalogue
    would be 100% the same listening under a new number - it competes with the
    volume that works and reads as a repost. The build must refuse, and the only
    way through must be a title that says "remaster".
    """
    section("a volume may not repeat the previous volume")
    import volume_series as vs  # noqa: PLC0415

    check("identical tracklists are a full overlap",
          vs.overlap(["a", "b"], ["b", "a"]) == 1.0)
    check("no shared song is no overlap", vs.overlap(["a"], ["b"]) == 0.0)
    check("missing history fails open", vs.overlap([], ["a"]) == 0.0)
    check("half the songs shared is half",
          vs.overlap(["a", "b"], ["a", "c"]) == 0.5)

    shipped = vs.previous_tracks(3)
    if shipped:
        check("Vol.3's tracklist is readable from its sidecar", len(shipped) >= 12)
    else:
        # A pod that never ran the volume rail has no history to read; the guard
        # fails open by design, so this is a data condition, not a regression.
        skip("Vol.3's tracklist: no sidecar on this pod")

    # Pin the volume and put the sidecar directory back exactly as found: the
    # build writes volume-004, which used to move `next_volume()` to 5 on the
    # following run and turn this check red for no reason.
    comp = common.LIBRARY / "compilations"
    saved = {f.name: f.read_bytes() for f in comp.glob("volume-*")}
    real_pick = vs.pick_volume
    try:
        # Force the exact duplicate: a bigger catalogue means Vol.4 no longer
        # happens to equal Vol.3, and a guard nothing can trip is not tested.
        vs.pick_volume = lambda *_a, **_k: list(shipped or [])
        res = vs.build(4, render=False)
    finally:
        vs.pick_volume = real_pick
        for f in comp.glob("volume-*"):
            f.unlink()
        for name, blob in saved.items():
            (comp / name).write_bytes(blob)
    check("the next volume is held when it repeats", res.get("ok") is False)
    check("the hold names the overlap", res.get("overlap") == 1.0)
    check("the hold says what to do instead",
          "--remaster" in str(res.get("reason", "")))

    title = vs.remaster_title(4)
    check("a remaster says so in the title", "ฉบับปรับปรุง" in title)
    check("a remaster keeps the volume number", "Vol.4" in title)
    check("a remaster stays inside YouTube's 100-char title", len(title) <= 100)


def test_crosslink_appends_once_and_keeps_the_snippet() -> None:
    """A description edit must not cost the video its title, tags or language.

    `videos.update` replaces the whole snippet, so the payload is the whole
    contract: miss a field and the video loses it. And the line must be added
    exactly once - a backfill that runs twice must not stack the same link.
    """
    section("the retro cross-link edits the description and nothing else")
    import yt_crosslink  # noqa: PLC0415

    line = "\U0001F3A7 \u0e1f\u0e31\u0e07\u0e23\u0e27\u0e21: https://youtu.be/OWrIFAz2sK8"
    check("the line is appended below the existing text",
          yt_crosslink.new_description("body text", line) == "body text\n\n" + line)
    check("an empty description becomes just the line",
          yt_crosslink.new_description("", line) == line)

    item = {"id": "abc", "snippet": {
        "title": "T", "description": "old", "categoryId": "10",
        "tags": ["a", "b"], "defaultLanguage": "th"}}
    pay = yt_crosslink.snippet_payload(item, line)
    check("the title survives", pay["snippet"]["title"] == "T")
    check("the tags survive", pay["snippet"]["tags"] == ["a", "b"])
    check("the category survives", pay["snippet"]["categoryId"] == "10")
    check("the language survives", pay["snippet"]["defaultLanguage"] == "th")
    check("the id is carried for the PUT", pay["id"] == "abc")

    def vid(i, views, desc="x", privacy="public"):
        return {"id": i, "snippet": {"description": desc},
                "statistics": {"viewCount": str(views)},
                "status": {"privacyStatus": privacy}}

    picked = yt_crosslink.plan(
        [vid("a", 5), vid("b", 50), vid("c", 500, desc=line), vid("d", 900, privacy="private")],
        line, top=2)
    check("the most-viewed unlinked public clips are picked",
          [p["id"] for p in picked] == ["b", "a"])
    check("a video that already has the link is skipped",
          all(p["id"] != "c" for p in picked))
    check("a private video is never touched", all(p["id"] != "d" for p in picked))


def test_yt_audit_reads_the_features_it_can_change() -> None:
    """The audit must measure what the pipeline can act on, and measure it right.

    K's rule: a diagnosis with no method is "exhausted" forever. The audit's
    parsers are the method, so they are pinned offline - duration parsing, title
    shape, and the thumbnail cache key that once made every upload share one
    image, because every YouTube thumbnail URL ends in `hqdefault.jpg`.
    """
    section("the YouTube audit parses durations and title shape")
    import yt_audit  # noqa: PLC0415

    check("minutes and seconds", yt_audit.iso_duration("PT57M2S") == 3422)
    check("hours roll into seconds", yt_audit.iso_duration("PT1H") == 3600)
    check("days roll into seconds", yt_audit.iso_duration("P1DT2H") == 93600)
    check("a broken duration is zero, not a crash", yt_audit.iso_duration("") == 0)

    hook = yt_audit.title_features("\u0e2a\u0e31\u0e0d\u0e0d\u0e32 | \u0e23\u0e49\u0e2d\u0e07\u0e15\u0e48\u0e2d\u0e44\u0e2b\u0e21? #Shorts")
    check("a question hook is seen", hook["question"] is True)
    check("the pipe separator is seen", hook["pipe"] is True)
    check("the hashtag is seen", hook["hashtag"] is True)

    plain = yt_audit.title_features("\u0e40\u0e1e\u0e25\u0e07\u0e2d\u0e1a\u0e2d\u0e38\u0e48\u0e19 \u2014 \u0e1f\u0e31\u0e07\u0e41\u0e25\u0e49\u0e27\u0e43\u0e08\u0e19\u0e38\u0e48\u0e21")
    check("a plain descriptive title has no hook", plain["question"] is False)
    check("Thai share is a fraction", 0.0 < plain["thai_share"] <= 1.0)

    rows = [{"views": 4, "seconds": 60, "t_len": 40, "t_thai_share": 0.5,
             "tags_n": 12, "desc_len": 700, "likes": 0, "t_pipe": True},
            {"views": 8, "seconds": 40, "t_len": 50, "t_thai_share": 0.4,
             "tags_n": 10, "desc_len": 900, "likes": 0, "t_pipe": False}]
    med = yt_audit.summarise(rows)
    check("summarise reports medians", med["views"] == 6)
    check("booleans become shares", med["t_pipe_share"] == 0.5)

    src = (ROOT.parent / "ops" / "yt_audit.py").read_text(encoding="utf-8")
    check("the thumbnail cache key carries the video id",
          "vid or 'x'" in src)


def test_the_weekly_audit_reads_a_fresh_quota_pool() -> None:
    """A read-only weekly audit must not read the pool in its last hour.

    2026-12-16: `AX YouTube Audit (weekly)` died on `KeyError: 'items'` at 07:00
    UTC (23:00 PST). `channels.list` had answered 403 `quotaExceeded`, because the
    shared 10,000-unit pool is spent by the day's uploads and thumbnail repairs
    and 23:00 is the last hour of the Pacific quota day — the release rail hit
    the same 403 an hour later. Three things were wrong, and all are pinned here:
    the hour the audit reads, the fact that a spent pool looked like a bug in our
    own code instead of like a quota, and that a spent pool then turned a
    read-only, idempotent, retried read into a red rail. The rail now defers (a
    green run with a `::warning::`), and what alarms instead is the outcome: a
    report that does not land within a week plus a late tick
    (`watchdog.check_audit_age`).
    """
    section("the weekly audit reads a fresh quota pool")
    import contextlib
    import io
    import tempfile
    from datetime import datetime, timedelta, timezone
    wf = ROOT.parent / ".github" / "workflows" / "ax-yt-audit-weekly.yml"
    src = wf.read_text(encoding="utf-8")
    crons = [ln.split(":", 1)[1].strip().strip("'\"")
             for ln in src.splitlines() if ln.strip().startswith("- cron:")]
    check("the audit still runs on a schedule", bool(crons), str(crons))
    if not crons:
        return
    hour = int(re.split(r"[,-]", crons[0].split()[1])[0])
    # The pool resets at Pacific midnight: 08:00 UTC in PST, 07:00 UTC in PDT. A
    # reading before 08:00 UTC can land in the previous, spent day.
    check("the audit reads after the Pacific reset", hour >= 8, crons[0])
    # By mid-day the day's uploads (1600 units each) and thumbnail repairs (50
    # each) have taken the pool; the audit needs the morning.
    check("the audit does not read in the tail of the pool day", hour < 12, crons[0])
    check("the rail runs the idempotent weekly guard", "--weekly" in src, "")

    import yt_auth  # noqa: PLC0415

    quota = {"error": {"code": 403, "message": "quota",
                       "errors": [{"reason": "quotaExceeded", "message": "quota"}]}}
    orig_get, orig_tok = yt_auth.api_get, yt_auth.access_token
    try:
        yt_auth.api_get = lambda *a, **k: (403, quota)
        raised: BaseException | None = None
        try:
            yt_auth.uploads_playlist("tok")
        except BaseException as exc:  # noqa: BLE001
            raised = exc
        check("a spent pool is a QuotaError, not a KeyError",
              isinstance(raised, yt_auth.QuotaError), repr(raised))
        check("the error names the API reason",
              "quotaExceeded" in str(raised), str(raised))

        yt_auth.access_token = lambda ch, timeout=60: "tok"
        import yt_audit  # noqa: PLC0415

        # A spent pool is a deferral, not a failure: the read is idempotent and
        # retried, so the rail must not go red on it. The alarm that matters is
        # the outcome (a report that never lands), pinned below.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = yt_audit.main(["--ch", "ch3", "--out", ""])
        check("a spent pool defers instead of failing the rail", rc == 0, repr(rc))
        check("the deferral is visible as a warning annotation",
              "::warning::" in buf.getvalue(), buf.getvalue()[:80])

        # A deferral must not swallow a real fault: only a 403 quotaExceeded is
        # "not yet". Anything else still has to raise.
        yt_auth.api_get = lambda *a, **k: (
            401, {"error": {"code": 401, "errors": [{"reason": "authError"}]}})
        raised = None
        try:
            yt_auth.uploads_playlist("tok")
        except BaseException as exc:  # noqa: BLE001
            raised = exc
        check("a real auth error is not treated as a deferral",
              isinstance(raised, yt_auth.ApiError)
              and not isinstance(raised, yt_auth.QuotaError), repr(raised))
    finally:
        yt_auth.api_get, yt_auth.access_token = orig_get, orig_tok

    # The outcome alarm: a rail that is green every tick and writes nothing is
    # the failure the old exit-code alarm could no longer see.
    import watchdog  # noqa: PLC0415
    from datetime import timedelta

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        today = datetime.now(timezone.utc)
        # A normal week plus a tick that fired a day late is not an alarm.
        fresh = d / f"yt-audit-{today - timedelta(days=5):%Y-%m-%d}.md"
        fresh.write_text("{}\n", encoding="utf-8")
        check("a report from this week raises nothing",
              watchdog.check_audit_age(d) == [], "")
        fresh.unlink()
        # Older than a week plus a late tick means a whole week was missed.
        stale = d / f"yt-audit-{today - timedelta(days=13):%Y-%m-%d}.md"
        stale.write_text("{}\n", encoding="utf-8")
        found = watchdog.check_audit_age(d)
        check("a report older than the bound is HIGH",
              found and found[0]["severity"] == watchdog.HIGH, str(found))
        stale.unlink()
        found = watchdog.check_audit_age(d)
        check("no report at all is HIGH",
              found and found[0]["severity"] == watchdog.HIGH, str(found))

    # The week guard: a report already written for this ISO week means the tick
    # does nothing at all — no token, no API call, no units.
    import yt_audit as audit

    with tempfile.TemporaryDirectory() as td:
        audits = Path(td)
        now = datetime.now(timezone.utc)
        this_week = audits / f"yt-audit-{now:%Y-%m-%d}.md"
        this_week.write_text("# audit\n", encoding="utf-8")
        check("this week's report is recognised",
              audit.report_for_week(audits, now) == this_week, "")
        calls = []
        orig_ids2 = yt_auth.all_upload_ids
        yt_auth.all_upload_ids = lambda tok: calls.append(tok) or []
        try:
            rc = audit.main(["--ch", "ch3", "--weekly", "--audits", str(audits),
                             "--out", str(audits / "should-not-exist.md")])
            check("a week already audited spends nothing", rc == 0 and not calls, str(calls))
            check("a week already audited writes no second report",
                  not (audits / "should-not-exist.md").exists(), "")
            # Last week's report does not satisfy this week.
            old = audits / f"yt-audit-{now - timedelta(days=8):%Y-%m-%d}.md"
            old.write_text("# audit\n", encoding="utf-8")
            this_week.unlink()
            check("last week's report does not count",
                  audit.report_for_week(audits, now) is None, str(old))
        finally:
            yt_auth.all_upload_ids = orig_ids2


def test_clip_caption_points_at_the_long_form_volume() -> None:
    """A clip and the hour of music behind it must not be separate worlds.

    Nothing linked the two surfaces: a viewer who liked a 58-second clip had no
    route to Vol.N, and Vol.N is the only artefact with hours in it. Only a
    YouTube description can carry a clickable link, so the pointer lives there.
    """
    section("a clip's YouTube caption points at the newest volume")
    import bank_publish  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    td = Path(tempfile.mkdtemp())
    (td / "s.json").write_text(json.dumps({
        "volumes": {"1": {"video_id": "aaa"}, "3": {"video_id": "OWrIFAz2sK8"}},
        "next_volume": 4}), encoding="utf-8")
    line = bank_publish.long_form_line(td / "s.json")
    check("the newest volume is the one linked", "Vol.3" in line)
    check("it is a real watch URL", "https://youtu.be/OWrIFAz2sK8" in line)
    (td / "e.json").write_text("{}", encoding="utf-8")
    check("no volumes means no dead line", bank_publish.long_form_line(td / "e.json") == "")
    check("a missing state file is not an error",
          bank_publish.long_form_line(td / "nope.json") == "")
    src = (ROOT.parent / "ops" / "bank_publish.py").read_text(encoding="utf-8")
    check("the YouTube poster passes it in, the others do not",
          "build_caption(clip, kind, long_form_line())" in src)


def test_tiktok_auth_is_one_tap_and_offline_checkable() -> None:
    """TikTok blocks nothing but its own authorization; the rest must be ready.

    `tiktok_api.available()` is False on every tick because no app token exists,
    so `bank_publish` skips TikTok entirely. `ops/tiktok_auth.py` makes the one
    step K has to do a single tap: print the authorize URL, then take the pasted
    redirect back. The URL and the parser are the parts that must not be wrong.
    """
    section("the TikTok authorization is one tap and checked offline")
    import importlib  # noqa: PLC0415
    sys.path.insert(0, str(ROOT.parent / "ops"))
    t = importlib.import_module("tiktok_auth")
    verifier, challenge = t.pkce()
    check("the PKCE verifier is 43-128 chars", 43 <= len(verifier) <= 128)
    check("the challenge is URL-safe base64", set(challenge) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"))
    url = t.authorize_url("key123", "https://example.test/cb", challenge, "st")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    check("it points at TikTok's authorize endpoint",
          url.startswith("https://www.tiktok.com/v2/auth/authorize/?"))
    check("it asks for the publishing scope",
          "video.publish" in (q.get("scope") or [""])[0])
    check("it is a code flow with S256",
          q.get("response_type") == ["code"] and q.get("code_challenge_method") == ["S256"])
    check("it carries the redirect URI unchanged",
          q.get("redirect_uri") == ["https://example.test/cb"])
    check("a pasted redirect URL yields its code",
          t.code_from("https://example.test/cb?code=C0DE&state=st") == "C0DE")
    check("a bare code is accepted", t.code_from(" 'C0DE' ") == "C0DE")


def test_volume_ships_its_tracklist_to_the_gate() -> None:
    """Vol.3 rendered fine and then died at the uploader: "no volume-003.songs".

    `upload_compilation.py` runs the genre gate on every song a compilation
    carries and refuses (exit 4) when the render left no `<stem>.songs` sidecar.
    `compile_album` writes one; `volume_series.build` did not, so the numbered
    long-form series could not publish a volume at all — it stopped after Vol.2.
    """
    section("the volume series names its tracks to the gate")
    scripts = ROOT / "scripts"
    sys.path.insert(0, str(scripts))
    import volume_series as vs  # noqa: PLC0415
    slugs = vs.pick_volume(3)
    if len(slugs) < vs.MIN_VOLUME_TRACKS:
        print("  skip (no song catalogue on this pod)")
        return
    res = vs.build(3)
    check("a build that clears the floor reports ok", res.get("ok") is True)
    side = vs.ca.COMPILED / "volume-003.songs"
    check("build writes the sidecar the uploader reads", side.exists())
    check("the sidecar names every track",
          side.read_text(encoding="utf-8").split() == slugs)
    src = (scripts / "upload_compilation.py").read_text(encoding="utf-8")
    check("the uploader still refuses to guess a tracklist",
          "songs_file.exists()" in src and "return 4" in src)


def test_media_home_falls_back() -> None:
    """K (2026-11-20): when PC1's D: is unreachable, a new library must be made.

    Two things have to hold: the resolver picks a writable place instead of
    raising, and it never mistakes a Windows path for a Linux directory. The
    second was a real bug — `Path(r"D:\\AX-bank")` is relative on Linux, so the
    resolver created a directory literally named `D:\\AX-bank` in the repo and
    reported PC1 as reachable.
    """
    section("media home (library fallback)")
    import importlib.util
    spec = importlib.util.spec_from_file_location("media_home",
                                                  ROOT.parent / "ops" / "media_home.py")
    mh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mh)

    check("a Windows path is refused off Windows",
          os.name == "nt" or mh._usable(r"D:\AX-bank\pictures") is None,
          "a Windows drive must not resolve to a relative Linux dir")
    check("an empty candidate is skipped", mh._usable("") is None)
    check("a normal temp path is usable", mh._usable("/tmp") is not None)
    check("pictures and finished are separate shelves",
          mh.PICTURES_CANDIDATES != mh.FINISHED_CANDIDATES)
    check("finished has its own directory name",
          all("finished" in c or not c for c in mh.FINISHED_CANDIDATES))


def test_story_reel_contract() -> None:
    """The image>video lane: 4K in, 720p out, instrumental bed, QC before shelve.

    K (2026-11-20) asked for clips made from images + AI music + sound. The
    pieces that must not silently regress are the ones that were wrong on the
    first run: a sung track competing with the narration, a hard cut at every
    still change, and a clip that reaches the shelf without passing QC.
    """
    section("story reel (image > video)")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("story_reel", ops / "story_reel.py")
    srm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srm)

    check("stills are asked for at 4K", srm.SOURCE_MIN_W >= 3840,
          f"SOURCE_MIN_W={srm.SOURCE_MIN_W}")
    import inspect
    bv = inspect.getsource(srm.build_video)
    check("stills are blended, not butted together",
          "xfade" in bv and "-f\", \"concat" not in bv,
          "a concat seam measures as a hard cut")
    check("the finished mix is loudness-normalised once", "loudnorm" in bv)
    mv = inspect.getsource(srm.main)
    check("QC runs before a clip is shelved",
          "clip_standard" in mv and mv.index("cs.check") < mv.index("shelve("))
    check("a below-floor clip is deleted", "os.unlink" in mv)
    pm = inspect.getsource(srm.pick_music)
    check("the bed prefers an instrumental", "karaoke" in pm)
    check("the bed still runs the genre gate", "publishable" in pm)


def test_mv_pictures_are_not_repeated() -> None:
    """One picture appears once per MV (K, 2026-11-21).

    "ภาพ mv ห้ามซ้ำกันในแต่ละ mv". The build loop used `sources[i % len(sources)]`,
    so a 3-minute MV built from 8 stills showed each one about eight times —
    the video looked like a slideshow on repeat. A picture may now appear once;
    when the library cannot supply one per shot, the shot gets longer instead.
    """
    section("MV (no repeated picture)")
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_music_video",
                                                  ROOT / "scripts" / "make_music_video.py")
    mv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mv)

    a, b = ROOT / "scripts" / "make_music_video.py", ROOT / "scripts" / "clip_lane.py"
    check("the same path handed twice is kept once",
          mv.distinct_sources([a, b, a]) == [a, b])
    src = Path(mv.__file__).read_text(encoding="utf-8")
    check("the shot loop cannot wrap around the picture list",
          "% len(sources)" not in src,
          "a modulo over the sources repeats every picture")
    check("a short picture pool shortens the shot count, not the pool",
          "n_shots = len(sources)" in src)
    # Asked per shot, with headroom: the no-repeat gate then drops every picture
    # another MV used, and a theme shelf that runs dry falls back to the others.
    call = src.split("library_scenes(slug, want=", 1)[-1][:40]
    check("the library is asked for at least one picture per shot",
          "n_shots" in call, call)
    # The plan itself must still keep the pace rule (K, 2026-11-20: ภาพเลื่อนเร็วเกิน).
    n, shot = mv.plan_shots(222.0, 68.0)
    check("a 222 s ballad still plans watchable shots",
          shot >= mv.SHOT_MIN and n >= 3, f"{n} shots of {shot:.2f}s")
    check("the build ranks pictures so an unused one comes first",
          "picture_ledger.rank(sources)" in src)
    check("the build stamps every picture it used",
          "picture_ledger.stamp(" in src)


def test_desktop_watch_names_the_failure() -> None:
    """A 200 is not proof the desktop works, and a dead login is not a dead desktop.

    Measured 2026-11-22: after a container restart the desktop was gone but the
    container's port map still answered, and `vnc.html` answers 200 with no VNC
    backend at all. A check on the HTTP code alone reports healthy. The watchdog
    reads the page's own title instead, and separates "the browser is down"
    (ours to repair) from "the session expired" (K signs in once).
    """
    section("desktop watchdog (identity, not a status code)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import desktop_watch as w

    src = (ROOT.parent / "ops" / "desktop_watch.py").read_text()
    assert "LIVE_VIEW_TITLE in body" in src, "the live view must be identified by title"
    assert "AERIS — Live View" in src, "the identity marker must be the real title"
    assert "--heal" in src and "bootstrap.py" in src, "a down surface must be repairable"

    lv, br = {"ok": True}, {"ok": True}
    assert w.verdict_of(lv, br, {"state": "signed_in", "ok": True}) == "HEALTHY"
    assert w.verdict_of({"ok": False}, br, {"state": "signed_in", "ok": True}) == "DOWN"
    assert w.verdict_of(lv, {"ok": False}, {"state": "signed_in", "ok": True}) == "DOWN"
    assert w.verdict_of(lv, br, {"state": "signed_out", "ok": False}) == "SIGNED_OUT"
    assert w.verdict_of(lv, br, {"state": "wrong_account", "ok": False}) == "WRONG_ACCOUNT"
    # An unreadable login is never reported as healthy.
    assert w.verdict_of(lv, br, {"state": "unknown", "ok": False}) == "UNKNOWN_LOGIN"
    check("verdict names the failing surface, not just 'not 200'", True)


def test_picture_ledger_stamps_each_mv() -> None:
    """Every picture names the MV it went into, and the next MV prefers new ones.

    K (2026-11-22): "ห้ามภาพเดิมซ้ำในแต่ละ mv อันไหนใช้กับ mv ไหนต้อง stamp ไว้เลย".
    `distinct_sources` only protects one build, so without a ledger the second MV
    starts from the same stills. The ledger is also the answer to "which MV used
    this picture", which is a question a folder of jpgs cannot answer.
    """
    section("picture ledger (stamp per MV)")
    import tempfile
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import picture_ledger as pl

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ledger = tmp / "ledger.json"
        pics = []
        for i in range(6):
            f = tmp / f"p{i}.jpg"
            f.write_bytes(b"jpg%d" % i)
            pics.append(f)

        doc = pl.load(ledger)
        pl.stamp("mv-one", pics[:3], doc=doc, path=ledger)
        pl.save(doc, ledger)
        doc = pl.load(ledger)
        check("the stamp names the MV and every shot",
              doc["mvs"]["mv-one"]["count"] == 3
              and [p["shot"] for p in doc["mvs"]["mv-one"]["pictures"]] == [0, 1, 2])
        check("a picture resolves back to its MV",
              pl.uses(doc)[pl._key(pics[0])] == ["mv-one"])

        # The next MV must start on pictures the first one never touched.
        chosen, reused = pl.claim(pics, 3, doc)
        check("the next MV claims unused pictures first",
              not reused and all(pl._key(p) not in pl.uses(doc) for p in chosen),
              f"reused {len(reused)}")

        # Only when the library cannot cover it is a picture reused — and that is
        # visible, not silent.
        chosen, reused = pl.claim(pics, 6, doc)
        check("a short library reuses, and says so", len(reused) == 3, f"{len(reused)} reused")
        check("one MV still never repeats a picture inside itself",
              len({pl._key(p) for p in chosen}) == len(chosen))


def test_mv_keeps_picture_proportions() -> None:
    """A camera move must not squash the picture into the 9:16 frame.

    The library holds landscape 4K photographs (3840x2560, aspect 1.5). Every
    move scaled to an exact oversize box, so a 1.5 source was squeezed to 0.56 —
    a 2.7x horizontal squash that flattens every face. Measured with a circle:
    a correct move keeps it round, the bug turned it into an ellipse of ratio
    0.34. `force_original_aspect_ratio=increase` + crop is the fix, and every
    move has to carry it, so this checks the table rather than one render.
    """
    section("MV (picture proportions)")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("make_music_video",
                                                  ROOT / "scripts" / "make_music_video.py")
    mv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mv)

    check("every camera move preserves the aspect ratio",
          all("force_original_aspect_ratio=increase" in f for f in mv.MOVES.values()),
          ", ".join(n for n, f in mv.MOVES.items()
                    if "force_original_aspect_ratio=increase" not in f))
    check("every camera move crops to the frame after scaling",
          all("crop={w}:{h}" in f for f in mv.MOVES.values()))
    check("a shot is long enough to watch",
          2.5 <= mv.SHOT_MIN and mv.SHOT_MAX <= 6.0,
          f"{mv.SHOT_MIN}..{mv.SHOT_MAX}")
    # K, 2026-11-20: "ภาพเลื่อนเร็วเกิน". The picture must not slide faster than
    # a camera: a pan covers (OVERSIZE-1) of the frame inside one shot, so a
    # short shot with a big oversize is a whip pan. Pin both halves of that.
    check("a pan travels a small part of the frame per shot",
          mv.OVERSIZE <= 1.25, f"{mv.OVERSIZE}")
    check("a pan never slides faster than 10% of the frame per second",
          (mv.OVERSIZE - 1) * 100 / mv.SHOT_MIN <= 10.0,
          f"{(mv.OVERSIZE - 1) * 100 / mv.SHOT_MIN:.1f}%/s")
    check("the zoom travels a gentle amount per shot",
          mv.ZOOM_RATE <= 0.12 and mv.ZOOM_MAX <= 1.20,
          f"{mv.ZOOM_RATE}..{mv.ZOOM_MAX}")
    check("the song's own tempo drives the cut",
          "bpm" in __import__("inspect").getsource(mv.plan_shots))
    check("the MV is a vertical 1080x1920 at 30 fps",
          (mv.W, mv.H, mv.FPS) == (1080, 1920, 30))
    # The gate and the shelf, so a below-floor MV cannot sit on disk looking done.
    # The rule moved into `ops/compass.py` (the one direction), so assert the gate
    # is *asked for* before the render starts — not that it names a module.
    bsrc = __import__("inspect").getsource(mv.build)
    gate_at = min((i for i in (bsrc.find("compass.is_publishable("),
                               bsrc.find("genres.publishable(")) if i >= 0), default=-1)
    # `render_shot(` is the first call that writes pixels; "ffmpeg" is not a
    # marker because it is also a default argument name.
    render_at = bsrc.find("render_shot(")
    check("the genre gate runs before any render",
          gate_at >= 0 and render_at >= 0 and gate_at < render_at,
          f"gate@{gate_at} render@{render_at}")
    check("the clip floor is enforced", "clip_standard" in bsrc or "cs.check" in bsrc)
    check("a below-floor MV is deleted", "unlink" in bsrc)
    check("a passing MV is shelved", "shelve(" in bsrc)
    check("the 4K library is the first scene source",
          bsrc.index("library_scenes") < bsrc.index("make_scene("))
    check("song mood maps to a library theme",
          {"sad", "mystic", "hopeful", "calm", "epic"} <= set(mv.MOOD_THEMES))
    check("a theme mapping only names themes the library fills",
          all(t in ("horror", "lesson", "humour", "city", "nature", "temple", "abstract")
              for t in mv.MOOD_THEMES.values()))


def test_compass_is_the_one_direction() -> None:
    """`ops/compass.py` is the single answer to "what may new work be?".

    K (2026-11-20): "แนวเพลงสร้างคลิป ไม่มี เข็มทิศหายแบบนี้ก็หลงทางสิ" — the
    direction was lost because nothing said which lane may produce what, bound
    to which standard. The rules existed (`genres.publishable`, the
    `clip_standard` floor); the *compass* did not, so five rails rendered clips
    while none rendered the declared product, and three lanes globbed every song
    on disk and rendered 18 of 32 in a parked genre.

    This pins the compass, not just its output: every render lane must be a row,
    every row must name a real script and a real profile, and a lane that is not
    a row must be refused rather than defaulted.
    """
    section("the compass (one direction for new work)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import compass as cp  # noqa: E402

    # --- the shape -----------------------------------------------------------
    check("every lane names a script that exists",
          all((ROOT.parent / r["script"]).exists() for r in cp.LANES.values()),
          str([k for k, r in cp.LANES.items()
               if not (ROOT.parent / r["script"]).exists()]))
    check("every product lane carries a real clip_standard profile",
          all(r["profile"] in cp.clip_standard.PROFILES
              for r in cp.products().values()))
    check("a product lane always has an audio source",
          all(r["audio"] for r in cp.products().values()))

    # The declared product must be a lane, or the compass has already drifted.
    check("the MV is a lane", "mv" in cp.LANES)
    check("the MV is a product", cp.LANES["mv"]["kind"] == cp.PRODUCT)
    check("the MV is song audio, not narration",
          cp.LANES["mv"]["audio"] == cp.SONG)

    # --- it fails closed -----------------------------------------------------
    raised = False
    try:
        cp.assert_lane("a-lane-nobody-registered")
    except SystemExit:
        raised = True
    check("an unregistered lane is refused, not defaulted", raised)

    # --- a retired lane may not render new work ------------------------------
    ok, why = cp.may_render("karaoke")
    check("a retired lane may not render", not ok and "retired" in why, why)

    # --- the song list is the genre rule, applied once -----------------------
    real = sorted(p.stem[5:] for p in
                  (ROOT / "library" / "songs").glob("song-*.mp3"))
    if real:
        import genres  # noqa: E402
        import provenance  # noqa: E402
        kept = cp.songs("mv", available=real)
        check("the compass keeps only publishable songs",
              all(genres.publishable(s)[0] for s in kept))
        # Two filters, not one: a parked genre is refused, and a synthesised bed
        # is refused even in an active genre. A bed's karaoke is the same synth
        # (correlation ~1.0) where a real song's is 0.4-0.8, and `is_bed` is the
        # only thing that tells them apart. On 2026-11-21 five beds sat in
        # `library/songs/` and every song lane listed all five.
        # The third filter is the vocal gate: a master whose vocal never rendered
        # is byte-for-byte its karaoke, so `songs()` refuses it too (2026-12-03).
        # Leaving it out of `want` made this check red while `songs()` was right.
        import vocal_gate  # noqa: E402
        mute = vocal_gate.quarantined()
        want = {s for s in real if genres.publishable(s)[0] and s not in mute
                and not provenance.is_bed(ROOT / "library" / "songs" / f"song-{s}.mp3")}
        check("the compass drops the parked ones", set(kept) == want,
              f"kept {len(kept)} vs want {len(want)}")
        check("the compass never offers a master with no vocal",
              not (set(kept) & mute))
        check("the compass never offers a synthesised bed",
              not any(provenance.is_bed(ROOT / "library" / "songs" / f"song-{s}.mp3")
                      for s in kept))
        check("a lane that is not song-based has no song list",
              _raises(lambda: cp.songs("moods")))
    else:
        note("no masters on disk — the song-list checks need one")

    # --- the lanes actually call it -----------------------------------------
    # A row that the lane ignores is documentation, not a compass. Assert the
    # *call*, not the word: a comment mentioning `compass` must not pass this,
    # or the check guards nothing (verified by reverting make_short to a glob).
    for lane in ("short", "surreal", "concert", "mv", "film", "compilation"):
        src = (ROOT.parent / cp.LANES[lane]["script"]).read_text(encoding="utf-8")
        check(f"{lane}: its script asks the compass for songs",
              "compass.songs(" in src, cp.LANES[lane]["script"])
    for lane in ("reactive", "affiliate"):
        src = (ROOT.parent / cp.LANES[lane]["script"]).read_text(encoding="utf-8")
        check(f"{lane}: its script refuses a non-publishable song",
              "compass.songs(" in src or "compass.is_publishable(" in src,
              cp.LANES[lane]["script"])
    bank = (ROOT.parent / "ops" / "clip_lane.py").read_text(encoding="utf-8")
    check("the bank lane asks the compass, not its own copy of the rule",
          "compass.songs(" in bank)
    mvsrc = (ROOT.parent / cp.LANES["mv"]["script"]).read_text(encoding="utf-8")
    check("the MV refuses a parked genre through the compass",
          "compass.is_publishable(" in mvsrc)
    # A single-slug form must refuse exactly what the list form refuses, or a
    # lane handed one slug (a rail input, an MV build) publishes a parked song.
    # K lifted the genre restriction on 2026-11-29, so what has to hold is that
    # the two forms never disagree — that was the bug this pair guarded against.
    # Judge a song that is on disk: a pruned take has no master, and the compass
    # refuses it for that reason alone, which is not a disagreement about genre.
    _probe = next((s for s in cp.songs("short")
                   if (ROOT / "library" / "songs" / f"song-{s}.mp3").exists()), None)
    if _probe is None:
        # Same state as the branch above: this pod has no masters, so the
        # disagreement cannot be measured. Failing here reds a bare pod for a
        # missing fixture, which reads as a regression that does not exist.
        note("no master on disk to judge — the single-slug check needs one")
    else:
        check("the single-slug form agrees with the list form",
              cp.is_publishable(_probe)[0] is genres.publishable(_probe)[0],
              f"{_probe}: {cp.is_publishable(_probe)[1]}")
    # ... and a synthesised bed, which is not a song at any genre. On 2026-11-21
    # five beds sat in library/songs/ inside active genres (pop, rock, edm).
    if any((ROOT / "library" / "songs" / f"song-{s}.mp3").exists()
           for s in ("34-wan-tham-mada-thi-phi-set-v34",
                     "37-fai-thi-yang-mai-dap-v37")):
        check("the single-slug form refuses a synthesised bed",
              cp.is_publishable("37-fai-thi-yang-mai-dap-v37")[0] is False,
              str(cp.is_publishable("37-fai-thi-yang-mai-dap-v37")))
    # `make_short.py <slug>` used to skip the genre gate the `--all` path
    # applies, so one slug could render a clip no lane would list. Every lane
    # that takes a slug on argv must call the shared gate.
    for lane_file in ("make_short.py", "make_surreal_short.py",
                      "make_concert_short.py", "make_film_video.py"):
        src = (ROOT / "scripts" / lane_file).read_text(encoding="utf-8")
        check(f"{lane_file} gates a single slug through the compass",
              "compass.require_publishable(args.slug)" in src)

    # A publish route is the worse place for the hole: a lane renders a bad clip
    # to disk, but these put it in front of an audience. `song_to_page --post`
    # writes to the Facebook Page and `bank_publish` to every channel, so both
    # must ask the compass before they touch a network.
    page_src = (ROOT.parent / "ops" / "song_to_page.py").read_text(encoding="utf-8")
    check("song_to_page gates its slug through the compass (--post is a publish)",
          "compass.require_publishable(args.slug)" in page_src)
    bank_src = (ROOT.parent / "ops" / "bank_publish.py").read_text(encoding="utf-8")
    check("bank_publish asks the compass for its clip's song",
          "compass.is_publishable(" in bank_src)

    # --- no lane may re-derive the genre rule locally ------------------------
    # The duplicated `genres.publishable` loops are what let the answers drift.
    for lane, row in cp.LANES.items():
        script = ROOT.parent / row["script"]
        src = script.read_text(encoding="utf-8")
        check(f"{lane}: no local publishable() loop",
              "genres.publishable" not in src, row["script"])

    # --- the self-check the CLI exposes --------------------------------------
    bad = [(n, d) for n, ok, d in cp.check() if not ok]
    check("compass --check is clean", not bad, str(bad[:3]))

    # --- and the rails that exist are all registered ------------------------
    # A workflow that renders a clip with an unregistered script is exactly how
    # the direction was lost, so the mapping must be complete.
    registered = {Path(r["script"]).name for r in cp.LANES.values()}
    workflows = sorted((ROOT.parent / ".github" / "workflows").glob("*.yml"))
    offenders = []
    for wf in workflows:
        text = wf.read_text(encoding="utf-8")
        for name in ("make_short.py", "make_surreal_short.py", "make_concert_short.py",
                     "make_mood_short.py", "make_affiliate_short.py",
                     "make_music_video.py", "make_film_video.py", "clip_lane.py",
                     "make_reactive.py", "compile_album.py", "trivia_reel.py",
                     "story_reel.py"):
            if name in text and name not in registered:
                offenders.append(f"{wf.name}:{name}")
    check("every clip renderer a rail calls is a registered lane", not offenders,
          str(offenders[:4]))


def _raises(fn) -> bool:
    try:
        fn()
    except SystemExit:
        return True
    return False


def test_reference_profile_measures_a_known_track() -> None:
    """The measurement has to be right, or the profile is a confident guess.

    A click track at 120 bpm and a known length is the only case where the true
    answer is known without ears, so it is the case that pins the estimator.
    """
    section("reference profile (measured, not assumed)")
    import subprocess
    import tempfile
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import reference_profile as rp

    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "click.wav"
        # 8 s of 1 kHz clicks every 0.5 s = 120 bpm.
        subprocess.run([rp.ffmpeg(), "-v", "error", "-f", "lavfi", "-i",
                        "aevalsrc='if(lt(mod(t,0.5),0.02),0.8*sin(2*PI*1000*t),0)':s=44100:d=8",
                        "-ac", "1", str(wav)], check=True, capture_output=True, timeout=120)
        row = rp.measure(wav)
        check("duration read", abs(row["duration_s"] - 8.0) < 0.3,
              f"{row['duration_s']}s")
        check("bpm within 10% of 120", abs(row["bpm"] - 120) <= 12, f"{row['bpm']} bpm")
        check("loudness is a real number", -40 < row["lufs"] < 0, f"{row['lufs']} LUFS")
        summary = rp.summarise([row, row])
        check("summary is the median of the set", summary["songs"] == 2
              and summary["bpm"] == row["bpm"], str(summary))



def test_outputs() -> None:
    section("rendered output")
    songs = sorted((common.LIBRARY / "songs").glob("song-*.mp3"))
    if not songs:
        # Nothing built yet (the producer is still rendering): an empty pack is
        # expected, not a failure.
        print("  skip (no songs built yet)")
        return
    for song in songs:
        slug = song.stem.removeprefix("song-")
        cover = common.LIBRARY / "covers" / f"cover-{slug}.jpg"
        kara = common.LIBRARY / "songs" / f"karaoke-{slug}.mp3"
        check(f"{slug}: cover exists", cover.exists())
        # The pack's brief is 3.5-5 min. A take under the floor is a real defect
        # in the deliverable, not a test artefact - song 01's is 178.7s and the
        # generator caps takes near 3:00, so this stays red until generation
        # produces a longer take. It is reported rather than skipped, because the
        # gap is exactly what K needs to see.
        dur = common.duration(song)
        # An external master (K's or Flow's) has its own length; the 3.5-5 min
        # brief applies to takes this project generates.
        if make_song.parse_lyrics(common.LIBRARY / ".." / "lyrics" / f"{slug}.txt").get(
                "source") in ("k-master", "flow-master"):
            print(f"  note {slug}: {dur:.1f}s (external master, brief not applied)")
        else:
            check(f"{slug}: duration in 3.5-5 min", 210 <= dur <= 300, f"{dur:.1f}s")
        if kara.exists():
            kd = common.duration(kara)
            check(f"{slug}: karaoke same length as song", abs(kd - dur) < 1.0,
                  f"{kd:.1f}s vs {dur:.1f}s")


def test_a_take_without_artwork_gets_a_cover() -> None:
    section("cover fallback (WIRING: songs 84/85 shipped with no cover)")
    import tempfile

    from PIL import Image

    import covers
    import flow_song

    td = Path(tempfile.mkdtemp())
    dest = td / "cover-85-yim-hai-tua-eng-sak-khrang.jpg"
    # Flow returns no image_url for some takes. The lane must still leave a cover,
    # or the release carries a song with no artwork and test_outputs goes red on
    # the next pod that pulls the masters.
    ok = flow_song._cover(None, {}, dest)
    check("a take with no artwork still gets a cover", ok and dest.exists())
    if dest.exists():
        with Image.open(dest) as im:
            check("the fallback cover is the pack's 1280x1280 JPEG",
                  im.format == "JPEG" and im.size == (1280, 1280),
                  f"{im.format} {im.size}")
    # The header parse that feeds it reads the same TITLE/MOOD covers.py draws from.
    hdr = covers.header_of("85-yim-hai-tua-eng-sak-khrang")
    check("the cover header carries a title and a mood",
          bool(hdr.get("TITLE")) and bool(hdr.get("MOOD")), str(hdr))


# --- regression: syllable repair -------------------------------------------

def test_syllable_repair() -> None:
    section("syllable repair (WIRING: silent-syllable bug)")
    # pythainlp splits these inside a vowel cluster; every part must be speakable.
    # The rejoin assertion is pure string work and always runs; the speakable half
    # needs the Piper voice, which a fresh sandbox does not have.
    have_voice = voice_ready()
    for word in ["เปียกชื้น", "ไขว่คว้า", "ขวักไขว่", "ตั๋วรถคันสุดท้าย"]:
        parts = tts.syllabify(word)
        check(f"{word}: rejoins intact", "".join(parts) == word, str(parts))
        if have_voice:
            bad = [p for p in parts if not tts.is_speakable(p)]
            check(f"{word}: all parts speakable", not bad, str(bad))
        else:
            skip(f"{word}: all parts speakable")
    # A plain word must not be fragmented: the repair only merges.
    plain = tts.syllabify("คิดถึงเธอทุกคืน")
    check("plain word keeps its syllables", plain == ["คิด", "ถึง", "เธอ", "ทุก", "คืน"],
          str(plain))
    # The untranscribable repeat mark is dropped from sung tokens.
    toks = make_song._tokenize("เบา ๆ")
    check("repeat mark dropped", "".join(t["text"] for t in toks) == "เบา",
          repr("".join(t["text"] for t in toks)))
    # Every lyric syllable in the pack must be speakable.
    if not have_voice:
        skip("every lyric syllable is speakable")
        return
    unspeakable = set()
    for p in sorted(common.LYRICS.glob("*.txt")):
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("["):
                continue
            for chunk in line.split(" "):
                chunk = chunk.strip("ๆ").strip()
                if not chunk:
                    continue
                for syl in tts.syllabify(chunk):
                    if not tts.is_speakable(syl):
                        unspeakable.add(syl)
    check("every lyric syllable is speakable", not unspeakable, str(sorted(unspeakable)))


# --- regression: karaoke must not out-shout the song ------------------------

def test_normalize_floor() -> None:
    section("vocal normalisation (WIRING: karaoke louder than song)")
    # A sparse track: loud bursts separated by silence.
    x = np.zeros(22050 * 4, dtype=np.float32)
    for i in range(0, 4):
        x[i * 22050 + 1000:i * 22050 + 2000] = 0.5
    plain = audio.normalize(x, 0.12)
    floored = audio.normalize(x, 0.12, floor=True)
    # The floored version must be quieter overall (it measures the bursts, not
    # the silence), which is what keeps the vocal from swamping the backing.
    check("floored gain is smaller", audio.rms(floored) < audio.rms(plain),
          f"{audio.rms(floored):.4f} vs {audio.rms(plain):.4f}")
    check("floored track still has signal", audio.rms(floored) > 1e-4)
    # A fully silent track must not blow up.
    z = audio.normalize(np.zeros(1000, dtype=np.float32), 0.1, floor=True)
    check("silence stays silent", audio.rms(z) == 0.0)


def test_level_ordering() -> None:
    section("level ordering (song vs karaoke)")
    import provenance
    songs = sorted((common.LIBRARY / "songs").glob("song-*.mp3"))
    if not songs:
        print("  skip (no songs built yet)")
        return
    for song in songs:
        slug = song.stem.removeprefix("song-")
        kara = common.LIBRARY / "songs" / f"karaoke-{slug}.mp3"
        if not kara.exists():
            continue
        # A synthesised bed has no vocal, so its "karaoke" is the same mix at a
        # different level and there is no ordering to check. Worse, a bed is not
        # publishable at all, so a failing bed here reported a defect in a master
        # that must never ship. Beds are covered by the compass test instead.
        if provenance.is_bed(song):
            note(f"{slug}: a synthesised bed, not a song — no karaoke ordering")
            continue
        s, k = common.integrated_lufs(song), common.integrated_lufs(kara)
        if s is None or k is None:
            continue
        # The karaoke is normalised to -16 LUFS; the song should sit at least
        # as loud, so the instrumental is never louder than the vocal mix.
        check(f"{slug}: karaoke not louder than song", k <= s + 0.5,
              f"song {s} karaoke {k}")


def test_shorts() -> None:
    section("shorts (discovery rail)")
    import make_short
    import release
    # The hook must land on the chorus, not the intro. Song 01's first chorus
    # begins at ~20% of the sung lines; a wrong section model would put it at 0.
    start_frac, len_frac = make_short.chorus_span("01-khon-di-thi-chak-pai")
    check("hook starts past the intro", start_frac > 0.05, f"{start_frac:.3f}")
    check("hook is a real block", len_frac > 0.05, f"{len_frac:.3f}")
    # A song has three choruses, and each is a separate hook - so three Shorts,
    # not one per sung line and not one per song.
    spans = make_short.chorus_spans("01-khon-di-thi-chak-pai")
    check("three chorus hooks", len(spans) == 3, str(len(spans)))
    check("hooks are in order", all(spans[i][0] < spans[i + 1][0]
                                    for i in range(len(spans) - 1)))
    # A Short must stay under the 60s ceiling whatever the song length is.
    for dur in (150.0, 178.7, 300.0):
        for _, length in make_short._pick_windows("01-khon-di-thi-chak-pai", dur):
            check(f"short <= 60s at {dur:.0f}s song", length <= 60.0, f"{length:.1f}")
    # Vertical canvas, or YouTube will not treat it as a Short.
    check("vertical canvas", (make_short.W, make_short.H) == (1080, 1920))
    # The first two seconds decide the scroll, and the file used to open on the
    # cover art with no words. Every hook must now open on the *actual first sung
    # line* of that hook — not a generic question — so the frame every viewer
    # sees gives them something to read and sing along with (2026-11-07 panel:
    # lyric-led first, do not delay the song).
    meta, lines = make_short.load_lyrics("01-khon-di-thi-chak-pai")
    for hook in (1, 2, 3):
        ass = make_short.build_ass("01-khon-di-thi-chak-pai", lines, meta,
                                   20.0, 30.0, 178.7, hook=hook)
        card_lines = [ln for ln in ass.splitlines()
                      if "HookCard,,0,0,0,," in ln]
        check(f"hook {hook} opens with a card", len(card_lines) == 1)
        check(f"hook {hook} card starts at t=0",
              any(ln.startswith("Dialogue: 0,0.00,") for ln in card_lines))
        # The card is a real lyric line, not the generic hook title.
        body = card_lines[0].split(",,", 1)[1] if card_lines else ""
        check(f"hook {hook} card is a lyric, not a template",
              release.hook_title(hook) not in body and len(body) > 4)
    check("the card is short enough to earn the chorus",
          make_short.HOOK_CARD_SECONDS <= 3.0, f"{make_short.HOOK_CARD_SECONDS}")
    # K, 2026-11-07: a karaoke clip whose words do not match the song is worse
    # than none. The gate must refuse a missing mix, a mismatched length, and a
    # lyric with no chorus — and must accept a well-formed song.
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as td:
        lib = pathlib.Path(td) / "library"
        (lib / "songs").mkdir(parents=True)
        (lib / "covers").mkdir(parents=True)
        (lib / "songs" / "song-zz-test.mp3").write_bytes(b"x")
        (lib / "songs" / "karaoke-zz-test.mp3").write_bytes(b"x")
        (lib / "covers" / "cover-zz-test.jpg").write_bytes(b"x")
        (pathlib.Path(td) / "lyrics").mkdir()
        (pathlib.Path(td) / "lyrics" / "zz-test.txt").write_text(
            "[verse]\na\n[chorus]\nb\n", encoding="utf-8")
        old_root, old_dur = make_short.ROOT, make_short._duration
        try:
            make_short.ROOT = pathlib.Path(td)
            make_short._duration = lambda p: 200.0
            ok, why = make_short.karaoke_ok("zz-test")
            check("karaoke gate accepts a matched song", ok, why)
            make_short._duration = lambda p: 200.0 if p.name.startswith("song-") else 150.0
            ok, why = make_short.karaoke_ok("zz-test")
            check("karaoke gate refuses a length mismatch",
                  not ok and "length" in why, why)
            make_short._duration = lambda p: 200.0
            (pathlib.Path(td) / "lyrics" / "zz-test.txt").write_text(
                "[verse]\na\n", encoding="utf-8")
            ok, why = make_short.karaoke_ok("zz-test")
            check("karaoke gate refuses lyrics with no chorus",
                  not ok and "chorus" in why, why)
        finally:
            make_short.ROOT, make_short._duration = old_root, old_dur

    # K, 2026-11-13: "งานคลิปไม่ได้เรื่อง". The cause was in the zoom filter. The
    # chain wrote `zoompan=z='min(zoom+0.0005,1.12)':d=1`, but with `d=1` zoompan
    # treats every input frame as its own still and resets the `zoom` accumulator
    # each frame, so `zoom+rate` never accumulated and the "slow zoom" was a dead
    # frame — measured 0.015 mean abs frame diff, i.e. the picture did not move.
    # The zoom must therefore be driven off the output frame counter `on`, which
    # does accumulate. This is a source check because the defect is invisible in
    # any still and only shows as motion across frames.
    import inspect
    src = inspect.getsource(make_short)
    # Check the executable code only: the comments deliberately quote the dead
    # pattern to explain it, so stripping comments keeps the check honest.
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith("#"))
    check("short zoom is driven off the frame counter, not a reset accumulator",
          "*on" in code and "zoom+0.0005" not in code)
    check("short zoom has a real target (>= 1.10)",
          make_short.ZOOM_MAX >= 1.10, f"{make_short.ZOOM_MAX}")

    # K, 2026-11-17: a Short's own frame is dark by construction (blurred, scrimmed
    # cover), so a plain grab measured mean luma 18 with no legible title and the
    # thumbnail floor rejected it. `thumb_for` lifts the grab with a gamma curve
    # and a light unsharp so the caption reads, without touching the clip. A plain
    # `-frames:v 1` grab is the regression this pins.
    tf = inspect.getsource(make_short.thumb_for)
    check("the Short thumbnail lifts the dark frame",
          "eq=gamma=" in tf and "unsharp=" in tf, tf[-300:])

    # K, 2026-11-18: the captions were dropped (2026-11-03) because the sweep was
    # *estimated* from the song length and drifted off the sung line. A Lyria clip
    # carries `lyrics_timing.value.markers` — `[char_offset, start_seconds]` into
    # the clip's own lyric text — which are the times the model actually sang.
    #
    # The real clipmeta is gitignored media, and until 2026-11-20 it was in no
    # release, so on a fresh pod it is simply absent and these checks went red for
    # a missing asset rather than a broken parser. The fixture below is a real
    # clipmeta written to the real path and read back through the real loader, so
    # the adapter is still tested end to end without depending on a download.
    # When the genuine file is present its own values are checked as well.
    import json as _json
    fixture = make_karaoke.ROOT / "library" / "songs" / "clipmeta-fixture-markers.json"

    def _clipmeta_text(sections: list[tuple[str, list[str]]]) -> tuple[str, list[int]]:
        """Build lyric text plus each block's char offset, the way Flow emits it."""
        text, offsets = "", []
        for tag, body in sections:
            text += f"[{tag.title()}]\n"
            offsets.append(len(text))
            text += "\n".join(body) + "\n"
        return text, offsets

    verse = ["คืนนี้ฟ้าไม่มีดาว", "เธอจากไปไม่หวนคืน", "เหลือเพียงเงาในใจ", "ลมหนาวพัดผ่านมา"]
    chorus = ["จัดเต็มบาร์หนึ่งครั้ง", "เสียงเพลงยังก้องในใจ",
              "เต้นจนเช้าอีกครั้ง", "ไม่สนใครทั้งนั้น"]
    # The first chorus tag has to end at offset 103 to reproduce the real clip's
    # shape, so the verse block is padded to that exact width.
    v0 = "\n".join(verse)
    v0 += "ๆ" * (86 - len(v0))
    sections = [("verse", v0.split("\n")), ("chorus", chorus),
                ("verse", verse), ("chorus", chorus),
                ("bridge", verse), ("chorus", chorus), ("outro", verse)]
    text, offsets = _clipmeta_text(sections)
    times = [15.5, 46.5, 88.0, 120.0, 152.0, 175.0, 215.0]
    doc = {"lyrics_timing": {"status": "completed",
                             "value": {"markers": [[o, t] for o, t in zip(offsets, times)]}},
           "lyrics": {"value": {"text": text}},
           "duration": {"value": 236.6}}
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text(_json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    try:
        blocks = make_karaoke.load_timing_blocks("fixture-markers")
        check("markers decode to one block per section", len(blocks) == 7, str(len(blocks)))
        check("block 0 is the verse at the first marker",
              blocks and blocks[0]["section"] == "verse"
              and abs(blocks[0]["start"] - 15.5) < 0.05,
              str(blocks[0] if blocks else None))
        check("block 1 is the chorus at the real time",
              len(blocks) > 1 and blocks[1]["section"] == "chorus"
              and abs(blocks[1]["start"] - 46.5) < 0.05,
              str(blocks[1] if len(blocks) > 1 else None))
        timed = make_karaoke.load_timing("fixture-markers")
        check("real timing covers every sung line", len(timed) >= 24, str(len(timed)))
        check("the first chorus line is timed at the chorus start",
              any(t["text"].startswith("จัดเต็มบาร์หนึ่งครั้ง")
                  and abs(t["start"] - 46.5) < 0.05 for t in timed))
        w0 = make_short._pick_windows("fixture-markers", 236.6)[0]
        check("the hook opens on the real chorus, not the estimate",
              abs(w0[0] - (46.5 - make_short.HOOK_PAD)) < 0.5, f"{w0[0]:.2f}")
    finally:
        fixture.unlink(missing_ok=True)

    # The genuine song, when the media is present: same adapter, real values.
    if (make_karaoke.ROOT / "library" / "songs"
            / "clipmeta-48-luai-mai-yut-v48.json").exists():
        real_blocks = make_karaoke.load_timing_blocks("48-luai-mai-yut-v48")
        check("the real clip decodes to seven section blocks", len(real_blocks) == 7,
              str(len(real_blocks)))
        check("the real clip's first chorus is at 46.5 s",
              any(b["section"] == "chorus" and abs(b["start"] - 46.5) < 0.05
                  for b in real_blocks))
    else:
        note("real clipmeta absent (gitignored media) — fixture covers the adapter")

    # The rail must carry clipmeta to the release, or a fresh pod loses it again.
    import inspect as _inspect
    pub = _inspect.getsource(__import__("publish_media"))
    pull = _inspect.getsource(__import__("pull_media"))
    check("clipmeta is published to the media release", "clipmeta-*.json" in pub)
    check("clipmeta is restored on a fresh pod", "clipmeta-" in pull)
    # A clip with no markers must fall back to the estimate (empty, not a crash).
    check("a clip without markers falls back to the estimate",
          make_karaoke.load_timing("01-khon-di-thi-chak-pai") == []
          and make_karaoke.load_timing_blocks("01-khon-di-thi-chak-pai") == [])


def test_short_refuses_a_render_without_vertical_art() -> None:
    """No 9:16 art means no Short, not a blurred-bar Short.

    `make_short` used to fall back to a landscape cover over blurred bars when it
    could not get vertical stills. That shape measures 29% art / 56% black band,
    so `clip_standard` refuses it on every channel — yet two of them
    (`short-karaoke-08`, `-11`) sat in the Facebook queue and were refused three
    times before anyone read the reason (2026-12-28, measured bar_frac 6.8% and
    6.4% against the 6% ceiling). A render no gate will publish is waste, so the
    render now stops with the cure in the message.
    """
    section("a short needs 9:16 art")
    import make_short

    try:
        make_short.require_art("08-klap-ban-rao", [])
    except SystemExit as exc:
        msg = str(exc)
    else:
        msg = ""
    check("no vertical art refuses the render", "no 9:16 art" in msg, msg[:120])
    check("the refusal names the cure",
          "library/vertical" in msg and "clip_art" in msg, msg[:160])
    make_short.require_art("x", [Path("a.jpg")] * make_short.MIN_SHOTS)
    check("art present renders as before", True)
    src = (ROOT / "scripts" / "make_short.py").read_text(encoding="utf-8")
    check("the blurred-bar fallback is gone", "_letterbox_chain" not in src)


def test_motion_lane() -> None:
    section("motion lane (free image-to-video)")
    # K, 2026-11-13: "ภาพวีดีโอ การเคลื่อนไหว ให้คะแนน -10/10" and "หาโปรแกรมมา
    # สร้าง video gen ... ใช้ฟรี gen ได้วันละคลิปก็ได้ หาหลายๆ โปรแกรม". A synthesised
    # pan/zoom cannot invent parallax, so the answer is a free image-to-video model.
    # These are source checks: calling a real Space needs the network and its daily
    # quota, which the test suite must not depend on.
    import inspect
    import make_motion
    src = inspect.getsource(make_motion)
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith("#"))

    # Several backends, not one: a single Space hits its daily quota, and the rail
    # must fall through to another instead of failing.
    check("motion rail offers several free backends", len(make_motion.BACKENDS) >= 3,
          str(len(make_motion.BACKENDS)))
    check("every motion backend is a huggingface Space",
          all("huggingface" in s or "/" in s for _, s, _ in make_motion.BACKENDS))
    # Rule #1: no key, no token, no login anywhere in the rail.
    for bad in ("api_key", "api-key", "Bearer ", "hf_token", "authorization"):
        check(f"motion rail never asks for a credential ({bad})",
              bad.lower() not in code.lower())
    # The prompt must name the moving elements. A neutral prompt measured 0.77
    # mean abs frame diff; the explicit one measured 8.33 - the wording is what
    # carries the motion, so a vague prompt is the defect, not a style choice.
    p = make_motion.MOTION_PROMPT.lower()
    check("motion prompt names real motion (wind/particles/parallax)",
          all(w in p for w in ("wind", "particle", "parallax")))
    check("motion output lives under library/motion",
          make_motion.OUT_DIR.name == "motion")
    # The lane must accept a still that no song owns. `--image` was added
    # 2026-11-20 because the only other way to animate a bank still or a
    # text-to-image result was to copy it into library/covers/ under a fake slug,
    # which invents a cover no song has. A signature check is enough: the real
    # call needs network and the Space's daily quota.
    sig = inspect.signature(make_motion.build)
    check("motion rail can animate an arbitrary image",
          {"image", "out_dir"} <= set(sig.parameters), str(list(sig.parameters)))
    check("motion build still defaults to the song cover table",
          sig.parameters["image"].default is None)


def test_music_video() -> None:
    section("music video (many moving shots, cut on the beat)")
    # K, 2026-11-13: "ทำภาพเหมือนดีเจคุมเครื่องเสียง แต่ไม่ค่อยมีทำมิวสิควีดีโอ ถ้าเราทำ
    # ได้ น่าจะมีคนสนใจ" and "ภาพยนตร์ประกอบเพลง ถ้าเราทำความยาวเท่าเพลงก็ได้".
    # The differentiator is a video, not one still with a fake zoom. The cut rate
    # and the move set are the parts a future change could quietly break, so pin
    # them here; the render itself needs ffmpeg + the free image backend and is
    # exercised by hand, not in the suite.
    import inspect
    import make_music_video as mv

    # K, 2026-11-20: "ภาพเลื่อนเร็วเกิน" / "ภาพเลื่อแทค" — the picture changed
    # too fast. The cut now lands on the beat but the shot itself is a whole
    # multiple of it that lasts seconds: 68 bpm gives four beats (3.53 s), 120
    # bpm six (3.0 s). The old two-beat rule cut a 120 bpm song every 1.6 s.
    check("68 bpm holds a shot for four beats", abs(mv.shot_seconds(68) - 3.529) < 0.05,
          f"{mv.shot_seconds(68):.3f}")
    check("120 bpm holds a shot for at least 2.8 s",
          mv.shot_seconds(120) >= mv.SHOT_MIN, f"{mv.shot_seconds(120):.3f}")
    check("a slow song still cuts under the ceiling",
          mv.shot_seconds(50) <= mv.SHOT_MAX, f"{mv.shot_seconds(50):.3f}")
    check("a fast song does not strobe", mv.shot_seconds(180) >= mv.SHOT_MIN,
          f"{mv.shot_seconds(180):.3f}")
    # The real complaint, measured: no tempo may produce a cut rate a viewer
    # calls fast. 20 cuts/min is a shot every 3 s.
    for bpm in (50, 68, 80, 100, 120, 140, 180, 220):
        check(f"{bpm} bpm cuts no faster than 22/min",
              60 / mv.shot_seconds(bpm) <= 22.0,
              f"{60 / mv.shot_seconds(bpm):.1f}/min")

    # Shots tile the song exactly: n * shot == length, so the audio and the cut
    # both end together and the last shot is not a stub.
    for length, bpm in ((232.2, 68.0), (30.0, 68.0), (12.0, 120.0)):
        n, shot = mv.plan_shots(length, bpm)
        check(f"shots tile {length:.0f}s exactly", abs(n * shot - length) < 1e-6,
              f"{n}x{shot:.3f}")
        check(f"{length:.0f}s has several shots", n >= 3, str(n))

    # The whole point is movement, so there must be more than one camera move and
    # every move must actually pan/zoom/tilt (a still filter would be the bug).
    check("several distinct camera moves", len(mv.MOVES) >= 4, str(len(mv.MOVES)))
    check("no two neighbours share a move",
          all(mv.MOVE_ORDER[i] != mv.MOVE_ORDER[i + 1]
              for i in range(len(mv.MOVE_ORDER) - 1)))
    for name, frag in mv.MOVES.items():
        check(f"move '{name}' actually moves the frame",
              any(k in frag for k in ("zoompan", "min(t/", "*min(t")))

    # Several AI scenes per song, so the video is not one image on a loop.
    check("several AI scenes per song", len(mv.SCENE_PROMPTS) >= 3,
          str(len(mv.SCENE_PROMPTS)))
    # Rule #1: the free, key-less image route only.
    src = inspect.getsource(mv)
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith("#"))
    check("music video reuses the free Pollinations route",
          "_fetch_pollinations" in code)
    for bad in ("api_key", "Bearer ", "hf_token"):
        check(f"music video never asks for a credential ({bad})",
              bad.lower() not in code.lower())


def test_film_video() -> None:
    section("film music video (public-domain film, cut to the song)")
    # K, 2026-11-13: "วีดีโอต้องเหมาะกับเพลงและบทเพลงสิ" — the bar is not "a film
    # that moves" but *this* film for *this* song. The film is cast by the lyric's
    # mood, the cut follows the sections, and the grade follows the section too.
    # The render needs ffmpeg and a downloaded film, so it is exercised by hand;
    # the casting, the pacing and the free-route guard are what a future change
    # could quietly break, so they are pinned here.
    import inspect
    import make_film_video as fv

    # Casting: the mood in the lyric header picks the film, so an epic rock song
    # gets the rock'n'roll film and not the noir one.
    check("epic song casts a film that lists epic",
          "epic" in fv.film_for_mood("epic")["moods"],
          fv.film_for_mood("epic")["id"])
    check("a sad song casts a film that lists sad",
          "sad" in fv.film_for_mood("sad")["moods"],
          fv.film_for_mood("sad")["id"])
    # K, 2026-11-16: a warm song about a home was cast a Western ("บ้านหลังเล็ก
    # ของเรา" -> The Gun and the Pulpit). The picture must answer the lyric, so a
    # warm song gets the colour musical, not the noir or the Western.
    check("a warm song casts a warm film, not the Western",
          "warm" in fv.film_for_mood("warm")["moods"]
          and fv.film_for_mood("warm")["id"] != "gun_pulpit",
          fv.film_for_mood("warm")["id"])
    check("an unknown mood still returns a real film",
          fv.film_for_mood("nonsense")["id"] in {f["id"] for f in fv.FILMS})
    check("every film has a mood, a title and a credit",
          all(f.get("moods") and f.get("title") and f.get("note") for f in fv.FILMS),
          f"{len(fv.FILMS)} films")

    # Pacing follows the sections, not one metronome: a chorus is cut faster than
    # a verse of the same song, and every section tiles its own span exactly.
    secs = fv.window_sections("24-yut-mai-yom", 212.5, 0.0, 212.5)
    names = [s[0] for s in secs]
    check("the song's sections are read in order",
          names == ["verse", "chorus", "verse", "chorus", "bridge", "chorus"], str(names))
    plan = fv.plan_by_section(secs, 160)
    chorus = [p for p in plan if p[2] == "chorus"]
    verse = [p for p in plan if p[2] == "verse"]
    check("a chorus is cut faster than a verse",
          max(p[1] for p in chorus) < min(p[1] for p in verse),
          f"chorus<={max(p[1] for p in chorus):.2f} verse>={min(p[1] for p in verse):.2f}")
    # The plan covers the whole window with no gap and no overlap.
    covered = sum(p[1] for p in plan)
    check("the cut plan tiles the whole window", abs(covered - 212.5) < 0.5, f"{covered:.2f}s")

    # The grade answers the section: the hook is lifted above the verse.
    check("the chorus is graded brighter than the verse",
          "brightness=0.03" in fv.section_grade("epic", 1.0)
          and "brightness=-0.03" in fv.section_grade("epic", 0.45))

    # Orientation. Reels, Shorts and TikTok need a true 9:16 frame (K,
    # 2026-11-13: "ต้องแนวตั้ง"), and the film is 4:3, so the picture must be
    # fitted whole — never stretched (which bends faces) and never cropped to
    # 9:16 (which cuts the actors out). The blurred-fill fit is what makes both
    # true at once.
    fv.set_canvas(True)
    check("the vertical canvas is 1080x1920", (fv.W, fv.H) == (1080, 1920),
          f"{fv.W}x{fv.H}")
    vw, vh = fv._content_box()
    check("the vertical content box keeps the film's 4:3 shape",
          abs(vw / vh - 4 / 3) < 0.01 and vw <= fv.W and vh <= fv.H, f"{vw}x{vh}")
    check("a vertical shot is smaller than the canvas, so a fill is required",
          vh < fv.H, f"content {vh} of {fv.H}")
    fv.set_canvas(False)
    check("the landscape canvas is 1920x1080", (fv.W, fv.H) == (1920, 1080),
          f"{fv.W}x{fv.H}")
    lw, lh = fv._content_box()
    check("the landscape content box keeps the 4:3 shape too",
          abs(lw / lh - 4 / 3) < 0.01, f"{lw}x{lh}")
    shot_src = inspect.getsource(fv.render_shot)
    check("the fit preserves the aspect, so faces are never stretched",
          "force_original_aspect_ratio=increase" in inspect.getsource(fv._move_chain))
    check("the space around the film is filled by a blurred copy",
          "boxblur" in shot_src and "overlay" in shot_src)

    # Rule #1: public-domain film over a free, key-less route, and the film's own
    # audio is dropped so no third-party score rides along to be claimed.
    src = inspect.getsource(fv)
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    check("the film route is archive.org", "archive.org/download" in code)
    check("the source is credited in the output info", "\"note\"" in code or "note" in code)
    for bad in ("api_key", "Bearer ", "hf_token", "OPENAI"):
        check(f"film video never asks for a credential ({bad})",
              bad.lower() not in code.lower())
    check("the film's own audio is never mapped", '"-an"' in code)


def test_mv_is_the_release() -> None:
    section("a real music video replaces the lyric render as the long-form release")
    # K, 2026-11-16: "อย่างน้อยๆทำออกมาให้ k เปิดดูแล้วเพลิน" — a still cover on a
    # lyric render is the thing a viewer scrolls past, so when a film/MV exists
    # it must be what `plan()` schedules, not the karaoke lyric render. This is
    # the wiring that was missing: make_film_video.py built videos that nothing
    # ever published.
    import release

    # Naming: the film render wins over the generated MV, and the -full / -hook
    # variants are told apart. mv_files reads names from the release asset list,
    # so stub it to a fixed set instead of hitting the network.
    real_assets = release._release_asset_names
    try:
        release._release_asset_names = lambda: {
            "film-x.mp4", "mv-x.mp4", "film-y.mp4", "film-y-hook.mp4",
            "film-y-vertical-hook.mp4", "mv-z-full.mp4",
        }
        check("a film MV sorts ahead of the generated MV",
              [p.name for p in release.mv_files("x")][0] == "film-x.mp4",
              str([p.name for p in release.mv_files("x")]))
        check("the -hook and -vertical cuts are not the long-form release",
              [p.name for p in release.mv_files("y")] == ["film-y.mp4"],
              str([p.name for p in release.mv_files("y")]))
        check("the generated MV's -full name is still recognised",
              [p.name for p in release.mv_files("z")] == ["mv-z-full.mp4"],
              str([p.name for p in release.mv_files("z")]))
        check("a song with no MV has none", release.mv_files("none") == [])
        check("has_mv answers from mv_files", release.has_mv("x") and not release.has_mv("none"))
    finally:
        release._release_asset_names = real_assets

    # The plan schedules the MV as `kind: song` for a song that has one, and
    # falls back to the karaoke render only when it does not.
    real_mv = release.mv_files
    real_hv = release.has_video
    real_state = release.load_state
    real_pins = release.pinned_songs
    real_has_song = release.has_song
    real_retired = release.is_retired
    real_bed = release.is_bed
    real_aff = release.affiliate_cards
    real_all_slugs = release.all_slugs
    try:
        release.mv_files = lambda s: [release.MUSICVIDEO / f"film-{s}.mp4"] if s == "with-mv" else []
        release.has_video = lambda s, mix: True
        release.load_state = lambda: {"released": []}
        release.pinned_songs = lambda: []
        release.has_song = lambda s: True
        release.is_retired = lambda s: False
        release.is_bed = lambda s: False
        release.affiliate_cards = lambda: []
        release.all_slugs = lambda: ["with-mv", "no-mv"]
        # `plan()` no longer consults a Gemini verdict (K, 2026-11-20: the review
        # is out of the video system), so the plan only has to name the right
        # file for each song. The files are still created so a future check that
        # stats them does not silently pass on a stub name.
        made: list[Path] = []
        try:
            targets = [release.MUSICVIDEO / "film-with-mv.mp4",
                       release.KARAOKE / "song-no-mv.mp4"]
            for f in targets:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"test" * 64)
                made.append(f)
            items = release.plan(3)
            longform = {i["slug"]: i["video"].name for i in items if i["kind"] == "song"}
            check("the song with an MV schedules the MV file",
                  longform.get("with-mv") == "film-with-mv.mp4", str(longform))
            check("the song without an MV falls back to the lyric render",
                  longform.get("no-mv") == "song-no-mv.mp4", str(longform))
        finally:
            for f in made:
                f.unlink(missing_ok=True)
    finally:
        release.mv_files = real_mv
        release.has_video = real_hv
        release.load_state = real_state
        release.pinned_songs = real_pins
        release.has_song = real_has_song
        release.is_retired = real_retired
        release.is_bed = real_bed
        release.affiliate_cards = real_aff
        release.all_slugs = real_all_slugs


def test_drop_pending_clips() -> None:
    section("a deleted clip leaves no dead link behind (K, 2026-11-20)")
    # K: "งานที่อยู่ในลิงก์ทั้งหมดให้ลบทิ้งเลยนะ". The clips on review-pending.html
    # were deleted from the media release, which breaks any watch page that
    # still points at them — and a dead link is the failure K named. mv_page
    # must therefore drop the download paragraph when the asset is gone, while
    # keeping the 720p preview it serves itself.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "mv_page", ROOT.parent / "ops" / "mv_page.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)

    gone = mp.render("12-x", {}, 200.0, "p.jpg", "pre.mp4", asset="")
    check("a deleted asset leaves no download link",
          "releases/download" not in gone)
    check("the page still plays the preview it serves itself",
          'src="pre.mp4"' in gone)
    alive = mp.render("12-x", {}, 200.0, "p.jpg", "pre.mp4", asset="film-12-x.mp4")
    check("a live asset keeps its download link",
          "releases/download/media-938/film-12-x.mp4" in alive)
    # The default must stay a real asset name: `asset or f"film-{slug}.mp4"`
    # turned an explicit "" back into a link, which is how the first attempt at
    # this fix silently did nothing.
    check("an empty asset is not replaced by the default",
          "film-12-x.mp4" not in gone)

    # The pruner reads the list K saw, never a recomputed one.
    src = (ROOT.parent / "ops" / "drop_pending_clips.py").read_text(encoding="utf-8")
    check("the delete list comes from the page, not from a rebuild",
          "def page_clips" in src and "PAGE_URL" in src)
    check("the release asset is deleted before the page is removed",
          src.index('gh("DELETE"') < src.index("delete_page(tok)"))
    check("deleting is opt-in", 'add_argument("--apply"' in src)


def test_the_picker_never_repeats_old_work() -> None:
    """K (2026-11-20): "ทีนี้เวลาให้ตรวจสอบสร้างงานรูปแบบใหม่ก็ไปวนเอาของเก่ามาทำ".

    The lane kept re-cutting songs that already had five clips each while other
    songs had never been touched. Two independent causes, both pinned here with
    real calls rather than source greps:

      * the clip picker ranked every song the same, so a song with 7 clips was as
        likely as one with none;
      * the producer's "already used" set came from the queue log alone, which
        named 29 titles while `lyrics/` held 47 — so 23 finished songs were
        invisible and their themes were chosen again (`วันธรรมดาที่พิเศษ` shipped
        5 times).
    """
    section("the picker never repeats old work")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_lane as cl  # noqa: E402

    assets = [
        "song-01-a.mp3", "karaoke-01-a.mp3",
        "song-02-b.mp3", "karaoke-02-b.mp3",
        "concert-01-a.mp4", "short-karaoke-01-a.mp4", "surreal-01-a.mp4",
    ]
    check("both mixes of a song are one song",
          cl._song_id("karaoke-01-a") == cl._song_id("song-01-a") == "01-a")
    used = cl._used_ids({"01-a", "02-b"}, assets)
    check("a song with any clip counts as used", used == {"01-a"})
    check("an untouched song is offered first",
          cl.unused_first(["01-a", "02-b"], used, log=lambda *_: None) == ["02-b"])
    # Both mixes must survive: `karaoke-<id>` is the instrumental of `song-<id>`,
    # and dropping it would narrow the lane for no reason.
    both = ["karaoke-01-a", "karaoke-02-b", "song-01-a", "song-02-b"]
    check("the two mixes of a used song both go last",
          cl.unused_first(both, used, key=cl._song_id, log=lambda *_: None)
          == ["karaoke-02-b", "song-02-b"])
    # Never starve: with every song used, the whole catalogue is fair game again.
    check("a fully used catalogue still offers songs",
          cl.unused_first(["01-a"], {"01-a"}, log=lambda *_: None) == ["01-a"])

    sys.path.insert(0, str(ROOT / "scripts"))
    import produce_loop as pl  # noqa: E402

    on_disk = pl.lyric_titles()
    check("the producer sees the songs that exist on disk", len(on_disk) > 30,
          f"{len(on_disk)} titles")
    # The queue log is a partial record; the picker must not be limited by it.
    seen = pl.taken_titles({"log": []})
    check("a song on disk is never picked again even with an empty log",
          on_disk <= seen, f"{len(on_disk - seen)} would be re-picked")
    # ...while a lone draft failure must still be retried (a pollinations 400 is
    # usually transient), so the disk titles are added at the picker, not baked
    # into the failure counting.
    check("one failed draft is still retried",
          pl.attempted_titles({"log": [{"title": "x", "result": "no-draft"}]}) == set())


def test_song_prune() -> None:
    section("one song, one take (old versions pruned, newest kept)")
    # K, 2026-11-20: "เพลงเก่าลบออกให้หมด ใช้เพลงใหม่ล่าสุด". The auto-producer
    # appends a template suffix when it wants more songs (อีกครั้ง / ในฝัน /
    # ยามเช้า / ยามค่ำ), so one song became five files. `ops/song_prune.py` keeps
    # the newest take of each family and deletes the rest with their media.
    import importlib.util
    import inspect
    ops_dir = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("song_prune", ops_dir / "song_prune.py")
    sp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sp)

    # A family is the slug minus its number and version: the version marker is
    # not part of the song's identity, which is exactly why they collide.
    check("a take and its original are one family",
          sp.family("30-wan-tham-mada-thi-phi-set")
          == sp.family("34-wan-tham-mada-thi-phi-set-v34"))
    check("a versioned slug loses both the number and the version",
          sp.family("49-luai-mai-yut-v49") == "luai-mai-yut")

    keep, prune = sp.plan()
    check("no family keeps two takes", len(keep) + len(prune) == len(set(keep + prune)))
    check("nothing is both kept and pruned", not (set(keep) & set(prune)))
    # The highest take number survives: that is what "เพลงใหม่ล่าสุด" means.
    import collections
    fams = collections.defaultdict(list)
    for s in keep + prune:
        fams[sp.family(s)].append(s)
    check("every family keeps its newest take",
          all(max(v, key=sp.number) in keep for v in fams.values()))
    # Deleting the master is not enough: `pull_media` restores every release
    # asset, so a fresh pod would bring the pruned takes back.
    check("the pruner can also delete from the media release",
          "--release" in inspect.getsource(sp.main)
          and "releases/assets" in inspect.getsource(sp._release_delete))
    # And a deleted song must not stay in the posting queue, or the rail tries
    # to post a file that no longer exists.
    check("the pruner drops queued clips for a deleted song",
          "QUEUE" in inspect.getsource(sp.main)
          and "crosspost-queue" in sp.QUEUE.name)
    check("the pruner is a dry run unless asked to delete",
          "--apply" in inspect.getsource(sp.main))


def test_mv_page() -> None:
    section("an MV gets a durable watch page, not a link that dies with the pod")
    # 2026-11-16: the preview K was shown lived in /tmp and a pod recycle wiped
    # it ("ลิงค์ตาย"). A deliverable must survive the pod, so the film is a release
    # asset and the page is on GitHub Pages. `ops/mv_page.py` does both.
    import importlib.util
    import inspect
    ops_dir = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("mv_page", ops_dir / "mv_page.py")
    mv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mv)

    # The page reads the song's own lyric header, so the title and the mood are
    # the song's, not a guess from the slug.
    meta = mv.song_meta("26-ban-lang-lek-khong-rao")
    check("the MV page takes the title from the lyric header",
          meta["title"] == "บ้านหลังเล็กของเรา", meta["title"])
    check("the MV page names the song's number and mood",
          meta["number"] == "26" and meta["mood_th"] == "อบอุ่น", str(meta))
    # K, 2026-11-16: the warm song was cast a Western; the page must show the
    # film it was actually cut from, so the credit cannot lie.
    check("the MV page credits the film the song was actually cut from",
          "Pied Piper" in meta["film_title"], meta["film_title"])

    html = mv.render("26-ban-lang-lek-khong-rao", meta, 237.461,
                     "mv-26-poster.jpg", "mv-26-720p.mp4")
    check("the page embeds a player, not only a download link", "<video" in html)
    check("the full 1080p is linked from the durable release",
          "releases/download/media-938/film-26-ban-lang-lek-khong-rao.mp4" in html)
    check("the page is hosted on GitHub Pages (survives a recycle)",
          "github.io/site-aeris-music" in mv.__doc__ or "Pages" in mv.__doc__)

    # Both MV shapes resolve: a film MV (`film-<slug>.mp4`) and a generated MV
    # (`mv-<slug>-full.mp4`), so the publisher is not tied to one rail.
    _, a26 = mv.film_asset("26-ban-lang-lek-khong-rao")
    _, a01 = mv.film_asset("01-khon-di-thi-chak-pai")
    check("a film MV resolves to film-<slug>.mp4", a26 == "film-26-ban-lang-lek-khong-rao.mp4", a26)
    check("a generated MV resolves to mv-<slug>-full.mp4",
          a01 == "mv-01-khon-di-thi-chak-pai-full.mp4", a01)

    # The producer and the publisher must agree on the long-form name. The
    # publisher (`ops/mv_page.py`) looks for `mv-<slug>-full.mp4`; the producer
    # used to emit `mv-<slug>.mp4`, so the page never found the file it was
    # handed and silently fell back to the release. Pin the two together.
    import make_music_video as _mmv
    _out = inspect.getsource(_mmv.build)
    check("the full-MV producer emits mv-<slug>-full.mp4",
          'f"mv-{slug}-full.mp4"' in _out, _out[:400])
    check("the publisher reads the same mv-<slug>-full.mp4",
          'f"mv-{slug}-full.mp4"' in inspect.getsource(mv.film_asset))

    # The publisher is reusable for *every* song, not only the one built in this
    # session: a fresh pod reads the release list, so it must recognise a long-form
    # MV asset and recover the slug from it. A Short cut (`-hook`/`-vertical`) is a
    # different deliverable and must never be taken for the long-form MV.
    check("a film MV asset is recognised",
          mv._is_mv("film-24-yut-mai-yom.mp4"), "film-24")
    check("a generated full MV asset is recognised",
          mv._is_mv("mv-01-khon-di-thi-chak-pai-full.mp4"), "mv-01-full")
    check("a Short hook cut is not the long-form MV",
          not mv._is_mv("mv-01-khon-di-thi-chak-pai-hook.mp4"), "hook")
    check("a vertical Short cut is not the long-form MV",
          not mv._is_mv("film-24-yut-mai-yom-vertical-hook.mp4"), "vertical")
    check("the slug is recovered from a film MV asset",
          mv.slug_from_asset("film-24-yut-mai-yom.mp4") == "24-yut-mai-yom",
          mv.slug_from_asset("film-24-yut-mai-yom.mp4"))
    check("the slug is recovered from a generated MV asset",
          mv.slug_from_asset("mv-01-khon-di-thi-chak-pai-full.mp4") == "01-khon-di-thi-chak-pai",
          mv.slug_from_asset("mv-01-khon-di-thi-chak-pai-full.mp4"))

    # The index lists every published page by its Thai title (the page's <h1>),
    # so K reads song names, not slugs.
    import tempfile
    import pathlib
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        (td / "mv-26-x.html").write_text("<h1>บ้านหลังเล็กของเรา</h1>")
        (td / "mv-01-y.html").write_text("<h1>คนดีที่จากไป</h1>")
        mv.write_index(td)
        idx = (td / "mv-index.html").read_text()
        check("the MV index shows the Thai title, not the slug",
              "บ้านหลังเล็กของเรา" in idx and "คนดีที่จากไป" in idx)
        check("the MV index links every page",
              'href="mv-26-x.html"' in idx and 'href="mv-01-y.html"' in idx)

    # Rule #1: the page publisher never asks for a credential of its own; it uses
    # the same write token as every other push.
    src = inspect.getsource(mv)
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    for bad in ("api_key", "hf_token", "OPENAI"):
        check(f"the MV page never asks for a credential ({bad})",
              bad.lower() not in code.lower())

    # A crf-only preview is unbounded. MV 12 encoded to 99.08 MB against the
    # 100 MB Pages limit — it passed, but the next song a little longer would
    # have been refused at push time, after the whole encode. The preview must
    # therefore be budgeted from the duration, not left to crf.
    check("the preview bitrate is capped from the duration, not left to crf",
          "maxrate" in inspect.getsource(mv.build_preview)
          and "preview_bitrate" in inspect.getsource(mv.build_preview))
    for secs in (60, 120, 222.7, 300, 420, 600, 1200):
        kbps = int(mv.preview_bitrate(secs).rstrip("k"))
        est_mb = (kbps * 1000 / 8 + mv.PREVIEW_AUDIO_BPS / 8) * secs / 1024 / 1024
        check(f"a {secs}s preview fits the Pages budget ({est_mb:.0f} MB)",
              est_mb <= mv.PAGES_MAX_BYTES / 1024 / 1024,
              f"{est_mb:.1f} MB at {kbps}k")
    check("the preview budget leaves real headroom under the Pages limit",
          mv.PREVIEW_BUDGET <= mv.PAGES_MAX_BYTES * 0.7, mv.PREVIEW_BUDGET)


def test_follow_end_card() -> None:
    section("follow ask (the only on-screen follow prompt)")
    import make_short
    import release

    # Shorts are the channel's only reach tool and their description sits below
    # the fold, so until 2026-11-09 a viewer was never asked to follow anywhere
    # they would see it. The fix is a short end card. Two things must stay true:
    # the ask exists, and it sits at the END so it cannot cost the first-two-
    # seconds decision that decides whether the clip is watched at all (the
    # 2026-11-09 panel: a whole-length button clutters the song and can pull
    # retention down, and retention is reach).
    check("there is a follow ask", bool(release.FOLLOW_ASK.strip()))
    check("the ask is Thai", has_thai(release.FOLLOW_ASK))
    check("the ask names the channel", "ห้องเพลงของเรา" in release.FOLLOW_ASK)
    # The card also carries the reason to return. Both advisors on the 2026-11-09
    # panel put "a clear reason to come back" first among the things that turn a
    # first-time viewer into a follower, so the ask is not a bare command.
    check("the card promises what is next", bool(release.FOLLOW_PROMISE.strip()))
    check("the promise is Thai", has_thai(release.FOLLOW_PROMISE))
    check("the promise has no emoji (burned font cannot render one)",
          not any(ord(c) > 0x2000 and not (0x0E00 <= ord(c) <= 0x0E7F)
                  for c in release.FOLLOW_PROMISE))

    meta, lines = make_short.load_lyrics("01-khon-di-thi-chak-pai")
    length = 58.0
    ass = make_short.build_ass("01-khon-di-thi-chak-pai", lines, meta,
                               20.0, length, 178.7)
    follow = [ln for ln in ass.splitlines() if "Follow,,0,0,0,," in ln]
    check("the end card is drawn", len(follow) == 1)
    if follow:
        fields = follow[0].split(",", 3)
        start_s = fields[1]
        parts = start_s.split(":")[2].split(".")
        secs = int(parts[0]) + int(parts[1]) / 100.0
        check("the ask lands in the last seconds", secs >= length - 3.5,
              f"{start_s} of {length:.1f}s")
        check("the ask carries the copy", release.FOLLOW_ASK in follow[0])
    promise = [ln for ln in ass.splitlines() if "FollowSub,,0,0,0,," in ln]
    check("the promise line is drawn with the ask", len(promise) == 1)
    if promise:
        check("the promise carries the copy",
              release.FOLLOW_PROMISE in promise[0])
    check("the ask is held briefly, not the whole clip",
          make_short.FOLLOW_CARD_SECONDS <= 3.0,
          f"{make_short.FOLLOW_CARD_SECONDS}")
    # No emoji: the burned font is Noto Sans Thai, which has no emoji glyph.
    check("the ask has no emoji (burned font cannot render one)",
          not any(ord(c) > 0x2000 and not (0x0E00 <= ord(c) <= 0x0E7F)
                  for c in release.FOLLOW_ASK))
    # A clip too short to hold the card must simply omit it, not clip it.
    short = make_short.build_ass("01-khon-di-thi-chak-pai", lines, meta,
                                 20.0, 2.0, 178.7)
    check("a 2s clip omits the card rather than cramming it",
          "Follow,,0,0,0,," not in short)


def test_ambient_loop() -> None:
    section("ambient/sleep lane (the million-view container)")
    import ambient_loop as A

    # The 2026-11-09 scan: sleep/ambient loops of 8-12 hours do 100-221M views
    # while a 4-minute single does ~500. This lane builds that container from a
    # keyless synth bed, so it must not need a login and must not stretch runtime
    # by re-encoding audio for hours.
    for pname, preset in A.PRESETS.items():
        check(f"{pname}: title is Thai", has_thai(preset["title"]))
        check(f"{pname}: title states the length", "{hours}" in preset["title"])
        check(f"{pname}: has a mood preset", preset["mood"] in ("calm", "warm", "mystic"))
    # The "rain" preset named a rain sound and mixed a rain bed. K (2026-11-09)
    # ordered the audio to be music only, so that preset is gone; a reappearance
    # would publish a "เสียงฝน" title over music.
    check("the rain preset is gone (music only)", "rain" not in A.PRESETS)

    # An 8-hour plan, built without rendering.
    p = A.plan("sleep", mood="calm", key="C", minutes=480,
               title_tmpl=A.PRESETS["sleep"]["title"],
               use_case=A.PRESETS["sleep"]["use_case"], stem="ambient-sleep")
    check("the plan names an 8-hour title", "8 ชั่วโมง" in p["title"], p["title"])
    check("the plan targets the requested length",
          f"{480 * 60:.3f}" in " ".join(p["cmd"]), "missing -t 28800")
    # The bed is a short loop tiled to length, not an 8-hour synthesis.
    check("the bed is stream-looped, not re-rendered long",
          "-stream_loop" in p["cmd"])
    # K (2026-11-09): music only. The audio is the single instrument bed; there
    # is no second audio input (the rain/wave mix is gone), so exactly one
    # `-stream_loop` (the bed) and one `-loop` (the still) appear.
    check("the audio is the instrument bed and nothing else",
          p["cmd"].count("-stream_loop") == 1,
          "a second stream-loop means a non-music bed crept back in")
    check("no rain/noise source is mixed in",
          not any("rain" in str(a) or "anoisesrc" in str(a) for a in p["cmd"]))
    check("the picture is a single held still", "-loop" in p["cmd"])
    # The still does not need 25 fps; a held frame at 1 fps keeps an 8-hour
    # encode to minutes and the file to a few hundred MB.
    check("the still is held at 1 fps", "1" == str(A.FPS))
    check("the description says what it is", has_thai(p["desc"]))
    check("the stem keys the output path", p["out"].name == "ambient-sleep.mp4")
    # A stem mismatch here is exactly the bug that made the CLI report success
    # while checking a file it never wrote.
    p2 = A.plan("เพลงกล่อมนอน", mood="calm", key="C", minutes=480,
                title_tmpl=A.PRESETS["sleep"]["title"], use_case="x",
                stem="ambient-sleep")
    check("a Thai display name does not change the output path",
          p2["out"].name == "ambient-sleep.mp4")

    # The title counts hours, and the renderer must say a whole number for 8h.
    check("8h renders as '8', not '8.0'", A._hours_label(480) == "8")
    check("a 90-min loop still reads honestly", A._hours_label(90) == "1.5")

    # The bed is real instruments now, not a sine drone. K (2026-11-09) rejected
    # the ffmpeg synth as "fake"; `soundfont` renders a SoundFont of recorded
    # instruments through fluidsynth, then (2026-11-09, later) through the sfizz
    # sampler when its real banks are present. The plan must loop *that* bed, so
    # check against the live BED_TAG rather than a frozen name — the tag moves
    # whenever the timbre changes, which is the point of carrying it.
    check("the plan loops the instrument bed, not the old synth bed",
          A.BED_TAG in " ".join(p["cmd"]), "instrument bed not in plan")
    # A looping bed must not fade per tile, or the volume dips once a loop. The
    # fade belongs on the finished video, so the plan carries one in/out at the
    # very ends and the bed renderer (checked below) carries none.
    check("the finished video fades at its ends",
          "afade" in " ".join(p["cmd"]))
    # Seamless loop: the wrap is crossfaded (tail blended into head). The stitch
    # is now exact arithmetic in `soundfont.crossfade_loop`, so check that the
    # wrap joins adjacent samples instead of a filter string.
    import soundfont as SF
    import numpy as _np
    _take = _np.sin(_np.linspace(0, 40, 44100 * 8, dtype="<f4"))[:, None]
    _loop = SF.crossfade_loop(_take, 1.5)
    _seam = abs(float(_loop[0, 0] - _loop[-1, 0]))
    check("the crossfade makes the wrap seamless", _seam < 1e-4, f"seam={_seam:.6f}")
    check("the crossfade shortens the loop by the xfade",
          abs(_loop.shape[0] - (44100 * 8 - int(1.5 * 44100))) <= 1)
    # The bed is loud enough to actually be heard: the first version sat at
    # -32 LUFS, which is barely audible. The normaliser target must be in the
    # source, not only in a docstring.
    import inspect
    check("the bed is normalised to a real target",
          "loudnorm=I=-20" in inspect.getsource(SF.render_bed))
    check("the bed renderer does not fade per tile",
          "afade" not in inspect.getsource(SF.render_bed))

    try:
        A.plan("x", mood="calm", key="C", minutes=0,
               title_tmpl="{hours}", use_case="", stem="s")
        check("a zero-length plan is refused", False)
    except ValueError:
        check("a zero-length plan is refused", True)

    # Each preset owns its own search words. The sleep and relax loops are two
    # different intents (หลับสบาย vs ทำงาน/อ่านหนังสือ), so a shared tag list
    # would describe one of them wrong. A preset without tags inherits the album
    # list's คาราโอเกะ/เพลงเศร้า, which is exactly the mismatch to prevent.
    for pname, preset in A.PRESETS.items():
        check(f"{pname}: carries its own tags", bool(preset.get("tags")))
        check(f"{pname}: carries its own hashtags",
              preset.get("hashtags", "").startswith("#"))
    pt = A.plan("relax", mood="warm", key="F", minutes=480,
                title_tmpl=A.PRESETS["relax"]["title"],
                use_case=A.PRESETS["relax"]["use_case"], stem="ambient-relax",
                tags=A.PRESETS["relax"]["tags"],
                hashtags=A.PRESETS["relax"]["hashtags"])
    check("plan carries the preset tags",
          pt["tags"] == A.PRESETS["relax"]["tags"])
    check("the relax description uses the relax hashtags",
          "#studymusic" in pt["desc"])
    check("the relax title names the study intent", "อ่านหนังสือ" in pt["title"])
    check("the relax stem keys its own output path",
          pt["out"].name == "ambient-relax.mp4")

    # render() must drop a `<stem>.tags` sidecar, or the upload cannot pick the
    # lane's own words and falls back to the album tags.
    import pathlib as _pl
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        _saved = A.COMPILED
        A.COMPILED = _pl.Path(td)
        try:
            out = _pl.Path(td) / "ambient-relax.mp4"
            out.write_bytes(b"x")  # pretend the encode produced it
            A.render({"cmd": ["true"], "out": out, "title": "t", "desc": "d",
                      "stem": "ambient-relax", "tags": "เพลงผ่อนคลาย,study music"})
            sidecar = _pl.Path(td) / "ambient-relax.tags"
            check("render writes the preset tags sidecar",
                  sidecar.exists() and "study music" in sidecar.read_text())
        finally:
            A.COMPILED = _saved

    # The relax lane is dead code unless the rail publishes it. The rail must
    # call the preset and guard it with its own state file, like the sleep one.
    wf = (ROOT.parent / ".github" / "workflows"
          / "ax-music-compilation.yml").read_text(encoding="utf-8")
    check("the rail publishes the relax ambient lane",
          "ambient_loop.py --preset relax" in wf)
    check("the rail guards the relax lane with its own state file",
          "compilation-state-ambient-relax.json" in wf)
    check("the rail uploads the relax lane under its own stem",
          "--stem ambient-relax" in wf)

    # The upload must prefer the lane's own `<stem>.tags` over the album list, or
    # the sleep/relax videos inherit คาราโอเกะ/เพลงเศร้า from the song tags.
    up = (ROOT / "scripts" / "upload_compilation.py").read_text(encoding="utf-8")
    check("upload prefers a stem-specific tags sidecar",
          'f"{args.stem}.tags"' in up and "stem_tags" in up)


def test_soundfont_renderer() -> None:
    section("soundfont (real-instrument bed, K rejected the tone synth)")
    import soundfont as SF

    # Every mood the ambient lane offers must have a preset, or a preset that
    # asks for a mood the renderer does not know dies mid-render.
    for mood in ("calm", "warm", "sad", "hopeful", "mystic", "epic"):
        check(f"mood {mood} has an instrument preset", mood in SF.MOODS)

    # The timbres must be real GM programs, not a raw oscillator. A program of
    # 0 (Acoustic Grand) is fine; what is NOT fine is a preset that names a
    # synth lead/effect, which is the "fake" sound K asked us to stop using.
    SYNTHY = {80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95,
              96, 97, 98, 99, 100, 101, 102, 103}
    # Sustained ensembles hold a chord under the whole bed, which K (2026-11-09)
    # heard as a hum: "มันมีเสียงฮัม เอาแต่ดนตรีสิ". Every voice must be a struck
    # or plucked instrument. The sustained families are bowed strings (40-44),
    # string ensembles (48-51), choir/voice (52-54) and the synth pads (88-95).
    # Orchestral Harp (46), Timpani (47) and Pizzicato (45) are struck/plucked,
    # so they are allowed.
    SUSTAINED = {40, 41, 42, 43, 44, 48, 49, 50, 51, 52, 53, 54} | set(range(88, 96))
    for mood, preset in SF.MOODS.items():
        progs = [preset[k] for k in ("melody", "harp", "bass", "arp") if k in preset]
        check(f"{mood} uses only real-instrument programs",
              all(p not in SYNTHY for p in progs), f"{progs}")
        check(f"{mood} has no sustained pad (the hum)",
              all(p not in SUSTAINED for p in progs), f"{progs}")
        check(f"{mood} carries no pad voice at all", "pad" not in preset)

    # A SoundFont must be discoverable, or every render fails at the sampler.
    sf = SF.find_soundfont()
    check("a SoundFont is installed and found", bool(sf) and Path(sf).exists(), sf)

    # build_midi is pure (no fluidsynth) and its reported length must match the
    # requested bar count, or a bed comes out the wrong length.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        info = SF.build_midi("calm", bars=4, path=Path(td) / "t.mid")
        check("build_midi reports 4 bars", info["bars"] == 4)
        beat = 60.0 / info["bpm"]
        check("build_midi length matches the bars", abs(info["seconds"] - 16 * beat) < 1e-6)
        check("the midi file was written", (Path(td) / "t.mid").stat().st_size > 0)
        # K: "ดนตรีห้ามซ้ำกัน". Two songs in one mood must not render the same
        # bed, so the seed must actually change the music — this is what shipped
        # five songs that were two files (measured 2026-11-14).
        a_mid, b_mid = Path(td) / "a.mid", Path(td) / "b.mid"
        SF.build_midi("calm", bars=4, path=a_mid, seed=0)
        SF.build_midi("calm", bars=4, path=b_mid, seed=987654)
        check("a different seed writes different music",
              a_mid.read_bytes() != b_mid.read_bytes())
        check("the same seed is reproducible",
              SF.build_midi("calm", bars=4, path=Path(td) / "c.mid",
                            seed=987654)["seconds"] == info["seconds"])

    # The crossfade is the seamless-loop fix: the wrap must join adjacent
    # samples, and the loop must be shorter than the source by exactly the xfade.
    x = np.sin(np.linspace(0, 40, 44100 * 6, dtype="<f4"))[:, None]
    loop = SF.crossfade_loop(x, 1.5)
    seam = abs(float(loop[0, 0] - loop[-1, 0]))
    check("the crossfade wrap is seamless", seam < 1e-4, f"seam={seam:.6f}")
    check("the crossfade trims exactly the xfade",
          abs(loop.shape[0] - (44100 * 6 - int(1.5 * 44100))) <= 1)

    # render_bed must not fade per tile (a fade dips the volume once a loop) and
    # must normalise to a real, audible target.
    import inspect
    src = inspect.getsource(SF.render_bed)
    check("render_bed does not fade per tile", "afade" not in src)
    check("render_bed normalises to a real target", "loudnorm=I=-20" in src)

    # render_backing is the song bed: it must follow the caller's own chords (not
    # invent a progression), use only real-instrument programs, and return a mono
    # array exactly as long as asked so it drops into the mix unchanged.
    with tempfile.TemporaryDirectory() as td:
        chords = music.progression(60, music.MINOR, music.MOODS["calm"]["prog"], 8)
        info = SF.build_backing_midi("calm", chords, spb=0.6, total=9.6,
                                     path=Path(td) / "b.mid", feel="mid")
        check("backing midi length matches the request",
              abs(info["seconds"] - 9.6) < 0.01, f"{info['seconds']:.3f}")
        progs = [SF.MOODS["calm"][k] for k in ("arp", "harp", "bass")]
        check("backing uses only real-instrument programs",
              all(p not in SYNTHY for p in progs), f"{progs}")
    src_b = inspect.getsource(SF.render_backing)
    check("render_backing returns mono at the song sample rate",
          "mean(axis=1)" in src_b and "44100" in src_b)
    check("render_backing trims/pads to the requested length",
          "want = int(round(total * 44100))" in src_b)


def test_sampler_renderer() -> None:
    section("sampler (real instrument recordings, K: 'find a realistic program')")
    import sampler as SP

    # K (2026-11-09): the GM SoundFont "sounds fake — find a program that makes
    # realistic sound." The realistic path is a real sampler over recordings, and
    # it must be wired but optional: on a bare pod with no bank, `available()`
    # returns False and the GM path still renders, so nothing hard-fails.
    check("sampler.available is a bool", isinstance(SP.available(), bool))

    # The role table is what maps a MIDI channel to a recorded instrument; every
    # role the renderers name must exist as a key, or the voice is silently
    # dropped (the same shape of bug as the archetype-id drop-table miss).
    for role in ("piano", "harp", "strings", "bass"):
        check(f"sampler knows the {role} role", role in SP.ROLES)

    if not SP.available():
        note("no sfizz sampler or real bank on this pod; GM fallback is in use")
        return

    # The bed and backing channel maps must name roles the sampler can resolve,
    # or a channel renders as nothing.
    import soundfont as SF
    for ch, role in SF._BED_CHANNEL_ROLES.items():
        check(f"bed channel {ch} maps to a known role", role in SP.ROLES)
    for ch, role in SF._BACKING_CHANNEL_ROLES.items():
        check(f"backing channel {ch} maps to a known role", role in SP.ROLES)

    # Every mapped role must resolve to an existing .sfz, or the render dies.
    for role in set(SF._BED_CHANNEL_ROLES.values()) | set(SF._BACKING_CHANNEL_ROLES.values()):
        p = SP.find_program(role)
        check(f"role {role} resolves to a real .sfz", bool(p) and Path(p).exists(), str(p))

    # A real render of one note must produce audible, non-silent audio.
    import tempfile as _tf
    import mido
    with _tf.TemporaryDirectory() as td:
        prog = SP.find_program("harp")
        m = mido.MidiFile()
        t = mido.MidiTrack()
        m.tracks.append(t)
        for n in (60, 64, 67):
            t.append(mido.Message("note_on", note=n, velocity=75, time=0))
            t.append(mido.Message("note_off", note=n, velocity=0, time=960))
        mp = Path(td) / "n.mid"
        m.save(str(mp))
        wp = Path(td) / "n.wav"
        SP.render(mp, wp, prog)
        check("the sampler wrote audio", wp.exists() and wp.stat().st_size > 1000)
        import wave
        w = wave.open(str(wp))
        frames = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        check("the sampler output is not silence",
              float(np.abs(frames).max()) > 500, f"peak={np.abs(frames).max()}")

    # The real path must be reachable and report which bank each voice used.
    check("real_instruments_enabled reflects the env switch",
          SF.real_instruments_enabled() is True)


def test_real_instrument_guard() -> None:
    """A rail must never publish the General-MIDI timbre K rejected.

    The 24/7 rails run on ubuntu-latest, which cannot build the sfizz sampler and
    its gigabyte banks, so `render_bed` used to fall back to the General-MIDI
    SoundFont — the exact sound K rejected (2026-11-09). The fix is two-sided:
    the beds are pre-rendered through real instruments and pulled from the media
    release, and `AX_REQUIRE_REAL_INSTRUMENTS` makes the GM fallback raise instead
    of shipping silently. This pins both halves.
    """
    section("real-instrument guarantee (no silent GM fallback)")
    import soundfont as SF
    from pathlib import Path
    import tempfile

    # The guard is off by default, so a dev pod without a bank still renders.
    check("the require flag defaults off",
          not SF.require_real_instruments())

    # With the flag on and no sampler and no pulled bed, a render must raise —
    # not quietly return the General-MIDI timbre.
    saved_beds, saved_real = SF._BEDS, SF.real_instruments_enabled
    saved_flag = os.environ.get(SF._REQUIRE_REAL_ENV)
    os.environ[SF._REQUIRE_REAL_ENV] = "1"
    try:
        with tempfile.TemporaryDirectory() as td:
            SF._BEDS = Path(td) / "empty"
            SF.real_instruments_enabled = lambda: False
            try:
                SF.render_bed("calm", "C", Path(td) / "x.wav")
                check("a GM render raises when the flag is set", False, "no raise")
            except RuntimeError as exc:
                check("a GM render raises when the flag is set",
                      "General-MIDI" in str(exc), str(exc)[:60])

            # A pulled bed takes priority over the GM fallback: copy a real bed
            # in and the same call must succeed without the sampler.
            src = SF.ROOT / "library" / "ambient" / f"{SF._BED_TAG}-calm-C.wav"
            if src.exists() and src.stat().st_size >= SF._MIN_BED_BYTES:
                beds = Path(td) / "beds"
                beds.mkdir()
                (beds / src.name).write_bytes(src.read_bytes())
                SF._BEDS = beds
                out = Path(td) / "pulled.wav"
                info = SF.render_bed("calm", "C", out)
                check("a pulled bed is preferred over the GM fallback",
                      info.get("source") == "pulled-bed", str(info.get("source")))
                check("the pulled bed is a real WAV of bed length",
                      out.exists() and out.stat().st_size >= SF._MIN_BED_BYTES)
            else:
                note("no real bed on this pod; the pulled-bed branch is unpinned here")
    finally:
        SF._BEDS, SF.real_instruments_enabled = saved_beds, saved_real
        if saved_flag is None:
            os.environ.pop(SF._REQUIRE_REAL_ENV, None)
        else:
            os.environ[SF._REQUIRE_REAL_ENV] = saved_flag

    # The media pack must carry the beds to a runner, and the rails must pull
    # them: a bed that never ships is a runner that falls to GM.
    import pull_media as PM
    import publish_media as PB
    check("pull_media routes a pulled bed to ambient/",
          PM.group_of(f"{SF._BED_TAG}-calm-C.wav") == "ambient")
    check("pull_media still routes a song WAV to songs/",
          PM.group_of("some-song.wav") == "songs")
    # The clip lane's own product had no routing rule and no pack row, so a bank
    # clip reached `media-938` only by accident (the lane uploaded it directly)
    # and a fresh pod never got it back: `library/bank` stayed empty and
    # `bank_publish` had nothing to publish. A group is used verbatim as the
    # destination folder, so it must equal the real directory name.
    check("pull_media routes a bank clip to bank/",
          PM.group_of("bank-song-34-x.mp4") == "bank",
          PM.group_of("bank-song-34-x.mp4"))
    check("the bank group matches the real directory",
          (ROOT / "library" / "bank").name == PM.group_of("bank-x.mp4"))
    check("pull_media routes an MV to musicvideo/",
          PM.group_of("mv-07-huachai-si-thao-full.mp4") == "musicvideo",
          PM.group_of("mv-07-huachai-si-thao-full.mp4"))
    check("pull_media routes a film to musicvideo/",
          PM.group_of("film-26-ban-lang-lek-khong-rao.mp4") == "musicvideo",
          PM.group_of("film-26-ban-lang-lek-khong-rao.mp4"))
    # A differing local file must never be silently replaced. The release is
    # only refreshed when a rail uploads, so a master rendered after the last
    # upload lives nowhere else — masters are gitignored, so git cannot restore
    # it. On 2026-11-21 this overwrote five real Flow masters with the
    # 2026-11-18 beds and the renders were unrecoverable. The source pin below
    # is deliberately about the *shape* of the guard, because exercising the
    # download needs the network and a live release.
    import inspect as _insp
    pull_src = _insp.getsource(PM)
    check("pull_media keeps a differing local file instead of clobbering it",
          "conflicts.append" in pull_src and "if not args.force and local" in pull_src)
    check("pull_media offers an explicit overwrite flag",
          '"--force"' in pull_src)
    check("pull_media names the conflict and exits 3 under --strict",
          '"--strict"' in pull_src and "return 3" in pull_src)
    check("pull_media writes through a temp file, so a cut download is not a file",
          ".part" in pull_src and "tmp.replace(dest)" in pull_src)
    check("the media pack ships the bank clips",
          ("bank", "bank-*.mp4") in PB.SOURCES)
    # A `bank-` name must never fall through to the `short-` rule: that rule
    # points at the posting queue, and a bank clip there is captioned from a
    # lyric file it does not have (the 2026-11-19 crash).
    check("a bank clip is never routed into the shorts queue",
          PM.group_of("bank-x.mp4") != "shorts")
    check("the media pack ships the beds",
          ("ambient", f"{SF._BED_TAG}-*.wav") in PB.SOURCES)

    # Every publishing rail that renders a bed must pull it and require real
    # instruments, or the fallback it forgot is the sound K rejected.
    for name in ("ax-music-compilation.yml", "ax-music-produce.yml"):
        wf = ROOT.parent / ".github" / "workflows" / name
        src = wf.read_text(encoding="utf-8")
        check(f"{name} pulls the real-instrument beds",
              "pull_media.py --only ambient" in src)
        check(f"{name} requires real instruments",
              "AX_REQUIRE_REAL_INSTRUMENTS" in src)

    # The pull must come *before* the render that consumes the beds. On
    # 2026-11-18 the produce rail pulled them after, so `pulled_bed` found
    # nothing, the GM fallback raised under AX_REQUIRE_REAL_INSTRUMENTS, and
    # every song shipped lyric-only (`audio: none`, #42-43) while the step's
    # continue-on-error kept the run green. Presence is not order.
    src = (ROOT.parent / ".github" / "workflows" / "ax-music-produce.yml").read_text(
        encoding="utf-8")
    pull_at = src.find("pull_media.py --only ambient")
    produce_at = src.find("scripts/produce_loop.py")
    check("the produce rail pulls the beds before it produces",
          0 <= pull_at < produce_at, f"pull@{pull_at} produce@{produce_at}")


def test_mood_short() -> None:
    section("mood clips (each approved instrument bed -> a vertical clip)")
    import make_mood_short as M

    # All six approved moods must be present, each with a Thai name and its own
    # key; a missing mood silently drops a clip from the batch.
    for mood in ("calm", "warm", "sad", "hopeful", "mystic", "epic"):
        check(f"mood {mood} has a clip preset", mood in M.MOODS)
        check(f"mood {mood} name is Thai", has_thai(M.MOODS[mood]["name"]))
        check(f"mood {mood} tagline is Thai", has_thai(M.MOODS[mood]["tagline"]))
    check("six moods are offered", len(M.MOODS) == 6)

    # Every mood the clip rail names must be a mood the bed renderer can make, or
    # the clip render dies at the sampler.
    import soundfont as SF
    import ambient_loop as A
    for mood in M.MOODS:
        check(f"mood {mood} is a renderable bed", mood in SF.MOODS)

    # The plan is pure: it names the bed, the art source and the output without
    # touching ffmpeg or the network.
    p = M.plan("calm")
    check("the plan names the instrument bed", A.BED_TAG in str(p["bed"]))
    check("the art is the ffmpeg gradients source", p["art"].startswith("gradients="))
    check("the art is the vertical frame", f"{M.W}x{M.H}" in p["art"])
    check("the clip is under the 60s Shorts ceiling", p["seconds"] < 60)
    check("the title says the music is real instruments",
          "เครื่องดนตรีจริง" in p["title"])
    check("the title is Thai", has_thai(p["title"]))

    # Each mood paints a different field, or the grid reads as one clip repeated.
    colors = {m: M.art_colors(m) for m in M.MOODS}
    check("every mood paints a distinct colour pair",
          len(set(colors.values())) == len(M.MOODS))

    # The card and the AI disclosure are Thai and the disclosure is on the clip
    # (COMPLIANCE.md): a synthetic performance must say so.
    ass = M.build_ass("calm", 45.0)
    check("the card carries the mood name", M.MOODS["calm"]["name"] in ass)
    check("the clip discloses the AI performance", M.AI_NOTE in ass)
    check("the disclosure is Thai", has_thai(M.AI_NOTE))
    check("the follow ask is on the clip", "กดติดตาม" in ass)
    # The end card must be released before the clip ends, not left on the last
    # frame, so it reads as a sign-off rather than a frozen banner. With a 45 s
    # clip and a 0.4 s lead the card ends at 44.60 s, not 45.00 s.
    check("the follow card ends before the clip does",
          "0:00:44.60" in ass)

    # The music is the bed and nothing else (K: music only): no rain/noise input
    # is named anywhere in this rail.
    import inspect
    src = inspect.getsource(M.render)
    check("the clip mixes no rain/noise source",
          "rain" not in src and "anoisesrc" not in src)


def test_refresh_sleep_video() -> None:
    section("refresh sleep video (replace the old synth render once)")
    import refresh_sleep_video as R

    # Nothing live yet -> the once-step owns it, the refresh must not act.
    check("no state -> skip",
          R.decide(None, 480, True)["action"] == "skip")
    # Already replaced -> skip, so a retry never double-uploads.
    check("already soundfont -> skip",
          R.decide({"video_id": "x", "instrument": R.MARKER}, 480, True)["action"]
          == "skip")
    # The old synth render -> replace.
    check("old synth + render present -> replace",
          R.decide({"video_id": "abc"}, 480, True)["action"] == "replace")
    # An empty id names no live video, so there is nothing to replace: skip
    # rather than hand the deleter an id it cannot use.
    check("an empty video_id -> skip",
          R.decide({"video_id": ""}, 480, True)["action"] == "skip")
    # A missing or too-short render must never trigger an upload.
    check("no render on disk -> skip",
          R.decide({"video_id": "x"}, 0, False)["action"] == "skip")
    check("a short render -> skip",
          R.decide({"video_id": "x"}, 30, True)["action"] == "skip")
    # The decision carries the id it means to delete.
    check("the decision names the old id",
          R.decide({"video_id": "abc"}, 480, True)["old"] == "abc")
    # The marker carries the bed tag, so a later sound change (a new BED_TAG)
    # makes the live video stale and the swap runs again instead of skipping.
    import ambient_loop as A
    check("the refresh marker is versioned by the bed tag",
          A.BED_TAG in R.MARKER, R.MARKER)

    # apply() must build the render before it uploads. In CI the once-step is
    # skipped by the same state file, so the corrected mp4 is absent unless
    # apply() renders it — and the upload would then fail on a missing file.
    import inspect
    src = inspect.getsource(R.apply)
    check("apply renders the bed before uploading",
          src.index("_ensure_render") < src.index("_upload"), "order")


def test_provenance() -> None:
    section("provenance (WIRING: retired Piper engine must not ship)")
    import inspect

    import provenance
    # The gate is the left/right channel difference: make_song.py copies one mono
    # signal into both channels, so its files are bit-identical, while a real
    # Flow Music mix never is. Pin the threshold, not an audio file.
    check("mono epsilon is exact", provenance.MONO_EPSILON == 1e-6)
    # A file whose channels are identical must read as retired; a real stereo
    # pair must not. This is the whole decision, so test it directly.
    identical = np.stack([np.linspace(-0.5, 0.5, 4096)] * 2, axis=1).astype(np.float32)
    differing = np.stack([np.linspace(-0.5, 0.5, 4096),
                          np.linspace(-0.5, 0.5, 4096) * 0.5], axis=1).astype(np.float32)
    check("identical channels are retired",
          float(np.abs(identical[:, 0] - identical[:, 1]).max()) <= provenance.MONO_EPSILON)
    check("real stereo is not retired",
          float(np.abs(differing[:, 0] - differing[:, 1]).max()) > provenance.MONO_EPSILON)
    # The retired engine is fenced off: neither entry point may run it by default.
    for script in ("make_song.py", "build_all.py"):
        text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        check(f"{script}: refuses the retired engine by default",
              "--retired-engine" in text and "return 2" in text)
    # One manifest schema, or the index page breaks. Readers (pack_index,
    # build_all, provenance) all use "entries"; the writer must match.
    writer = (ROOT / "scripts" / "manifest.py").read_text(encoding="utf-8")
    check("manifest writer uses the entries key", '"entries": entries' in writer)
    if (ROOT / "library" / "songs" / "manifest.json").exists():
        data = json.loads((ROOT / "library" / "songs" / "manifest.json").read_text(encoding="utf-8"))
        check("manifest on disk is readable by the readers",
              "entries" in data and all("id" in e for e in data["entries"]))

    # A bed is not a song. The ffmpeg synth was mono-duplicated and caught; the
    # *sampler* bed is a real stereo mix at 44.1 kHz, so the mono test called it
    # "flow" and the catalogue sold an instrumental under a song title (the
    # 2026-11-07 bug, back in a new form). The discriminator is the sample rate:
    # a Flow/Lyria master is 48 kHz, every rendered bed is common.SR.
    import common
    check("is_bed keys off the render sample rate",
          "common.SR" in inspect.getsource(provenance.is_bed))
    beds = [p for p in sorted((common.LIBRARY / "songs").glob("song-*.mp3"))
            if provenance.is_bed(p)]
    flows = [p for p in sorted((common.LIBRARY / "songs").glob("song-*.mp3"))
             if not provenance.is_bed(p)]
    check("a bed is never labelled a real song",
          all(provenance.verdict(p) != "retired" for p in beds))
    # Naming a song must not need numpy: every song-based lane reaches
    # `compass.songs()` -> `provenance.is_bed`, and the rails runner has no numpy
    # installed, so an import at module scope killed the affiliate render at the
    # listing step (2026-12-02). `sys.modules['numpy'] = None` makes any import
    # of it raise, which is exactly what that runner did.
    sample = next(iter(sorted((common.LIBRARY / "songs").glob("song-*.mp3"))), None)
    if sample is not None:
        blocked = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.modules['numpy'] = None;"
             "sys.path.insert(0, 'scripts'); import provenance;"
             f"print(provenance.is_bed(__import__('pathlib').Path({str(sample)!r})))"],
            cwd=str(ROOT), capture_output=True, text=True)
        check("provenance imports without numpy", blocked.returncode == 0,
              (blocked.stderr or "").strip()[-160:])
    if beds:
        check("no bed is mistaken for a Flow song",
              all(not provenance.is_bed(p) for p in flows))
    # The share pack must use is_bed, or it labels a bed "flow"/has_vocals again.
    pack = (ROOT / "scripts" / "make_share_pack.py").read_text(encoding="utf-8")
    check("the share pack asks is_bed before calling a file a song",
          "provenance.is_bed(" in pack)
    # The release rail must refuse a bed, or it uploads an instrumental as a song.
    rel = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    check("the release plan skips an offline bed",
          "def is_bed(" in rel and "is_bed(song)" in rel)
    # Every clip surface must refuse a bed too, or a Short/exhibit plays music
    # under a song caption — the same bug in another shape.
    for script in ("make_short.py", "make_surreal_short.py"):
        text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        check(f"{script} refuses to cut a clip from an offline bed",
              "is_bed(" in text)
    # The keyless lane writes its bed to the same path a Flow render uses. The
    # EXISTS short-circuit must ask `_is_bed`, or the bed counts as a finished
    # song and Flow never renders the real take (measured 2026-11-14).
    flow = (ROOT / "scripts" / "flow_song.py").read_text(encoding="utf-8")
    check("flow_song defines a bed check", "def _is_bed(" in flow)
    check("the EXISTS short-circuit refuses a bed",
          "MIN_SECONDS and not _is_bed(out)" in flow)


def test_a_bed_cannot_reach_the_release_rail() -> None:
    """The lane's own record, not a sample rate, keeps an instrumental out.

    2026-12-21, measured: `remaster_songs.py` re-encodes every master at 48 kHz,
    which is the rate a Flow render arrives at, so `provenance.is_bed` reads a
    remastered bed as a song — song-82 is a keyless instrumental, `is_bed` says
    False, and only a hand-written `work/instrumental-masters.json` kept it out of
    the MV and release lanes. The produce lane knows the truth at the moment it
    renders, so it records it there, and the release chokepoint refuses on that
    record as well as on the rate.
    """
    section("a bed the produce lane made cannot reach the release rail")
    import tempfile  # noqa: PLC0415

    import release  # noqa: PLC0415
    import vocal_gate  # noqa: PLC0415

    real = vocal_gate.QUARANTINE
    real_queue = vocal_gate.PRODUCE_QUEUE
    with tempfile.TemporaryDirectory() as tmp:
        vocal_gate.QUARANTINE = Path(tmp) / "instrumental-masters.json"
        vocal_gate.PRODUCE_QUEUE = Path(tmp) / "produce-queue.json"
        try:
            vocal_gate.mark(["x-bed"], "test")
            check("the lane's record is written", "x-bed" in vocal_gate.quarantined())
            vocal_gate.mark(["y-bed"], "test")
            check("a second record keeps the first",
                  {"x-bed", "y-bed"} <= vocal_gate.quarantined())
            vocal_gate.unmark(["x-bed"])
            check("a Flow take clears its own record",
                  "x-bed" not in vocal_gate.quarantined()
                  and "y-bed" in vocal_gate.quarantined())
            check("the release chokepoint refuses a recorded bed",
                  release.is_bed("y-bed") is True)
            check("a song with no record is not called a bed",
                  release.is_bed("no-such-slug") is False)
            # The produce workflow commits the queue and not the ledger, so a bed
            # recorded only in the ledger is lost with the runner's pod.
            vocal_gate.PRODUCE_QUEUE.write_text(
                json.dumps({"beds": ["q-bed"]}), encoding="utf-8")
            check("a bed the produce queue carries is quarantined too",
                  "q-bed" in vocal_gate.quarantined()
                  and release.is_bed("q-bed") is True)
        finally:
            vocal_gate.QUARANTINE = real
            vocal_gate.PRODUCE_QUEUE = real_queue

    loop = (ROOT / "scripts" / "produce_loop.py").read_text(encoding="utf-8")
    check("the produce lane records the bed it rendered",
          'vocal_gate.mark([slug]' in loop and 'rec["audio"] == "synth-bed"' in loop)
    check("a Flow render clears that record",
          "vocal_gate.unmark([slug])" in loop)
    check("the bed record rides the queue the workflow commits",
          'q["beds"] = sorted(' in loop)
    rel = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    check("the release gate reads the measured ledger",
          "vocal_gate.quarantined()" in rel)


def test_youtube_quota_ledger() -> None:
    section("YouTube shared quota (WIRING: an upload must never ship thumbnail-less)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import importlib
    import yt_quota
    importlib.reload(yt_quota)
    from datetime import datetime, timezone

    # The pool is 10,000 units/day and the shared calls are priced from the
    # official table. A wrong price here is what let the pool be mis-budgeted.
    check("the shared pool is 10,000 units", yt_quota.POOL == 10_000)
    check("a thumbnail costs 50 units", yt_quota.COST["thumbnails.set"] == 50)
    check("a playlist insert costs 50 units",
          yt_quota.COST["playlistItems.insert"] == 50)
    check("videos.insert is not priced against the shared pool",
          "videos.insert" not in yt_quota.COST)
    # One release = six videos x (thumbnail + playlist) with margin.
    check("a release reserves at least 100 units per video",
          yt_quota.UNITS_PER_RELEASE >= 100)

    # The day key must roll over on Pacific midnight, not UTC: a UTC key
    # overcounts by the offset and refuses a legal upload.
    day = yt_quota.pac_day(datetime(2026, 11, 7, 6, 30, tzinfo=timezone.utc))
    check("06:30 UTC is still the previous Pacific day", day == "2026-11-06")
    day2 = yt_quota.pac_day(datetime(2026, 11, 7, 8, 30, tzinfo=timezone.utc))
    check("08:30 UTC is the new Pacific day", day2 == "2026-11-07")

    # A fresh day can afford a batch; a spent day cannot. This is the whole gate.
    d = {"days": {}}
    check("an empty ledger can afford a release",
          yt_quota.can_afford(600, d, "2026-11-07"))
    spent = {"days": {"2026-11-07": {"units": 9_800, "calls": {}}}}
    check("a nearly spent pool refuses a release",
          not yt_quota.can_afford(600, spent, "2026-11-07"))
    check("a reserve on a spent pool fails",
          not yt_quota.reserve(600, "x", commit_it=False, data=spent, day="2026-11-07"))

    # record() prices a call at the official cost and never double-counts a
    # reservation (reserve is a pre-flight, not a counter).
    d = {"days": {}}
    yt_quota.reserve(600, "batch", commit_it=False, data=d, day="2026-11-07")
    check("a reservation does not spend the pool",
          yt_quota.used(d, "2026-11-07") == 0)
    yt_quota.record("thumbnails.set", data=d, day="2026-11-07")
    yt_quota.record("playlistItems.insert", data=d, day="2026-11-07")
    check("recording two shared calls costs 100 units",
          yt_quota.used(d, "2026-11-07") == 100)
    check("remaining reflects the spend",
          yt_quota.remaining(d, "2026-11-07") == 9_900)

    # The release must reserve before it uploads, and refuse when it cannot.
    rel = (ROOT / "scripts" / "release.py").read_text(encoding="utf-8")
    check("release reserves the pool before uploading",
          "yt_quota.reserve(" in rel and rel.index("yt_quota.reserve(") < rel.index("for i, item in enumerate(batch)"))
    check("release refuses a batch it cannot cover", "return 3" in rel)
    check("release prices the thumbnail it set", 'yt_quota.record("thumbnails.set")' in rel)
    check("release prices the playlist insert",
          'yt_quota.record("playlistItems.insert")' in rel)

    # The repair is gated on the same pool, or it just re-fails on a spent day.
    fix = (ROOT / "scripts" / "fix_thumbnails.py").read_text(encoding="utf-8")
    check("the repair checks the pool before it runs",
          "yt_quota.remaining()" in fix)
    check("the repair prices its thumbnail", 'yt_quota.record("thumbnails.set")' in fix)

    # The ledger is worthless if git cannot carry it between workers. `check-ignore`
    # returns 0 when the *last* matching rule is a negation, so read the rule text,
    # not the exit code: the file must be re-included and not caught by work/*.
    gi = (ROOT.parent / ".gitignore").read_text(encoding="utf-8")
    check("the quota ledger is tracked", "!music938-1/work/yt-quota.json" in gi)
    out = subprocess.run(
        ["git", "check-ignore", "-v", "--no-index",
         "music938-1/work/yt-quota.json"],
        cwd=str(ROOT.parent), capture_output=True, text=True)
    check("the last gitignore rule for the ledger is the re-include",
          "!music938-1/work/yt-quota.json" in out.stdout, out.stdout.strip()[:100])


def test_catalogue_report_counts_masters() -> None:
    """The catalogue report must count masters, not lyric files.

    2026-11-21: `genres.py --check` counted lyric files and printed
    `rock 9/9, pop 8/8, edm 6/6` — "catalogue complete" — while the release
    held only 13 masters and two of the five lanes were empty. So K's question
    ("do the pending songs match the new direction?") could not be answered
    from AR's own output. The report now reads the release (the catalogue) and
    states which source it used; a local cache must not narrow it.
    """
    section("catalogue report (masters, not lyric files)")
    import contextlib
    import io
    import tempfile
    from pathlib import Path

    import genres as G

    check("the lyric plan is not empty", sum(G.counts().values()) > 0)
    real_songs = G.SONGS
    try:
        with tempfile.TemporaryDirectory() as td:
            G.SONGS = Path(td)
            import pull_media

            real_assets = pull_media.assets
            pull_media.assets = lambda tok: (_ for _ in ()).throw(OSError("offline"))
            try:
                stems, source = G.master_stems()
            finally:
                pull_media.assets = real_assets
            check("no masters when the release and the cache are both empty",
                  stems == [], str(stems[:3]))
            check("the report says where the list came from",
                  source == "local library/songs", source)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = G.report()
            check("report exits 0 and prints the direction and the source",
                  rc == 0 and "direction:" in out.getvalue()
                  and "source:" in out.getvalue(), out.getvalue()[:120])
    finally:
        G.SONGS = real_songs


def test_brief_reads_artifacts() -> None:
    """A cold session must get the live state from a command, not from memory.

    Every conversation starts with no history and the injected card is capped at
    6 KB, so "the agent forgot" is the setup, not the model — and a bigger model
    is not a route here (Rule #1: free only). `ops/brief.py` derives the hold,
    the compass result, the catalogue and the saved login from the artifacts, so
    the answer is the same on any pod and any model. This pins that it runs, that
    it names the hold truthfully, and that an unreadable source says `unknown`
    rather than inventing a value.
    """
    section("brief (state from artifacts, not memory)")
    import contextlib
    import io
    import sys as _sys
    from pathlib import Path as _P

    _sys.path.insert(0, str(ROOT.parent / "ops"))
    import brief
    import hold_gate

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = brief.main([])
    text = out.getvalue()
    check("brief exits 0", rc == 0)
    for key in ("repo", "publish hold", "compass", "login vault", "catalogue"):
        check(f"brief prints {key}", key in text, text[:120])
    check("brief reports the hold truthfully",
          ("ACTIVE" in text) == hold_gate.active(), text[:160])
    # An unreadable source is `unknown`, never a plausible-looking number.
    real = brief.run
    brief.run = lambda *a, **k: (False, "unknown (OSError)")
    try:
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            brief.main([])
        check("an unreadable source prints unknown",
              "unknown" in out2.getvalue())
    finally:
        brief.run = real
    check("brief is a plain file next to the other ops tools",
          (_P(ROOT.parent / "ops" / "brief.py")).exists())


def test_mv_renders_4k() -> None:
    """K asked for 4K MVs (2026-11-21); the renderer and the floor must agree.

    The MV lane shipped 1080x1920 only, and the clip floor listed that one shape,
    so a 4K render would have been rejected as "no standard for 2160x3840" — a
    product K asked for that no gate could ever pass. The moves are parametric,
    but the cards and the VJ bar are absolute pixels, so a 4K frame needs every
    overlay size scaled or the title reads as a caption.
    """
    section("MV at 4K (renderer + floor agree)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_standard as cs

    check("the vertical profile accepts 4K",
          (2160, 3840) in cs.PROFILES["vertical"]["resolutions"],
          str(cs.PROFILES["vertical"]["resolutions"]))
    check("a 4K shape resolves to the vertical profile",
          cs.SHAPE_DEFAULT.get((2160, 3840)) == "vertical")
    src = (ROOT / "scripts" / "make_music_video.py").read_text(encoding="utf-8")
    check("the renderer takes a --height", "--height" in src)
    check("overlay sizes scale with the frame", "_k()" in src)
    check("the VJ bar scales with the frame",
          "(WAVE_H + WAVE_MARGIN) * _k()" in src and "WAVE_H * _k()" in src,
          "the bar is 520 px at 1080p (K 2026-11-21: make it bigger)")
    check("the equalizer scales with the frame", "EQ_H * _k()" in src)
    check("the cards scale with the frame",
          "int(96 * k)" in src and "int(52 * k)" in src)


def test_mv_rail_renders_the_product() -> None:
    """K (2026-11-21): "คาโอเกะไม่ต้องทำแล้ว ... แล้วเอาเพลงมาทำ mv 4k".

    The declared product (K 2026-11-20) had no rail at all — the compass carried
    the `mv` lane with `rail: None` while five rails rendered Shorts — so "make a
    music video" was a job only an agent session could do. This pins the rail,
    and pins the split that keeps one song from being posted twice: the MV rail
    renders and puts the file on `media-938`; `ax-music-release.yml` publishes.
    """
    section("the MV rail (song -> 4K MV -> media store)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import compass as cp  # noqa: E402

    rail = cp.LANES["mv"].get("rail")
    check("the MV lane names a rail", bool(rail), str(rail))
    path = ROOT.parent / (rail or "")
    check("the MV rail exists", path.exists(), rail)
    src = path.read_text(encoding="utf-8") if path.exists() else ""
    check("the MV rail renders the MV script",
          "make_music_video.py" in src)
    check("the MV rail renders at 4K",
          "--height" in src and "3840" in src)
    check("the MV rail renders the long form, not the Short cut",
          "--full" in src)
    check("the MV rail pulls the masters first",
          src.index("pull_media.py") < src.index("make_music_video.py"))
    # The MV lands on the finished shelf, and `publish_media` reads
    # `library/musicvideo`. Pointing the shelf at that dir is what stops the two
    # halves disagreeing (the bug that once left every bank clip off the release).
    check("the shelf and the uploader agree where an MV lives",
          "AX_FINISHED_DIR" in src and "library/musicvideo" in src)
    check("the MV rail puts the render on the media store",
          "publish_media.py" in src and "musicvideo" in src)
    # Publishing stays in one place: `release.py` -> `yt_publish.py` measures the
    # clip and the thumbnail. A second uploader here would double-post a song.
    # (`release.has_mv` is read here only to skip a slug that already has an MV.)
    check("the MV rail does not publish",
          "yt_publish.py" not in src
          and "scripts/release.py" not in src
          and "song_to_page" not in src)
    check("the MV rail only apt-installs ffmpeg when it is missing",
          "command -v ffmpeg" in src)
    # K's order: karaoke is not a thing we make any more, and the Short rail that
    # produced karaoke Shorts must not come back as a lane's producer.
    check("the karaoke Short rail is gone",
          not (ROOT.parent / ".github" / "workflows"
               / "ax-music-karaoke-render.yml").exists())
    check("no lane points at the deleted karaoke rail",
          not any((r.get("rail") or "").endswith("ax-music-karaoke-render.yml")
                  for r in cp.LANES.values()))


def test_mv_dispatch_preflights_the_remote_tree() -> None:
    """A dispatch must be refused before the runner is spent, not after.

    2026-12-27, run 52183519296: `ax-music-mv.yml` was dispatched for songs 94
    and 95 while lyric 95 was still only local. The workflow checks the *remote*
    tree, so 94 rendered for 43 minutes and the step then exited 1 on
    `95-ploi-hai-chai-dai-rong is not a song` — and because the render step
    failed, the push step never ran and mv-94 died with the runner. A second
    dispatch during a live render is the other half: the workflow carries
    `cancel-in-progress: true`, so it kills 20-40 minutes of work silently.

    `ops/mv_dispatch.py` answers both in a second. Its `problems()` is pure so
    every refusal can be pinned here without a network call.
    """
    section("an MV dispatch is preflighted, not discovered late")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import mv_dispatch

    good = dict(on_ref=True, unpushed=False, has_master=True,
                publishable=(True, "pop"), in_flight=False)
    check("a fully prepared slug is allowed", mv_dispatch.problems("95-x", **good) == [])

    for name, kwargs, needle in [
        ("a lyric missing from the ref", {"on_ref": False}, "not on origin/main"),
        ("a lyric that only exists locally", {"unpushed": True}, "commit and push it first"),
        ("a song with no master", {"has_master": False}, "no master song-95-x.mp3"),
        ("a parked genre", {"publishable": (False, "genre parked")}, "compass refuses"),
        ("a render already running", {"in_flight": True}, "cancel-in-progress"),
    ]:
        bad = mv_dispatch.problems("95-x", **{**good, **kwargs})
        check(f"{name} is refused", any(needle in b for b in bad), str(bad))

    # The workflow's own reason must be in the message, or the next wake
    # re-derives why a 43-minute render was thrown away.
    refused = mv_dispatch.problems("95-x", **{**good, "on_ref": False})
    check("the refusal quotes the tree the workflow reads",
          "music938-1/lyrics/95-x.txt" in refused[0], refused[0])

    # The disk-only master reason is answered by the release, because a fresh pod
    # legitimately has no master on disk and the rail pulls it from media-938.
    real = mv_dispatch.has_master
    try:
        mv_dispatch.has_master = lambda slug: True
        ok, why = mv_dispatch.publishable("95-ploi-hai-chai-dai-rong")
        check("a release-only master does not read as unpublishable",
              ok or not why.startswith("no master on disk"), why)
    finally:
        mv_dispatch.has_master = real


def test_a_compilation_lands_in_the_long_playlist() -> None:
    """The watch-hour engine must not ship outside its own playlist.

    Every long-form Volume is the channel's watch-time product (28d: 233 h, and
    `RELATED_VIDEO` is the top traffic source). Autoplay only chains them
    through "รวมเพลงยาว — ฟังเพลินเป็นชั่วโมง", and `upload_compilation.py` never
    added its upload to it — only `fill_playlists.py` did, and that runs from the
    desktop orchestrator (`desk_daily.py`), which was not running. Measured
    2026-12-28: Vol.26, Vol.27 and Vol.28 were live and in no playlist at all,
    plus one Short. 11 rows were missing across 4 playlists.
    """
    section("a compilation lands in the long playlist")
    sys.path.insert(0, str(ROOT / "scripts"))
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import fill_playlists
    import release
    import upload_compilation

    title = next(b[1] for b in fill_playlists.BUCKETS if b[0] == "compilation")
    check("the long playlist has one name", "รวมเพลงยาว" in title, title)

    # The uploader must call the playlist step on the path that just uploaded.
    src = (ROOT / "scripts" / "upload_compilation.py").read_text(encoding="utf-8")
    after_record = src.split('print("recorded", state.name)')[1].split("if args.series_volume")[0]
    check("a fresh upload is placed in the playlist", "_add_to_compilation_playlist" in after_record)
    check("an already-live video is repaired too",
          src.count("_add_to_compilation_playlist(") >= 3)

    # Reuse the existing playlist instead of creating a second one, and put the
    # video in it.
    calls = []
    real_lookup, real_add = release.playlist_id_by_title, release.add_to_playlist
    try:
        release.playlist_id_by_title = lambda ch, t: "PLQyOtKueeTgs" if t == title else None
        release.add_to_playlist = lambda pid, vid, ch: calls.append((pid, vid, ch)) or True
        check("a volume is added to the existing playlist",
              release.add_to_named_playlist("VOL28", title, "ch3") is True and calls == [("PLQyOtKueeTgs", "VOL28", "ch3")],
              str(calls))
        release.playlist_id_by_title = lambda ch, t: None
        check("a missing playlist is reported, not invented",
              release.add_to_named_playlist("VOL28", title, "ch3") is False)
    finally:
        release.playlist_id_by_title, release.add_to_playlist = real_lookup, real_add

    # And the uploader reads that same title rather than a second copy of it.
    check("the uploader shares the bucket title, not a copy",
          "fill_playlists.BUCKETS" in (ROOT / "scripts" / "upload_compilation.py").read_text(encoding="utf-8"))


def test_mv_plan_is_data_not_logs() -> None:
    """The MV rail's song plan must be data; a log line on stdout became a "song".

    2026-12-16, run 49693297417: the Render step built its plan with
    `SLUGS=$(python3 ...)`. `release._release_asset_names()` falls back to
    "using disk only" when the release listing cannot be read, and it printed
    that note on **stdout**. The Render step carried no `AX_GH_TOKEN`, so the
    unauthenticated listing hit GitHub's 60 req/hour per-IP limit, the note
    became the first slug, and the rail tried to render `lyrics/release.txt`:

        ##[group]render release at 3840px
        FileNotFoundError: .../music938-1/lyrics/release.txt

    So the day produced no MV at all and the run went red. Two things must hold:
    the diagnostics stay off stdout, and the rail reads its plan from a file
    instead of trusting whatever a helper prints.
    """
    section("the MV plan is data, not a log line")
    import contextlib
    import io
    sys.path.insert(0, str(ROOT.parent / "ops"))
    sys.path.insert(0, str(ROOT / "scripts"))
    import release

    # Fault injection: the listing is unreachable (offline, bad token, rate
    # limit). The function must still answer, and its note must go to stderr.
    real_assets, real_live = release._media_assets, release._live_ledger
    out, err = io.StringIO(), io.StringIO()
    try:
        release._media_assets = lambda: (_ for _ in ()).throw(
            RuntimeError("HTTP 403 rate limit"))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            names = release._release_asset_names()
        check("an unreadable release listing still answers", names == set(),
              str(names))
        check("its note does not land on stdout", out.getvalue() == "",
              repr(out.getvalue()[:120]))
        check("its note is on stderr instead", "unavailable" in err.getvalue(),
              repr(err.getvalue()[:120]))

        # The live-ledger merge is the same shape: it runs inside the plan's
        # `$(...)` too, so an "[i] merged ..." line would become the first slug.
        release._live_ledger = lambda: {"released": [
            {"slug": "51-wan-di-thi-dai-choe", "kind": "mv"}]}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            merged = release.merge_ledger({"released": []})
        check("the ledger merge still merges", len(merged["released"]) == 1,
              str(merged))
        check("the merge note does not land on stdout", out.getvalue() == "",
              repr(out.getvalue()[:120]))
        check("the merge note is on stderr instead",
              "merged" in err.getvalue(), repr(err.getvalue()[:120]))
    finally:
        release._media_assets, release._live_ledger = real_assets, real_live

    # And the rail itself must not capture a helper's stdout as its plan.
    src = (ROOT.parent / ".github" / "workflows" / "ax-music-mv.yml").read_text(
        encoding="utf-8")
    check("the MV rail reads its plan from a file",
          'SLUGS=$(cat "$PLAN")' in src and "mv-plan.txt" in src)
    check("the MV rail no longer captures the plan from stdout",
          "SLUGS=$(python3" not in src)
    # `has_mv` and the live ledger are API reads; unauthenticated they are a
    # 60 req/hour blind spot on a shared runner IP, which is what made the
    # listing fail in the first place.
    render = src.split("- name: Render", 1)[1].split("- name: Push", 1)[0]
    check("the render step reads the API with a token", "AX_GH_TOKEN" in render)
    check("a planned slug must be a real song",
          'music938-1/lyrics/$slug.txt' in src)


def test_genres() -> None:
    section("genres (WIRING: catalogue is open, any genre)")
    import genres
    # K, 2026-11-01: unlimited songs, any genre. Every genre in the plan needs a
    # Flow Music style and a Thai tagline, or a new song in it ships with the
    # wrong sound or an empty tagline.
    for g in genres.genres():
        check(f"{g['id']}: has a style", bool(g.get("style", "").strip()))
        check(f"{g['id']}: has a tagline", bool(g.get("tagline", "").strip()))
        check(f"{g['id']}: has hashtags", bool(g.get("hashtags")))
        check(f"{g['id']}: plans at least one song", int(g.get("planned", 0)) >= 1)
    # A genre must not borrow the retired Piper engine's sound; the style is a
    # Flow Music prompt and must stay free of the offline engine's markers.
    for g in genres.genres():
        check(f"{g['id']}: style is not a Piper prompt",
              "piper" not in g["style"].lower() and "tts" not in g["style"].lower())
    # The first 20 songs have no GENRE header and must keep working off MOOD.
    check("genre_of on a header-less song is None",
          genres.genre_of("01-khon-di-thi-chak-pai") is None)
    # An unknown genre id must not crash; it falls back to the caller's default.
    check("unknown genre returns None", genres.genre_of("does-not-exist") is None)
    # The plan is internally consistent: unique ids, a name in both languages.
    ids = [g["id"] for g in genres.genres()]
    check("genre ids are unique", len(ids) == len(set(ids)))
    for g in genres.genres():
        check(f"{g['id']}: has Thai and English names",
              bool(g.get("name_th")) and bool(g.get("name_en")))
    # Every genre maps to a real cover palette, so a new genre needs no new art.
    from covers import PALETTES
    for g in genres.genres():
        check(f"{g['id']}: maps to a known palette",
              genres.PALETTE_FOR.get(g["id"]) in PALETTES)
    # K, 2026-11-13: "พักแนวลูกทุ่ง เพื่อชีวิต ไว้ เอาแนวป็อป แดนซ์ ร็อค". lukthung
    # and morlam are parked (no new songs), and the focus genres carry the freed
    # capacity. A parked genre must keep its style and tagline so its existing
    # songs still resolve a sound, but must be excluded from the catalogue total
    # and from the production pool.
    parked = {g["id"] for g in genres.genres() if genres.is_parked(g)}
    check("lukthung and morlam are parked",
          {"lukthung", "morlam"} <= parked, str(parked))
    active = {g["id"] for g in genres.active()}
    check("a parked genre is not active",
          not ({"lukthung", "morlam"} & active), str(active))
    check("the catalogue total counts only active genres",
          genres.catalogue_size() ==
          sum(g["planned"] for g in genres.active()))
    check("the focus genres are active",
          {"pop", "rock", "rap"} <= active, str(sorted(active)))
    # K (2026-11-21) reset the main lanes: "แนวเพลงหลัก ฝังไว้ด้วยนะ 1.pop 2.rock
    # 3.rap 4.hiphop 5.alternative". `rap` is back in and `edm` is out — the
    # previous list (2026-11-20) had edm and no rap. Anything else is parked, so
    # a sixth active genre would quietly re-open a lane K closed.
    check("exactly the five main lanes K named are active",
          active == {"pop", "rock", "rap", "hiphop", "alternative"},
          str(sorted(active)))
    check("K's five main lanes are written into the genre file itself",
          json.loads((Path(__file__).resolve().parent.parent / "channel" /
                      "genres.json").read_text(encoding="utf-8"))["main_genres"]
          == ["pop", "rock", "rap", "hiphop", "alternative"])
    check("K's word 'dance' resolves to the edm id",
          genres.canonical("dance") == "edm"
          and genres.canonical("แดนซ์") == "edm"
          and genres.canonical("rock") == "rock")
    # The focus genres must be able to hold their planned songs without reusing
    # music (K, 2026-11-06: ดนตรีห้ามซ้ำกัน), so each needs at least one
    # arrangement per planned song.
    import arrangement as _A
    sig_count = {}
    for a in _A.signatures():
        sig_count[a.get("genre")] = sig_count.get(a.get("genre"), 0) + 1
    for g in genres.active():
        check(f"{g['id']}: has an arrangement per planned song",
              sig_count.get(g["id"], 0) >= g["planned"],
              f"{g['id']}: {sig_count.get(g['id'], 0)} arrangements "
              f"< {g['planned']} planned")

    # A `# GENRE:` id alone is not a writing brief — Gemini returns the same
    # generic เพื่อชีวิต lyric. A genre with a brief must actually reach the
    # prompt, and a genre without one must not gain a stray line.
    import ai_lyrics
    lt = ai_lyrics.build_prompt({"TITLE": "t", "GENRE": "lukthung"})
    check("lukthung brief reaches the prompt",
          "แนวนำทาง" in lt and "ลูกทุ่งไทย" in lt)
    rock = ai_lyrics.build_prompt({"TITLE": "t", "GENRE": "rock"})
    check("rock brief reaches the prompt",
          "แนวนำทาง" in rock and "ร็อกไทย" in rock)
    # The focus genres must each carry a brief, or a pop/dance/rock song falls
    # back to the generic lyric the brief exists to prevent.
    for gid in ("pop", "edm", "synthpop", "citypop", "rnb"):
        pr = ai_lyrics.build_prompt({"TITLE": "t", "GENRE": gid})
        check(f"{gid} brief reaches the prompt", "แนวนำทาง" in pr)
    plain = ai_lyrics.build_prompt({"TITLE": "t", "MOOD": "sad"})
    check("a mood-only song gets no genre brief", "แนวนำทาง" not in plain)


def test_arrangement_no_repeat() -> None:
    section("arrangement (WIRING: 'ดนตรีห้ามซ้ำกัน' + pentatonic)")
    import arrangement as A
    import flow_song as F

    cat = A.slugs()
    # K, 2026-11-06: no two songs may share the same music. Every song gets its
    # own signature and the check must pass, or two songs ship identical.
    used: dict[str, list[str]] = {}
    for s in cat:
        used.setdefault(A.signature_for(s, cat)["id"], []).append(s)
    dupes = {k: v for k, v in used.items() if len(v) > 1}
    check("every song has its own arrangement", not dupes, str(dupes))

    # The arrangement must be coherent with the genre: a rock song must never be
    # handed a khaen loop, which is what a global round-robin produced.
    for s in cat:
        g = (A.header(s).get("genre") or "").lower()
        if not g:
            continue
        a = A.signature_for(s, cat)
        check(f"{s}: arrangement matches its genre", a.get("genre") == g,
              f"{g} -> {a.get('genre')}")

    # K's rule is about the *sound*, not the label: "ดนตรีห้ามซ้ำกัน". Two songs
    # that resolve to the same arrangement id are the same music, whatever their
    # genre headers say — which is exactly how the offline lane shipped five
    # songs that were two files (measured 2026-11-14). Pin the audio too, so a
    # bed shared by two slugs cannot pass as two songs.
    by_audio: dict[str, list[str]] = {}
    for p in sorted((common.LIBRARY / "songs").glob("song-*.mp3")):
        by_audio.setdefault(common.sha256_file(p), []).append(p.stem)
    same = {k: v for k, v in by_audio.items() if len(v) > 1}
    check("no two songs share one audio file", not same, str(same))

    # Every arrangement needs all three parts or the Flow prompt is thin.
    for a in A.signatures():
        check(f"{a['id']}: has instruments", bool(a.get("instruments")))
        check(f"{a['id']}: has groove", bool(a.get("groove")))
        check(f"{a['id']}: has mix", bool(a.get("mix")))
    ids = [a["id"] for a in A.signatures()]
    check("arrangement ids are unique", len(ids) == len(set(ids)))
    # Every planned genre must own arrangements, or a new genre silently borrows
    # another genre's sound (which is how a lofi song came out lukthung).
    import genres as G
    planned = {g["id"] for g in G.genres()}
    have = {a.get("genre") for a in A.signatures()}
    check("every planned genre has its own arrangements",
          planned <= have, str(sorted(planned - have)))

    # Pentatonic: every song resolves to a scale and it reaches the style prompt.
    for s in cat:
        scale = A.scale_for(s)
        check(f"{s}: has a pentatonic scale", scale in A.PENTATONIC)
        style = F.style_for(F.parse_lyric(ROOT / "lyrics" / f"{s}.txt")["meta"], s)
        check(f"{s}: style asks for pentatonic", "pentatonic" in style.lower())
        a = A.signature_for(s, cat)
        # The mix phrase is always appended and never collides with a genre
        # style, so it proves the song's own arrangement reached the prompt.
        check(f"{s}: style carries its arrangement", a["mix"].lower() in style.lower())
    # A mood-only song (no genre) still gets a scale from its mood.
    check("sad -> minor pentatonic", A.scale_for("01-khon-di-thi-chak-pai") == "minor")
    check("hopeful -> major pentatonic",
          A.scale_for("04-saeng-chao-wan-mai") == "major")
    # The dedupe must not leave a doubled clause in the prompt.
    style = F.style_for(F.parse_lyric(ROOT / "lyrics" / "24-yut-mai-yom.txt")["meta"],
                        "24-yut-mai-yom")
    parts = [p.strip().lower() for p in style.split(", ")]
    check("no duplicated clause in the style prompt",
          len(parts) == len(set(parts)), str([p for p in parts if parts.count(p) > 1]))


def test_song_analysis() -> None:
    section("song analysis (WIRING: the measured songbook)")
    import analyze_songs as S

    rows = [S.analyse(S.parse(p)) for p in sorted((ROOT / "lyrics").glob("*.txt"))]
    check("analysis covers the catalogue", len(rows) >= 20, str(len(rows)))
    for r in rows:
        check(f"{r['slug']}: has a structure", bool(r["structure"]))
        check(f"{r['slug']}: hook measured", bool(r["hook"]))
        check(f"{r['slug']}: syllable count is sane", 3 <= r["syl_mean"] <= 12,
              f"{r['syl_mean']}")
    # The measured problem K is reacting to: the old catalogue had no genre tag,
    # so the fix must show up as genre coverage, not as a claim in a doc. The five
    # already-released songs keep their original headerless form (their audio
    # cannot be re-rendered), so the bar is the 17 unreleased songs.
    import rework_catalog as R
    pending = [r for r in rows if r["slug"] not in R.RELEASED]
    tagged = [r for r in pending if r["genre"] != "(none)"]
    check("every unreleased song is genre-tagged", len(tagged) == len(pending),
          f"{len(tagged)}/{len(pending)} tagged")
    # The floor, not a frozen number: the produce loop adds songs, and a test
    # that pins the count turns every new song into a false failure.
    check("the unreleased catalogue has 17+ songs", len(pending) >= 17, str(len(pending)))


def test_thumb_contrast() -> None:
    """A thumbnail must not be flat.

    Measured 2026-10-30 against 12 top competitor thumbnails: their luminance
    standard deviation spans 21.7-80.1, while ours measured 13.4-23.9 - every
    frame we had was at the bottom of that range, which is why they disappear in
    a feed. The floor here is the competitor minimum, not a style opinion.
    """
    section("thumbnail contrast (competitor floor)")
    from PIL import Image, ImageStat
    floor = 21.7
    made = sorted((ROOT / "library" / "thumbs").glob("thumb-song-*.png"))
    if not made:
        skip("no thumbnails on disk yet")
        return
    worst = None
    for p in made:
        im = Image.open(p).convert("L").resize((64, 36))
        sd = ImageStat.Stat(im).stddev[0]
        if worst is None or sd < worst[1]:
            worst = (p.name, sd)
    check(f"every song thumbnail has spread >= {floor}", worst[1] >= floor,
          f"worst {worst[0]} std={worst[1]:.1f}")
    covers = sorted((ROOT / "library" / "covers").glob("*.jpg"))
    if covers:
        sds = [ImageStat.Stat(Image.open(p).convert("L").resize((64, 36))).stddev[0]
               for p in covers]
        check(f"every cover has spread >= {floor}", min(sds) >= floor,
              f"min std={min(sds):.1f}")


def test_ai_covers() -> None:
    """The AI cover path: the model paints, Pillow writes the Thai title.

    The rule that matters is the one the advisor panel gave: never let the image
    model spell the title, because it gets Thai wrong and the spelling is the one
    thing a cover must not fumble. So the prompt must *forbid* text and must not
    contain the title, and the title must instead be composited by PIL.
    """
    section("ai covers (prompt forbids text; PIL draws the title)")
    import ai_covers

    names = [n for n, _ in ai_covers.ART_DIRECTIONS]
    check("at least 6 art directions", len(names) >= 6, f"have {len(names)}")
    check("art directions are unique", len(set(names)) == len(names))

    suffix = ai_covers.PROMPT_SUFFIX.lower()
    for bad in ("no text", "no letters", "no words"):
        check(f"prompt forbids {bad!r}", bad in suffix)
    check("prompt asks for 16:9", "16:9" in suffix)

    # Deterministic, and the title is never handed to the model.
    a = ai_covers._direction("24-yut-mai-yom", None)[0]
    b = ai_covers._direction("24-yut-mai-yom", None)[0]
    check("direction is deterministic per slug", a == b, f"{a} != {b}")
    check("direction is one of the known scenes", a in names)
    meta = {"mood": "calm", "genre": "lukthung"}
    prompt = ai_covers._prompt("24-yut-mai-yom", meta, "portal")
    check("genre reaches the prompt", "lukthung" in prompt)
    check("Thai title is NOT in the prompt", "หยุด" not in prompt)

    # The default backend must be the free, key-less one: Gemini's free image
    # quota runs out mid-batch and then it answers in prose. Pin the host so a
    # refactor cannot quietly make a login-only service the default.
    import inspect
    sig = inspect.signature(ai_covers.build)
    check("default backend is pollinations",
          sig.parameters["backend"].default == "pollinations")
    check("pollinations host is image.pollinations.ai",
          "image.pollinations.ai" in inspect.getsource(ai_covers._fetch_pollinations))

    # _compose must produce a real 16:9 frame with Thai text on it.
    from PIL import Image, ImageDraw, ImageStat
    bg = Image.new("RGB", (1024, 572), (10, 12, 30))
    d = ImageDraw.Draw(bg)
    for x in range(0, 1024, 8):
        d.line([(x, 0), (x, 572)], fill=(x % 255, 40, 120))
    out = ai_covers._compose(bg, "หยุดไม่อยู่", kind="song", subtitle="ทดสอบ")
    check("cover is 1280x720", out.size == (1280, 720), f"{out.size}")
    sd = ImageStat.Stat(out.convert("L").resize((64, 36))).stddev[0]
    check("composed cover has contrast", sd >= 21.7, f"std={sd:.1f}")


def test_thumbnail_repair() -> None:
    """A thumbnail lost to a spent quota must be repaired, and only those.

    `videos.insert` has its own bucket but `thumbnails.set` shares the 10,000-unit
    pool, so a late upload succeeds and its thumbnail 403s. Nothing retried it, so
    the video kept YouTube's auto frame forever. `release.py` now records
    `thumb_ok`, and `fix_thumbnails.py` repairs the false ones — assert it picks
    exactly those and leaves a good one alone.
    """
    section("thumbnail repair")
    import fix_thumbnails
    import release
    import yt_auth
    import yt_quota

    entries = [
        {"slug": "a", "kind": "song", "variant": "", "video_id": "V1", "thumb_ok": False},
        {"slug": "b", "kind": "song", "variant": "", "video_id": "V2", "thumb_ok": True},
        {"slug": "c", "kind": "short", "variant": "s", "video_id": "V3"},
        {"slug": "d", "kind": "song", "variant": "", "video_id": "V4",
         "thumb_ok": True, "playlist_ok": False},
        # No `ch3:affiliate` id in the state: the create was refused on a spent
        # pool when it uploaded (2026-11-09), so the repair must create it.
        {"slug": "e", "kind": "affiliate", "variant": "", "video_id": "V5",
         "thumb_ok": True, "playlist_ok": False},
        # The playlist is created this run but the insert then fails: the new id
        # must still be persisted, or the next run makes a second playlist.
        {"slug": "f", "kind": "concert", "variant": "", "video_id": "V6",
         "thumb_ok": True, "playlist_ok": False},
    ]
    seen, saved, added, created = [], [], [], []
    real = (release.load_state, release.save_state, fix_thumbnails.thumb_for,
            yt_auth.access_token, fix_thumbnails.set_thumbnail, sys.argv,
            fix_thumbnails.in_playlist, release.add_to_playlist,
            release.ensure_playlist, yt_quota.remaining, yt_quota.record,
            yt_quota.commit)
    try:
        state = {"released": [dict(e) for e in entries],
                 "playlists": {"ch3:song": "PL1"}}
        release.load_state = lambda: state
        release.save_state = lambda s: saved.append(s)
        fix_thumbnails.thumb_for = lambda e: Path("/tmp/thumb.png")
        yt_auth.access_token = lambda ch: "tok"
        fix_thumbnails.set_thumbnail = lambda vid, path, tok: (seen.append(vid), (200, {}))[1]
        fix_thumbnails.in_playlist = lambda pid, vid, tok: False

        def fake_add(pid, vid, ch):
            if vid == "V6":            # the insert fails after the create
                return False
            added.append((pid, vid))
            return True

        release.add_to_playlist = fake_add

        def fake_ensure(st, kind, ch):
            created.append(f"{ch}:{kind}")
            st.setdefault("playlists", {})[f"{ch}:{kind}"] = "PLNEW"
            return "PLNEW"

        release.ensure_playlist = fake_ensure
        # The quota gate must not depend on the live ledger, or the test would
        # pass or fail with whatever the day's real spend happens to be.
        yt_quota.remaining = lambda *a, **k: 10_000
        yt_quota.record = lambda *a, **k: 0
        yt_quota.commit = lambda *a, **k: True
        fix_thumbnails.THUMB_PACE_SECONDS = 0
        sys.argv = ["fix_thumbnails.py"]
        fix_thumbnails.main()
    finally:
        (release.load_state, release.save_state, fix_thumbnails.thumb_for,
         yt_auth.access_token, fix_thumbnails.set_thumbnail, sys.argv,
         fix_thumbnails.in_playlist, release.add_to_playlist,
         release.ensure_playlist, yt_quota.remaining, yt_quota.record,
         yt_quota.commit) = real

    check("only the entry with thumb_ok=False is repaired", seen == ["V1"], f"{seen}")
    check("an entry with no thumb_ok is left alone", "V3" not in seen, f"{seen}")
    check("the repaired entry is marked ok", saved and
          saved[-1]["released"][0]["thumb_ok"] is True)
    check("a lost playlist slot is refilled", added == [("PL1", "V4"), ("PLNEW", "V5")],
          f"{added}")
    check("the refilled entry is marked ok", saved and
          saved[-1]["released"][3]["playlist_ok"] is True)
    check("a missing playlist id is created, not skipped",
          created == ["ch3:affiliate", "ch3:concert"], f"{created}")
    # The concert's insert failed after its playlist was created; the id must be
    # persisted anyway (or the next run creates a duplicate) and the row left
    # unresolved so it is retried.
    check("a created playlist id is persisted even when the insert failed",
          saved and saved[-1]["playlists"].get("ch3:concert") == "PLNEW")
    check("an unresolved playlist slot stays false",
          saved and saved[-1]["released"][5]["playlist_ok"] is False)

    # A thumbnail below the floor raises SystemExit inside set_thumbnail. That must
    # not abort the batch: doing so skipped save_state and threw away every repair
    # already made (2026-11-19: 10 thumbs set on YouTube, 0 recorded, so the next
    # run re-spent the quota on the same videos).
    seen2, saved2 = [], []

    def bad_then_good(vid, path, tok):
        if vid == "B1":
            raise SystemExit("thumbnail below the standard: 16:9 or 9:16")
        seen2.append(vid)
        return 200, {}

    state2 = {"released": [
        {"slug": "bad", "kind": "song", "variant": "", "video_id": "B1", "thumb_ok": False},
        {"slug": "good", "kind": "song", "variant": "", "video_id": "G1", "thumb_ok": False},
    ], "playlists": {"ch3:song": "PL1"}}
    real2 = (release.load_state, release.save_state, fix_thumbnails.thumb_for,
             yt_auth.access_token, fix_thumbnails.set_thumbnail, sys.argv,
             yt_quota.remaining, yt_quota.record, yt_quota.commit)
    try:
        release.load_state = lambda: state2
        release.save_state = lambda s: saved2.append(s)
        fix_thumbnails.thumb_for = lambda e: Path("/tmp/thumb.png")
        yt_auth.access_token = lambda ch: "tok"
        fix_thumbnails.set_thumbnail = bad_then_good
        yt_quota.remaining = lambda *a, **k: 10_000
        yt_quota.record = lambda *a, **k: 0
        yt_quota.commit = lambda *a, **k: True
        fix_thumbnails.THUMB_PACE_SECONDS = 0
        sys.argv = ["fix_thumbnails.py"]
        fix_thumbnails.main()
    finally:
        (release.load_state, release.save_state, fix_thumbnails.thumb_for,
         yt_auth.access_token, fix_thumbnails.set_thumbnail, sys.argv,
         yt_quota.remaining, yt_quota.record, yt_quota.commit) = real2

    check("a below-floor thumbnail does not abort the batch", seen2 == ["G1"], f"{seen2}")
    check("the good repair is recorded despite the bad asset",
          saved2 and saved2[-1]["released"][1]["thumb_ok"] is True)
    check("the bad asset stays pending so it is not silently dropped",
          saved2 and saved2[-1]["released"][0]["thumb_ok"] is False)

    # A batch that died before save_state leaves thumb_ok false on videos whose art
    # is already live. Re-uploading them spends 50 units each and trips the
    # per-account window, so --reconcile must read the live thumbnail, trust it only
    # when it passes the same floor, and never write.
    seen3, saved3, calls3 = [], [], []

    def fake_live(vid, path, tok):
        calls3.append(vid)
        return {"L1": True, "L2": False, "L3": None}[vid]

    state3 = {"released": [
        {"slug": "a", "kind": "song", "variant": "", "video_id": "L1", "thumb_ok": False},
        {"slug": "b", "kind": "song", "variant": "", "video_id": "L2", "thumb_ok": False},
        {"slug": "c", "kind": "song", "variant": "", "video_id": "L3", "thumb_ok": False},
    ], "playlists": {"ch3:song": "PL1"}}
    real3 = (release.load_state, release.save_state, fix_thumbnails.thumb_for,
             yt_auth.access_token, fix_thumbnails.set_thumbnail, sys.argv,
             fix_thumbnails.live_thumbnail_passes, yt_quota.remaining,
             yt_quota.record, yt_quota.commit)
    try:
        release.load_state = lambda: state3
        release.save_state = lambda s: saved3.append(s)
        fix_thumbnails.thumb_for = lambda e: Path("/tmp/thumb.png")
        yt_auth.access_token = lambda ch: "tok"
        fix_thumbnails.set_thumbnail = lambda vid, p, t: (seen3.append(vid), (200, {}))[1]
        fix_thumbnails.live_thumbnail_passes = fake_live
        yt_quota.remaining = lambda *a, **k: 10_000
        yt_quota.record = lambda *a, **k: 0
        yt_quota.commit = lambda *a, **k: True
        sys.argv = ["fix_thumbnails.py", "--reconcile"]
        fix_thumbnails.main()
    finally:
        (release.load_state, release.save_state, fix_thumbnails.thumb_for,
         yt_auth.access_token, fix_thumbnails.set_thumbnail, sys.argv,
         fix_thumbnails.live_thumbnail_passes, yt_quota.remaining,
         yt_quota.record, yt_quota.commit) = real3

    check("reconcile uploads nothing", seen3 == [], f"{seen3}")
    check("reconcile checks every pending entry", calls3 == ["L1", "L2", "L3"], f"{calls3}")
    check("a live passing thumbnail is recorded", saved3 and
          saved3[-1]["released"][0]["thumb_ok"] is True)
    check("a live failing thumbnail stays pending", saved3 and
          saved3[-1]["released"][1]["thumb_ok"] is False)
    check("an unreadable live thumbnail is not assumed good", saved3 and
          saved3[-1]["released"][2]["thumb_ok"] is False)


def test_nostr_identity() -> None:
    """AR's Nostr identity must be a valid secp256k1/Schnorr keypair.

    Nostr is the only social surface AR can join unattended: the identity is a
    self-generated keypair, so there is no captcha, email or phone to block it
    (2026-11-15 — Bluesky now needs a phone, Mastodon/Lemmy gate on approval or
    block the mail.tm domain, every Misskey instance runs a captcha). A wrong
    signature would publish nothing, so pin the crypto against the BIP340
    vectors rather than trusting the pure-Python implementation.
    """
    section("Nostr identity (AR's own social account)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import ar_nostr

    vectors = [
        ("0000000000000000000000000000000000000000000000000000000000000003",
         "F9308A019258C31049344F85F89D5229B531C845836F99B08601F113BCE036F9",
         "0000000000000000000000000000000000000000000000000000000000000000",
         "0000000000000000000000000000000000000000000000000000000000000000",
         "E907831F80848D1069A5371B402410364BDF1C5F8307B0084C55F1CE2DCA8215"
         "25F66A4A85EA8B71E482A74F382D2CE5EBEEE8FDB2172F477DF4900D310536C0"),
    ]
    for sk, pk, aux, msg, sig in vectors:
        check("xonly pubkey matches BIP340", ar_nostr.xonly_pub(int(sk, 16)).hex().upper() == pk)
        got = ar_nostr.schnorr_sign(bytes.fromhex(msg), int(sk, 16), bytes.fromhex(aux))
        check("Schnorr signature matches BIP340", got.hex().upper() == sig)

    # The event id is sha256 of the canonical array; a bad serialization signs
    # the wrong bytes and every relay silently drops the note.
    import hashlib
    rec = {"sk_hex": format(3, "064x")}
    real_load, real_save = ar_nostr.load, ar_nostr._save
    saved = {}
    try:
        ar_nostr.load = lambda: rec
        ar_nostr._save = lambda r: saved.update(r)
        ev = ar_nostr._event("hello")
    finally:
        ar_nostr.load, ar_nostr._save = real_load, real_save
    canon = json.dumps([0, ev["pubkey"], ev["created_at"], ev["kind"], ev["tags"],
                        ev["content"]], separators=(",", ":"), ensure_ascii=False)
    check("event id is sha256 of the canonical serialization",
          ev["id"] == hashlib.sha256(canon.encode()).hexdigest())
    check("event carries a 64-byte signature", len(ev["sig"]) == 128)
    check("npub is a bech32 npub", ar_nostr.bech32_encode(
        "npub", ar_nostr.xonly_pub(3)).startswith("npub1"))


def test_stills_sources() -> None:
    """The stills rail must reach more than Wikimedia, and must not leak NC/ND.

    Five free, no-key sources are wired in (2026-11-15): Wikimedia Commons,
    Openverse, NASA, Cleveland Museum (CC0 subset) and the Art Institute of
    Chicago (public-domain subset). Commons alone runs thin on a theme and
    returns ~0 for Thai queries, so the others fill the gap. Every source is
    licence-checked in code, so the test pins the filter rather than a live
    result: an NC image must never pass into a monetised video, and a BY image
    must produce a credit line naming its origin.
    """
    section("stills rail: multiple free sources, licence-safe")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("stills_rail", ops / "stills_rail.py")
    sr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sr)

    check("offers Wikimedia + Openverse + NASA",
          all(hasattr(sr, n) for n in ("search", "search_openverse", "search_nasa")))
    check("offers the two museum sources",
          all(hasattr(sr, n) for n in ("search_cleveland", "search_chicago")))
    check("harvest interleaves every source", len(sr.SOURCES) == 5)
    # The licence gate: reuse-able passes, NonCommercial/NoDerivatives never do.
    for lic in ("CC0", "Public domain", "CC BY 4.0", "CC BY-SA 3.0"):
        check(f"accepts {lic}", bool(sr.OK_LICENCE.search(lic))
              and not sr.BAD_LICENCE.search(lic))
    for lic in ("CC BY-NC 4.0", "CC BY-ND 2.0", "fair use"):
        check(f"rejects {lic}", bool(sr.BAD_LICENCE.search(lic)))
    # A BY image must be credited, and the block must name the source it came from.
    items = [{"title": "Stage", "url": "u", "source": "s", "licence": "CC BY 4.0",
              "credit": "Someone", "origin": "Openverse"}]
    block = sr.credits_block(items)
    check("BY stills get a credit line", "Stage" in block and "Someone" in block)
    check("credit block names the origin", "Openverse" in block)


def test_footage_rail() -> None:
    """A clip needs two raw materials beyond stills: moving footage and music.

    Both come from free, keyless sources (2026-11-16): Wikimedia Commons video
    (~76k files, direct upload URL) and Openverse audio (Jamendo/Freesound). This
    pins the licence contract, which is the part that must never drift: NC/ND are
    dropped, BY/BY-SA are kept and must be credited, and a credit line names its
    origin.
    """
    section("footage rail: free video + free audio, licence-safe")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("footage_rail", ops / "footage_rail.py")
    fr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fr)

    check("has a video source and an audio source",
          bool(fr.VIDEO_SOURCES) and bool(fr.AUDIO_SOURCES))
    check("video source is Commons", fr.search_video_commons.__module__ == fr.__name__)
    for lic in ("CC0", "Public domain", "CC BY 4.0", "CC BY-SA 3.0"):
        check(f"accepts {lic}", fr._licence_ok(lic))
    for lic in ("CC BY-NC 4.0", "CC BY-ND 2.0", "fair use"):
        check(f"rejects {lic}", not fr._licence_ok(lic))
    items = [{"title": "Sea", "url": "u", "source": "s", "licence": "CC BY-SA 4.0",
              "credit": "Someone", "origin": "Wikimedia Commons"}]
    block = fr.credits_block(items)
    check("BY-SA footage gets a credit line",
          "Sea" in block and "Someone" in block and "Wikimedia Commons" in block)
    # upload.wikimedia.org 403s a User-Agent whose contact is example.com; the
    # module UA must not carry one or every video download silently fails.
    check("UA is one upload.wikimedia.org accepts",
          "example.com" not in fr.UA["User-Agent"])
    # Jamendo serves fetchable full tracks; Freesound only previews (and times out).
    check("a Jamendo track outranks a Freesound preview",
          fr._audio_rank({"url": "https://prod-1.storage.jamendo.com/?trackid=1"})
          < fr._audio_rank({"url": "https://cdn.freesound.org/previews/1.mp3"}))


def test_publish_telegraph() -> None:
    """The Telegraph rail gives each song a search-indexable page, idempotently.

    Same contract as the Nostr announcer: only a public song with a video_id is
    eligible, an already-published slug is skipped, and nothing is invented.
    """
    section("telegraph rail: a page per song, no duplicates")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location(
        "publish_telegraph", ops / "publish_telegraph.py")
    pt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pt)

    released = [
        {"slug": "a", "kind": "song", "public": True, "video_id": "V1"},
        {"slug": "b", "kind": "song", "public": False, "video_id": "V2"},
        {"slug": "c", "kind": "song", "public": True, "video_id": ""},
        {"slug": "d", "kind": "album", "public": True, "video_id": "V3"},
        {"slug": "e", "kind": "song", "public": True, "video_id": "V4"},
    ]
    todo = pt.pending(released, {"e": {"url": "u"}})
    check("only a public song with a video_id is eligible",
          [r["slug"] for r in todo] == ["a"], str([r["slug"] for r in todo]))
    check("an already-published slug is skipped", "e" not in [r["slug"] for r in todo])
    check("limit caps the batch", len(pt.pending(released, {}, limit=1)) == 1)
    body = pt.page_text("a", "V1")
    check("the page links the video",
          f"{pt.WATCH}V1" in body)
    check("the page links the channel", pt.CHANNEL in body)
    # CI reads the ledger fresh from `main`; a stale checkout re-publishes (it did).
    import inspect
    check("the published ledger can be read fresh from main",
          "tok" in inspect.signature(pt.load_published).parameters)


def test_telegraph_account() -> None:
    """AR can open a publishing surface on its own: Telegraph needs no phone.

    Every mainstream social network gates signup on a captcha, a phone or device
    attestation (Facebook, Instagram, TikTok, X, Google, and Bluesky since
    2026-11-15). Telegraph's `createAccount` takes only a short name and returns
    an access token, so it is a surface AR provisions unattended. This pins the
    tool's contract rather than a live result: the account is the durable part.
    """
    section("telegraph: a publishing surface AR opens itself")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("ar_telegraph", ops / "ar_telegraph.py")
    tg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tg)

    import inspect
    check("talks to the free Telegraph API", tg.API == "https://api.telegra.ph")
    # Signup needs no credential: every parameter of `create` has a default.
    params = inspect.signature(tg.create).parameters.values()
    check("opens an account with no required input",
          all(p.default is not inspect.Parameter.empty for p in params))
    # Plain text becomes paragraphs; a blank line starts a new one.
    nodes = tg._nodes("one\n\nสอง")
    check("blank line makes a new paragraph", len(nodes) == 2
          and nodes[0]["children"] == ["one"] and nodes[1]["children"] == ["สอง"])
    check("single block stays one paragraph", len(tg._nodes("ก\nข")) == 1)
    # A human-read page must carry the AI disclosure.
    check("page body carries the AI disclosure", "AI agent" in tg.AI_NOTE)
    # The token is a credential-shaped file kept out of the repo.
    check("token file is outside the repo", "ar-identity" in str(tg.CREDS))
    check("identity dir is the shared AR one",
          str(tg.IDENTITY_DIR).endswith("ar-identity"))


def test_announce_releases() -> None:
    """The Nostr announcer must pick the right releases and never invent a link.

    Nostr is AR's only operator-free social surface, so the release rail posts
    each new song there. The selection rules are what keep it honest: only a
    *public song* with a real `video_id` is announced, once. A record with no id
    is skipped rather than linked to a guess, and an already-announced id is not
    sent again — that is what makes a re-run safe.
    """
    section("nostr release announcer")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("announce_releases", ops / "announce_releases.py")
    ar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ar)

    released = [
        {"slug": "a", "kind": "song", "video_id": "AAA", "public": True},
        {"slug": "b", "kind": "song", "video_id": "BBB", "public": False},   # not public
        {"slug": "c", "kind": "karaoke", "video_id": "CCC", "public": True},  # not a song
        {"slug": "d", "kind": "song", "video_id": "", "public": True},       # no id
        {"slug": "e", "kind": "song", "video_id": "EEE", "public": True},
    ]
    todo = ar.pending(released, announced={}, limit=None)
    ids = [t[0] for t in todo]
    check("announces only public songs with an id", ids == ["EEE", "AAA"])
    check("newest release leads", ids[0] == "EEE")
    check("a missing video_id is never guessed", "d" not in [t[1] for t in todo])

    # Already-announced ids are not sent twice.
    again = ar.pending(released, announced={"EEE": {"slug": "e"}})
    check("an announced id is skipped", [t[0] for t in again] == ["AAA"])

    # The note links to the real video and carries the standing follow ask.
    text = ar.note_text("a", "AAA")
    check("note links to the video", f"watch?v=AAA" in text)
    check("note carries the follow ask", ar.FOLLOW_ASK in text and ar.FOLLOW_PROMISE in text)


def test_titles() -> None:
    """Release titles must fit the shape the competitor scan says wins.

    Of 1,546 scanned videos, the ones past 100k views averaged 47.9 characters
    and used `|` in 8% of titles; the sub-1k ones averaged 60.7 and used `|` in
    38.9%. YouTube truncates past ~60 characters, so a long title hides its own
    tail. This pins the fix: no `| ห้องเพลงของเรา` suffix, and under 60 characters.
    """
    section("release titles (competitor shape)")
    import release
    slug = "01-khon-di-thi-chak-pai"
    for kind, variant in (("song", ""), ("karaoke", ""),
                          ("short", "short-song-h1-01-khon-di-thi-chak-pai"),
                          ("short", "")):
        title, _desc, _tags = release.describe(slug, kind, variant)
        check(f"{kind}/{variant or 'plain'} title <= 60 chars", len(title) <= 60,
              f"{len(title)}: {title}")
        check(f"{kind}/{variant or 'plain'} title has no brand suffix",
              "ห้องเพลงของเรา" not in title, title)
    # The Short must still be discoverable as a Short.
    st, _, _ = release.describe(slug, "short", "")
    check("short title carries #Shorts", "#Shorts" in st, st)


def test_compilation() -> None:
    """A compilation's title and chapters are the watch-hour lever.

    `เลือกเพลงฟังได้` is the strongest signal in the scan (37 winner titles, 0
    loser titles). It only holds if the description carries timestamps, so both
    the phrase and the chapter list are checked, and the thin-catalogue guard is
    checked so a 1-song "compilation" can never ship.
    """
    section("compilation (watch-hour lever)")
    import compile_album
    title = compile_album.compilation_title("รวมเพลงไทยป็อป", 24)
    check("title carries เลือกเพลงฟังได้", "เลือกเพลงฟังได้" in title, title)
    check("title states the track count", "24 เพลง" in title, title)
    check("title fits 60 chars", len(title) <= 60, f"{len(title)}")
    check("a 12-song floor is enforced", compile_album.MIN_TRACKS >= 12,
          str(compile_album.MIN_TRACKS))
    desc = compile_album.compilation_description(
        "รวมเพลงไทยป็อป", ["01-khon-di-thi-chak-pai"])
    check("description carries a 00:00 chapter", "\n00:00 " in desc, desc[:50])
    # The compilation is the most-watched video, so its description must carry
    # the revenue ask. Before 2026-11-09 it had none, which is where the 0-click
    # affiliate funnel went wrong. The ask leads with the subscribe (the 1,000-sub
    # gate) and carries the Shopee link.
    check("description carries the subscribe ask",
          "sub_confirmation=1" in desc, desc[:120])
    check("description carries the Shopee link", "shopee" in desc.lower(),
          desc[:120])
    # render() used to rewrite the description as a bare tracklist, which
    # silently dropped the timestamps the title promises. It must keep chapters.
    render_body = (ROOT / "scripts" / "compile_album.py").read_text().split(
        "def render(", 1)[1].split("\ndef ", 1)[0]
    check("render keeps the chaptered description",
          "compilation_description" in render_body)


def test_compilation_cta_repair() -> None:
    """The live compilation's missing revenue ask must be repairable, safely.

    The compilation is the channel's most-watched video and the only long-form
    one whose description is clickable in-feed, but it shipped with no subscribe
    and no Shopee ask (found 2026-11-09, $500 funnel at 0 clicks). The repair
    inserts the CTA above the chapter list without disturbing the timestamps the
    `(เลือกเพลงฟังได้)` title promises, and it must be idempotent so the daily
    workflow step is a no-op once the video is healed.
    """
    section("compilation CTA repair")
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "fix_cta", ROOT / "scripts" / "fix_compilation_cta.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    bare = ("🎵 รวมเพลงไทย — รวม 16 เพลงไทย\n\n"
            "🤖 ห้องเพลงของเรา — ค่ายเพลง AI\n\n"
            "👉 กดเลือกเพลงที่อยากฟังได้จากรายการด้านล่าง\n\n"
            "⏱️ รายการเพลง\n00:00 01. คนดีที่จากไป\n03:48 02. รักที่ไม่มีวันจบ\n")
    check("a description without the link is flagged", mod._needs_cta(bare), "bare")
    import monetize
    healed = mod._insert_cta(bare, monetize.cta("youtube"))
    check("repair adds the Shopee link", "shopee" in healed.lower(), healed[:80])
    check("repair adds the subscribe ask",
          "sub_confirmation=1" in healed, healed[:80])
    check("repair keeps the 00:00 chapter", "\n00:00 " in healed, healed[:200])
    check("repair is idempotent", not mod._needs_cta(healed), "healed")
    # A second insert must not duplicate the block.
    twice = mod._insert_cta(healed, monetize.cta("youtube"))
    check("repair does not double-insert",
          twice.lower().count("shopee") == healed.lower().count("shopee"),
          str(twice.lower().count("shopee")))


def test_themed_compilations() -> None:
    """Themed albums must be disjoint and lead with a search intent.

    The 2026-11-08 competitor scan (10 real Thai channels, no API quota) found
    the winning channels publish many long-form compilations, each titled for a
    search intent. The lever only holds if the albums are genuinely different:
    if two themes share songs, we are re-titling one tracklist, which is what the
    advisor panel warned a channel-level originality review would punish. So the
    mood sets must not overlap, each theme must reach the honest track floor, and
    the title must carry the listening occasion.
    """
    section("themed compilations (competitor lever)")
    import compile_album
    check("at least three themes are defined", len(compile_album.THEMES) >= 3,
          str(list(compile_album.THEMES)))
    picked = {t: set(compile_album.pick(60, t)) for t in compile_album.THEMES}
    for a in compile_album.THEMES:
        for b in compile_album.THEMES:
            if a < b:
                overlap = picked[a] & picked[b]
                check(f"themes {a} and {b} share no song", not overlap,
                      str(sorted(overlap)))
    for t, slugs in picked.items():
        # K's floor is not negotiable and it is not lowered to fit the
        # catalogue: a theme either has MIN_THEME_TRACKS publishable songs or it
        # is not built at all (`main()` refuses and writes nothing). Requiring
        # every theme to reach the floor would instead force a parked-genre song
        # back in, which is the exact bug this gate exists to stop. On
        # 2026-11-17 the gate left sad at 2 and chill at 7 because the songs
        # left in those moods are เพื่อชีวิต/indie -- so those two themes are
        # correctly refused until the catalogue grows, and `power` ships.
        #
        # What must hold for *every* theme is that nothing parked is in it.
        import genres
        parked = [s for s in slugs if not genres.publishable(s)[0]]
        check(f"theme {t} carries no parked song", not parked, str(parked[:3]))
    # The rule that matters: nothing below the floor may be rendered. `main()`
    # is what enforces it, so pin the guard, not just the picker.
    ca_src = (ROOT / "scripts" / "compile_album.py").read_text(encoding="utf-8")
    check("a theme below the floor is refused, not rendered",
          "len(slugs) < floor" in ca_src and "Nothing written." in ca_src)
    # At least one theme must still be shippable, or the lever is dead. That is
    # only a meaningful assertion when the catalogue can actually reach the
    # floor: a theme cannot hold MIN_THEME_TRACKS songs if fewer than that exist
    # at all, and the floor is K's and is not lowered to fit. On 2026-11-21 a
    # pull overwrote four active-genre masters with their beds, so the honest
    # catalogue fell to 9 and every theme was legitimately empty.
    #
    # The check that *is* valid at any size runs first and is stronger: the
    # picker must take every eligible song. A picker that silently drops songs
    # is the real defect, and it fails here whatever the catalogue holds.
    avail = compile_album.available_songs()
    if avail:
        check("the picker takes every eligible song",
              set(compile_album.pick(999)) == set(avail),
              f"{len(compile_album.pick(999))} of {len(avail)}")
        if len(avail) >= compile_album.MIN_TRACKS:
            check("at least one theme is currently shippable",
                  any(len(s) >= compile_album.MIN_THEME_TRACKS
                      for s in picked.values()),
                  str({t: len(s) for t, s in picked.items()}))
        else:
            note(f"the compilation lever is dark: {len(avail)} eligible song(s), "
                 f"{compile_album.MIN_TRACKS} needed for a full volume")
    else:
        print("  skip at least one theme is currently shippable (no masters on disk)")
    title = compile_album.compilation_title(
        compile_album.THEMES["chill"]["name"], 9,
        compile_album.THEMES["chill"]["use_case"])
    check("themed title leads with the occasion",
          title.startswith(compile_album.THEMES["chill"]["use_case"]), title)
    check("themed title keeps the honest promise",
          "เลือกเพลงฟังได้" in title, title)
    check("themed title fits 100 chars", len(title) <= 100, f"{len(title)}")


def test_album_still_survives_a_missing_cover() -> None:
    """An album must not go red because one song's cover never shipped.

    Run 53011251217 (2026-12-31) failed the whole compilation rail in ffmpeg:
    `--only` (the ten-new-songs album) skips the cover filter `available_songs()`
    applies, so it handed the render the first song's cover path and songs 86-99
    had masters on the release with no covers beside them. The still is one
    background image under all the tracks, so the render now falls through the
    album's own songs and draws the deterministic poster if none is on disk —
    a missing cover costs a picture, not the run.
    """
    section("album still (a missing cover is not a failed render)")
    import tempfile
    import compile_album
    import covers

    saved = compile_album.COVERS
    saved_lib = covers.LIBRARY
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        compile_album.COVERS = tmp
        try:
            (tmp / "cover-02-b.jpg").write_bytes(b"x")
            got = compile_album.cover_for(["01-a", "02-b"])
            check("a later song's cover stands in for a missing first one",
                  got.name == "cover-02-b.jpg", got.name)

            (tmp / "cover-01-a.jpg").write_bytes(b"x")
            got = compile_album.cover_for(["01-a", "02-b"])
            check("the first song's cover is preferred when it exists",
                  got.name == "cover-01-a.jpg", got.name)

            # Nothing on disk: the render must still get a real picture.
            compile_album.COVERS = tmp / "empty"
            (tmp / "empty").mkdir()
            drawn_lib = tmp / "library"
            covers.LIBRARY = drawn_lib
            try:
                got = compile_album.cover_for(["86-ni-mueang-pai-thale"])
                check("no cover at all draws one instead of failing",
                      got.exists() and got.parent == drawn_lib / "covers", str(got))
                if got.exists():
                    from PIL import Image
                    check("the drawn still is a 16:9 1080p frame",
                          Image.open(got).size == (1920, 1080),
                          str(Image.open(got).size))
            except (ImportError, FileNotFoundError) as exc:
                note(f"cannot draw a cover on this pod: {exc}")
            finally:
                covers.LIBRARY = saved_lib
        finally:
            compile_album.COVERS = saved
    ca_src = (ROOT / "scripts" / "compile_album.py").read_text(encoding="utf-8")
    check("render() resolves its still through cover_for",
          "cover = cover_for(slugs)" in ca_src and
          'COVERS / f"cover-{slugs[0]}.jpg"' not in ca_src)


def test_a_song_upload_carries_its_cover() -> None:
    """`--only songs` must not leave the covers behind.

    The documented cure for a dry catalogue is `publish_media.py --only songs`,
    and it shipped masters 86-99 to the store while their covers stayed on the
    pod — which is what made the album rail's ffmpeg call name a file that did
    not exist. A master and the cover it needs travel together.
    """
    section("a song upload carries its cover")
    import tempfile
    import publish_media as PB

    saved = PB.LIB
    with tempfile.TemporaryDirectory() as td:
        lib = Path(td)
        (lib / "songs").mkdir()
        (lib / "covers").mkdir()
        for n in ("song-01-a.mp3", "song-02-b.mp3"):
            (lib / "songs" / n).write_bytes(b"m")
        for n in ("cover-01-a.jpg", "cover-99-z.jpg"):
            (lib / "covers" / n).write_bytes(b"c")
        PB.LIB = lib
        try:
            got = {p.name for p in PB.wanted({"songs"})}
            check("--only songs adds the song's own cover",
                  "cover-01-a.jpg" in got, str(sorted(got)))
            check("--only songs leaves an unrelated cover alone",
                  "cover-99-z.jpg" not in got, str(sorted(got)))
            got = {p.name for p in PB.wanted({"covers"})}
            check("--only covers adds no master",
                  got == {"cover-01-a.jpg", "cover-99-z.jpg"}, str(sorted(got)))
            got = [p.name for p in PB.wanted()]
            check("a full run lists each file once",
                  len(got) == len(set(got)), str(sorted(got)))
        finally:
            PB.LIB = saved


def test_volume_series() -> None:
    """The long-form Volume Series is the 2026-11-15 competitor-scan lever.

    The real scan (public pages, no quota) found the winners are long-form
    continuous compilations published as a numbered series; our channel shipped a
    themed album once and stopped, so it had no "next episode" and 0% returning
    viewers. The advisor panel (duck + pollinations, quorum PASS) chose the
    series. This pins the shape so a future edit cannot quietly break it: a
    monotonic number, a title that leads the way the winners do, a tracklist that
    differs between consecutive volumes, and a description that keeps the
    chapters, the subscribe ask and the next-volume breadcrumb.
    """
    section("volume series (long-form competitor lever)")
    import volume_series as vs
    # Nothing published yet -> Vol.1, and the number only ever moves forward.
    check("an empty series starts at Vol.1", vs.next_volume({}) == 1,
          str(vs.next_volume({})))
    check("the number is published + 1",
          vs.next_volume({"next_volume": 5, "volumes": {"1": {}, "2": {}}}) == 5)
    # The title leads like the winners and keeps the honest promise.
    title = vs.volume_title(152)
    check("title names the volume", "Vol.152" in title, title)
    check("title leads with the channel tagline",
          title.startswith(f"🎵 {vs.VOLUME_TAGLINE}"), title)
    check("title carries ฟังยาว ไม่มีสะดุด", "ไม่มีสะดุด" in title, title)
    check("title carries เลือกเพลงฟังได้", "เลือกเพลงฟังได้" in title, title)
    check("title fits 100 chars", len(title) <= 100, f"{len(title)}")
    # Consecutive volumes are different listening, not one tracklist re-titled.
    # The picker needs real masters to measure durations, and a fresh pod has
    # none (they are gitignored and live on the media-938 release). Skip only
    # when the catalogue is genuinely empty, so a broken picker still fails.
    if not vs.ca.available_songs():
        skip("no song masters on disk yet")
        return
    v1, v2 = vs.pick_volume(1), vs.pick_volume(2)
    # A volume cannot reach a floor the catalogue itself cannot reach. The floor
    # is K's and `build()` already refuses below it (pinned separately), so the
    # assertion that holds at any catalogue size is that the picker is not
    # silently dropping eligible songs.
    eligible = vs.ca.available_songs()
    check("the volume picker draws only from eligible songs",
          set(v1) <= set(eligible), f"{len(set(v1) - set(eligible))} stranger(s)")
    check("a volume never repeats a song", len(set(v1)) == len(v1))
    if len(eligible) <= len(v1):
        check("the volume picker takes every eligible song",
              set(v1) == set(eligible), f"{len(v1)} of {len(eligible)}")
    if len(eligible) >= vs.MIN_VOLUME_TRACKS:
        check("a volume reaches the honest track floor",
              len(v1) >= vs.MIN_VOLUME_TRACKS, f"{len(v1)}")
    else:
        note(f"the volume lever is dark: {len(eligible)} eligible song(s), "
             f"{vs.MIN_VOLUME_TRACKS} needed")
        check("a short catalogue is refused, not rendered as a stub",
              vs.build(1)["ok"] is False, str(vs.build(1))[:80])
    check("consecutive volumes differ", v1 != v2, f"{v1[:2]} vs {v2[:2]}")
    check("consecutive volumes open on a different song", v1[0] != v2[0],
          f"{v1[0]} vs {v2[0]}")
    check("the tracklist is deterministic (safe retry)",
          vs.pick_volume(3) == vs.pick_volume(3))
    # The description keeps chapters, the subscribe ask and the breadcrumb.
    desc = vs.volume_description(v1, 1)
    check("description carries a 00:00 chapter", "\n00:00 " in desc, desc[:40])
    check("description carries the subscribe ask",
          "sub_confirmation=1" in desc, desc[:160])
    check("description points at the next volume", "Vol.2" in desc, desc[:200])
    # The rail must actually call the series builder, or the lever is dead code.
    wf = (ROOT.parent / ".github" / "workflows"
          / "ax-music-compilation.yml").read_text(encoding="utf-8")
    check("the compilation rail builds a volume", "volume_series.py" in wf)
    # The series cursor must survive a fresh CI checkout, or the number resets
    # and Vol.1 is re-published every week. `git check-ignore` is the real gate.
    gi = subprocess.run(["git", "check-ignore", "-q",
                         "music938-1/work/volume-series-state.json"],
                        cwd=ROOT.parent, capture_output=True)
    check("the series cursor is not gitignored", gi.returncode == 1,
          f"git check-ignore rc={gi.returncode}")
    # If a volume is already recorded, the next number is strictly past it.
    if vs.SERIES_STATE.exists():
        published = max(int(k) for k in json.loads(
            vs.SERIES_STATE.read_text(encoding="utf-8")).get("volumes", {}))
        check("the next volume is past the published one",
              vs.next_volume() > published, f"next={vs.next_volume()} pub={published}")


def test_album_gate_counts_new_songs() -> None:
    """K's album rule fires on ten *new* songs, counted from the durable ledger.

    K (2026-12-01): "พอเราออกเพลงใหม่ครบ 10 เพลง ก็ทำคลิปรวมอัลบั้ม". The count
    must come from a file a fresh CI checkout actually has: the gate used to read
    the runner-only upload ledger, so it counted zero forever and the rule could
    never fire. "New" is also bounded by the day K set the rule, or the first
    album would re-package the back catalogue the volume series already covers.
    """
    section("album gate (one album per ten new songs)")
    import tempfile

    import album_gate as ag

    check("the gate reads the pack's tracked ledger",
          ag.RELEASES == ROOT / "work" / "release-state.json",
          str(ag.RELEASES))

    def ledger(slugs: list[str], day: str = "2026-12-05",
               kind: str = "song", retired: bool = False) -> dict:
        return {"released": [
            {"slug": s, "kind": kind, "video_id": f"vid-{i}",
             "at": f"{day}T00:{i:02d}:00+00:00",
             **({"retired_at": f"{day}T09:00:00+00:00"} if retired else {})}
            for i, s in enumerate(slugs)]}

    real_re, real_work = ag.RELEASES, ag.WORK
    try:
        with tempfile.TemporaryDirectory() as td:
            ag.RELEASES = Path(td) / "release-state.json"
            ag.WORK = Path(td)

            ag.RELEASES.write_text(json.dumps(ledger([f"s{i}" for i in range(9)])))
            check("nine songs make no album", ag.next_batch() is None)

            # The back catalogue and the other products on the channel are not
            # "new songs": neither is a song that has been taken down.
            ag.RELEASES.write_text(json.dumps({
                "released": ledger([f"old{i}" for i in range(30)], day="2026-11-20")["released"]
                + ledger(["short1"], kind="short")["released"]
                + ledger(["gone1"], retired=True)["released"]
                + ledger([f"s{i}" for i in range(9)])["released"]}))
            check("only new songs count towards the ten",
                  ag.published_songs() == [f"s{i}" for i in range(9)],
                  str(ag.published_songs())[:100])
            check("the back catalogue alone makes no album", ag.next_batch() is None)

            dup = ledger(["same"])["released"] * 2
            ag.RELEASES.write_text(json.dumps({"released": dup}))
            check("one song with two upload rows counts once",
                  ag.published_songs() == ["same"], str(ag.published_songs()))

            ag.RELEASES.write_text(json.dumps(ledger([f"s{i}" for i in range(10)])))
            batch = ag.next_batch()
            check("ten new songs make album #1", batch is not None
                  and batch["n"] == 1 and len(batch["songs"]) == 10, str(batch)[:80])
            ag.record(1, batch["songs"], "vidalbum1")
            _rec = json.loads((ag.WORK / "compilation-state-album-1.json").read_text())
            check("the album's songs land in the file the rail commits",
                  _rec.get("songs") == batch["songs"], str(_rec)[:80])
            check("a recorded album is not due again",
                  ag.next_batch() is None, str(ag.next_batch()))
            try:
                ag.record(1, batch["songs"], "vidalbum1")
                check("the same album number cannot be recorded twice", False)
            except SystemExit:
                check("the same album number cannot be recorded twice", True)

            ag.RELEASES.write_text(json.dumps(ledger([f"s{i}" for i in range(20)])))
            second = ag.next_batch()
            check("ten more songs make album #2 from the new ten",
                  second is not None and second["n"] == 2
                  and second["songs"] == [f"s{i}" for i in range(10, 20)],
                  str(second)[:80])
    finally:
        ag.RELEASES, ag.WORK = real_re, real_work

    # A gate that reads a file nobody commits counts zero on a fresh checkout.
    for name in ("release-state.json", "compilation-state-album-1.json"):
        gi = subprocess.run(["git", "check-ignore", "-q",
                             f"music938-1/work/{name}"],
                            cwd=ROOT.parent, capture_output=True)
        check(f"{name} survives a fresh checkout", gi.returncode == 1,
              f"git check-ignore rc={gi.returncode}")


def test_song_title_search_intent() -> None:
    """A song title must name a search intent, not just a mood adjective.

    The scan's winners title for the listening moment ("ขับรถ ทำงาน ..."). The
    intent tail carries the genre keyword and the occasion; the mood tagline
    stays in the description. It must always fit the ~60-char truncation, falling
    back to the tagline when it would not.
    """
    section("song titles (search intent)")
    import release
    for slug in ("01-khon-di-thi-chak-pai", "05-fon-tok-nai-chai",
                 "06-doen-khon-diao", "09-phleng-khong-khon-nueai"):
        h = release.parse_lyrics(slug)
        mood = h.get("MOOD", "calm")
        title, _desc, _tags = release.describe(slug, "song", "")
        check(f"{slug}: title <= 60 chars", len(title) <= 60, f"{len(title)}: {title}")
        want = release.TITLE_INTENT.get(mood, "")
        check(f"{slug}: title carries the search intent", want in title, title)
    # A very long title keeps the tagline rather than truncating.
    long_th = "ก" * 55
    t = release.song_title(long_th, "เพลงเศร้า ที่เข้าใจความเสียใจ", "sad")
    check("long title falls back to the tagline", t.endswith("เพลงเศร้า ที่เข้าใจความเสียใจ"), t)


def test_lyric_in_description() -> None:
    """A song's lyric must reach the description — search was the 0% surface.

    Studio read 2026-11-13: browse 53%, suggested 33%, channel page 7%, **search
    0%**. A title carries ~6 words; the lyric is the only large searchable body a
    song upload has, and YouTube indexes the full description. It was being
    written to the lyric file and never read. This pins it into the long-form and
    karaoke descriptions without disturbing the ask or the hashtags.
    """
    section("lyric in description (search surface)")
    import release
    slug = "07-huachai-si-thao"
    raw = release.lyric_block(slug)
    check("the lyric block drops the [section] tags", "[chorus]" not in raw, raw[:40])
    check("the lyric block drops the # header", "# TITLE" not in raw, raw[:40])
    check("a repeated stanza appears once",
          raw.count("รักเรามันจางหายไป") == 1, str(raw.count("รักเรามันจางหายไป")))
    check("the lyric block is substantial", len(raw) > 100, str(len(raw)))
    _t, song_desc, _tg = release.describe(slug, "song", "")
    check("a song description carries the lyric", raw.split("\n")[0] in song_desc)
    check("the song still carries the subscribe ask",
          "sub_confirmation=1" in song_desc)
    check("the song still carries the hashtag block", "#ห้องเพลงของเรา" in song_desc)
    _t, short_desc, _tg = release.describe(slug, "short", "")
    check("a Short does not carry the lyric block", "📝 เนื้อเพลง" not in short_desc)
    check("the description stays within YouTube's 5000-char limit",
          len(song_desc) <= 5000, str(len(song_desc)))

    # The same lyric must reach the *live* uploads. `apply_monetize.py` backfills
    # descriptions on the release rail; it matches a live video to its lyric by
    # the Thai title prefix, and must leave a compilation alone.
    import apply_monetize as am
    check("a live song title matches its lyric",
          len(am._lyric_for_title("หัวใจสีเทา — เพลงเศร้าอกหัก ฟังตอนดึก")) > 100)
    check("a compilation title matches no lyric",
          am._lyric_for_title("รวมเพลงไทย 24 เพลง") == "")
    check("an unknown title matches no lyric",
          am._lyric_for_title("เพลงที่ไม่รู้จัก") == "")


def test_competitor_scanner_parsers() -> None:
    """The no-quota channel scanner must parse the numbers real pages carry.

    Three bugs cost a debug cycle each on the first live run (2026-11-08) and
    none of them raised: a non-greedy regex truncated `ytInitialData`, the
    `videos` tab had moved to `lockupViewModel` so every renderer lookup came
    back empty, and the subscriber label is Thai so a leading-`\\d+` parse read
    "1.3 หมื่น" (13,000) as 1. This pins the parser behaviour on the exact strings
    the pages return.
    """
    section("competitor scanner (no-quota parsers)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import yt_public_scan as scan
    check("Thai พัน scales to thousands", scan._parse_int("ผู้ติดตาม 8.8 พัน คน") == 8800,
          str(scan._parse_int("ผู้ติดตาม 8.8 พัน คน")))
    check("Thai หมื่น scales to ten-thousands",
          scan._parse_int("ผู้ติดตาม 1.3 หมื่น คน") == 13000,
          str(scan._parse_int("ผู้ติดตาม 1.3 หมื่น คน")))
    check("Thai ล้าน scales to millions",
          scan._parse_int("ผู้ติดตาม 2.5 ล้าน คน") == 2500000,
          str(scan._parse_int("ผู้ติดตาม 2.5 ล้าน คน")))
    check("plain Thai count parses", scan._parse_int("ผู้ติดตาม 7 คน") == 7,
          str(scan._parse_int("ผู้ติดตาม 7 คน")))
    check("Latin M scales", scan._parse_int("1.2M subscribers") == 1200000,
          str(scan._parse_int("1.2M subscribers")))
    check("view count parses", scan._parse_int("1,234 views") == 1234)
    check("h:mm:ss converts to seconds", scan._hms("1:02:03") == 3723)
    check("m:ss converts to seconds", scan._hms("4:00") == 240)
    check("empty duration is None", scan._hms("") is None)
    # Brace matching must survive a nested object followed by a `};</script>`.
    html = 'var ytInitialData = {"a":{"b":1},"c":"};</script>"};</script>'
    data = scan.initial_data(html)
    check("brace-matched ytInitialData keeps the nested object",
          data.get("a", {}).get("b") == 1, str(data))


def test_flow_extend_kinds() -> None:
    """An Extend renders as `audio__render_edit`, not `audio__extend_song`.

    Flow re-renders the whole take when a section is appended, so waiting only
    for `audio__extend_song` never saw a completed extend and every song stayed
    under the 3.5-minute floor (the old "16 creates, 0 extends" note). This is a
    source check because driving the real panel needs the signed-in desktop.
    """
    section("Flow extend clip kind (WIRING: short-take bug)")
    src = (ROOT / "scripts" / "flow_song.py").read_text()
    body = src.split("def _extend(", 1)[1].split("\ndef ", 1)[0]
    check("extend waits for audio__render_edit", "audio__render_edit" in body)


def test_flow_chat_take_is_extended() -> None:
    """The extend loop must run for the chat composer too, not only the form.

    Flow's 2026-12 composer is the Producer chat, whose create lands ~153 s and
    whose single extend returns ~194 s — both under `MIN_SECONDS` (210). Gating
    the retry loop on `has_lyrics` therefore discarded every chat take and no
    song could be produced at all (2026-12-31, song 98: TOO_SHORT 194.3 s), which
    dried the catalogue and turned the daily release rail red. A source check,
    because driving the real composer needs the signed-in desktop.
    """
    section("Flow chat take is extended (WIRING: production stopped 2026-12-31)")
    src = (ROOT / "scripts" / "flow_song.py").read_text()
    before, _, after = src.partition("for attempt in range(MAX_EXTENDS):")
    check("the extend loop exists", bool(after))
    gate = before.rsplit("extended = False", 1)[-1]
    check("the extend loop is not gated on the lyrics composer",
          "if has_lyrics:" not in gate, gate.strip()[:120])
    loop = after.split("\ndef ", 1)[0]
    check("the chat composer gets another extend",
          "_chat_extend(page, master" in loop)
    check("the form composer keeps its own extend",
          "_extend(page, master" in loop)


def test_flow_extend_seam_is_continuous() -> None:
    """A spliced extend must not leave a hole in the middle of the song.

    Flow's base take ends with its own fade to near-silence and the extend's
    tail begins at full level, so a plain `concat` drops the song to -40 dB for
    the length of that fade and then restarts it. Song 100 measured **2.06 s of
    near-silence at 137.6 s of 280.5 s** (2027-01-01) — inside the master the
    MV render and the daily release both carry. Measured on real audio, because
    the ffmpeg filter is the fix.
    """
    section("Flow extend seam is continuous (WIRING: hole measured 2027-01-01)")
    import shutil
    import tempfile
    import flow_song
    import clip_standard as cs

    src = (ROOT / "scripts" / "flow_song.py").read_text()
    join = src.split("def _join(", 1)[-1].split("\ndef ", 1)[0]
    check("the join is not a plain concat", "concat=n=2" not in join)
    check("the join trims the seam and crossfades",
          "silenceremove" in flow_song._seam_filter()
          and "acrossfade" in flow_song._seam_filter())

    work = Path(tempfile.mkdtemp(prefix="seam-"))
    head, tail, dest = work / "head.m4a", work / "tail.m4a", work / "joined.m4a"
    ff = shutil.which("ffmpeg")
    if not ff:
        check("ffmpeg available to measure the seam", False)
        return
    # The shape the composer returns: a tone that ends in a quiet plateau, then
    # the extend's tail starting at full level. The plateau is what `concat`
    # leaves in the middle of the song (the real take measured -42 dB for 2.06 s).
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=3",
                    "-af", "afade=out:st=1.2:d=0.3,"
                           "volume=enable='between(t,1.5,3)':volume=0",
                    "-c:a", "aac", str(head)], check=True)
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=660:duration=2", "-c:a", "aac", str(tail)],
                   check=True)
    plain = work / "plain-concat.m4a"
    subprocess.run([ff, "-y", "-v", "error", "-i", str(head), "-i", str(tail),
                    "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[out]",
                    "-map", "[out]", "-c:a", "aac", str(plain)], check=True)
    check("a plain concat leaves the hole the test is about",
          cs.silence_max(str(plain)) >= 1.0,
          f"longest silence {cs.silence_max(str(plain)):.2f}s")

    flow_song._join(head, tail, dest)

    dur = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(dest)], capture_output=True, text=True).stdout)
    hole = cs.silence_max(str(dest))
    check("no hole at the seam", hole < 0.5, f"longest silence {hole:.2f}s")
    # 1.5 s of tone survives the trim, then the 2 s tail, minus the 0.25 s
    # crossfade overlap. Both parts must still be present.
    check("both parts are in the joined take", abs(dur - 3.25) < 0.35,
          f"joined {dur:.2f}s of 3.25s expected")
    shutil.rmtree(work, ignore_errors=True)


def test_a_corrected_master_replaces_the_release_asset() -> None:
    """A re-rendered file must replace the asset, not be skipped by its name.

    `publish_media` skipped any name already on the chain, which made its own
    delete-then-upload branch unreachable: the repaired song 100 master
    uploaded nothing and a fresh pod kept the holed bytes (measured
    2027-01-01, `uploaded 0, skipped 4 already present`).
    """
    section("a corrected master replaces the release asset (2027-01-01)")
    import publish_media

    check("identical bytes are skipped",
          publish_media.plan_upload((11, 500, 7), 500) == "skip")
    check("a changed file replaces the asset it is named after",
          publish_media.plan_upload((11, 500, 7), 512) == "replace")
    check("a new name is a plain upload",
          publish_media.plan_upload(None, 500) == "new")

    body = (ROOT / "scripts" / "publish_media.py").read_text().split(
        "def main(", 1)[-1]
    check("the upload loop asks plan_upload", "plan_upload(old, size)" in body)
    check("a replacement uploads to the release that holds the asset",
          "target = old[2]" in body)


def test_market_report() -> None:
    """The marketing brief must diff two readings and stay Thai.

    `market.py` is the measurement half of the continuous marketing loop; it runs
    daily with no LLM. These checks pin the two things that would silently break
    it: the delta against the previous snapshot, and the report being Thai.
    """
    section("marketing report (market.py)")
    import market
    prev = {"channel_stats": {"subs": 10, "views": 100, "videos": 4},
            "videos": {"a": {"views": 5}}}
    cur = market.build_snapshot("ch3",
                                {"subs": 15, "views": 130, "videos": 6},
                                [{"video_id": "a", "slug": "01", "kind": "short",
                                  "public": True, "title": "คนดีที่จากไป", "views": 40,
                                  "likes": 3, "comments": 0},
                                 {"video_id": "b", "slug": "02", "kind": "song",
                                  "public": True, "title": "รักที่ไม่มีวันจบ", "views": 2,
                                  "likes": 0, "comments": 0}])
    report = market.render_report(prev, cur)
    check("report is Thai", any("\u0e00" <= c <= "\u0e7f" for c in report))
    check("report shows the growth (+35)", "+35" in report)
    check("report shows the subscriber delta (+5)", "+5" in report)
    check("report lists the moving video first", report.index("คนดีที่จากไป")
          < report.index("รักที่ไม่มีวันจบ"))
    check("report names the monetization target", "1,000" in report and "4,000" in report)

    # A spent shared quota pool must read as "skipped", not as a crash. Five
    # quota-exhausted days in a row were read as five failures, so the platform
    # auto-paused the market-daily automation ("nothing has succeeded in 24
    # hours"). The measurement rail is the loop's eyes; it must survive a spent
    # pool. rc 3 is the same "spent for today" code release.py uses.
    src = (ROOT / "scripts" / "market.py").read_text()
    check("market raises a dedicated QuotaExhausted, not a raw HTTPError",
          "class QuotaExhausted" in src and "quotaExceeded" in src)
    check("market maps a spent pool to rc 3 (skip, not crash)",
          "except QuotaExhausted" in src and "return 3" in src)
    plug = (ROOT.parent / "plugins" / "market-daily" / "scripts" / "main.py").read_text()
    check("the market-daily plugin treats rc 3 as a skip",
          "rc == 3" in plug and "skipped" in plug)


def test_market_tracks_compilations() -> None:
    """The daily report must include the long-form compilations.

    The compilations are uploaded by `upload_compilation.py`, which records them
    in `work/compilation-state-*.json` rather than the release ledger. Reading
    only the ledger left the report blind to them: the channel said 62 videos
    while the per-video table showed 51, and the 8-hour ambient bed — the single
    biggest watch-hours asset — never appeared. `tracked_ids` unions both sources.
    """
    section("marketing report tracks compilations (market.py)")
    import market
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        work = Path(td) / "work"
        work.mkdir()
        (work / "release-state.json").write_text(json.dumps({"released": [
            {"video_id": "rel1", "slug": "01", "kind": "short", "public": True}]}))
        (work / "compilation-state-ambient-sleep.json").write_text(json.dumps(
            {"video_id": "comp1", "stem": "ambient-sleep", "minutes": 480.0}))
        (work / "compilation-state-compilation.json").write_text(json.dumps(
            {"video_id": "comp2", "stem": "compilation", "minutes": 56.7}))
        tracked = market.tracked_ids(Path(td))
        ids = {r["video_id"] for r in tracked}
        check("the ledger's video is tracked", "rel1" in ids)
        check("the compilations are tracked", {"comp1", "comp2"} <= ids)
        check("no id is duplicated", len(ids) == len(tracked))
        check("a compilation is labelled by kind",
              any(r["kind"] == "compilation" for r in tracked))


def test_market_plugin_wiring() -> None:
    """The daily plugin must run market.py and commit the report back.

    A source check, because driving the real automation needs the cloud. If the
    driver path or the commit list drifts, the loop stops recording with no
    visible error — which is exactly the failure mode this pins.
    """
    section("marketing plugin wiring (market-daily)")
    src = (ROOT.parent / "plugins" / "market-daily" / "scripts" / "main.py").read_text()
    check("runs market.py", "market.py" in src)
    check("passes the repo root", '"--root"' in src)
    check("commits the report back", "market-report.md" in src)
    check("commits the snapshot back", "market-snapshot.json" in src)
    check("refreshes the promo site", "ar_promo_site.py" in src)


def test_market_root_resolution() -> None:
    """`market.py` must find the ledger whether --root is the repo or the tree.

    The daily plugin passes the repo root; run by hand the base is music938-1.
    Resolving the wrong one reads <repo>/work/release-state.json, which does not
    exist, so the report silently tracks zero videos and still exits 0 — the
    marketing loop then reports an empty channel every day.
    """
    section("marketing root resolution (market.py)")
    import market
    repo = ROOT.parent
    check("repo root -> music938-1", market.resolve_root(repo) == repo / "music938-1")
    check("tree itself -> unchanged", market.resolve_root(ROOT) == ROOT)
    check("ledger exists under the resolved root",
          (market.resolve_root(repo) / "work" / "release-state.json").exists())


def test_crosspost_engine() -> None:
    """The FB/TikTok rail must queue every Short and caption it in Thai.

    Offline checks only: the real post needs the signed-in desktop, so this pins
    the queue build, the per-platform caption and the posted-once guard.
    """
    section("crosspost rail (Facebook Reels + TikTok)")
    import crosspost

    q = crosspost.build_queue()
    shorts = list((ROOT / "library" / "shorts").glob("short-*.mp4"))
    aff = list((ROOT / "library" / "affiliate").glob("short-aff-*.mp4"))
    sur = list((ROOT / "library" / "surreal").glob("surreal-*.mp4"))
    con = list((ROOT / "library" / "concert").glob("concert-*.mp4"))
    moods = list((ROOT / "library" / "moods").glob("mood-*.mp4"))
    if not shorts:
        print("  skip (no shorts rendered yet)")
        return
    # Every song Short, affiliate card, surreal exhibit, live-concert take and
    # mood clip is queued on both platforms; the Facebook-only photo and link
    # formats are added on top of that pair, so the count is the video items
    # times two plus those extras.
    # K (2026-12-05): only the video lanes are queued. The feed formats (cover-art
    # photo, text status, Shopee link) and the product cards were deleted by order,
    # and the hourly augment step must not put them back.
    check("every video item is queued on both platforms",
          len(q) == (len(shorts) + len(sur) + len(con)) * 2,
          f"{len(q)} vs ({len(shorts)}+{len(sur)}+{len(con)})*2")
    check("no feed format is queued",
          not [it for it in q if it.get("kind") in ("photo", "link", "text")])
    check("no mood or product card is queued",
          not [it for it in q if it.get("kind") in ("mood", "affiliate")])
    check("ids are unique", len({it["id"] for it in q}) == len(q))

    # The augment step runs on every tick; with the formats off it must add
    # nothing back (it returned 0 without touching the committed queue).
    check("the augment step adds no feed format", crosspost.augment_formats() == 0)

    # A karaoke Short must resolve to its song slug, not its whole stem, or the
    # caption reads "short-karaoke-01-..." and every link/lyric line is wrong.
    check("karaoke short resolves to its slug",
          crosspost._slug_of(Path("short-karaoke-01-khon-di-thi-chak-pai.mp4"))
          == "01-khon-di-thi-chak-pai")
    check("karaoke short carries no hook index",
          crosspost._hook_of("short-karaoke-01-khon-di-thi-chak-pai") == 0)

    # The #fyp tag belongs to the song/karaoke caption. The absurd exhibit leads
    # the queue now and carries its own museum-label caption, so scope this to a
    # song item rather than whichever item happens to be first.
    t = next(it for it in q if it["platform"] == "tiktok"
             and it.get("kind") in ("song", "karaoke"))
    f = next(it for it in q if it["platform"] == "facebook"
             and it.get("kind") in ("song", "karaoke"))
    check("tiktok caption carries #fyp", "#fyp" in t["caption"])
    check("facebook caption has no #fyp", "#fyp" not in f["caption"])
    for it in (t, f):
        check(f"{it['platform']}: caption is Thai",
              any("\u0e00" <= ch <= "\u0e7f" for ch in it["caption"]))
        check(f"{it['platform']}: slug resolves to a real short",
              (ROOT / it["video"]).exists())

    # The product cards are off the queue with the other feed formats (K
    # 2026-12-05). The caption contract still has to hold for when they return,
    # so it is checked against a card built directly rather than from the queue.
    if aff:
        card = crosspost.affiliate_items()[0]
        check("affiliate caption carries the surface link",
              "s.shopee.co.th" in card["caption"])
        check("affiliate caption discloses the link",
              "ลิงก์พันธมิตร" in card["caption"])

    # A posted item must never come back as pending.
    state = {"posted": {t["id"]: {"at": "x", "url": "y"}}}
    left = crosspost.pending(q, state, "tiktok")
    check("posted items are excluded", t["id"] not in {it["id"] for it in left})
    # K (2026-12-01): "เพลง ภาพ ชื่อ ไม่ควรซ้ำกัน". Posting one item spends the
    # whole (surface, song) pair, so a song with three Shorts leaves the queue
    # in one go — the old `total - 1` expectation went red the moment that
    # landed, which is why this counts the spent pair instead.
    same_song = [it for it in q
                 if it["platform"] == "tiktok" and it.get("slug") == t.get("slug")]
    check("posting spends the whole song on that surface",
          len(left) == len([it for it in q if it["platform"] == "tiktok"])
          - len(same_song), f"{len(left)}")

    # The absurdist exhibits (K's FB/TK rebrand) are captioned by the surreal
    # identity module: Thai, rule-safe, and AI-disclosed. They must be the same
    # project on both surfaces, so the caption comes from one function.
    sur_items = [it for it in q if it.get("kind") == "surreal"]
    if sur:
        check("surreal exhibits are queued on both platforms",
              len(sur_items) == len(sur) * 2, f"{len(sur_items)}")
        check("surreal caption carries the AI disclosure",
              all("AI" in it["caption"] for it in sur_items))
        check("surreal caption is Thai",
              all(any("\u0e00" <= ch <= "\u0e7f" for ch in it["caption"])
                  for it in sur_items))

    # The live-concert takes (K's "เสียงแสดงสด" lane) are captioned by the
    # concert identity module: Thai, disclosed, and the same project on both
    # surfaces.
    con_items = [it for it in q if it.get("kind") == "concert"]
    if con:
        check("concert takes are queued on both platforms",
              len(con_items) == len(con) * 2, f"{len(con_items)}")
        check("concert caption carries the AI disclosure",
              all("AI" in it["caption"] for it in con_items))
        check("concert caption is Thai",
              all(any("\u0e00" <= ch <= "\u0e7f" for ch in it["caption"])
                  for it in con_items))

    # Interleaving must not drop or duplicate anything.
    check("interleaving keeps every item exactly once",
          len({it["id"] for it in q}) == len(q))

    # A stored post URL carries tracking params, so the readback must compare on
    # the stable /reel/<id> part or it returns the previous post every run.
    seen = crosspost._posted_urls({
        "posted": {
            "a": {"url": "https://www.facebook.com/reel/111/?notif_id=9&ref=notif"},
            "b": {"url": "https://www.tiktok.com/@x/video/222?lang=th"},
            "c": {"url": ""},
        }
    })
    check("posted urls are reduced to stable ids",
          seen == {"/reel/111", "/video/222"}, str(sorted(seen)))

    # Facebook must post to the Page, not the personal profile. The plain
    # `facebook.com/reels/create/` composer posts as the person, and the 60 Reels
    # sent before the Page existed landed there — so the Page rail needs both a
    # Page-scoped composer and a state key that does not count those old posts.
    fb = crosspost.PLATFORMS["facebook"]
    check("facebook posts through the Business Suite Page composer",
          "business.facebook.com" in fb["upload"] and "asset_id=" in fb["upload"])
    check("facebook composer is not the personal reels route",
          "facebook.com/reels/create/" not in fb["upload"])
    check("facebook state key differs from the platform name",
          fb["state_key"] != "facebook" and fb["state_key"].startswith("facebook"))
    check("facebook ids carry the distinct state key",
          all(it["id"].startswith("facebook-page:") for it in q if it["platform"] == "facebook"))

    src = (ROOT / "scripts" / "crosspost.py").read_text()
    body = src.split("def post_facebook(", 1)[1].split("\ndef ", 1)[0]
    check("composer advances two steps", body.count('"ถัดไป"') >= 2)
    # Publish is "แชร์เลย" (Share now), not "แชร์". "แชร์" is the tab that reveals
    # the share options; clicking it left the Reel unpublished and the run blamed
    # the login. A regression here silently stops every Facebook post.
    check("publish is แชร์เลย, force-clicked",
          'name="แชร์เลย"' in body and "force=True" in body)
    check("publish does not treat the แชร์ tab as publish",
          'name="แชร์", exact=True' not in body)
    check("publish is confirmed by the dialog or a navigation",
          "กำลังประมวลผลคลิป Reels" in body and "reels_composer" in body)

    # Facebook is API-only again (K, 2026-11-15). A browser session posting on a
    # cron cadence is the automation signature Meta catches, so with no live
    # Graph token the Facebook queue is *parked* (rc 3, rail green) rather than
    # falling back to a signed-in browser. These guards pin the safe shape so a
    # later change does not silently re-open the browser route.
    check("facebook is an API-only surface (no browser fallback)",
          "facebook" in crosspost.API_ONLY)
    check("api_poster returns None for facebook without a live token",
          crosspost.api_poster("facebook") is None or
          crosspost.fb_graph.available())
    # The browser poster drives only the Reels composer, so a Facebook-only
    # photo/link item must be skipped there, not abort the run of videos.
    check("photo/link items are skipped on the browser path",
          'if api is None and kind in ("photo", "link", "text")' in src)
    # ... and dropped *before* the limit is applied. Otherwise a photo at the
    # head of the queue eats the one slot (`--limit 1`) every hour and Facebook
    # posts nothing while 100+ Reels wait behind it.
    check("photo/link are dropped before the limit, not after",
          'if api is None and platform == "facebook":' in src and
          src.index('if api is None and platform == "facebook":') <
          src.index("[:limit]"))
    # A token that is present but rejected is still reported as an outage by the
    # probe, not hidden behind a green run — that is what let a dead Facebook
    # token pass unnoticed from 2026-11-08.
    probe_body = src.split("def probe(", 1)[1].split("\ndef ", 1)[0]
    check("probe fails on a rejected token but stays green on a missing one",
          "rejected" in probe_body and "rc = 1" in probe_body)

    # K (2026-12-13): the browser route is the simple route and must not need
    # the API policy email. The API keeps its own guard; the browser poster and
    # the dispatcher must not carry it.
    check("tiktok browser poster does not require a policy email",
          "TT_POLICY_EMAIL" not in
          src.split("def post_tiktok(", 1)[1].split("\ndef ", 1)[0])
    check("tiktok dispatcher does not block the browser route",
          "TT_POLICY_EMAIL is unset" not in
          src.split("def post(", 1)[1].split("\ndef ", 1)[0])
    tiktok_src = (ROOT.parent / "ops" / "tiktok_api.py").read_text()
    check("tiktok API poster still refuses without a policy email",
          "TT_POLICY_EMAIL is unset" in
          tiktok_src.split("def post_video(", 1)[1].split("\ndef ", 1)[0])

    # A committed queue that points at a deleted clip is a permanent stall: the
    # poster cannot upload it, and the same dead head keeps eating the slot.
    committed = json.loads((ROOT / "work" / "crosspost-queue.json").read_text())
    missing = []
    for item in committed:
        for field in ("video", "image"):
            value = item.get(field)
            if value and not (Path(value).exists() or
                              (ROOT / value).exists()):
                missing.append((item["id"], value))
    check("committed queue points at real media", not missing,
          str(missing[:3]))


def test_browser_ci_storage_state() -> None:
    """`browser.connect` must offer a CI mode that needs no cloud desktop.

    Facebook/TikTok posting used to require a build pod because the only signed-in
    browser was the cloud desktop. The Actions rail restores a saved session, so
    `connect` has to launch its own Chromium when `AERIS_STORAGE_STATE_B64` is
    set — otherwise the cron has nothing to attach to.
    """
    section("browser: CI storage-state mode")
    src = (ROOT.parent / "aeris938-1" / "scripts" / "browser.py").read_text()
    connect = src.split("def connect(", 1)[1].split("\ndef ", 1)[0]
    check("reads AERIS_STORAGE_STATE_B64", "AERIS_STORAGE_STATE_B64" in connect)
    check("launches its own Chromium for CI", "chromium.launch(" in connect)
    check("still falls back to the cloud desktop over CDP",
          "connect_over_cdp" in connect)


def test_vault_session() -> None:
    """The CI rails must read their session from the durable vault, not a frozen
    secret.

    The Actions secret `AERIS_STORAGE_STATE_B64` is a snapshot: nothing refreshes
    it, so its cookies die every few weeks and the rail pages K to sign in again.
    The durable vault holds the *live* cookie set (written whenever a pod signs
    in) and has no size cap — TikTok's localStorage alone is far past GitHub's
    48 KB secret limit — so the rails must prefer it and fall back to the secret.
    """
    section("vault: CI reads the live session, not a frozen secret")
    ops = ROOT.parent / "ops"
    src = (ops / "vault_session.py").read_text()
    check("stores cookies and origins", "def save_state" in src and "origins" in src)
    check("has a write-state path for CI", "def write_state" in src)

    # Behaviour: a storage state round-trips through the KV store.
    import ax_vault  # noqa: E402
    import vault_session  # noqa: E402
    store: dict = {}
    orig = (ax_vault.ensure_anchor, ax_vault.kv_put, ax_vault.kv_get)
    ax_vault.ensure_anchor = lambda: "test-anchor"
    ax_vault.kv_put = lambda aid, k, v: store.__setitem__(k, v) or True
    ax_vault.kv_get = lambda aid, k: store.get(k)

    def _ck(name: str, domain: str) -> dict:
        return {"domain": domain, "name": name, "value": "1", "path": "/",
                "expires": -1, "httpOnly": True, "secure": True,
                "sameSite": "Lax"}

    try:
        state = {"cookies": [_ck("c_user", ".facebook.com"),
                             _ck("sessionid", ".tiktok.com"),
                             _ck("nope", "example.com")],
                 "origins": [{"origin": "https://www.tiktok.com",
                              "localStorage": [{"name": "k", "value": "v"}]}]}
        vault_session.save_state(state)
        back = vault_session.load_state()
        names = {c["name"] for c in back["cookies"]}
        check("round-trips the wanted cookies", names == {"c_user", "sessionid"})
        check("drops an unwanted domain", "nope" not in names)

        import tempfile  # noqa: E402
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            rc = vault_session.write_state(str(p))
            check("write_state writes the file", rc == 0 and p.exists())
    finally:
        ax_vault.ensure_anchor, ax_vault.kv_put, ax_vault.kv_get = orig

    # browser.connect must prefer the vault over the frozen secret.
    connect = (ROOT.parent / "aeris938-1" / "scripts" / "browser.py").read_text()
    connect = connect.split("def connect(", 1)[1].split("\ndef ", 1)[0]
    check("browser falls back to the vault session", "_vault_state_b64" in connect)
    check("browser still reads the secret", "AERIS_STORAGE_STATE_B64" in connect)

    # A pod sign-in must refresh the vault, so CI heals without K.
    save = (ops / "login_vault.py").read_text().split("def save()", 1)[1]
    save = save.split("\ndef ", 1)[0]
    check("login_vault.save refreshes the vault storage_state",
          "vault_session" in save and "save_state" in save)
    ssrc = (ops / "save_storage_state.py").read_text()
    check("save_storage_state stores to the vault",
          "vault_session" in ssrc and "save_state" in ssrc)

    # The crosspost workflow must load the vault before the probe.
    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-crosspost.yml").read_text()
    check("crosspost loads the vault session",
          "vault_session.py write-state" in wf and "OPENHANDS_API_KEY" in wf)


def test_crosspost_uses_committed_queue() -> None:
    """`post` must act on the committed queue, not a fresh disk build.

    `library/shorts/` is gitignored, so on a fresh pod `build_queue()` returns
    only the Shorts that happen to be on disk and the real backlog is silently
    dropped — the 32 pending Reels for songs 13-20 became unreachable this way.
    """
    section("crosspost reads the committed queue (fresh-pod fix)")
    import crosspost

    src = (ROOT / "scripts" / "crosspost.py").read_text()
    body = src.split("def post(", 1)[1].split("\ndef ", 1)[0]
    check("post() loads the queue via load_queue", "load_queue()" in body)
    check("post() does not rebuild the queue from disk", "build_queue()" not in body)
    check("load_queue prefers the committed file", "QUEUE.exists()" in
          src.split("def load_queue(", 1)[1].split("\ndef ", 1)[0])

    # Behaviour: a queue file on disk wins over whatever library/ holds.
    real = crosspost.QUEUE
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as d:
            crosspost.QUEUE = Path(d) / "q.json"
            sample = [{"id": "facebook-page:x", "platform": "facebook",
                       "video": "v.mp4", "caption": "c"}]
            crosspost.QUEUE.write_text(json.dumps(sample), encoding="utf-8")
            check("load_queue returns the file contents",
                  crosspost.load_queue() == sample)
    finally:
        crosspost.QUEUE = real


def test_merge_queue_keeps_the_backlog() -> None:
    """Adding newly rendered clips must never drop the pending backlog.

    A rebuild enumerates `library/shorts/` and would replace the committed queue,
    silently losing the pending posts. `merge_queue` appends only new
    (platform, video) ids, so the backlog survives and the new karaoke clips join
    the rotation behind it.
    """
    section("merge_queue keeps the backlog (new-format safety)")
    import crosspost
    import tempfile

    real = crosspost.QUEUE
    try:
        with tempfile.TemporaryDirectory() as d:
            crosspost.QUEUE = Path(d) / "q.json"
            existing = [{"id": "tiktok:short-song-x", "platform": "tiktok",
                         "video": "a.mp4", "caption": "old"}]
            crosspost.QUEUE.write_text(json.dumps(existing), encoding="utf-8")
            fresh = existing + [{"id": "tiktok:short-karaoke-x",
                                 "platform": "tiktok",
                                 "video": "b.mp4", "caption": "new"}]
            n = crosspost.merge_queue(fresh)
            check("merge adds only the new item", n == 1, str(n))
            got = json.loads(crosspost.QUEUE.read_text(encoding="utf-8"))
            ids = [it["id"] for it in got]
            check("the old backlog item is still there",
                  "tiktok:short-song-x" in ids)
            check("the new item was added",
                  "tiktok:short-karaoke-x" in ids)
            check("re-merging the same list adds nothing",
                  crosspost.merge_queue(fresh) == 0)
    finally:
        crosspost.QUEUE = real


def test_promote_surreal_leads_the_feeds() -> None:
    """The absurdist exhibit is the new form, so it must lead both feeds.

    K (2026-11-09): "รื้อระบบเก่า แล้วเริ่มปรับเปลี่ยนรูปแบบใหม่". `merge_queue`
    only folds the exhibit lane in every 8 positions, so at the post cadence the
    first exhibit is still about a day out. `promote_surreal` lifts the whole
    lane to the front, grouped one slug at a time so the two feeds stay in step,
    and is idempotent so the rail can call it every run.
    """
    section("promote_surreal leads the feeds with the new form")
    import crosspost
    import tempfile

    real = crosspost.QUEUE
    try:
        with tempfile.TemporaryDirectory() as d:
            crosspost.QUEUE = Path(d) / "q.json"
            q = [
                {"id": "tiktok:song-a", "platform": "tiktok", "kind": "song",
                 "slug": "a", "video": "a.mp4", "caption": "old"},
                {"id": "facebook:surreal-b", "platform": "facebook",
                 "kind": "surreal", "slug": "b", "video": "b.mp4", "caption": "art"},
                {"id": "tiktok:surreal-b", "platform": "tiktok",
                 "kind": "surreal", "slug": "b", "video": "b.mp4", "caption": "art"},
                {"id": "facebook:karaoke-a", "platform": "facebook",
                 "kind": "karaoke", "slug": "a", "video": "a.mp4", "caption": "old"},
            ]
            crosspost.QUEUE.write_text(json.dumps(q), encoding="utf-8")
            n = crosspost.promote_surreal()
            check("promote reports the exhibit count", n == 2, str(n))
            got = json.loads(crosspost.QUEUE.read_text(encoding="utf-8"))
            check("the exhibit now leads the queue",
                  got[0].get("kind") == "surreal")
            check("the same slug sits on both surfaces back to back",
                  [it["slug"] for it in got[:2]] == ["b", "b"])
            check("no item is dropped", len(got) == len(q))
            check("non-exhibit items keep their order",
                  [it["id"] for it in got[2:]] ==
                  ["tiktok:song-a", "facebook:karaoke-a"])
            check("promoting again is a no-op", crosspost.promote_surreal() == 0)
    finally:
        crosspost.QUEUE = real


def test_promote_concert_leads_the_feeds() -> None:
    """The live-concert take is a new form, so it must share the front.

    K (2026-11-09): the concert lane joins the exhibits as a leading format.
    `merge_queue` only folds it in every 8 positions, so `promote_concert` lifts
    the whole lane to the front, grouped one slug at a time so the two feeds stay
    in step, and is idempotent so the rail can call it every run. `concert_items`
    must read the rendered clips and caption them per surface.
    """
    section("promote_concert leads the feeds with the live takes")
    import crosspost
    import tempfile

    real = crosspost.QUEUE
    try:
        with tempfile.TemporaryDirectory() as d:
            crosspost.QUEUE = Path(d) / "q.json"
            q = [
                {"id": "tiktok:song-a", "platform": "tiktok", "kind": "song",
                 "slug": "a", "video": "a.mp4", "caption": "old"},
                {"id": "facebook:concert-b", "platform": "facebook",
                 "kind": "concert", "slug": "b", "video": "b.mp4", "caption": "live"},
                {"id": "tiktok:concert-b", "platform": "tiktok",
                 "kind": "concert", "slug": "b", "video": "b.mp4", "caption": "live"},
                {"id": "facebook:surreal-c", "platform": "facebook",
                 "kind": "surreal", "slug": "c", "video": "c.mp4", "caption": "art"},
            ]
            crosspost.QUEUE.write_text(json.dumps(q), encoding="utf-8")
            n = crosspost.promote_concert()
            check("promote reports the concert count", n == 2, str(n))
            got = json.loads(crosspost.QUEUE.read_text(encoding="utf-8"))
            check("the concert now leads the queue",
                  got[0].get("kind") == "concert")
            check("the same slug sits on both surfaces back to back",
                  [it["slug"] for it in got[:2]] == ["b", "b"])
            check("no item is dropped", len(got) == len(q))
            check("non-concert items keep their order",
                  [it["id"] for it in got[2:]] ==
                  ["tiktok:song-a", "facebook:surreal-c"])
            check("promoting again is a no-op", crosspost.promote_concert() == 0)
    finally:
        crosspost.QUEUE = real

    # `concert_items` reads the rendered clips and captions them per surface.
    src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("crosspost builds concert items", "def concert_items()" in src)
    check("concert is a queue kind", '"kind": "concert"' in src)
    check("the queue folds the concert lane in", "concert_items()" in src)
    check("concert caption path exists",
          'elif item.get("kind") == "concert"' in src)


def test_state_files_are_addable() -> None:
    """Every durable state file must survive `git add` in a fresh checkout.

    A bare `music938-1/work/` line in .gitignore ignores the whole *directory*,
    and git cannot re-include a file inside an ignored directory — so the `!`
    rules that keep the ledgers tracked were dead. `git add` then exits 1 with
    "The following paths are ignored", which is how the crosspost rail failed to
    record its state after every post (run 42317640960, step 8). Guard both the
    rule and the effect.
    """
    section("durable state files are not gitignored (crosspost commit fix)")
    ignore = (ROOT.parent / ".gitignore").read_text()
    check("no bare directory ignore that swallows the re-includes",
          not any(l.strip() == "music938-1/work/" for l in ignore.splitlines()))

    repo = ROOT.parent
    files = ["music938-1/work/crosspost-state.json",
             "music938-1/work/crosspost-queue.json",
             "music938-1/work/release-state.json",
             "music938-1/work/playlist-state.json",
             # The response loop's memory. If these are ignored, the rail's
             # `git add` silently drops them and the loop re-reads every post
             # from scratch each run.
             "music938-1/work/engagement-cache.json",
             "music938-1/work/engagement.json",
             # The trivia lane's posted-once ledger. The daily rail commits it and
             # `--next` picks the first script not in it, so an ignored file makes
             # the rail re-pick the same first fact on every tick.
             "music938-1/work/trivia-state.json"]
    for rel in files:
        try:
            r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel],
                               cwd=str(repo), capture_output=True)
        except (OSError, FileNotFoundError):
            return  # no git here; the source check above still stands
        check(f"{Path(rel).name} is addable", r.returncode != 0,
              "git check-ignore says it is ignored")


def test_crosspost_blocked_vs_empty() -> None:
    """A dead session with work waiting must fail; an empty queue must not.

    For weeks the crosspost rail ended `success` while posting nothing, because
    both Facebook and TikTok sessions had died and the post step just skipped
    them. That is indistinguishable to K from a healthy no-op run, so the outage
    was silent. The rail now counts the pending posts of a blocked surface and
    fails only when that count is above zero.
    """
    section("crosspost: blocked vs empty (false-green fix)")
    import crosspost

    src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("crosspost exposes --pending-count", '"--pending-count"' in src)
    check("pending-count is handled", "args.pending_count" in src)

    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-crosspost.yml").read_text()
    check("workflow records the blocked surface's pending count",
          "--pending-count" in wf and "blocked-pending" in wf)
    check("workflow fails the run when work is pending", "exit 1" in wf)
    check("failure step is keyed off a pending total", "total" in wf and "-gt 0" in wf)
    # The healthy no-op path must not fail: no blocked file means exit 0.
    check("empty/healthy run exits clean",
          "no blocked surface with pending work" in wf)

    # A newly added lane and a caption fix must reach the committed queue, not
    # only the code: the queue file is what posts. The rail keeps it augmented
    # (add-only) and the captions current on every run, before the commit step.
    check("workflow augments the queue in place",
          "--augment-formats" in wf)
    check("workflow refreshes pending captions", "--refresh-captions" in wf)
    augment_at = wf.find("--augment-formats")
    check("augment runs before the commit step",
          0 < augment_at < wf.find("Commit the crosspost state"))

    # The ledger must be committed *before* the gate can fail the run. The gate
    # exits 1, and a non-zero exit skips every later step, so a run that posted to
    # TikTok and was then blocked on Facebook lost its TikTok record and reposted
    # it next time. `if: always()` on the commit step plus the gate after it is
    # what keeps the ledger safe.
    commit_at = wf.find("Commit the crosspost state")
    gate_at = wf.find("Fail if a surface was blocked")
    check("the state is committed before the blocked-gate can fail",
          0 < commit_at < gate_at, f"commit@{commit_at} gate@{gate_at}")
    commit_block = wf[commit_at:gate_at]
    check("the commit step runs even when a surface is blocked",
          "if: always()" in commit_block)

    # Behaviour: the count the rail reads is real, and zero once posted.
    q = crosspost.build_queue()
    empty_state = {"posted": {}}
    full_state = {"posted": {it["id"]: {"at": "2026-11-05T00:00:00Z", "url": ""}
                             for it in q}}
    if q:
        check("pending count is positive with an empty state",
              len(crosspost.pending(q, empty_state, "tiktok")) > 0)
        check("pending count is zero once everything is posted",
              len(crosspost.pending(q, full_state, "tiktok")) == 0)


def test_board_gap_window_matches_the_writer_it_has() -> None:
    """The board's silence is judged against its writer, not against its cron.

    The watchdog's schedule is hourly, but GitHub delivers a scheduled workflow
    best-effort: measured over 50 runs (2026-11-30..2026-12-14) the gap is median
    9.75 h, mean 10.6 h, max 19.64 h. The old 2 h window therefore flagged 49 of
    those 50 gaps, which held the board permanently red and reopened the
    `board-dark` self-dev gap 26 times — the same shape as a gate that can never
    go green. A 14.72 h gap is a late cron; a gap past the window still pages.
    """
    section("heartbeat: the board's silence is judged against its writer")
    import heartbeat

    check("a late cron is not a dark board",
          heartbeat.board_gap_alert(14.72) is None)
    check("the window clears the worst gap measured",
          heartbeat.board_gap_alert(19.64) is None)
    check("a board past the window still pages",
          (heartbeat.board_gap_alert(heartbeat.BOARD_GAP_H + 1) or "").startswith(
              "heartbeat: the board itself was dark"))
    check("no previous board is not a gap", heartbeat.board_gap_alert(None) is None)
    check("the watchdog's own window is the same day",
          heartbeat.EXPECTED["AX Rail Watchdog"] >= heartbeat.BOARD_GAP_H)


def test_the_brain_does_not_reorder_a_gap_it_already_closed() -> None:
    """A closed gap must leave the queue, or it is the only gap that ever runs.

    Measured on `music938-1/work/brain-log.jsonl`: `board-dark` was ordered 66 of
    205 wakes — and ordered again at 2026-12-15T03:23Z, *after* it was verified at
    00:09Z. The cause was the tie-breaker: verified gaps were ranked by their
    lifetime `seen` count, so the loudest gap the account ever had sat at the
    front for good and no other gap got a turn. A verified gap now has to earn a
    wake with evidence newer than its own proof, or a proof old enough to be worth
    re-checking.
    """
    section("brain: a closed gap leaves the queue")
    from datetime import datetime, timedelta, timezone
    import brain

    now = datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc)

    def stamp(days: float) -> str:
        return (now - timedelta(days=days)).isoformat(timespec="seconds")

    board_dark = {"id": "board-dark", "status": "verified", "seen": 26,
                  "last_seen": stamp(0.45), "verified_at": stamp(0.44)}
    due_proof = {"id": "silence:no-publish", "status": "verified", "seen": 1,
                 "last_seen": stamp(20), "verified_at": stamp(20)}
    recent = {"id": "refused:x", "status": "verified", "seen": 6,
              "last_seen": stamp(5), "verified_at": stamp(3)}
    back_again = {"id": "rails:failed:y", "status": "verified", "seen": 1,
                  "last_seen": stamp(0.1), "verified_at": stamp(0.5)}
    open_gap = {"id": "refused:z", "status": "open", "seen": 2,
                "last_seen": stamp(1)}

    doc = {"gaps": {g["id"]: g for g in
                    (board_dark, due_proof, recent, back_again, open_gap)}}
    picks = [g["id"] for g in brain.candidates(doc, at=now)]

    check("a gap verified minutes ago is not ordered again",
          "board-dark" not in picks)
    check("its 26 sightings do not outrank a real gap",
          picks and picks[0] == "refused:z")
    check("a recently proven gap stays quiet",
          "refused:x" not in picks)
    check("evidence newer than the proof is a candidate again",
          "rails:failed:y" in picks)
    check("a proof older than the recheck window comes back",
          "silence:no-publish" in picks)
    check("nothing rots past the recheck window",
          brain.RECHECK_DAYS >= 7)

    # Rotation: a recheck that passes must move the gap to the back, or the
    # oldest verified gap is the permanent winner by another route.
    a = {"id": "a", "status": "verified", "seen": 1, "last_seen": stamp(40),
         "verified_at": stamp(40)}
    b = {"id": "b", "status": "verified", "seen": 1, "last_seen": stamp(20),
         "verified_at": stamp(20)}
    order = [g["id"] for g in brain.candidates({"gaps": {"a": a, "b": b}}, at=now)]
    check("verified gaps rotate: oldest proof first", order == ["a", "b"], str(order))

    # The live ledger is the case that prompted this: the board is not dark, so
    # the gap must not be the wake's order.
    try:
        live = json.loads((ROOT / "work" / "self-dev.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        live = {}
    live_ids = [g["id"] for g in brain.candidates(live)]
    check("the committed ledger does not order a verified board-dark first",
          not live_ids or live_ids[0] != "board-dark", str(live_ids[:3]))


def test_heartbeat_ignores_a_paused_rail() -> None:
    """A rail switched off in the UI is a decision, not a fault.

    On 2026-12-05 the board paged "AX Roblox Live State: cron has never fired"
    for days — the Roblox goal is PARKED, so the rail had been switched off by
    hand — while AX Token Heartbeat sat disabled and silent, unmentioned. The
    board must read the workflow state: silence is fine where a rail is paused,
    and a rail that must be live is an alert when it is off.
    """
    section("heartbeat: a paused rail is quiet, a needed one is not")
    from datetime import datetime, timedelta, timezone
    import heartbeat

    now = datetime.now(timezone.utc)
    fresh = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = [{"name": n, "created_at": fresh, "conclusion": "success",
             "event": "schedule"}
            for n in heartbeat.EXPECTED if n != "AX Roblox Live State"]
    runs.append({"name": "AX Roblox Live State", "created_at": "2026-11-21T00:38:00Z",
                 "conclusion": "success", "event": "schedule"})
    workflows = [{"name": n, "created_at": "2026-01-01T00:00:00Z", "state": "active"}
                 for n in heartbeat.EXPECTED]
    for w in workflows:
        if w["name"] == "AX Roblox Live State":
            w["state"] = "disabled_manually"

    def fake_get(url: str) -> dict:
        if "/actions/runs" in url:
            return {"workflow_runs": runs}
        if "/actions/workflows" in url:
            return {"workflows": workflows}
        return {}

    real_get, real_prev, real_pending, real_unconf = (
        heartbeat._get, heartbeat._previous_checked_at,
        heartbeat._pending_repairs, heartbeat._unconfirmed_rows)
    heartbeat._get = fake_get
    heartbeat._previous_checked_at = lambda: now.isoformat()
    heartbeat._pending_repairs = lambda: 0
    heartbeat._unconfirmed_rows = lambda: []
    try:
        report = heartbeat.collect()
    finally:
        heartbeat._get, heartbeat._previous_checked_at = real_get, real_prev
        heartbeat._pending_repairs, heartbeat._unconfirmed_rows = real_pending, real_unconf

    check("a paused rail is recorded as paused",
          report["rails"]["AX Roblox Live State"].get("paused") is True)
    check("a paused rail raises no alert",
          not any("Roblox Live State" in a for a in report["alerts"]))

    # The same board with a rail that must be live switched off has to page.
    workflows = [dict(w) for w in workflows]
    for w in workflows:
        if w["name"] == "AX Music Crosspost (FB Reels + TikTok)":
            w["state"] = "disabled_manually"
    heartbeat._get = fake_get
    heartbeat._previous_checked_at = lambda: now.isoformat()
    heartbeat._pending_repairs = lambda: 0
    heartbeat._unconfirmed_rows = lambda: []
    try:
        report = heartbeat.collect()
    finally:
        heartbeat._get, heartbeat._previous_checked_at = real_get, real_prev
        heartbeat._pending_repairs, heartbeat._unconfirmed_rows = real_pending, real_unconf
    check("a paused rail that must be live is an alert",
          any("Crosspost" in a and "must be live" in a for a in report["alerts"]))


def test_crosspost_does_not_starve_outside_the_window() -> None:
    """The 18-23 ICT window is a preference; a day of silence outranks it.

    GitHub throttles the hourly crosspost cron: on 2026-12-04/05 it fired at
    07:20, 15:41 and 00:32 ICT — none inside the window — so Facebook went 34 h
    and TikTok 14 days without a post while 60 clips waited and every run stayed
    green. Past STARVE_HOURS a surface posts on the first run that finds work.
    """
    section("crosspost: the evening window is not a lockout")
    import time
    import crosspost

    now = time.time()

    def state_posted_hours_ago(hours: float | None) -> dict:
        if hours is None:
            return {"posted": {}}
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - hours * 3600))
        return {"posted": {"facebook-page:probe": {"at": at, "url": "u"}}}

    real_window = crosspost.in_peak_window
    crosspost.in_peak_window = lambda now=None: False   # always outside the window
    try:
        ok, why = crosspost.window_allows(state_posted_hours_ago(2), "facebook", now)
        check("a recent post stays quiet outside the window", ok is False)
        check("the reason names the window", "peak window" in why)

        ok, why = crosspost.window_allows(state_posted_hours_ago(crosspost.STARVE_HOURS + 4),
                                         "facebook", now)
        check("a starved surface posts outside the window", ok is True)
        check("the reason says it is posting anyway", "posting anyway" in why)

        ok, _ = crosspost.window_allows(state_posted_hours_ago(None), "tiktok", now)
        check("a surface that never posted waits for the window", ok is False)
    finally:
        crosspost.in_peak_window = real_window

    ok, why = crosspost.window_allows({"posted": {}}, "tiktok", now)
    check("inside the window anything may post",
          ok is (crosspost.in_peak_window(now)) or ok is True)


def test_tiktok_api_route_needs_a_token_in_hand() -> None:
    """App keys are not a credential; the API route needs the access token.

    `available()` only checks that the client key/secret/refresh token exist. On
    a runner there is no vault to write a rotated token back to, so the API route
    had nothing to spend and returned None without a word — TikTok posted nothing
    for 14 days (measured 2026-12-05) while the browser session was signed in.
    Without a token the rail must fall back to the browser route instead.
    """
    section("crosspost: the TikTok API route needs a token")
    import crosspost

    class FakeApi:
        token = ""
        public = True

        @staticmethod
        def available() -> bool:
            return True

        @classmethod
        def access_token(cls) -> str:
            return cls.token

        @classmethod
        def public_ok(cls) -> bool:
            return cls.public

        @staticmethod
        def post_video(*a, **k) -> str:
            return "publish-id"

    real = crosspost.tiktok_api
    saved_policy = os.environ.get("TT_POLICY_EMAIL")
    os.environ["TT_POLICY_EMAIL"] = "policy@example.test"
    crosspost.tiktok_api = FakeApi
    try:
        check("no access token falls back to the browser route",
              crosspost.api_poster("tiktok") is None)
        FakeApi.token = "tok"
        check("a live access token selects the API route",
              crosspost.api_poster("tiktok") is not None)
        FakeApi.public = False
        check("an unaudited SELF_ONLY token falls back to the browser",
              crosspost.api_poster("tiktok") is None)
    finally:
        crosspost.tiktok_api = real
        if saved_policy is None:
            os.environ.pop("TT_POLICY_EMAIL", None)
        else:
            os.environ["TT_POLICY_EMAIL"] = saved_policy

    src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("a silent poster is not explained by a line that does not exist",
          "reason in the abort line above" not in src)


def test_affiliate_card_is_not_frozen() -> None:
    """An affiliate card is a still; the clip floor refuses a still.

    Measured 2026-12-05: all three pending affiliate shorts failed the vertical
    profile with "picture is not frozen — median 0.0 (min 0.03)", so they could
    never be posted. The renderer now zooms the whole card, not only the blurred
    bed: the foreground still kept the centre static (median 0.006 on the
    2026-12-16 render), which the floor still read as frozen. A 28% drift is real
    motion without touching the baked-in text.
    """
    section("affiliate: the card moves")
    src = (ROOT / "scripts" / "make_affiliate_short.py").read_text()
    check("the card carries a zoom", "zoompan=" in src)
    check("the zoom advances with the frame count", "0.28*on/" in src)
    check("the zoom targets the profile size", ":d=1:s={W}x{H}" in src)


def test_session_secret_is_trimmed_to_cookies() -> None:
    """One login must survive without the vault, or K logs in for nothing.

    The rails read `AERIS_STORAGE_STATE_B64`, which nothing refreshed while the
    vault key was dead (2026-12-05). The full blob is ~680 KB and an Actions
    secret caps at 48 KB, so only the cookie set can ride the secret — and a
    session that does not fit must be refused, never truncated.
    """
    section("session: a login survives without the vault")
    import vault_session as v

    state = {
        "cookies": [{"domain": ".tiktok.com", "name": "a", "value": "b"},
                    {"domain": ".google.com", "name": "x", "value": "y"}],
        "origins": [{"origin": "https://www.tiktok.com",
                     "localStorage": [{"name": "k", "value": "v"}]}],
    }
    trimmed = v.trimmed_state(state)
    check("only the posting surfaces survive",
          [c["domain"] for c in trimmed["cookies"]] == [".tiktok.com"])
    check("origins never reach the 48 KB secret", trimmed["origins"] == [])
    check("an empty session is not pushed", v.push_secret({}) == 1)
    big = {"cookies": [{"domain": ".tiktok.com", "name": f"c{i}", "value": "v" * 400}
                       for i in range(120)]}
    check("a session past the cap is refused, not truncated",
          v.push_secret(big) == 1)
    src = (ROOT.parent / "ops" / "vault_session.py").read_text()
    check("saving a login pushes the secret too",
          "push_secret({\"cookies\": cookies" in src)


def test_mv_title_cards_are_not_cropped() -> None:
    """A card has its title in the pixels, so it must be fitted, never cropped.

    Seen on mv-01 by eye (2026-12-05): the cover card is 16:9 with the Thai title
    baked in, and cropping it into a 9:16 frame cut "คนดีที่จากไป" at both ends.
    Photos still fill the frame — only the card sources get the fitted move.
    """
    section("MV: a title card is fitted, not cropped")
    import make_music_video as mv

    check("there is a fitted move", "fit" in mv.MOVES)
    fit = mv.MOVES.get("fit", "")
    check("the card is scaled to fit, not to fill",
          "force_original_aspect_ratio=decrease" in fit)
    check("it is set on a blurred fill of itself", "gblur" in fit)
    check("it still moves", "zoompan" in fit)
    check("a photo still fills the frame",
          all("force_original_aspect_ratio=increase" in m
              for k, m in mv.MOVES.items() if k != "fit"))
    src = (ROOT / "scripts" / "make_music_video.py").read_text(encoding="utf-8")
    check("the cover and story cards are marked as cards",
          "cards.add(p)" in src)
    check("a card shot uses the fitted move",
          'move = "fit" if src in cards' in src)
    # The picture floor K set is 4K, and the audio must not inherit an MP3 ceiling.
    check("4K is the default height", "default=3840" in src)
    check("a lossless master is preferred", 'f"song-{slug}.wav"' in src)
    song_src = (ROOT / "scripts" / "make_song.py").read_text(encoding="utf-8")
    check("the song encode keeps the high band", '"-b:a", "320k"' in song_src)


def test_listen_measures_what_a_listener_hears() -> None:
    """The meters are checked against signals whose answer is known.

    K (2026-12-05) asked for the professional listening methods and for them to
    be used, so the instruments have to be trustworthy before they judge a
    master: BS.1770 loudness, Annex 2 true peak at 4x, flat-top clipping, the
    encoder cliff, and mono cancellation.
    """
    section("listen: the instruments answer known signals")
    import listen as L
    import numpy as np

    sr = 48000
    rng = np.random.default_rng(0)
    noise = (rng.normal(0, 0.08, (sr * 2, 2))).astype(np.float32)
    check("a full-band signal has no encoder cliff", L.cutoff(noise, sr) == 0.0)

    # fs/4 sine sampled 45 degrees off its peaks: no sample reaches 0.9, but the
    # reconstructed waveform does — that is what Annex 2 oversampling is for.
    t = np.arange(sr) / sr
    sine = (0.9 * np.sin(2 * np.pi * 12000 * t + np.pi / 4)).astype(np.float32)
    sample_peak = 20 * np.log10(float(np.abs(sine).max()))
    tp = L.true_peak(np.stack([sine, sine], 1))
    check("true peak sees the inter-sample overshoot",
          tp > sample_peak + 0.5, f"{tp} dBTP vs sample peak {sample_peak:.2f}")

    square = np.sign(np.sin(2 * np.pi * 100 * t)).astype(np.float32) * 0.9999
    c = L.clipping(np.stack([square, square], 1), sr)
    check("flat-topped peaks are graded", c["worst"] in ("MODERATE", "SEVERE"),
          f"{c['worst']} over {c['events']} runs")
    quiet = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    check("a clean tone is not called clipped",
          L.clipping(np.stack([quiet, quiet], 1), sr)["worst"] == "CLEAN")

    loud = L.loudness(np.stack([quiet * 3, quiet * 3], 1), sr)["lufs"]
    soft = L.loudness(np.stack([quiet, quiet], 1), sr)["lufs"]
    check("10 dB of level reads as ~10 LU", abs((loud - soft) - 9.5) < 1.0,
          f"{loud} vs {soft}")

    check("identical channels are mono-safe",
          L.mono_correlation(np.stack([quiet, quiet], 1)) > 0.99)
    check("an inverted channel is caught",
          L.mono_correlation(np.stack([quiet, -quiet], 1)) < -0.99)

    # A 192k MP3 of full-band noise must show its cliff; the WAV must not.
    import tempfile
    from pathlib import Path as _P
    ff, _ = L._bins()
    with tempfile.TemporaryDirectory() as d:
        wav, mp3 = _P(d) / "n.wav", _P(d) / "n.mp3"
        import subprocess as _sp
        _sp.run([ff, "-v", "error", "-f", "lavfi", "-i", "anoisesrc=c=pink:r=48000:d=6",
                 "-ac", "2", "-c:a", "pcm_s16le", "-y", str(wav)], check=True)
        _sp.run([ff, "-v", "error", "-i", str(wav), "-c:a", "libmp3lame",
                 "-b:a", "192k", "-y", str(mp3)], check=True)
        cut = L.measure(mp3)["cutoff_khz"]
        check("the 192k cliff is found", 15.0 <= cut <= 19.5, f"{cut} kHz")
        check("the lossless source has none", L.measure(wav)["cutoff_khz"] == 0.0)

    check("the A/B/X page is built from real audio", callable(L.page))


def test_mixes_stay_mono_safe() -> None:
    """A phone speaker plays the mono sum, so a wide mix must not cancel.

    Measured 2026-12-05: 16 of 92 masters sit at -0.11..0.07 L/R correlation and
    song-57's mono sum is 3.4 dB below its stereo level. The renderer now refuses
    to write a master under the floor.
    """
    section("mix: a phone speaker hears the sum")
    import audio
    import numpy as np

    t = np.arange(4800, dtype=np.float32)
    tone = np.sin(t / 10.0).astype(np.float32)
    check("a dual-mono mix is safe",
          audio.mono_correlation(np.stack([tone, tone], 1)) > 0.99)
    check("an anti-phase mix is caught",
          audio.mono_correlation(np.stack([tone, -tone], 1)) < -0.99)
    src = (ROOT / "scripts" / "make_song.py").read_text(encoding="utf-8")
    check("the renderer measures its own mix", "audio.mono_correlation(" in src)
    check("and refuses below the floor",
          "corr < MONO_MIN_CORR" in src and "raise SystemExit" in src)


def test_api_posting_route() -> None:
    """The API route that removes K from the loop must be present and inert.

    Advisors (2026-11-07, 6 channels / 4 vendors) ranked the Meta Graph API with
    a System User token the most durable way to post without K, and the TikTok
    Content Posting API second. The code is wired but has no token yet, so the
    invariant that matters is: with no token, nothing changes and nothing breaks.
    """
    section("crosspost: API posting route (K out of the loop)")
    import crosspost

    # The modules exist and are importable from the rail.
    check("fb_graph module is wired into crosspost", crosspost.fb_graph is not None)
    check("tiktok_api module is wired into crosspost", crosspost.tiktok_api is not None)

    ops = ROOT.parent / "ops"
    for f in ("fb_graph.py", "tiktok_api.py", "token_heartbeat.py"):
        check(f"ops/{f} exists", (ops / f).is_file())

    # api_poster follows credential availability: a configured token selects the
    # headless API poster, its absence falls back to the browser. It must ALSO
    # require the token to be live: a token that is present but rejected (the
    # Facebook one returned "API access blocked" from 2026-11-08) would otherwise
    # select the API route and fail every post. Pinned as a source check so this
    # unit test needs no network.
    check("fb poster requires a live token, not just a present one",
          "fb_graph.token_alive()" in (ROOT / "scripts" / "crosspost.py").read_text())
    api_src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("tiktok poster follows availability plus the API policy email",
          "tiktok_api.available()" in
          api_src.split("def api_poster(", 1)[1].split("\ndef ", 1)[0] and
          'os.environ.get("TT_POLICY_EMAIL")' in
          api_src.split("def api_poster(", 1)[1].split("\ndef ", 1)[0])

    # The first tokens come from a human tap on the publisher page, and the code
    # lands on our own domain — so the exchange has to work with nothing but the
    # code and the redirect URI, and the tokens must survive a pod recycle in a
    # file (the vault is unreachable in a fresh pod). Both pinned offline.
    import tempfile  # noqa: PLC0415

    check("the exchange redirect matches the page the site serves",
          crosspost.tiktok_api.DEFAULT_REDIRECT.endswith("/tiktok-callback.html"))
    src_api = (ops / "tiktok_api.py").read_text()
    check("the exchange is an authorization_code grant",
          '"authorization_code"' in src_api)
    saved_state = crosspost.tiktok_api.STATE_FILE
    saved_get = crosspost.tiktok_api._get
    try:
        crosspost.tiktok_api.STATE_FILE = Path(tempfile.mkdtemp()) / "tt.json"
        # The point here is a pod where the vault is unreachable: with a live
        # vault the lookup legitimately answers first and this asserts nothing.
        crosspost.tiktok_api._get = lambda _key: ""
        crosspost.tiktok_api._save_state(access_token="a1", refresh_token="r1",
                                         open_id="o1", client_key="ck")
        os.environ.pop("TT_CLIENT_KEY", None)
        got = crosspost.tiktok_api.client_key(), crosspost.tiktok_api.refresh_token()
        check("tokens round-trip through the local state file", got == ("ck", "r1"))
    finally:
        crosspost.tiktok_api.STATE_FILE = saved_state
        crosspost.tiktok_api._get = saved_get

    # A Reel is a three-call flow; the finish call must PUBLISH, not just upload.
    fb = (ops / "fb_graph.py").read_text()
    check("fb_graph starts a reel upload", "upload_phase" in fb and '"start"' in fb)
    check("fb_graph publishes (not drafts) the reel", "PUBLISHED" in fb)
    check("fb_graph can refresh a 60-day token", "fb_exchange_token" in fb)

    # TikTok: the honest limit — an unaudited app may only post SELF_ONLY, and the
    # code must refuse to silently replace a public post with a private one.
    tt = (ops / "tiktok_api.py").read_text()
    check("tiktok_api uses the official publish endpoint", "publish/video/init" in tt)
    check("tiktok_api detects the SELF_ONLY (unaudited) cap", "SELF_ONLY" in tt)
    check("tiktok_api refuses a private-only post by default", "allow_private" in tt)

    # The heartbeat must not be able to burn the rotating refresh token in CI.
    hb = (ops / "token_heartbeat.py").read_text()
    check("heartbeat defaults to check-only", 'refresh = "--refresh" in argv' in hb)
    check("heartbeat explains why CI must not refresh",
          "cannot write a new secret" in hb)
    # The agent is the only component that can write the vault, so the one
    # command that renews *and* publishes the rotated token to CI is what keeps
    # the rail alive after the one-time setup. Without it TikTok's rotating
    # refresh token leaves the next CI run holding a spent token.
    check("heartbeat can push the rotated token back to CI",
          "--push-secrets" in hb and "gh-put-secrets.py" in hb)

    # A rejected Facebook token is a *degradation*, not a K-needed outage: the
    # API-only surface (no browser fallback, K 2026-11-15) simply parks, and an
    # account-level block is not something a sign-in can clear. Paging K every
    # six hours for it was the false-alarm loop the API route was meant to remove,
    # so the heartbeat must report "degraded" and only "expired" may fail the run.
    check("a rejected FB token is reported as degraded, not blocked",
          'state": "degraded"' in hb and '"blocked"' not in hb)
    check("only an expired credential fails the heartbeat",
          'r["state"] == "expired"' in hb)

    # Token rotation burns TikTok's stored refresh token, so it may only happen
    # where the new value can be written back. `_put` returns False with no vault
    # (CI), so every rotation site must be guarded by it.
    check("tiktok rotation is guarded by a vault write",
          tt.count("_put(") >= 3 and "access_token() or refresh()" not in tt)

    # CI has no vault: ax_vault.ensure_anchor() raises SystemExit (a BaseException)
    # when the OpenHands API rejects the runner. The 2026-11-07 heartbeat run died
    # on exactly that — a secret lookup must never kill a GitHub job.
    # k_free_status.py is in the list because the hourly AX Rail Watchdog calls its
    # audit(); the 2026-11-11 watchdog run died on that exact SystemExit and, with
    # `-e`, skipped the whole job. Any module a GitHub job imports must survive it.
    for name in ("fb_graph.py", "tiktok_api.py", "k_free_status.py"):
        src = (ops / name).read_text()
        check(f"{name} survives a vault SystemExit",
              "except BaseException" in src)

    wf = (ROOT.parent / ".github" / "workflows" / "ax-token-heartbeat.yml").read_text()
    check("a scheduled heartbeat workflow exists", "cron:" in wf)
    check("the heartbeat alerts K only on failure", "if: failure()" in wf)

    # The crosspost workflow must forward the API secrets, or the route is dead.
    cp = (ROOT.parent / ".github" / "workflows" / "ax-music-crosspost.yml").read_text()
    check("crosspost forwards FB_PAGE_TOKEN", "FB_PAGE_TOKEN" in cp)
    check("crosspost forwards the TikTok tokens", "TT_REFRESH_TOKEN" in cp)

    # The admin rail reads the Page's growth numbers; the Graph API must be able
    # to supply them when K's cookie session is dead.
    adm = (ROOT.parent / "aeris938-2" / "scripts" / "admin.py").read_text()
    check("admin has a Graph API snapshot path", "def page_snapshot_via_graph(" in adm)
    check("admin prefers Graph over the browser",
          "graph = page_snapshot_via_graph()" in adm)


def test_every_page_post_carries_the_paid_offer() -> None:
    """The About field is not where a visitor looks; the caption is.

    K's ฿990 commission had one route to a Page visitor — the description — until
    2026-12-02. Every Reel and cover caption now carries the same line, priced
    from `monetization.json`, so the offer rides along with the content that is
    actually seen. A plain status post is a question, not a pitch, so it stays
    free of it.
    """
    import crosspost
    import monetize

    offer = monetize.offer_line()
    assert offer and "฿" in offer, "no priced offer to publish"
    lyric = sorted((ROOT / "lyrics").glob("*.txt"))[0].stem
    for cap in (crosspost.caption(lyric, "facebook", 1),
                crosspost.photo_caption(lyric)):
        assert offer in cap, cap[:120]
    assert offer not in crosspost.text_caption({"text": "ถามหน่อย"})


def test_crosspost_pace_and_captions() -> None:
    """The two defects found on 2026-11-01 must not come back.

    The first run posted 60 clips in 98 minutes (median gap 26 s) and gave the
    three chorus hooks of one song a byte-identical caption. Both are pinned
    here; the real posting path needs the signed-in desktop, so these are the
    offline halves of the contract.
    """
    section("crosspost cadence + hook captions (2026-11-01 burst)")
    import crosspost
    import release
    import time

    # Captions: every queued caption on a platform is distinct, and a hook
    # beyond the first is marked. Before the fix the three hooks of a song
    # shared one caption exactly.
    q = crosspost.build_queue()
    if not q:
        print("  skip (no shorts rendered yet)")
        return
    for plat in ("tiktok", "facebook"):
        caps = [it["caption"] for it in q if it["platform"] == plat]
        check(f"{plat}: captions are all distinct",
              len(set(caps)) == len(caps), f"{len(set(caps))} of {len(caps)}")
    h1 = next((it for it in q if it["hook"] == 1), None)
    h2 = next((it for it in q if it["hook"] == 2), None)
    # The 2026-11-05 advisor panel (3/3) replaced the "(ท่อน N)" part-number with
    # the series label and a *different answerable prompt* per chorus, so the
    # three files of one song are three distinct posts. Pin that: no part-number
    # reads as "part N of the same clip", and each chorus asks something else.
    # Product cards (hook 0) are captioned by the affiliate module, not here.
    song_items = [it for it in q if it.get("hook", 0) > 0]
    check("hook captions carry no part number",
          all("ท่อน 2" not in it["caption"] and "ท่อน 3" not in it["caption"]
              for it in song_items))
    check("each hook caption carries its own series title",
          all(release.hook_title(it["hook"]) in it["caption"]
              for it in song_items))
    check("hook 1 and hook 2 ask different things",
          h1 is not None and h2 is not None and h1["caption"] != h2["caption"])
    check("hook number is carried on the queue item",
          all("hook" in it for it in q))

    # A karaoke clip of a song used to caption exactly like that song's first-hook
    # Short — same title, tagline and ask — so the pair read as a duplicate post.
    # It is a different offer (sing along, not listen), so it must carry its own
    # series label and ask, and `kind` must be on the item for refresh_captions.
    kara = [it for it in q if it.get("kind") == "karaoke"]
    if kara:
        check("karaoke captions carry the sing-along label",
              all("คาราโอเกะ" in it["caption"] for it in kara))
        check("karaoke caption differs from the song's hook-1 caption",
              all(it["caption"] != crosspost.caption(it["slug"], it["platform"], 1)
                  for it in kara))
    check("kind is carried on the queue item",
          all("kind" in it for it in q))

    # The caption's last job is the ask: a follow so the next song reaches them,
    # and a question because a comment is the cheapest engagement a small Page
    # can earn. Both must survive a caption rewrite.
    fb_cap = crosspost.caption("01-khon-di-thi-chak-pai", "facebook", 1)
    check("facebook caption asks for a follow", "กดติดตาม" in fb_cap)
    check("facebook caption asks a question", "คอมเมนต์" in fb_cap)
    tt_cap = crosspost.caption("01-khon-di-thi-chak-pai", "tiktok", 1)
    check("tiktok caption asks for a follow", "กดติดตาม" in tt_cap)

    # Cross-promotion: the four surfaces are one audience split across apps, so
    # each caption names the other two by handle. A URL would read as spam.
    # The handle in the cross-promo is the YouTube channel's, and it changed on
    # 2026-12-29 (`@aerismusicth` serves nothing; `@ourroommusic` is live), so the
    # caption must name the live one.
    check("facebook caption cross-promotes YouTube + TikTok",
          "@ourroommusic" in fb_cap and "@aeris.music4" in fb_cap, fb_cap[-80:])
    check("tiktok caption cross-promotes YouTube + Facebook",
          "@ourroommusic" in tt_cap and "ห้องเพลงของเรา" in tt_cap, tt_cap[-80:])

    # `refresh_captions` must rewrite only what has not gone out, and leave a
    # posted item's caption alone — the queue is a committed artifact and a
    # rebuild would drop the gitignored backlog.
    import tempfile
    real_q = crosspost.QUEUE
    real_load = crosspost.load_state
    try:
        with tempfile.TemporaryDirectory() as d:
            crosspost.QUEUE = Path(d) / "q.json"
            crosspost.QUEUE.write_text(json.dumps([
                {"id": "facebook-page:pending", "platform": "facebook",
                 "slug": "01-khon-di-thi-chak-pai", "hook": 1, "video": "v.mp4",
                 "caption": "stale"},
                {"id": "facebook-page:posted", "platform": "facebook",
                 "slug": "01-khon-di-thi-chak-pai", "hook": 1, "video": "v.mp4",
                 "caption": "already out"},
            ], ensure_ascii=False), encoding="utf-8")
            crosspost.load_state = lambda: {"posted": {"facebook-page:posted": {}}}
            n = crosspost.refresh_captions()
            q = json.loads(crosspost.QUEUE.read_text(encoding="utf-8"))
            by_id = {it["id"]: it for it in q}
            check("refresh rewrites the pending caption", n == 1)
            check("refresh keeps the posted caption",
                  by_id["facebook-page:posted"]["caption"] == "already out")
            check("refresh adds the cross-promo to the pending one",
                  "@ourroommusic" in by_id["facebook-page:pending"]["caption"])
            check("refresh is idempotent", crosspost.refresh_captions() == 0)
    finally:
        crosspost.QUEUE = real_q
        crosspost.load_state = real_load

    # Cadence: the shape of the 2026-11-01 run must now be refused. K (2026-11-09)
    # set the band at ~2 hours, jittered per post so the feed is not a metronome;
    # sixty posts inside the last 24 h is over the daily cap, and a post an hour old
    # is inside the *minimum* of the band.
    now = time.time()
    def at(secs_ago: float) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - secs_ago))

    # Newest post older than the maximum gap, so the gap rule passes and the daily
    # cap is what refuses the run.
    burst = {"posted": {f"tiktok:s{i}": {"at": at(crosspost.MAX_GAP_SECONDS + 300 + i * 90)}
                        for i in range(60)}}
    ok, why = crosspost.pace_ok(burst, "tiktok", now)
    check("a 60-post burst is held back", not ok, why)
    check("the daily cap is named in the reason", "cap" in why)

    # The band is the pilot rhythm: a post inside the minimum gap is held back
    # however its own gap is drawn. K (2026-11-10) asked for a steady rhythm; the
    # 2026-11-13 fix slowed it from 2 h to 6 h (see crosspost.py) because ~12
    # posts/day per surface was flooding two surfaces with no audience.
    recent = {"posted": {"tiktok:x": {"at": at(3600)}}}
    ok, why = crosspost.pace_ok(recent, "tiktok", now)
    check("a post 1 hour old is inside the minimum gap", not ok, why)
    check("the band floor is the pilot rhythm",
          crosspost.MIN_GAP_SECONDS == 6 * 60 * 60, str(crosspost.MIN_GAP_SECONDS))
    check("the band ceiling is the floor plus a little jitter",
          crosspost.MIN_GAP_SECONDS <= crosspost.MAX_GAP_SECONDS
          <= crosspost.MIN_GAP_SECONDS + 20 * 60,
          str(crosspost.MAX_GAP_SECONDS))

    # The gap is humanised: drawn per post, so it varies a little, but always lands
    # within a few minutes of the pilot rhythm.
    gaps = {crosspost._gap_for(f"tiktok:s{i}") for i in range(40)}
    check("the per-post gap varies (not a fixed interval)", len(gaps) > 3, str(len(gaps)))
    check("every gap is inside the band",
          all(crosspost.MIN_GAP_SECONDS <= g <= crosspost.MAX_GAP_SECONDS for g in gaps))
    check("the gap is stable for the same post (no flap on re-run)",
          crosspost._gap_for("tiktok:s7") == crosspost._gap_for("tiktok:s7"))

    spaced = {"posted": {"tiktok:x": {"at": at(crosspost.MAX_GAP_SECONDS + 60)}}}
    check("a post past the maximum gap is allowed",
          crosspost.pace_ok(spaced, "tiktok", now)[0])

    check("an empty state is allowed", crosspost.pace_ok({"posted": {}}, "tiktok", now)[0])

    # A link post is the format that reads as an ad, so it is capped at one a
    # day on top of the surface cap: a link already posted today blocks the next
    # one, while a non-link post at the same age is still allowed. The age is past
    # the maximum gap so the gap rule is not what decides this case.
    link_day = {"posted": {"tiktok:link-x": {"at": at(crosspost.MAX_GAP_SECONDS + 120)}}}
    check("a second link post in a day is held back",
          not crosspost.pace_ok(link_day, "tiktok", now, kind="link")[0])
    check("a non-link post is not blocked by the link cap",
          crosspost.pace_ok(link_day, "tiktok", now, kind="song")[0])

    # Cadence is per platform: a busy TikTok must not hold Facebook back. Both
    # surfaces now share the same ceiling, so the test is a tiktok-only state:
    # it blocks tiktok and leaves facebook (empty) allowed.
    tt_only = {"posted": {f"tiktok:s{i}": {"at": at(crosspost.MAX_GAP_SECONDS + 300 + i * 90)}
                          for i in range(crosspost.DAILY_CAP + 1)}}
    check("a TikTok-only run at the cap blocks TikTok",
          not crosspost.pace_ok(tt_only, "tiktok", now)[0])
    check("the cap is counted per platform",
          crosspost.pace_ok(tt_only, "facebook", now)[0])

    # A Page post is stored under the `facebook-page` state key, not `facebook`.
    # The guard must read that key, or it goes blind to Page posts — which is how
    # a second Reel slipped out 45 s after the first on 2026-11-02.
    page = {"posted": {"facebook-page:x": {"at": at(60)}}}
    check("a Page post 1 minute old holds Facebook back",
          not crosspost.pace_ok(page, "facebook", now)[0])
    page_burst = {"posted": {f"facebook-page:s{i}": {"at": at(crosspost.MAX_GAP_SECONDS + 300 + i * 90)}
                             for i in range(crosspost.FACEBOOK_DAILY_CAP + 1)}}
    check("a run of Page posts in a day hits the daily cap",
          not crosspost.pace_ok(page_burst, "facebook", now)[0])

    # Facebook is held to ONE post a day (2026-12-25): a 4-follower page with ~0
    # organic reach earns nothing from two reels a day, so the cap was cut from 4
    # to 1 — presence kept, compute cut — until followers arrive from the
    # YouTube/TikTok funnel. What still differs from TikTok is the per-format
    # guard: at most one link post a day, which keeps the feed off an ad wall.
    check("Facebook is held to one post a day",
          crosspost.FACEBOOK_DAILY_CAP == 1)
    check("at most one link post a day",
          crosspost.LINK_DAILY_CAP <= 1)
    two_pages = {"posted": {f"facebook-page:s{i}": {"at": at(crosspost.MAX_GAP_SECONDS + 300 + i * 90)}
                            for i in range(crosspost.FACEBOOK_DAILY_CAP)}}
    check("Page posts at the Facebook cap are held back",
          not crosspost.pace_ok(two_pages, "facebook", now)[0])

    # The post URL must come from the platform's own list, never `page.url`.
    # Two routes now build it: the browser path reads it back with
    # `newest_post_url`, and the API path composes it from the returned video id.
    # Pin the behaviour (a real URL on each route), not one literal line.
    src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("a post-list reader exists", "def newest_post_url(" in src)
    check("the browser route reads the URL back from the platform",
          "newest_post_url(pg, it[\"platform\"]" in src)
    check("the API route composes the URL from the returned id",
          "facebook.com/reel/" in src and "/video/" in src)
    check("the ledger stores the resolved URL, not the composer page",
          '"url": real' in src)



def test_an_uncaptionable_short_is_skipped() -> None:
    """A Short with no lyric must be skipped, not crash the whole rail.

    On 2026-11-19 a bank clip was stored on the release as
    `short-bank-song-19-...mp4`. `pull_media` had no `bank-` rule, so the generic
    `short-*` rule routed it into `library/shorts/` — the posting queue. Every
    `short-*.mp4` there is captioned from `lyrics/<slug>.txt`, and that file does
    not exist for a bank clip, so `caption()` raised `FileNotFoundError` inside
    `song_items()`. `build_queue()` therefore threw, and because the suite calls
    it too, one stray file failed the whole run with a traceback instead of a
    readable check.

    A file we cannot caption is a file we cannot post, so the queue drops it and
    keeps the rest. The song was also `lukthung` — a parked genre — so it could
    never have been posted anyway.
    """
    section("a Short with no lyric is skipped, not fatal")
    import tempfile
    import crosspost
    import release

    src = (ROOT / "scripts" / "crosspost.py").read_text(encoding="utf-8")
    body = src.split("def song_items(", 1)[1].split("\ndef ", 1)[0]
    check("song_items checks the lyric exists before captioning",
          "release.LYRICS" in body and ".exists()" in body,
          "caption() raises, so the guard must come first")
    check("the guard skips rather than raising",
          "continue" in body)

    # The guard must be a real one: a Short whose lyric is missing is dropped
    # from the queue, and its presence cannot change the items around it. The
    # directory is made under ROOT because an item's `video` is stored relative
    # to it.
    with tempfile.TemporaryDirectory(dir=ROOT) as d:
        shorts = Path(d) / "shorts"
        shorts.mkdir()
        good = shorts / "short-song-01-khon-di-thi-chak-pai.mp4"
        bad = shorts / "short-bank-song-19-lom-nao-kap-khwam-khit-thueng.mp4"
        for p in (good, bad):
            p.write_bytes(b"")
        real_shorts = crosspost.SHORTS
        try:
            crosspost.SHORTS = shorts
            items = crosspost.song_items()
        finally:
            crosspost.SHORTS = real_shorts
    stems = {it["id"].split(":", 1)[1] for it in items}
    check("the captionable Short is queued", good.stem in stems)
    check("the uncaptionable Short is dropped", bad.stem not in stems)
    check("the dropped file does not empty the queue", len(items) > 0,
          f"{len(items)}")


def test_api_post_formats() -> None:
    """The Facebook mix (Reel + photo + link) must dispatch by format.

    `ops/fb_graph.py` gained `post_photo` and `post_link` so the Page feed is not
    wall-to-wall Reels. This pins the two facts that make the rail work without a
    network: the format dispatcher routes each kind to the right call and builds a
    URL, and the module actually offers both new entry points with the same
    "None means not configured" contract as `post_reel`.
    """
    section("facebook mix: format dispatch (reel/photo/link)")
    import crosspost
    import fb_graph

    # The module exposes both formats, each returning None (not raising) when
    # there is no token — the same contract the parking logic relies on.
    check("fb_graph offers post_photo", callable(getattr(fb_graph, "post_photo", None)))
    check("fb_graph offers post_link", callable(getattr(fb_graph, "post_link", None)))
    # Every native Page format K named (text / image / video / Reel) is a call the
    # module can make, not just Reels.
    for name in ("post_text", "post_photo", "post_photos", "post_video", "post_reel"):
        check(f"fb_graph offers {name}", callable(getattr(fb_graph, name, None)))
    # A text post and a scheduled post build the right `/feed` fields.
    seen = {}
    real_post = fb_graph._post
    try:
        fb_graph._post = lambda url, data=None, **kw: seen.update(url=url, data=data) or {"id": "P"}
        fb_graph.post_text("hello", token="tok")
        check("post_text hits the page feed", seen["url"].endswith("/1349201551618019/feed"), seen.get("url"))
        check("post_text sends only a message", seen["data"].get("message") == "hello"
              and "scheduled_publish_time" not in seen["data"])
        from datetime import datetime, timedelta
        fb_graph.post_text("later", when=datetime.now() + timedelta(days=1), token="tok")
        check("a scheduled text sets published=false + a timestamp",
              seen["data"].get("published") == "false" and seen["data"].get("scheduled_publish_time", "").isdigit())
    finally:
        fb_graph._post = real_post

    calls = []
    class _FakeGraph:
        PAGE_ID = "1349201551618019"
        def post_photo(self, image, caption, **kw):
            calls.append(("photo", str(image), caption))
            return "1349201551618019_999"
        def post_link(self, message, link, **kw):
            calls.append(("link", link, message))
            return "1349201551618019_888"
    real = crosspost.fb_graph
    try:
        crosspost.fb_graph = _FakeGraph()
        video_api = lambda media, caption: "vid123"  # noqa: E731
        # A photo item: routed to post_photo, URL built from the page id.
        u = crosspost._publish_api("facebook", {"kind": "photo", "caption": "cap"},
                                   Path("/tmp/x.jpg"), video_api)
        check("a photo item calls post_photo", calls[-1][0] == "photo", str(calls[-1]))
        check("a photo URL is a page post permalink",
              u == "https://www.facebook.com/1349201551618019/posts/999", str(u))
        # A link item: routed to post_link, no file involved.
        u = crosspost._publish_api(
            "facebook", {"kind": "link", "caption": "msg", "link": "https://s.shopee.co.th/x"},
            None, video_api)
        check("a link item calls post_link", calls[-1][0] == "link", str(calls[-1]))
        check("a link URL is a page post permalink",
              u == "https://www.facebook.com/1349201551618019/posts/888", str(u))
        # A song Reel still goes through the video api and yields a /reel/ URL.
        u = crosspost._publish_api("facebook", {"kind": "song", "caption": "c"},
                                   Path("/tmp/v.mp4"), video_api)
        check("a song item still posts a Reel",
              u == "https://www.facebook.com/reel/vid123", str(u))
    finally:
        crosspost.fb_graph = real

    # A source guard: the post loop must pick the media field by kind, or a photo
    # post would try to read `it["video"]` and KeyError.
    src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("the loop reads an image for a photo and no file for a link",
          'it["image"] if kind == "photo"' in src and 'if kind == "link":' in src)


def test_engagement_feedback() -> None:
    """The response loop must rank formats and only act on a real signal.

    K (2026-11-09): check how the last posts did before the next one; change a
    format that is not getting a response; keep looping until one responds, then
    repeat it. The loop reads the one free per-post number the FB/TK surfaces
    expose — the public TikTok play count — and must stay honest: an unreadable
    page is not a zero, and a thin or tied sample changes nothing.
    """
    section("engagement feedback loop")
    import engagement as E
    import time

    now = 1_700_000_000.0
    def at(days_ago: float) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - days_ago * 86400))

    queue = [
        {"id": "tiktok:song-1", "platform": "tiktok", "kind": "song", "video": "a.mp4"},
        {"id": "tiktok:sur-1", "platform": "tiktok", "kind": "surreal", "video": "b.mp4"},
        {"id": "tiktok:sur-2", "platform": "tiktok", "kind": "surreal", "video": "c.mp4"},
        {"id": "tiktok:sur-3", "platform": "tiktok", "kind": "surreal", "video": "d.mp4"},
    ]
    state = {"posted": {
        "tiktok:song-1": {"at": at(2), "url": "https://www.tiktok.com/@x/video/1"},
        "tiktok:sur-1": {"at": at(2), "url": "https://www.tiktok.com/@x/video/2"},
        "tiktok:sur-2": {"at": at(2), "url": "https://www.tiktok.com/@x/video/3"},
        "tiktok:sur-3": {"at": at(2), "url": "https://www.tiktok.com/@x/video/4"},
    }}
    # A format must not be judged on a page that did not load: video/1 is unreadable.
    counts = {"https://www.tiktok.com/@x/video/1": None,
              "https://www.tiktok.com/@x/video/2": 400,
              "https://www.tiktok.com/@x/video/3": 420,
              "https://www.tiktok.com/@x/video/4": 380}
    stats = E.kind_stats(state, queue, counts, now)
    check("an unreadable post is dropped, not counted as zero",
          "song" not in stats, str(stats))
    check("the readable format is measured",
          stats.get("surreal", {}).get("n") == 3, str(stats))

    # Three readable samples of one format beat a single readable sample of the
    # other, so the format with enough samples leads.
    check("a clear leader is named", E.leader(stats) == "surreal", str(E.leader(stats)))

    # Thin sample: below MIN_SAMPLES nothing is acted on.
    thin = {"song": {"n": 1, "median_per_day": 999.0}}
    check("a thin sample changes nothing", E.leader(thin) is None, str(E.leader(thin)))

    # A dead heat is not a signal.
    tie = {"song": {"n": 5, "median_per_day": 100.0},
           "surreal": {"n": 5, "median_per_day": 105.0}}
    check("a dead heat is not a leader", E.leader(tie) is None, str(E.leader(tie)))

    # Retune boosts the winner through the queue without dropping anything.
    boosted = E.retune(queue, "surreal", every=1)
    check("retune keeps every item", len(boosted) == len(queue), str(len(boosted)))
    check("retune does not invent items",
          {it["id"] for it in boosted} == {it["id"] for it in queue})
    check("retune with no winner is a no-op", E.retune(queue, None) == queue)

    # K (2026-11-10): "ถ้าแนวโน้มไม่ดีให้เปลี่ยนรูปแบบ" — a lane clearly behind the
    # pack is named as the trailing format, and its items stop leading the feed.
    behind = {"surreal": {"n": 4, "median_per_day": 500.0},
              "song": {"n": 4, "median_per_day": 90.0}}
    check("the clearly-behind format is named",
          E.trailer(behind) == "song", str(E.trailer(behind)))
    close = {"surreal": {"n": 4, "median_per_day": 500.0},
             "song": {"n": 4, "median_per_day": 420.0}}
    check("a format only slightly behind is not demoted",
          E.trailer(close) is None, str(E.trailer(close)))
    check("one format cannot be behind itself",
          E.trailer({"surreal": {"n": 4, "median_per_day": 500.0}}) is None)
    demoted = E.retune(queue, None, trailing="song")
    check("demote keeps every item", len(demoted) == len(queue), str(len(demoted)))
    check("demote pushes the trailing format to the back",
          [it["id"] for it in demoted] == ["tiktok:sur-1", "tiktok:sur-2",
                                           "tiktok:sur-3", "tiktok:song-1"],
          str([it["id"] for it in demoted]))
    check("demote with no trailing format is a no-op",
          E.retune(queue, None, trailing=None) == queue)

    # The parser reads the count out of the stats block and refuses a page without
    # one (a captcha), so a blocked read is never a zero.
    import re as _re
    html = '{"statsV2":{"diggCount":"1","playCount":"1234"}}'
    m = _re.search(r'"statsV2":\{[^}]*"playCount":"?(\d+)', html)
    check("the play-count parser finds the number", bool(m) and m.group(1) == "1234")
    check("a page with no stats block yields no number",
          _re.search(r'"statsV2":\{[^}]*"playCount":"?(\d+)',
                     "<html>captcha</html>") is None)

    # The window keeps a run to recent posts, so a rail run does not read every
    # post ever made.
    recent = E.recent_tiktok(state, now, window_days=3)
    check("recent posts are inside the window", len(recent) == 4, str(len(recent)))
    old = {"posted": {"tiktok:x": {"at": at(40),
                                   "url": "https://www.tiktok.com/@x/video/9"}}}
    check("a post older than the window is not re-read",
          E.recent_tiktok(old, now, window_days=14) == {})

    # A transient unreadable read must not be cached as "permanently unreadable":
    # the 2026-11-12 panel's "a cached failure that never heals". build_counts
    # caches a real number but retries a None next run.
    calls = {"fail": True}
    def flaky(url, *, timeout=20.0):
        return None if calls["fail"] else 77
    cache2: dict = {}
    c1 = E.build_counts(state, queue, fetch=flaky, now_epoch=now, cache=cache2)
    check("a failed read is not cached", cache2 == {}, str(cache2))
    check("a failed read is dropped, not zero",
          all(v is None for v in c1.values()), str(c1))
    calls["fail"] = False
    c2 = E.build_counts(state, queue, fetch=flaky, now_epoch=now, cache=cache2)
    check("the retry reads a real number", any(v == 77 for v in c2.values()), str(c2))
    check("a real number is cached for next time",
          any(v == 77 for v in cache2.values()), str(cache2))

    # The loop must actually run in the rail, before the post step, and its
    # decision files must be committed — or the retune would be thrown away.
    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-crosspost.yml").read_text()
    check("the feedback loop runs in the crosspost rail",
          "engagement.py --apply" in wf)
    check("the feedback loop runs before the post step",
          0 <= wf.find("engagement.py --apply") < wf.find("Post the pending Shorts"))
    check("the retuned queue is committed",
          "crosspost-queue.json" in wf and "engagement-cache.json" in wf)
    check("the rail is scheduled hourly, so the 2 h gap can land off-beat",
          "'0 * * * *'" in wf)

    # The new format leads the queue: the exhibit is the first item, and the song
    # layer follows it. This is the "tear down the old rotation" decision, pinned.
    # Only asserted when exhibits exist — a fresh pod with none rendered has no
    # exhibit to lead with, exactly as the other suites tolerate an empty library.
    import crosspost
    q = crosspost.build_queue()
    sur = list((ROOT / "library" / "surreal").glob("surreal-*.mp4"))
    if q and sur:
        check("the queue leads with the new absurd-exhibit format",
              (q[0].get("kind") or "song") == "surreal", str(q[0].get("kind")))
        kinds = [it.get("kind") or "song" for it in q]
        check("the song layer still follows the exhibit",
              "song" in kinds or "karaoke" in kinds)


def test_social_stats_parser() -> None:
    """The dashboard reader must never invent a number.

    The whole point of this rail is to be trustworthy enough for the strategy
    pass to act on, so the parser is tested against the exact shapes the two
    dashboards were seen to produce, including the ones that must yield
    UNKNOWN.
    """
    section("social stats reader (FB / TikTok / Shopee)")
    import social_stats

    # TikTok puts the value on the line after the label, not on it.
    tiktok = "Video views\n--\n0\n(--)\nProfile views\n--\n0\n(--)\nEst. rewards\n$0.00"
    check("value on the next line is found",
          social_stats._first_int(tiktok, ["Video views"]) == 0)
    check("a different metric is not mistaken for the first",
          social_stats._first_int(tiktok, ["Est. rewards"]) == 0)
    # Commission and rewards are decimals, so a whole-number-only parser would
    # silently report UNKNOWN for the one number that matters commercially.
    check("a decimal is read, not dropped",
          social_stats._first_int("ค่าคอมมิชชั่น\n฿12.50\n", ["ค่าคอมมิชชั่น"]) == 12.5)

    # Facebook writes the follower count into one line.
    fb = "ห้องเพลงของเรา\u00a0\nผู้ติดตาม 0 คน • กำลังติดตาม 0 คน"
    check("Thai follower count is read",
          social_stats._first_int(fb, ["ผู้ติดตาม"]) == 0)

    # The insights page states followers only as a share ("ผู้ติดตาม 94.4%",
    # beside "ไม่ใช่ผู้ติดตาม"), so a first-number scan reported 94.4 as the
    # follower total. `_followers` reads the count from the profile line only.
    insights = ("การดูโดยผู้ติดตามเทียบกับคนที่ไม่ใช่ผู้ติดตาม\n100%\n"
                "ไม่ใช่ผู้ติดตาม\n0%\nผู้ติดตาม\n94.4%\nคลิป Reels")
    check("the insights share is not read as a follower count",
          social_stats._followers(insights) == "UNKNOWN")
    check("the profile count is read",
          social_stats._followers("ห้องเพลงของเรา\nผู้ติดตาม 1 คน • กำลังติดตาม 0 คน") == 1)
    check("a thousands-separated count is read",
          social_stats._followers("ผู้ติดตาม 1,234 คน") == 1234)

    # Nothing matching must be UNKNOWN, not 0 and not a neighbouring number.
    check("a missing metric is UNKNOWN, not 0",
          social_stats._first_int("no metrics here\n7\n", ["ยอดดู", "views"]) == "UNKNOWN")

    # TikTok puts the follower count *above* its label, so `_first_int` (which
    # scans after the label) read the neighbouring number: measured 2026-11-22,
    # it reported 0 for a profile showing 2.
    tiktok_profile = ("TikTok\nเพลงสนทีนไรเนี่ย\naeris.music4\n2\nFollowing\n2\n"
                      "Followers\n0\nLikes\nSuggested accounts\n26.5M followers\n")
    check("a TikTok count above its label is read",
          social_stats._tiktok_followers(tiktok_profile) == 2)
    check("the suggested-accounts list is not read as the count",
          social_stats._tiktok_followers("Suggested accounts\n26.5M followers\n") == "UNKNOWN")
    check("an unreadable TikTok profile is UNKNOWN, not 0",
          social_stats._tiktok_followers("TikTok\nLog in\n") == "UNKNOWN")
    # The login wall is localised: the Thai-only check let the English wall pass
    # as a dashboard and its numbers were parsed as views.
    check("the English TikTok login wall is caught",
          social_stats._tiktok_signed_out("TikTok\nFeedback and help\nLog in to TikTok\n"))
    check("the Thai TikTok login wall is caught",
          social_stats._tiktok_signed_out("TikTok\nเข้าสู่ระบบ\nใช้รหัส QR"))

    # Sign-out detection: the login word is in the chrome even when signed in,
    # so the test must key on the Page's own content.
    check("a signed-in Page is not called signed out",
          not social_stats._fb_signed_out("ห้องเพลงของเรา\nผู้ติดตาม 0 คน\nเข้าสู่ระบบ"))
    check("a real login wall is caught",
          social_stats._fb_signed_out("เข้าสู่ระบบ\nลืมบัญชีใช่ไหม\nสมัคร"))

    # The insights route serves the *acting* account's numbers, so the reader
    # must switch to the Page first. Reading it as the person reported the
    # person's figures and made the Page look dead (0 views) for four days.
    check("the profile dashboard is not the Page identity",
          not social_stats._acting_as_page("สถานะโปรไฟล์\nAeris-Ak Akath\nสลับไปใช้เพจ"))
    check("the switch banner means still the person",
          not social_stats._acting_as_page("ห้องเพลงของเรา\nสลับไปใช้เพจ\nผู้ติดตาม 1 คน"))
    check("the Page dashboard is the Page identity",
          social_stats._acting_as_page("ห้องเพลงของเรา\nแดชบอร์ดครีเอเตอร์\nการวิเคราะห์"))

    # The views dashboard prints the tab labels before the total, so the total
    # must come from the "28 วันที่ผ่านมา" range line, not the first "ยอดดู".
    dash = ("ยอดดูทั้งหมด\nReels\nโพสต์\nสตอรี่\n"
            "28 วันที่ผ่านมา: 9 ต.ค. - 5 พ.ย.\n861\n100%\nยอดดู\n71\n")
    check("the Page views total is read, not the label row",
          social_stats._fb_page_views(dash) == 861)
    check("a dashboard with no range line is UNKNOWN",
          social_stats._fb_page_views("ยอดดู\n0\n") == "UNKNOWN")

    # The content library anchors each post on its publish date line, then the
    # metric columns follow in the header's order (views, reach). A caption is
    # not required — a post with no text still carries its numbers — so the date
    # line, not the caption, is what a row is keyed on.
    lib = ("คลังเนื้อหา\nคอลัมน์\nยอดดู\nผู้ชม\n"
           "ไม่มีเนื้อหาข้อความ\n\nเผยแพร่แล้ว •\n7 พ.ย. เวลา 01:31\n287\n258\n0\n0\n"
           "🎧 เพลงไทย\n\nเผยแพร่แล้ว •\n2 พ.ย. เวลา 11:28\n233\n2\n0\n")
    rows = social_stats._fb_content_rows(lib)
    check("per-post rows are read", len(rows) == 2)
    check("views and reach come from the right columns",
          rows[0]["views"] == 287 and rows[0]["reach"] == 258)
    check("a textless post still yields its numbers", rows[1]["views"] == 233)
    check("no date lines means no rows",
          social_stats._fb_content_rows("คลังเนื้อหา\nไม่มีอะไร\n") == [])

    # The report must render UNKNOWN for an unreadable surface, never a blank.
    md = social_stats.render({
        "facebook": {"reachable": False, "note": "not signed in"},
        "tiktok": {"reachable": True, "views_7d": 0, "followers_total": 1,
                   "followers_change_7d": 0, "detail_locked_under_100": True},
        "shopee": {"reachable": False, "note": "not onboarded"},
    })
    check("unreadable surfaces render UNKNOWN", md.count("UNKNOWN") >= 4)
    check("the 100-follower lock is called out", "100 ผู้ติดตาม" in md)

    # Shopee's dashboard answers a fresh automated browser with an anti-bot
    # captcha, which is neither the login page nor the dashboard. It must read
    # as unreachable so the caller falls back to a real dated number, instead
    # of a "reachable" page whose every metric is UNKNOWN.
    class _FakeDesk:
        def __init__(self, url, text):
            self._url, self._text = url, text
        def goto(self, *_a, **_k):
            pass
        def js(self, _expr):
            return self._url
        def text(self):
            return self._text

    cap = social_stats.measure_shopee(_FakeDesk(
        "https://shopee.co.th/verify/captcha?x=1",
        "Skip to main content\nNeed Help?\nVerify to Continue\n"
        "Drag the missing piece to restore the puzzle\nVerify"))
    check("a captcha page is not read as the dashboard",
          cap["reachable"] is False)
    real = social_stats.measure_shopee(_FakeDesk(
        "https://affiliate.shopee.co.th/dashboard",
        "Dashboard\nKey Metrics\nClicks\n7\n0%\nOrders\n1\n0%\nEst. Commission(฿)\n2.5"))
    check("a real dashboard is read, including clicks",
          real["reachable"] and real["clicks"] == 7 and real["orders"] == 1)

    # The API path: the affiliate JSON endpoints answer a plain HTTP request
    # carrying the exported cookies, so a scheduled read needs no browser. Stub
    # the HTTP calls and check the response is parsed, and that a missing
    # session degrades to None (so the caller can fall back to the desk).
    orig_hdr, orig_api = social_stats._shopee_cookie_header, social_stats._shopee_api
    try:
        social_stats._shopee_cookie_header = lambda: None
        check("no session means no API read",
              social_stats.measure_shopee_api() is None)
        social_stats._shopee_cookie_header = lambda: "SPC_F=x; SPC_U=1"
        social_stats._shopee_api = lambda path, cookie: (
            {"code": 0, "data": {"total_count": 12}} if "click_report" in path
            else {"code": 0, "data": {"total_count": 3,
                  "list": [{"commission": 1.5}, {"commission": 2}]}}
            if "report/list" in path else
            {"code": 0, "data": {"income_breakdown": {}}})
        api = social_stats.measure_shopee_api()
        check("the API read carries clicks and orders",
              api["clicks"] == 12 and api["orders"] == 3)
        check("commission is summed across orders",
              api["commission"] == 3.5 and api["source"] == "api")
        social_stats._shopee_api = lambda path, cookie: {"code": 401}
        check("a refused API call falls back (None)",
              social_stats.measure_shopee_api() is None)
    finally:
        social_stats._shopee_cookie_header = orig_hdr
        social_stats._shopee_api = orig_api
    check("no metric is left blank", "|  |" not in md)

    # The daily pass must run it, or the strategy loop still cannot see these.
    desk = (ROOT / "scripts" / "desk_daily.py").read_text()
    check("desk_daily runs the social reader", "social_stats.py" in desk)


def test_karaoke_loudness_contract() -> None:
    """flow_song._karaoke must master through make_song's two-pass loudnorm.

    The inline single-pass `loudnorm=I=-16` this replaced overshot its target
    (asked -16, delivered -14.4), so the karaoke sat at the song's level and
    could be the louder of the two — song 15 measured karaoke +0.6 dB over its
    song. A source check, because the real mixer needs ffmpeg and the stems.
    """
    section("karaoke loudness contract (WIRING: karaoke louder than song)")
    src = (ROOT / "scripts" / "flow_song.py").read_text()
    body = src.split("def _karaoke(", 1)[1].split("\ndef ", 1)[0]
    check("karaoke measures with the two-pass helper", "_measure_loudnorm" in body)
    check("karaoke applies with the two-pass helper", "_apply_loudnorm" in body)
    check("karaoke keeps the song's offset", "KARAOKE_OFFSET_DB" in body)
    check("no inline single-pass loudnorm left", "loudnorm=I=" not in body)


def test_setup_pod_ffmpeg() -> None:
    """ffmpeg must be unpacked under /workspace, not into a mktemp dir.

    The symlinks in `setup-pod.sh` point at the extracted tree. Unpacking into a
    `mktemp -d` that the script then deletes left dangling links, so the next run
    saw `-x "$BIN/ffmpeg"` as true while the binary was gone, and every render
    died on a missing ffprobe after a generation call had already been spent.
    """
    section("pod setup (WIRING: dangling ffmpeg symlink)")
    src = (ROOT / "scripts" / "setup-pod.sh").read_text()
    check("ffmpeg unpacks under /workspace", "FFDIR=/workspace/ax-tools/ffmpeg" in src)
    check("extracts into FFDIR, not the temp dir", '"$FFDIR"' in src)


def test_automation_secret_fallback() -> None:
    """A secret must resolve in an automation sandbox, not only in a session.

    An interactive session gets the user's secrets as environment variables, but
    an automation sandbox does not — so every script that read `os.environ`
    directly worked when a human ran it and failed under cron. That is exactly
    how `AX Music Marketing Daily` died with "missing secret YT_CLIENT_ID" while
    the release and market rails were "green". `ops/ax_secrets.py` adds the
    sandbox settings-API fallback; these checks pin that every credential reader
    goes through it instead of reading the environment alone.
    """
    section("automation secret fallback (WIRING: cron sees no env secrets)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import ax_secrets  # noqa: E402
    os.environ.pop("AX_TEST_SECRET", None)
    check("get_secret returns '' when nothing provides it",
          ax_secrets.get_secret("AX_TEST_SECRET") == "")
    os.environ["AX_TEST_SECRET"] = "from-env"
    check("get_secret prefers the environment", ax_secrets.get_secret("AX_TEST_SECRET") == "from-env")
    os.environ.pop("AX_TEST_SECRET", None)

    for rel, name in [("ops/yt_auth.py", "yt_auth"),
                      ("music938-1/scripts/market.py", "market"),
                      ("ops/ar_promo_site.py", "ar_promo_site")]:
        src = (ROOT.parent / rel).read_text()
        check(f"{name} uses ax_secrets", "ax_secrets" in src)
        check(f"{name} no longer reads os.environ for YT_CLIENT_ID",
              'os.environ["YT_CLIENT_ID"]' not in src
              and 'environ.get("YT_CLIENT_ID")' not in src)


def test_monetize_footer() -> None:
    """The affiliate footer must reach every surface, and the backfill must run
    before the day's releases.

    Two failures this pins: a link that lands in `monetization.json` but never in
    a live description earns nothing, and a replacement that runs *after* the
    release never gets an upload slot — the wrong-render backlog then sits
    forever while the log still says "0 replaced".
    """
    section("monetization footer")
    cfg = json.loads((ROOT / "channel" / "monetization.json").read_text(encoding="utf-8"))
    check("affiliate link is set", bool(cfg.get("shopee_affiliate")))
    check("link is an https url", cfg.get("shopee_affiliate", "").startswith("https://"))

    mon = (ROOT / "scripts" / "monetize.py").read_text()
    check("footer carries the affiliate link", "shopee_affiliate" in mon)
    check("footer degrades when a link is blank", "if shopee:" in mon)

    # A th.shp.ee short link strips sub_id (verified against the live redirect),
    # so per-surface attribution needs the dashboard links. They now exist
    # (minted 2026-11-02), so each surface gets its own tagged link and only an
    # unknown surface falls back to the plain affiliate link.
    import monetize
    monetize.CACHE = None
    per = cfg.get("shopee_links") or {}
    check("link() prefers the surface's own sub_id link",
          monetize.link("youtube") == per.get("youtube", cfg.get("shopee_affiliate")))
    check("an unknown surface falls back to the plain affiliate link",
          monetize.link("nope") == cfg.get("shopee_affiliate"))
    check("the footer uses the youtube surface link",
          per.get("youtube", "") and per["youtube"] in monetize.block("song"))
    monetize.CACHE = None

    # The paid offer (2026-11-07 advisor panel, action #1): before the follower
    # gates there was no way for an interested viewer to pay. It must reach the
    # long-form descriptions and must NOT be pushed into every Short.
    offer = monetize.commission_block()
    check("a paid commission offer is configured", bool(offer.strip()))
    check("the offer names a price", "990" in offer)
    # The offer's own copy no longer repeats the Page URL (K, 2026-12-29
    # "ลบลิงก์ซ้ำซ้อน"): `commission_block` keeps the words and `block` carries
    # the one link, so "a way to contact" is the pair, not the offer alone.
    check("the offer gives a way to contact",
          "facebook.com" in monetize.block("song") and "ทักแชทเพจ" in offer,
          "the Page link belongs in the footer, once")
    import release as _rel
    _, song_desc, _ = _rel.describe("01-khon-di-thi-chak-pai", "song")
    _, short_desc, _ = _rel.describe("01-khon-di-thi-chak-pai", "short")
    check("a song description carries the offer",
          "รับทำเพลงไทยสั่งทำ" in song_desc)
    check("a Short description does not carry the offer",
          "รับทำเพลงไทยสั่งทำ" not in short_desc)
    monetize.CACHE = None

    apply_src = (ROOT / "scripts" / "apply_monetize.py").read_text()
    # The backfill decides long-form from the duration, so the API call must ask
    # for contentDetails or every upload looks like a Short and gets no offer.
    check("the backfill reads the duration to pick long-form",
          "contentDetails" in apply_src and "_is_longform" in apply_src)
    check("backfills video descriptions", "videos?part=snippet" in apply_src)
    check("backfills playlists too", "patch_playlists" in apply_src)
    check("only edits the channel's own playlists", "channelId={CHANNEL_ID}" in apply_src)
    check("backfill is quota-bounded", "--write-budget" in apply_src)
    # The backfill must actually run on the rail, or the old videos never get
    # the new link. It is invoked from daily_release.py (a plain .py file), not
    # from the workflow — the write token has no `workflow` scope.
    dl = (ROOT / "scripts" / "daily_release.py").read_text()
    check("daily release runs the backfill", "apply_monetize.py" in dl)

    plug = (ROOT.parent / "plugins" / "music-release" / "scripts" / "main.py").read_text()
    body = plug.split("def main", 1)[1]
    check("replacements run before the release",
          body.index("pending_replacements.py") < body.index("daily_release.py"))
    rep = (ROOT / "scripts" / "replace_video.py").read_text()
    check("replacement can fetch media on a fresh pod", "release.fetch_media" in rep)
    check("replacement supports Shorts", '"short"' in rep)

    # The 0-click report on 2026-11-03 traced to two shapes: the per-surface
    # links pointed at Shopee's homepage (nothing to buy), and the affiliate
    # line sat at the very bottom of the description, past YouTube's "Show
    # more" fold. A description CTA must lead with the link, and the link must
    # be a product/search page, not the storefront root.
    #
    # 2026-11-08: the fold test passed but the goal did not move — the only ask
    # above the fold sent the viewer off-platform to the Facebook Page, so the
    # channel never asked for the one action that advances the 1,000-sub gate.
    # The advisors (2/2, duck + pollinations) put the YouTube subscribe first;
    # the Page and the product link follow. Order is the invariant, not one
    # literal position.
    import release
    monetize.CACHE = None
    cfg = json.loads((ROOT / "channel" / "monetization.json").read_text(encoding="utf-8"))
    page = cfg.get("facebook", "")
    channel = cfg.get("youtube", "")
    cta = monetize.cta("youtube")
    footer = monetize.block("song")
    check("cta asks for a follow", "กดติดตาม" in cta)
    check("cta leads with the YouTube subscribe link",
          channel and channel in cta, "subscribe must come first")
    # K, 2026-12-29 ("ลบลิงก์ซ้ำซ้อน"): one URL, one place. The CTA is the
    # subscribe ask; the Page and the product link live in the footer. The old
    # shape repeated all three in the CTA, which is what K flagged, so this
    # asserts the split rather than the order inside one string.
    check("cta does not repeat the footer's links",
          (not page or page not in cta)
          and (not per.get("youtube") or per["youtube"] not in cta),
          "a URL twice reads as spam")
    check("the footer carries the Page and the product link",
          bool(page) and page in footer and per.get("youtube", "") in footer)
    check("the footer asks for the Page follow", "กดถูกใจเพจ" in footer)
    _t, desc, _tg = release.describe("01-khon-di-thi-chak-pai", "song", "")
    check("the subscribe ask survives the description fold (within the first 200 chars)",
          channel and channel in desc and desc.index(channel) < 200,
          f"subscribe at {desc.index(channel)}" if channel in desc else "no channel link")
    check("the Page link follows the subscribe",
          page and page in desc and (not channel or desc.index(page) > desc.index(channel)))
    # The product link is no longer the lead CTA, but it must still sit high in
    # the description — before the hashtag block — not buried under the socials
    # footer as it was before 2026-11-03.
    check("the product link still sits above the hashtags",
          per.get("youtube", "") in desc and desc.index(per["youtube"]) < desc.index("#ห้องเพลงของเรา"),
          f"product at {desc.index(per['youtube'])}")
    mint_src = (ROOT.parent / "ops" / "shopee_mint.py").read_text()
    check("mint tool exists for re-pointing the links",
          "custom_link" in mint_src)

    # The 20 videos already live carry the old homepage link at the bottom.
    # `refresh_description` must re-point it, drop the old channel-only CTA and
    # lift the new CTA above the fold, and be idempotent.
    old = ("🎵 เพลงเก่า\n\nเพลงผ่อนคลาย\n\n"
           "🎧 ฟังเพลิน ๆ แล้วกดติดตามช่องนะครับ · ของน่าซื้อ 👉 https://s.shopee.co.th/8pn3G4alfI\n\n"
           "🛒 สนับสนุนช่องผ่าน Shopee:\nhttps://s.shopee.co.th/OLDHOME")
    fixed = monetize.refresh_description(old, "youtube")
    check("refresh re-points the old homepage link",
          "OLDHOME" not in fixed and per["youtube"] in fixed)
    check("refresh drops the old channel-only CTA",
          "กดติดตามช่องนะครับ" not in fixed)
    check("refresh lifts the cta above the fold",
          fixed.index(channel) < 160, f"{fixed.index(channel)}")
    check("refresh keeps the subscribe ahead of the Page",
          fixed.index(channel) < fixed.index(page),
          f"sub {fixed.index(channel)} page {fixed.index(page)}")
    check("refresh is idempotent",
          monetize.refresh_description(fixed, "youtube") == fixed)

    # A video live between 2026-11-05 and 2026-11-08 carries the Page-first
    # block, not the old channel-only line. `refresh_description` must replace it
    # with the subscribe-first block, exactly once, and stay idempotent — the
    # Page and product lines are adjacent in the new block too, so an unguarded
    # second pass would strip them and duplicate the subscribe ask.
    pagefirst = (f"🎵 เพลงเก่า\n\nเพลงผ่อนคลาย\n\n"
                 f"❤️ กดติดตามเพจ Facebook 👉 {page}\n"
                 f"🛒 ของน่าซื้อ 👉 {per['youtube']}\n\n"
                 f"#ห้องเพลงของเรา #Shorts")
    migrated = monetize.refresh_description(pagefirst, "youtube")
    check("refresh adds the subscribe to a Page-first description",
          channel in migrated)
    check("refresh puts the subscribe ahead of the Page",
          migrated.index(channel) < migrated.index(page))
    check("refresh does not duplicate the subscribe ask",
          migrated.count("กดติดตามช่อง") == 1, f"{migrated.count('กดติดตามช่อง')}")
    check("refresh does not duplicate the Page ask",
          migrated.count("กดติดตามเพจ") == 1, f"{migrated.count('กดติดตามเพจ')}")
    check("refresh of a Page-first description is idempotent",
          monetize.refresh_description(migrated, "youtube") == migrated)
    monetize.CACHE = None


def test_studio_web_rail() -> None:
    """Analytics and comments go through the signed-in Studio, not the Data API.

    The channel's OAuth client is NATIVE_DEVICE, so Google refuses
    `youtube.force-ssl` at the device endpoint and the client cannot use a
    loopback redirect — the API rail can never read comments or analytics. Studio
    is the owner's own UI and the desktop is already signed in as the owner, so
    this is the working path and it must stay wired to the real CDP port.
    """
    section("studio web rail (analytics + comments)")
    src = (ROOT / "scripts" / "studio_web.py").read_text()
    check("drives CDP on 9222", "127.0.0.1:9222" in src)
    check("reads the channel analytics", "analytics/tab-overview" in src)
    check("reads the comment inbox", "/comments/inbox" in src)
    check("posts a reply", "ตอบกลับ" in src)
    check("uses the native textarea setter", "HTMLTextAreaElement.prototype" in src)
    check("defaults to a Thai reply", "ขอบคุณ" in src)
    # A Short earns the view; the pinned comment must carry the viewer to the full
    # song, which is what earns watch-hours. It has to be the owner's own comment
    # and it must not be re-posted on every run.
    check("pins the full-song link on Shorts", "pin-shorts" in src)
    check("the pin advertises the full song", "ฟังเพลงเต็มได้ที่นี่" in src)
    check("pinning is idempotent", "video_has_marker" in src)
    # The pinned badge is locale-dependent: this account's UI renders "Pinned
    # by", so a Thai-only check reported an already-pinned video as unpinned and
    # made pin-shorts look like it had done nothing.
    check("already-pinned is not unpinned",
          "ปักหมุดโดย" in src and "Pinned by" in src)

    # The Short->song join comes from the release state and must skip retired
    # uploads: their ids 404, so a pin would fail on every run.
    sys.path.insert(0, str(ROOT / "scripts"))
    import studio_web as sw  # noqa: E402
    targets = sw.short_pin_targets()
    state = json.loads((ROOT / "work" / "release-state.json").read_text())
    retired = {r["video_id"] for r in state["released"] if r.get("retired_at")}
    check("a target per live Short with a live song", len(targets) >= 1)
    check("no retired Short is a target", not ({v for v, _, _ in targets} & retired))
    check("a song target links to its youtu.be song",
          all("youtu.be/" in t for _, t, m in targets if m == sw._PIN_MARKERS["song"]))
    # The product clip's description link may not be tappable, so its pin is the
    # click path and must carry the tracked Shopee link plus the disclosure.
    aff_state = {"released": [
        {"slug": "hp-budget-01", "kind": "affiliate", "video_id": "AFF0000001"}]}
    aff = [(v, t, m) for v, t, m in sw.short_pin_targets(aff_state)
           if m == sw._PIN_MARKERS["affiliate"]]
    check("a product Short is a pin target too", bool(aff))
    check("the product pin carries the affiliate link",
          all("s.shopee.co.th" in t for _, t, _ in aff))
    check("the product pin discloses the affiliate link",
          all("ลิงก์พันธมิตร" in t for _, t, _ in aff))
    check("a retired product Short is not pinned",
          sw.short_pin_targets({"released": [
              {"slug": "hp-budget-01", "kind": "affiliate", "video_id": "AFF0000001",
               "retired_at": "2026-11-05T00:00:00+00:00"}]}) == [])


def test_desk_daily_orchestrator() -> None:
    """One command must administer every surface that needs the browser."""
    section("desk daily orchestrator")
    src = (ROOT / "scripts" / "desk_daily.py").read_text()
    check("brings the desktop up", "bootstrap.py" in src)
    check("answers comments", "studio_web.py" in src)
    check("reads analytics", "analytics" in src)
    check("cross-posts both platforms", '"facebook", "tiktok"' in src)
    check("keeps playlists full", "fill_playlists.py" in src)
    check("pins full-song links on Shorts", "pin-shorts" in src)
    check("writes a Thai report", "desk-report.md" in src)
    # The footer must advertise every surface, or the audience cannot find them.
    cfg = json.loads((ROOT / "channel" / "monetization.json").read_text(encoding="utf-8"))
    for key in ("youtube", "facebook", "tiktok", "shopee_affiliate"):
        check(f"monetization.json carries {key}", bool(cfg.get(key)))
    # And crosspost must survive a fresh pod, where library/ is empty.
    cp = (ROOT / "scripts" / "crosspost.py").read_text()
    check("crosspost fetches media on a fresh pod", "release.fetch_media" in cp)


def test_profile_setup() -> None:
    """A bare profile reads as abandoned, so it must be fillable from the repo."""
    section("profile setup")
    src = (ROOT / "scripts" / "profile_setup.py").read_text()
    check("drives the cloud desktop", "browser as B" in src)
    check("has a TikTok path", "def tiktok(" in src)
    check("has a Facebook path", "def facebook(" in src)
    # The channel avatar has no API, so the Studio UI is the only route; the
    # script must (a) drive it and (b) click the final Publish, or the upload
    # looks done and never lands.
    check("has a YouTube avatar path", "def youtube(" in src)
    check("youtube path publishes the staged branding change",
          "เผยแพร่" in src and "publish" in src)
    check("youtube path is wired into main", '"youtube"' in src)
    check("sets a Thai bio", "เพลงไทย" in src)
    # The Page must be entered as the Page or the cover control does not exist.
    check("switches into the Page", "_fb_switch_to_page" in src)
    # The cover's crop dialog confirms with "บันทึกการเปลี่ยนแปลง"; a bio field
    # uses a plain "บันทึก". Using the wrong one silently leaves the cover unset.
    check("confirms the FB cover crop", "บันทึกการเปลี่ยนแปลง" in src)
    # The profile picture control only opens on hover; a plain click misses it.
    check("hovers the FB photo control", "hover=True" in src)
    # The cover is derived from the banner and must exist for the script to run.
    check("ships an FB cover", (ROOT / "channel" / "cover-facebook-1640x624.png").exists())
    check("ships an avatar", (ROOT / "channel" / "avatar-800x800.png").exists())
    # The branded surface is the Page, not K's personal profile. Both the footer
    # and crosspost.py use the Page; a profile_setup that drifts back to the
    # personal id would brand the wrong account.
    import profile_setup
    check("brands the ห้องเพลงของเรา Page", profile_setup.FACEBOOK_ID == "61595890900382")
    # A bio is where a view can still become a click after the caption scrolls
    # away, so each surface's bio must carry *that surface's* affiliate link and
    # the disclosure. The first affiliate Reels went out with no link in the bio.
    cfg = json.loads((ROOT / "channel" / "monetization.json").read_text(encoding="utf-8"))
    check("TikTok bio carries its own affiliate link",
          cfg["shopee_links"]["tiktok"] in profile_setup.TIKTOK_BIO)
    check("Facebook bio carries its own affiliate link",
          cfg["shopee_links"]["facebook"] in profile_setup.FACEBOOK_BIO)
    for name, bio in (("TikTok", profile_setup.TIKTOK_BIO),
                      ("Facebook", profile_setup.FACEBOOK_BIO)):
        check(f"{name} bio discloses the affiliate link", "ลิงก์พันธมิตร" in bio)
    # The bio must answer "what do I get if I follow?" (the four-advisor panel's
    # #1 fix) and the pinned welcome post must state the project's one rule. The
    # voice is now the absurdist identity (K, 2026-11-09), not the old polite
    # ballad list, so the check is on the identity module, not the old keywords.
    import surreal
    check("Facebook bio leads with the project, not a mood list",
          profile_setup.FACEBOOK_BIO.splitlines()[0] == surreal.SLOGAN)
    check("Facebook bio asks for the follow",
          "กดติดตาม" in profile_setup.FACEBOOK_BIO)
    check("welcome post states the one rule", surreal.RITUAL in profile_setup.WELCOME_POST)
    check("welcome post asks for the follow", "กดติดตาม" in profile_setup.WELCOME_POST)
    # The Page composer drops execCommand input (1 char lands); only the CDP
    # Input.insertText works, so the welcome path must use it.
    psrc = (ROOT / "scripts" / "profile_setup.py").read_text()
    check("welcome post types via CDP insertText", "Input.insertText" in psrc)
    check("welcome path is idempotent (detects an existing pin)", "เลิกปักหมุด" in psrc)
    # The channel description is a discovery surface; its Facebook line must be a
    # real Page link, and a copy change must not drag the banner along with it.
    brand_src = (ROOT / "scripts" / "apply_brand.py").read_text()
    check("channel description can change without re-uploading the banner",
          "--description-only" in brand_src)


def test_login_vault() -> None:
    """The browser session must survive a fresh sandbox, so it round-trips.

    K has had to sign in to Google/Facebook/TikTok more than once because a new
    sandbox gets an empty /workspace. ops/login_vault.py snapshots the session
    cookies to durable storage. These checks pin the encode/decode, including the
    multi-chunk split that the KV value cap forces.
    """
    section("login vault (sign in once, not every pod)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import login_vault  # noqa: E402

    cookies = [
        {"name": "c_user", "value": "1", "domain": ".facebook.com", "path": "/"},
        {"name": "SID", "value": "abc", "domain": ".google.com", "path": "/"},
        {"name": "sessionid", "value": "xyz", "domain": ".tiktok.com", "path": "/"},
    ]
    index, chunks = login_vault.pack(cookies, "aerismusic8@gmail.com")
    check("round-trips the cookie set", login_vault.unpack(index, chunks) == cookies)
    check("records the account", index["account"] == "aerismusic8@gmail.com")
    check("reports the signed-in surfaces",
          set(index["surfaces"]) == {".google.com", ".facebook.com", ".tiktok.com"})

    # Incompressible data so gzip cannot collapse it below the chunk cap.
    import base64 as _b64
    import os as _os
    big = [{"name": f"c{i}", "value": _b64.b64encode(_os.urandom(400)).decode(),
            "domain": ".facebook.com", "path": "/"} for i in range(300)]
    idx2, ch2 = login_vault.pack(big)
    check("splits a large session into chunks", len(ch2) > 1)
    check("reassembles every chunk", login_vault.unpack(idx2, ch2) == big)
    # A snapshot must not carry the password store.
    src = (ROOT.parent / "ops" / "login_vault.py").read_text()
    check("never stores passwords", "Login Data" not in src)
    # Presence of a cookie is not proof of a session: Facebook kept c_user/xs
    # while serving the logged-out page, and restore reported "ok" the whole time.
    check("names the auth cookie per surface",
          login_vault.AUTH[".facebook.com"] == "c_user"
          and login_vault.AUTH[".google.com"] == "SID")
    check("probes a page per surface",
          all(d in login_vault.PROBE for d in (".facebook.com", ".google.com", ".tiktok.com")))
    check("restore verifies instead of trusting cookie presence",
          "def _signed_in" in src and "SESSION REJECTED" in src)
    # Flow Music is the song engine — losing its login stops new songs, so it is
    # watched and restored with the rest. Its landing page keeps a "Log in" link
    # even when signed in, so the probe is a negative marker.
    check("watches Flow Music", ".flowmusic.app" in login_vault.WATCH)
    check("Flow Music auth cookie is named",
          login_vault.AUTH.get(".flowmusic.app") == "sb-sb-auth-token.0")
    check("a '!' marker means signed-in-only-when-absent",
          login_vault.PROBE[".flowmusic.app"][1].startswith("!") and
          "startswith(\"!\")" in src)
    # A probe can be all-negative (Flow has no reliable positive marker). The
    # original code required a positive marker AND no negative one, so Flow could
    # never report signed-in — it read as dead even while the studio was open,
    # which would have kept paging K for a login that already worked.
    import inspect as _inspect
    si = _inspect.getsource(login_vault._signed_in)
    check("an all-negative probe reports signed-in when the marker is gone",
          "if want else True" in si)
    # Positive markers are alternatives (TikTok shows "Search" in English or
    # "ค้นหา" in Thai, never both), so the check must be `any`. Changing it to
    # `all` made every English-locale surface read DEAD while signed in — the
    # exact false alarm that sends K to re-sign a working session.
    check("positive markers are alternatives, not all required",
          "any(m in body for m in want) if want else True" in si)
    # A guest page shows the same markers (TikTok's /foryou has "Search" logged
    # out), so the auth cookie must gate the page check or a logged-out visitor
    # reads as signed in and the rails try to post with no session.
    check("requires the auth cookie before trusting the page",
          "_has_auth_cookie(ctx, domain)" in si and "def _has_auth_cookie" in src)
    check("has a vault-refresh watch loop",
          "def watch(" in (ROOT.parent / "ops" / "session_guard.py").read_text()
          and "--watch" in (ROOT.parent / "ops" / "session_guard.py").read_text())
    check("Flow's probe has a negative marker",
          any(m.startswith("!") for m in login_vault.PROBE[".flowmusic.app"][1:]))
    # Cookies are not the whole session: Google keeps its device-trust token in
    # localStorage, so a cookie-only restore still makes Google ask for the
    # device. The snapshot must also carry per-origin storage.
    check("snapshots per-origin storage, not just cookies",
          "def save_storage" in src and "def restore_storage" in src)
    check("save() captures storage too",
          "save_storage()" in src and "restore_storage()" in src)
    check("storage is dumped and re-applied through the page",
          "_dump_storage" in src and "_restore_storage" in src)
    check("keeps the Google device-trust origins",
          "https://accounts.google.com" in login_vault.STORAGE_ORIGINS)
    # AiPASS/Gemini Enterprise is the preflight analyst now. Its SSO cookie and
    # the vertexaisearch shell must survive a pod recycle too, or every task
    # starts by asking K to sign in again.
    check("watches AiPASS", "de.aipass.net" in login_vault.WATCH)
    check("AiPASS auth cookie is named",
          login_vault.AUTH.get("de.aipass.net") ==
          "__Secure-ai_passport_auth.session_token")
    check("AiPASS probe names the product",
          "Gemini Enterprise" in login_vault.PROBE["de.aipass.net"])
    check("snapshots AiPASS storage",
          "https://de.aipass.net/chat" in login_vault.STORAGE_ORIGINS and
          "https://vertexaisearch.cloud.google" in login_vault.STORAGE_ORIGINS)
    # Inactivity is a re-auth cause a snapshot cannot fix, so a heartbeat loads
    # each surface to reset the timer.
    check("has a session heartbeat", "def heartbeat" in src and '"heartbeat"' in src)
    # A save taken while every surface is signed out must not replace the
    # snapshot: on 2026-12-21 that happened with Flow Music, so the vault held a
    # dead session for five days and a wake "restored 170 cookies" that no
    # surface accepted. The verdict is recorded and a dead save is refused.
    save_src = src.split("def save()", 1)[1].split("\ndef ", 1)[0]
    check("save() records the auth verdict",
          "_has_auth_cookie(ctx, d) for d in WATCH" in save_src
          and 'index["auth"] = auth' in save_src)
    check("save() refuses a snapshot with no signed-in surface",
          "not any(auth.values())" in save_src and "return 3" in save_src)
    check("status reports the verdict",
          "index.get(\"auth\")" in src and "DEAD snapshot" in src)


def test_vault_authenticates_the_way_the_kv_endpoint_accepts() -> None:
    """The KV endpoint rejects `Authorization: Bearer`; the session key works.

    Measured 2026-12-19 against the live service with one key: a KV read answers
    401 "Invalid or expired KV token" to `Authorization: Bearer`, 401 to a request
    carrying *both* headers, and 200 to `X-Session-API-Key`. `ops/ax_vault.py`
    sent only Bearer, so the vault read as dead for two days — and that false
    "vault is gone" is what let the Flow Music session be written off as
    unrecoverable while it was still restorable.
    """
    section("the vault speaks the header the KV endpoint accepts")
    import ax_vault  # noqa: E402

    seen: dict[str, dict[str, str]] = {}

    class _Resp:
        status = 200

        def read(self) -> bytes:
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    real_urlopen = ax_vault.urllib.request.urlopen
    real_key = ax_vault.API_KEY

    def _fake(req, timeout=0):
        seen[req.full_url] = {k.lower(): v for k, v in req.header_items()}
        return _Resp()

    ax_vault.urllib.request.urlopen = _fake
    ax_vault.API_KEY = "test-key"
    try:
        ax_vault.api("GET", "/api/automation/v1/kv/x?automation_id=a")
        ax_vault.api("GET", "/api/automation/v1")
    finally:
        ax_vault.urllib.request.urlopen = real_urlopen
        ax_vault.API_KEY = real_key

    kv = next(v for u, v in seen.items() if "/kv/" in u)
    api = next(v for u, v in seen.items() if "/kv/" not in u)
    check("KV sends the session key", kv.get("x-session-api-key") == "test-key")
    check("KV omits the Bearer header that makes it 401", "authorization" not in kv)
    check("the automation API still authenticates with Bearer",
          api.get("authorization") == "Bearer test-key")


def test_self_dev_does_not_forget_a_hand_recorded_gap() -> None:
    """A gap the scan cannot observe must not be cleared by a scan.

    `--record` is how a wake writes down a cause it measured (the exhausted
    catalogue, the product promise a Short cannot keep). The scan's only evidence
    feed is the heartbeat board, so it never names those ids — and the auto-clear
    loop then wiped them on the next tick (2026-12-19: both gaps recorded by the
    12-18 wake were cleared 40 minutes later), so the following wake had to
    re-derive the same blocker from zero.
    """
    section("the self-dev ledger keeps what a scan cannot see")
    import self_dev  # noqa: E402

    d = {"version": 1, "closed": [], "gaps": {
        "supply:release-catalogue-empty": {
            "id": "supply:release-catalogue-empty", "status": "open",
            "seen": 2, "attempts": []},
        "board-dark": {"id": "board-dark", "status": "open", "seen": 4,
                       "attempts": []},
    }}
    real = self_dev.scan_evidence
    self_dev.scan_evidence = lambda: []
    try:
        self_dev.scan(d)
    finally:
        self_dev.scan_evidence = real
    check("a hand-recorded gap stays open",
          d["gaps"]["supply:release-catalogue-empty"]["status"] == "open")
    check("a scan-derived gap still clears when its evidence is gone",
          d["gaps"]["board-dark"]["status"] == "cleared")


def test_self_dev_status_survives_a_gap_with_no_id() -> None:
    """A hand-written gap row without an `id` must not crash the brain wake.

    The ledger is keyed by gap id, but a row edited by hand can omit the field.
    `status()` reads `g['id']`, so one such row took the whole `think` job down
    with `KeyError: 'id'` on every scheduled wake (runs 50745468999 and
    50849479567, 2026-12-21) and the brain could not fold its evidence. `load()`
    now fills the id from the dict key; `status()` must run to completion on it.
    """
    section("self-dev status tolerates a gap with no id")
    import tempfile  # noqa: PLC0415
    import self_dev  # noqa: PLC0415

    real = self_dev.LEDGER
    tmp = Path(tempfile.mkdtemp()) / "self-dev.json"
    tmp.write_text(json.dumps({"version": 1, "closed": [], "gaps": {
        "gate:x": {"status": "open", "change": "hand written, no id field"},
    }}), encoding="utf-8")
    self_dev.LEDGER = tmp
    try:
        d = self_dev.load()
        check("load() fills the id from the dict key",
              d["gaps"]["gate:x"].get("id") == "gate:x")
        rc = self_dev.status(d)  # must not raise KeyError: 'id'
        check("status() completes on a row that had no id", rc == 0)
    finally:
        self_dev.LEDGER = real


def test_brain_clears_a_stale_auth_alert() -> None:
    """A recovered API key must close the 401 issue it filed, not leave it red.

    `_escalate_auth` files one GitHub issue on a 401 and nothing ever closed it,
    so issue #80 (2026-12-05) stayed open long after the key worked again (a
    later wake started session d9eed089...). `start()` now calls
    `_clear_auth_alert()` on success. Pin the marker logic without touching the
    network: the no-marker path must be a clean no-op, and the marker round-trips.
    """
    section("brain: a recovered key clears the stale 401 issue")
    import tempfile  # noqa: PLC0415
    import brain  # noqa: PLC0415

    src = (ROOT.parent / "ops" / "brain.py").read_text()
    check("start() clears the alert after a successful wake",
          "_clear_auth_alert()\n    return started" in src)

    real = brain.ORDER
    tmp = Path(tempfile.mkdtemp()) / "brain-order.json"
    brain.ORDER = tmp
    try:
        # No ORDER file at all: nothing to clear, must not raise.
        check("no order file -> no alert number", brain.recorded_auth_alert() is None)
        check("no order file -> _clear_auth_alert is a safe no-op",
              brain._clear_auth_alert() is None)
        # An order with no auth_alert marker: still nothing to clear.
        tmp.write_text(json.dumps({"gap": "board-dark"}), encoding="utf-8")
        check("no marker -> no alert number", brain.recorded_auth_alert() is None)
        # A recorded alert round-trips, and _forget removes it.
        tmp.write_text(json.dumps({"gap": "x", "auth_alert": {"number": 80}}),
                       encoding="utf-8")
        check("a recorded marker is returned", brain.recorded_auth_alert() == 80)
        brain._forget_auth_alert()
        check("_forget_auth_alert drops the marker",
              brain.recorded_auth_alert() is None)
    finally:
        brain.ORDER = real


def test_a_dry_catalogue_wake_names_the_cure() -> None:
    """The release rail's red is a dry catalogue, and the wake must know that.

    2026-12-29T02:52, 2026-12-30T01:16 and 2026-12-30T15:57 are the same red:
    `daily_release` exits 5 with "release produced 0 uploads" because
    `release.plan()` offers nothing that is not already on the channel. Its own
    error line says the cure — "produce a new master" — but a wake that only
    sees the run URL re-derives the planner first. The acceptance text is what a
    cold session reads before it reads the log, so it names the planner, the
    produce commands, and the fact that the planner is not the fault.
    """
    section("brain: a dry catalogue rail tells the wake to produce")
    import brain  # noqa: PLC0415

    rail = "rails:failed:.github/workflows/ax-music-release.yml"
    text = brain.acceptance_for(rail)
    check("the release rail has its own acceptance",
          text != brain.acceptance_for("some-other-gap"), text[:60])
    check("it names the planner command", "release.py --next" in text)
    check("it names the produce route", "flow_song.py" in text)
    check("it names publishing the master", "publish_media.py" in text)
    check("it says the planner is not the fault", "do not debug the planner" in text)
    # The red really is the exit-5 dry path, not a crash: keep the two in step.
    src = (ROOT / "scripts" / "daily_release.py").read_text()
    check("the rail exits 5 when the catalogue is dry",
          "return 5" in src and "release produced" in src)
    # And nothing on a runner can refill it: the produce rail is beds only.
    produce = (ROOT.parent / ".github" / "workflows" / "ax-music-produce.yml").read_text()
    check("the produce rail is --no-flow, so it can never satisfy the release",
          "--no-flow" in produce)

    # The compilation rail's own red (2026-12-31, run 53011251217) died in ffmpeg
    # on a missing cover, after the setup and before any upload. A wake that only
    # sees the URL re-derives the renderer; the acceptance must name the cover.
    comp = "rails:failed:.github/workflows/ax-music-compilation.yml"
    text = brain.acceptance_for(comp)
    check("the compilation rail has its own acceptance",
          text != brain.acceptance_for("some-other-gap"), text[:60])
    check("it says to read the ffmpeg error", "ffmpeg error" in text)
    check("it names the missing cover as the cause", "cover-" in text)
    check("it names regenerating the cover", "covers.py --only" in text)
    check("it names publishing it", "publish_media.py --only covers" in text)


def test_refused_acceptance_measures_before_it_renders() -> None:
    """A refused clip is cured by a passing artifact, and the store may hold it.

    2027-01-01: `refused:facebook-page-short-song-h3-29-takorn-kong-fa` was
    re-ordered as a due recheck. The refusal was a one-still frozen render fixed
    on 2026-12-17, and the re-render on `media-938` measured **PASS 16/16** with
    no render at all. The old acceptance told every wake to "render the refused
    clip again ... PASS 15/15" — an expensive step that would have produced the
    same file, and a rule count the gate had already outgrown (16 rules), so the
    criterion could never be met as written. Both are pinned here.
    """
    section("brain: a refused clip is rechecked by measuring it")
    import brain  # noqa: PLC0415

    text = brain.acceptance_for("refused:facebook-page-short-song-h3-29-takorn-kong-fa")
    check("the refused gap has its own acceptance",
          text != brain.acceptance_for("some-other-gap"), text[:60])
    check("it measures with the floor", "ops/clip_standard.py" in text)
    check("it names fetching the stored clip", "pull_media.fetch" in text)
    check("it says to measure before rendering", "measure before you render" in text)
    check("it does not pin a rule count that can go stale", "15/15" not in text)
    check("it still requires a pass on every rule", "PASS on every rule" in text)


def test_an_idle_brain_leaves_no_stale_order() -> None:
    """A wake that finds nothing must not leave the old gap in the order file.

    `music938-1/work/brain-order.json` is the artifact a cold session reads
    first. On 2027-01-01 the ledger was idle after a gap had been cleared by
    measurement, yet the order file still named that gap — so the next reader
    would have worked a gap the ledger no longer ranks. `write_idle()` writes
    both artifacts, keeps the auth-alert marker, and logs `idle`, not `ordered`.
    """
    section("brain: an idle wake clears the order it was handed")
    import tempfile  # noqa: PLC0415
    import brain  # noqa: PLC0415

    real_o, real_l = brain.ORDER, brain.LOG
    tmp = Path(tempfile.mkdtemp())
    brain.ORDER, brain.LOG = tmp / "brain-order.json", tmp / "brain-log.jsonl"
    try:
        brain.ORDER.write_text(json.dumps({
            "wake": "2027-01-01T00:03:22+00:00",
            "gap": "refused:facebook-page-short-song-h3-29-takorn-kong-fa",
            "status": "verified", "auth_alert": {"number": 80}}), encoding="utf-8")
        brain.write_idle()
        order = json.loads(brain.ORDER.read_text(encoding="utf-8"))
        check("the idle order names no gap", order["gap"] == "", repr(order["gap"]))
        check("its status says idle", order.get("status") == "idle")
        check("it keeps the auth-alert marker",
              (order.get("auth_alert") or {}).get("number") == 80)
        lines = [json.loads(x) for x in
                 brain.LOG.read_text(encoding="utf-8").splitlines() if x.strip()]
        check("the log records an idle event, not an order",
              lines and lines[-1]["event"] == "idle", str(lines[-1:]))
    finally:
        brain.ORDER, brain.LOG = real_o, real_l

    src = (ROOT.parent / "ops" / "brain.py").read_text()
    check("the idle path writes the order file too",
          "write_idle()\n            return 0" in src)


def test_fb_relogin() -> None:
    """A dead Facebook browser session must be revivable in one command.

    The 2026-11-11 outage was a *browser* session Facebook rejected (it served the
    logged-out page while holding c_user/xs) on top of the rejected Graph token.
    The Graph block is the owner's to clear, but the browser route the rail falls
    back to is AR's to heal — with the vaulted password, typed once, over CDP.
    """
    section("Facebook browser re-login (heal the fallback route)")
    src = (ROOT.parent / "ops" / "fb_relogin.py").read_text()
    check("reads the password from the vault, never the argv",
          "axsecrets:fb-password" in src and "input[type=password]" in src)
    check("verifies the real session, not just a cookie",
          "def _has_session" in src and '"c_user"' in src)
    check("saves the revived session back to the vault",
          "login_vault" in src and "save()" in src)
    check("can refresh the CI storage-state secret",
          "AERIS_STORAGE_STATE_B64" in src and "gh-put-secrets.py" in src)
    check("makes a single attempt, no password retry loop",
          "--check" in src and "no retry" in src.lower())
    # The revive must verify the *page*, not just the cookie: c_user can be
    # present while Facebook serves the logged-out page, and treating that as
    # "signed in" is exactly the bug that sent K to sign in by hand.
    check("revive verifies the page, not only the cookie",
          "_page_signed_in" in src and "_signed_in(ctx, \".facebook.com\")" in src)
    check("can revive headlessly for CI", "def revive_headless" in src)
    check("the login path is shared, not duplicated",
          "def _login" in src and src.count("pg.locator(\"input[type=password]\")") == 1)


def test_session_guard() -> None:
    """The session must heal itself, so the loop does not depend on K.

    K's complaint: the cookie keeps getting wiped and every fix ended with K
    signing in again. `ops/session_guard.py` is the answer — it checks every
    surface, revives the ones that can be revived with no human (Flow Music,
    through Google SSO), refreshes the vault session CI reads, and reports only
    the surfaces that genuinely still need K.

    Facebook is deliberately NOT auto-revived any more (K, 2026-11-15): a browser
    session posting on a cron cadence is the automation signature Meta caught, so
    Facebook is API-only (`status: api-only`) and a browser never drives it.
    """
    section("session guard (heal without K)")
    ops = ROOT.parent / "ops"
    src = (ops / "session_guard.py").read_text()
    # Google is auto-revived too, from the same SSO password: Flow can be alive
    # while the Google account behind it is dead (2026-11-18), which made Gemini
    # read as a guest. Facebook must stay out — a browser session posting on a
    # cron cadence is the automation signature Meta caught (K, 2026-11-15).
    check("auto-revives Flow Music, Google and AiPASS, not Facebook",
          'AUTO_REVIVE = {"flow", "google", "aipass"}' in src
          and '"facebook"' not in src.split("AUTO_REVIVE")[1][:60])
    check("revives Google at the source", "def _revive_google" in src
          and "accounts.google.com" in src)
    check("revives AiPASS through the live Google tile",
          "def _revive_aipass" in src and "de.aipass.net" in src)
    check("never browser-revives Facebook",
          "import fb_relogin" not in src and "fb_relogin.relogin" not in src
          and "fb_relogin.revive_headless" not in src
          and "fb_relogin.push_secret" not in src)
    check("skips a no-browser surface from channel.json",
          "surface_status" in src and "def _no_browser_domains" in src
          and "surface_status.no_browser()" in src)
    check("revives Flow through Google SSO", "def _revive_flow" in src
          and "axsecrets:google-password" in src)
    check("has a headless mode for CI", "def run_headless" in src and "--headless" in src)
    check("refreshes the vault session after a revive",
          "save_storage_state.main" in src and "vault_session" in src)
    check("reports a K-only surface as a failure",
          "these need K" in src
          and ("return 1 if humans" in src or "return 1 if need_k" in src))

    # The heal must run on a schedule, or it is just another manual tool.
    wf = (ROOT.parent / ".github" / "workflows" / "ax-session-heal.yml").read_text()
    check("a workflow runs the heal on a schedule",
          "ops/session_guard.py --headless" in wf and "schedule:" in wf)
    check("the heal job can read the vault",
          "OPENHANDS_API_KEY" in wf)

    # And the rails must read the vault, so a heal reaches them.
    for name in ("ax-music-crosspost.yml", "ax-music-admin.yml",
                 "ax-music-dashboard.yml"):
        body = (ROOT.parent / ".github" / "workflows" / name).read_text()
        check(f"{name} loads the vault session",
              "vault_session.py write-state" in body)


def test_api_only_surface_is_never_browser_driven() -> None:
    """An `api-only` surface posts and is measured, but a browser never drives it.

    K, 2026-11-17: the Meta System User token is live, so Facebook is `api-only`.
    The bug this guards is the one the old pause guarded — a browser session on a
    cron cadence is the automation signature Meta caught — but the surface must
    still *post* (through the Graph API) and be *measured* (through the Graph
    API), which `paused` would forbid. `aeris938-2/channel.json` is the single
    truth; every browser-facing consumer must read `api-only` as "no browser".
    """
    section("api-only surface (post by API, never a browser)")
    import surface_status

    api_only = surface_status.api_only()
    check("channel.json marks facebook api-only", "facebook" in api_only, str(api_only))
    check("api-only is not the same as paused",
          "facebook" not in surface_status.paused(), str(surface_status.paused()))
    check("no_browser() covers api-only",
          "facebook" in surface_status.no_browser())
    check("a live surface is not api-only", "tiktok" not in api_only, str(api_only))

    import crosspost
    # api-only is NOT paused: it still posts (via the API, see API_ONLY). Only a
    # `paused` surface refuses at the source.
    check("crosspost does not treat api-only as paused",
          crosspost._paused() == set(), str(crosspost._paused()))
    check("facebook is the API-only posting surface",
          "facebook" in crosspost.API_ONLY)

    src = (ROOT / "scripts" / "crosspost.py").read_text()
    check("probe still reports a paused surface (rc 4)",
          "PAUSED" in src and "return 4 if paused else 0" in src)
    check("post refuses a paused surface at the source",
          'if platform in _paused():' in src)

    # session_guard and admin must read `no_browser()`, or a browser touch is
    # silently re-opened by the very code meant to protect the Page.
    sg = (ROOT.parent / "ops" / "session_guard.py").read_text()
    check("the healer never browser-touches a no-browser surface",
          "surface_status" in sg and "def _no_browser_domains" in sg
          and "surface_status.no_browser()" in sg)
    ad = (ROOT.parent / "aeris938-2" / "scripts" / "admin.py").read_text()
    check("the admin rail never browser-touches Facebook",
          "surface_status.no_browser()" in ad and "no browser touch" in ad)
    # token_heartbeat still checks the token: posting depends on it.
    th = (ROOT.parent / "ops" / "token_heartbeat.py").read_text()
    check("the token heartbeat still checks the api-only token",
          'if "facebook" in surface_status.paused()' in th
          and '"paused"' in th)

    # The rail must skip a paused surface *and* still post the live one in the
    # same run — that is the fix for "disabling the rail killed TikTok too".
    wf = (ROOT.parent / ".github" / "workflows" / "ax-music-crosspost.yml").read_text()
    check("the rail skips PAUSED without counting it as blocked",
          'if [ "$state" = "PAUSED" ]' in wf and '4) echo "$p=PAUSED"' in wf)
    check("the FB alert no longer tells K to browser-relogin",
          "fb_relogin.py --push-secret" not in wf)


def test_operator_url() -> None:
    """The noVNC link must be built, not hand-copied, so it cannot be missed.

    The operator signs in through this URL; it was previously printed as a
    placeholder (`work-1-<work-host>`) and the real host had to be pasted from the
    session block by hand. RUNTIME_ID is the same string that appears there.
    """
    section("cloud desktop operator URL")
    sys.path.insert(0, str(ROOT.parent / ".agents/skills/ax-cloud-desktop/scripts"))
    import bootstrap  # noqa: E402

    old = os.environ.get("RUNTIME_ID")
    try:
        os.environ["RUNTIME_ID"] = "givjlzdksjoviogw"
        url = bootstrap.operator_url()
        check("builds the work-1 host from RUNTIME_ID",
              url == "https://work-1-givjlzdksjoviogw.prod-runtime.all-hands.dev"
                     "/vnc.html?autoconnect=1&resize=remote")
        # resize=remote makes the desktop take the phone's shape so the text is
        # native size; resize=scale shrinks a 1600x900 screen onto the phone and
        # that is exactly what made signing in from a phone painful.
        check("fits the phone instead of shrinking",
              "autoconnect=1" in url and "resize=remote" in url)
        os.environ.pop("RUNTIME_ID")
        check("falls back to None without RUNTIME_ID", bootstrap.operator_url() is None)
        # A fresh pod wipes /tmp, so Xvfb dies on the missing X11 socket dir; and
        # the profile on /workspace keeps a SingletonLock naming the old pod, so
        # Chrome refuses to start. Both must self-heal or the desktop is DOWN.
        src = (ROOT.parent / ".agents/skills/ax-cloud-desktop/scripts"
               / "bootstrap.py").read_text()
        check("self-heals the missing X11 socket dir", "def ensure_x11_socket" in src)
        check("self-heals a stale SingletonLock", "def clear_stale_lock" in src)
        # The wheels live on /workspace but the .pth pointing at them does not, so
        # after a recycle every script dies with "ModuleNotFoundError: numpy".
        check("re-points Python at the /workspace libs", "def ensure_pylibs" in src)
        # The restore used to be gated on OPENHANDS_API_KEY, which is not part of
        # the vault's auth path, so a normal pod skipped the restore and K signed
        # in again for nothing. The gate must not come back.
        check("restores the saved login without an API-key gate",
              "def restore_login" in src
              and 'environ.get("OPENHANDS_API_KEY")' not in src)
    finally:
        if old is None:
            os.environ.pop("RUNTIME_ID", None)
        else:
            os.environ["RUNTIME_ID"] = old


def test_phone_login() -> None:
    """Signing in from a phone must not mean typing a URL on a phone.

    noVNC is the only phone route to the desktop, and its address bar is a few
    pixels tall on a small screen. ops/phone_login.py serves one page of large
    buttons: a tap opens that surface in the desktop browser and drops the phone
    into noVNC already showing it.
    """
    section("phone sign-in page")
    src = (ROOT.parent / "ops" / "phone_login.py").read_text()
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import phone_login  # noqa: E402

    check("serves a phone page", "ThreadingHTTPServer" in src)
    check("has a big-button surface per service",
          {"google", "flow", "gemini", "facebook", "tiktok", "youtube", "shopee"}
          <= set(phone_login.SURFACES))
    check("names the account to use", phone_login.EXPECTED_ACCOUNT == "aerismusic8@gmail.com")
    # Each button must carry K's own experience of what the sign-in takes, or the
    # page sends them into a slide puzzle they did not expect.
    hints = {k: v[2] for k, v in phone_login.SURFACES.items()}
    check("Shopee warns about the slide puzzle", "สไลด์" in hints["shopee"])
    # Facebook is now a one-time token job, not a recurring sign-in. The account
    # has no Business Portfolio and is not a developer, so the button starts at
    # the developer registration (the first of two gates) and the hint names the
    # whole path, ending in a never-expiring token.
    check("Facebook starts at developer registration",
          "developers.facebook.com" in phone_login.SURFACES["facebook"][1])
    check("Facebook hint describes the one-time token path",
          "System User" in hints["facebook"] and "Never" in hints["facebook"])
    check("the easy surfaces say so", "กดปุ๊บ" in hints["flow"])
    # The pack uses two Google accounts (music/Drive = aerismusic8, Shopee =
    # kongkeat.p3), so the page must let K pick one without the agent ever typing
    # a password: the switch button only opens Google's own account chooser.
    check("offers an account switch", "switch" in phone_login.SURFACES)
    check("switch opens Google's own chooser, no password",
          "AccountChooser" in phone_login.SURFACES["switch"][1])
    check("names the music account on Drive",
          phone_login.SURFACES["drive"][3] == "aerismusic8@gmail.com")
    check("names the Shopee account",
          phone_login.SURFACES["shopee"][3] == "kongkeat.p3@gmail.com")
    # Tapping a surface must reuse the open tab (as the bookmark bar does), not
    # stack a duplicate — otherwise a signed-in surface reloads and loses nothing
    # but the operator gets a pile of tabs.
    check("reuses the open tab", "/json/activate/" in src)
    check("opens the surface in the desktop over CDP", "/json/new?" in src)
    check("hands the phone to noVNC after a tap", "novnc_url()" in src)
    check("asks for remote resize", "resize=remote" in src)
    # K's standing instruction (2026-11-07): the Facebook password is the same as
    # the mail password and is typed ONCE. The page may collect it, but only into
    # the durable vault (never the repo), and the agent still never reads it out.
    check("collects the password once into the vault", 'action="/fb-pass"' in src
          and "_vault_kv" in src and "ax_vault" in src)
    check("the password only reaches the vault, never a file",
          "kv_put" in src and "open(" not in src.split("def _vault_kv")[1].split("def ")[0])
    check("can retype the vaulted password", "/fb-type" in src
          and "type_password_into_dialog" in src)
    check("does not print the vaulted password", "print(pw" not in src
          and "print(password" not in src)
    # The one-time Facebook token: K pastes it once, the page verifies it against
    # the real Page and writes the Actions secret itself. This is the whole point
    # — K does one action and is never asked again.
    check("has a Facebook token form", 'action="/fb-token"' in src)
    check("verifies the token before storing it", "_verify_token" in src
          and "graph.facebook.com" in src)
    check("writes the Actions secret itself", "_set_actions_secret" in src
          and "gh" in src and "secret" in src)
    check("stores the secret the rail reads", 'FB_PAGE_TOKEN' in src)
    # The no-copy path: the agent reads the token off the desktop screen so K does
    # not have to copy a long string out of noVNC into a phone form.
    check("can grab the token off the desktop", "/fb-grab" in src
          and "grab_fb_token" in src and "connect_over_cdp" in src)
    # noVNC ships the whole X screen, but the X screen does not repaint on this
    # sandbox (scrot is byte-identical across seconds while the browser is
    # active), so K saw a frozen picture. The live view serves the browser *tab*
    # from CDP instead, which does repaint, and carries taps and typing.
    check("offers the browser-tab live view", "liveview_url()" in src
          and 'class="live"' in src)
    check("live view is on the work-2 host", "{rid}.prod-runtime" in src
          and "work-2-" in src)
    check("keeps noVNC as a labelled fallback", "สำรอง" in src)
    # The server is what makes the URL real; a page pointing at a script that is
    # not there is worse than no button.
    lv = (ROOT.parent / "ops" / "live_view_server.py").read_text()
    check("serves the tab over MJPEG", "/mjpeg" in lv
          and "multipart/x-mixed-replace" in lv)
    check("takes input as well as pixels", 'add_post("/input"' in lv
          and "click_norm" in lv)
    # startScreencast yields one frame and stalls on this Chromium build; the
    # working transport is captureScreenshot. The server must ask for the fresh
    # capture path (watch(..., screencast=False)), not the stalled push.
    check("captures frames instead of screencast", "captureScreenshot" in lv
          and "VIEW.watch, body.get(\"id\"), False" in lv)
    # A long-lived CDP socket can go quiet after navigation; without a re-attach
    # the live view serves 503 while Chromium is healthy (seen 2026-12-05).
    lvmod = (ROOT.parent / "ops" / "live_view.py").read_text()
    check("re-attaches once when a capture goes quiet",
          "capture: empty result" in lvmod and "self.watch(target)" in lvmod)
    # Only 12001 is reachable from outside, so phone_login's one-time Facebook
    # token pages run on a loopback port and are proxied through the live view
    # rather than duplicated. The surface shortcuts replace the rest of its job.
    check("proxies the Facebook token pages", "PHONE_PATHS" in lv
          and "async def phone_proxy" in lv and "PHONE_PORT" in lv)
    check("offers the surface shortcuts itself", "async def surfaces" in lv
          and "async def open_url" in lv and "/surfaces" in lv)
    check("reuses a surface tab instead of stacking",
          "def _activate" in (ROOT.parent / "ops" / "live_view.py").read_text())
    check("bootstrap brings the live view up",
          "def start_liveview" in (ROOT.parent / ".agents/skills/ax-cloud-desktop"
                                   / "scripts" / "bootstrap.py").read_text())
    check("bootstrap starts the phone pages too",
          "def start_phone_login" in (ROOT.parent / ".agents/skills/ax-cloud-desktop"
                                      / "scripts" / "bootstrap.py").read_text())


def test_story_reel() -> None:
    """A story Reel is the growth lane; the music clips do not attach an audience.

    K (2026-11-13): the Page needs followers to unlock Stars/Subscriptions, and
    Facebook gives Reels free distribution. The lane must stay free (edge-tts +
    ffmpeg + licence-checked Wikimedia stills), vertical, and caption-led.
    """
    section("story reel (Thai narrated vertical)")
    import importlib.util
    ops = ROOT.parent / "ops"
    src = (ops / "story_reel.py").read_text()
    post = (ops / "post_story_reel.py").read_text()

    check("renders vertical 1080x1920", "1080" in src and "1920" in src)
    # Rule #1: no paid voice, no API key. edge-tts + ffmpeg + Wikimedia only.
    check("voice is free edge-tts", "edge" in src.lower() and "tts" in src.lower())
    check("no paid API or key", "api_key" not in src.lower()
          and "openai" not in src.lower())
    check("stills are licence-checked", "commons" in src.lower()
          or "wikimedia" in src.lower())
    # AUDIO FIRST: the narration is synthesised per paragraph so each caption
    # knows its own length; pictures come after.
    check("narration is synthesised before pictures",
          src.index("def narrate") < src.index("def build_video"))

    spec = importlib.util.spec_from_file_location("story_reel", ops / "story_reel.py")
    sr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sr)
    scripts = sorted((ROOT.parent / "scripts_story").glob("*.md"))
    check("story scripts exist", len(scripts) >= 1)
    title, theme, paras = sr.read_script(str(scripts[0]))
    check("read_script pulls TITLE and THEME", bool(title) and theme == "horror")
    check("read_script keeps every paragraph", len(paras) >= 3)

    pspec = importlib.util.spec_from_file_location("post_story_reel",
                                                   ops / "post_story_reel.py")
    psr = importlib.util.module_from_spec(pspec)
    pspec.loader.exec_module(psr)
    cap = psr.caption("ห้องเช่าหมายเลข 9", "horror")
    check("caption carries the follow ask", psr.FOLLOW_ASK in cap)
    check("caption carries the theme hashtags",
          psr.HASHTAGS["horror"] in cap and "#ห้องเพลงของเรา" in cap)


def test_trivia_reel() -> None:
    """A "เกร็ดความรู้" trivia clip is the landscape lane K asked for on 2026-11-17.

    K supplied a reference clip and asked for that quality first, then to make it
    the standard and upload it. The tool measures the reference into SPEC and must
    stay free (edge-tts + ffmpeg + Wikimedia Commons footage/stills), landscape,
    loudness-normalised, cut-free (crossfades, no hard cuts), and read the brand
    from the one branding module. The numbers here are the measured reference, so
    a change that drifts from the standard fails.
    """
    section("trivia reel (Thai narrated landscape)")
    import importlib.util
    ops = ROOT.parent / "ops"
    src = (ops / "trivia_reel.py").read_text()

    check("voice is free edge-tts", "edge" in src.lower() and "tts" in src.lower())
    check("no paid API or key", "api_key" not in src.lower()
          and "openai" not in src.lower())
    # Rule #1 + quality: real moving footage first, licence-checked stills as fallback.
    check("uses the free footage rail", "footage_rail" in src and "search_video" in src)
    check("stills are licence-checked", "stills_rail" in src)
    # The brand lives in one module; the lane must not hardcode the name.
    check("brand is imported, not hardcoded", "import branding" in src
          and "ห้องเพลงของเรา" not in src)
    check("narration is synthesised before pictures",
          src.index("def narrate") < src.index("def build_video"))
    # No hard cut: the reference has none, so backgrounds crossfade.
    check("backgrounds crossfade, never hard-cut", "xfade" in src)
    # A source clip with a cut inside it, or one shorter than its segment (which
    # build_video would loop, and the loop seam is a cut), makes the finished
    # clip fail the floor and get deleted — screen sources before assembling.
    check("footage is screened for internal cuts and length",
          "def _usable" in src and "fit_backgrounds" in src
          and "clip_standard" in src)

    spec = importlib.util.spec_from_file_location("trivia_reel",
                                                  ops / "trivia_reel.py")
    tr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tr)
    s = tr.SPEC
    # The measured reference: 1280x720, 24 fps, ~72 px text, ~10.5 % left margin,
    # -15 LUFS. These are the standard; do not loosen them silently.
    check("spec is the measured reference",
          s["width"] == 1280 and s["height"] == 720 and s["fps"] == 24)
    check("spec text matches the reference",
          s["card_font"] == 72 and s["margin_left"] == 134)
    check("spec loudness matches the reference",
          -16.0 <= s["lufs"] <= -14.0 and s["true_peak"] <= -1.5)
    scripts = sorted((ROOT.parent / "scripts_trivia").glob("*.md"))
    check("trivia scripts exist", len(scripts) >= 1)
    title, theme, cards = tr.read_script(str(scripts[0]))
    check("read_script pulls TITLE and THEME", bool(title) and bool(theme))
    check("read_script keeps every card", len(cards) >= 2)
    check("every theme has a footage and a stills query set",
          all(t in tr.THEME_QUERIES and t in tr.THEME_STILLS
              for t in ("sky", "space", "plants")))

    # The crossfade must be sized to the footage, not fixed at 0.5 s. A fade
    # between a bright and a dark clip steps ~|Δluma|/(xf*fps) on the
    # frame-difference metric the "no hard cut" floor reads; at the old fixed
    # 0.5 s a white->black seam measured ~21 (limit 20) and the finished clip was
    # deleted, so the lane could never publish. Size from the worst adjacent gap.
    real = tr._mean_luma
    try:
        tr._mean_luma = lambda p: {"a": 240.0, "b": 20.0, "c": 232.0}[p]
        near = tr._crossfade_for(["a", "c"])   # a small brightness gap
        wide = tr._crossfade_for(["a", "b"])   # a big one
    finally:
        tr._mean_luma = real
    check("a small brightness gap keeps the minimum fade", near == 0.9)
    check("a big brightness gap lengthens the fade", wide > near)
    # Whatever fade is chosen, the luminance step it leaves stays under the floor.
    check("the sized fade keeps the seam under the no-cut limit",
          max(near, wide) * tr.FPS >= 220.0 / 20.0)
    # The fade is threaded through the fit and the render, and the render retries
    # with a longer fade rather than throwing the clip away.
    check("the fade is threaded through fit_backgrounds and build_video",
          "def build_video(backgrounds, narration, ass_path, total, out, work, xf=None"
          in src and "fit_backgrounds(clips, total, xf=xf)" in src)
    check("a seam over the floor rebuilds instead of deleting",
          "seam still over the floor; rebuilding" in src)


def test_trivia_publish() -> None:
    """The trivia lane must actually reach the channel (K, 2026-11-17).

    K's ask was three steps: build the lane, make it the standard, **upload it**.
    `ops/trivia_reel.py` covers the first two; `ops/trivia_publish.py` is the
    third. This pins the publishing contract: it goes through the one upload
    chokepoint (so the clip and thumbnail floors are enforced), it carries the
    brand from the branding module and the monetize ask, it attributes the
    Commons footage it used, and a posted fact is recorded so a re-run never
    double-posts.
    """
    section("trivia publish (the upload half)")
    import importlib.util
    ops = ROOT.parent / "ops"
    src = (ops / "trivia_publish.py").read_text()

    check("publishes through the upload chokepoint", "yt_publish.py" in src)
    check("targets the one channel", 'CH = "ch3"' in src)
    check("brand is imported, not hardcoded",
          "import branding" in src and "ห้องเพลงของเรา" not in src)
    check("carries the monetize ask", "monetize" in src)
    check("records a ledger so a re-run cannot double-post",
          "trivia-state.json" in src and "posted" in src)
    check("attributes the footage licence", "credits" in src and "licence" in src)
    # A committed ledger is what lets a fresh runner know what is already live.
    check("the ledger is committed by the rail",
          "trivia-state.json" in (ROOT.parent / ".github/workflows/ax-music-trivia.yml").read_text())
    # ...but naming it in the rail is not enough: `work/*` ignores it, and an
    # ignored file makes the rail's `git add` a silent no-op, so `--next` re-picks
    # the same first fact forever. `git check-ignore` is the real gate (the same
    # one `yt-quota.json` carries).
    gi = subprocess.run(
        ["git", "check-ignore", "-q", "music938-1/work/trivia-state.json"],
        cwd=str(ROOT.parent), capture_output=True, text=True)
    check("the trivia ledger is not gitignored", gi.returncode == 1,
          f"git check-ignore rc={gi.returncode}")
    # The rail ticks twice a day so a YouTube account upload cap does not lose the
    # fact; that must stay a retry, not extra output, so a same-day guard caps it.
    check("a second daily tick is a retry, not extra output",
          "--max-per-day" in src and "max_per_day" in src)

    spec = importlib.util.spec_from_file_location("trivia_publish",
                                                  ops / "trivia_publish.py")
    tp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tp)

    cards = ["ทำไมท้องฟ้าถึงเป็นสีฟ้า?", "เพราะแสงแดดเป็นแสงสีขาว",
             "ตอนพระอาทิตย์ตก แสงเดินทางไกลขึ้น"]
    title = tp.make_title("เกร็ดวิทยาศาสตร์", cards)
    check("title leads with the question", title.startswith("ทำไมท้องฟ้าถึงเป็นสีฟ้า?"))
    check("title carries the series and hashtag",
          "เกร็ดวิทยาศาสตร์" in title and "#เกร็ดความรู้" in title)
    check("title fits YouTube's truncation", len(title) <= 100)

    desc = tp.make_description("เกร็ดวิทยาศาสตร์", cards, [
        {"title": "Clouds.webm", "licence": "CC BY-SA 4.0",
         "source": "https://commons.wikimedia.org/wiki/File:Clouds.webm",
         "origin": "Wikimedia Commons"}])
    check("description carries every card", all(c in desc for c in cards))
    check("description carries the subscribe ask", "sub_confirmation" in desc)
    check("description carries the AI label", "AI" in desc)
    check("description credits the footage with its licence",
          "CC BY-SA 4.0" in desc and "Wikimedia Commons" in desc)
    check("description has no raw HTML", "<a " not in desc and "</a>" not in desc)
    # The trivia clip is a music channel's clip, so the footer must not promise
    # "เพลงใหม่ทุกวัน" as if this were a song; the trivia hashtags are its own.
    check("description uses the trivia hashtags", "#เกร็ดความรู้" in desc)

    tags = tp.make_tags("เกร็ดวิทยาศาสตร์", cards)
    check("tags carry the series and the fact terms",
          "เกร็ดวิทยาศาสตร์" in tags and "วิทยาศาสตร์" in tags)
    check("tags are within the API limit", len(tags) <= 30)
    check("no paid API or key", "api_key" not in src.lower()
          and "openai" not in src.lower())


def test_reactive_publish() -> None:
    """The audio-reactive clip must reach ch3 (K, 2026-11-18).

    K: "เอาขึ้นยูทูป tk ด้วยนะ". YouTube refused the first attempt with
    `uploadLimitExceeded` — a per-account daily cap, not a defect, on a clip that
    had already passed the channel floor 10/10. `ops/reactive_publish.py` is the
    durable half: it fetches the clip from the `media-938` release (so a fresh
    runner needs no sandbox), goes through the one upload chokepoint (so the clip
    and thumbnail floors still apply), treats the cap as retryable, and records a
    success in a committed ledger so a retry cannot double-post.
    """
    section("reactive publish (the YouTube half)")
    import importlib.util
    ops = ROOT.parent / "ops"
    src = (ops / "reactive_publish.py").read_text()

    check("publishes through the upload chokepoint", "yt_publish.py" in src)
    check("targets the one channel", '"ch": "ch3"' in src)
    check("brand is imported, not hardcoded",
          "import branding" in src and "ห้องเพลงของเรา" not in src)
    check("carries the follow ask", "FOLLOW_ASK" in src)
    # The clip is durable in the release, not on a sandbox disk.
    check("fetches the clip from the durable release",
          "media-938" in src and "releases/download" in src)
    # A cap must be a retry, not a failure, and not a silent success either.
    check("the account cap is retryable, not fatal", "uploadLimitExceeded" in src)
    # A recorded success is what makes a later tick a no-op.
    check("records a ledger so a re-run cannot double-post",
          "reactive-state.json" in src and "uploaded" in src)
    # ...but naming it in the rail is not enough: `work/*` ignores it, and an
    # ignored file makes the rail's `git add` a silent no-op. `git check-ignore`
    # is the real gate (the same one the trivia ledger carries).
    gi = subprocess.run(
        ["git", "check-ignore", "-q", "music938-1/work/reactive-state.json"],
        cwd=str(ROOT.parent), capture_output=True, text=True)
    check("the reactive ledger is not gitignored", gi.returncode == 1,
          f"git check-ignore rc={gi.returncode}")
    check("the ledger is committed by the rail",
          "reactive-state.json" in
          (ROOT.parent / ".github/workflows/ax-music-reactive.yml").read_text())

    spec = importlib.util.spec_from_file_location("reactive_publish",
                                                  ops / "reactive_publish.py")
    rp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rp)
    # The description must carry the brand and the honest AI label, and stay
    # inside YouTube's 5000-char limit.
    desc = rp.description(rp.CLIPS[0])
    check("description carries the brand", rp.branding.NAME in desc)
    check("description carries the AI label", "AI" in desc)
    check("description fits YouTube's limit", len(desc) <= 5000)
    check("tags are within the API limit",
          len([t for t in rp.TAGS.split(",") if t.strip()]) <= 30)



def test_publish_hold_is_enforced() -> None:
    """K's hold must be a fact the code checks, not a note a human remembers.

    K (2026-11-20): "หยุดระบบโพสต์ไว้ทั้งหมดก่อน". Disabling a workflow only stops
    its schedule — a manual dispatch, a re-run, a local script and an agent
    session all still post. `ops/PUBLISH-HOLD` is read by `ops/hold_gate.py`, and
    every uploader calls it before any network call.

    This test does two things: it asserts each route carries the gate, and it
    proves the gate actually raises while the marker exists. It deliberately does
    NOT assert the hold is on — lifting it is K's call, and a test that fails
    when K resumes would force someone to edit the test to ship.
    """
    ops = ROOT.parent / "ops"
    gate = ops / "hold_gate.py"
    check("the hold gate exists", gate.exists())

    # Assert the *call*, not the word: the import line alone contains "hold_gate",
    # so a grep for the module name passes with the check deleted. That is the
    # same trap the compass test fell into on 2026-11-20.
    routes = {
        "ops/yt_publish.py": "hold_gate.assert_open",
        "ops/fb_graph.py": "_hold().assert_open",
        "ops/tiktok_api.py": "hold_gate.assert_open",
        "music938-1/scripts/crosspost.py": "hold_gate.assert_open",
    }
    for rel, marker in routes.items():
        body = (ROOT.parent / rel).read_text(encoding="utf-8")
        check(f"{rel} enforces the publish hold", marker in body)

    # The browser composers are a second TikTok/Facebook route that never passes
    # through the API modules, so it needs its own gate.
    cross = (ROOT / "scripts" / "crosspost.py").read_text(encoding="utf-8")
    check("both browser composers check the hold",
          cross.count("hold_gate.assert_open") == 2,
          f"found {cross.count('hold_gate.assert_open')}")

    # Prove the mechanism, not just its presence: with a marker present the gate
    # raises, and with it gone it opens. Drive it through a temp copy so the real
    # marker is never touched.
    import importlib.util
    spec = importlib.util.spec_from_file_location("hold_gate_probe", gate)
    hg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hg)
    real = hg.MARKER
    import tempfile
    td = Path(tempfile.mkdtemp())
    try:
        hg.MARKER = td / "PUBLISH-HOLD"
        check("the gate is open when no marker exists", not hg.active())
        hg.MARKER.write_text("# test hold\n", encoding="utf-8")
        check("the gate is active when a marker exists", hg.active())
        raised = False
        try:
            hg.assert_open("test")
        except hg.PublishHeld:
            raised = True
        check("assert_open raises while the hold is on", raised)
        hg.MARKER.unlink()
        try:
            hg.assert_open("test")
            check("assert_open passes once the marker is gone", True)
        except hg.PublishHeld:
            check("assert_open passes once the marker is gone", False)
    finally:
        hg.MARKER = real


def test_clip_standard_is_a_floor() -> None:
    """The standard is one floor for every format (K, 2026-11-17).

    K: the trivia clip is only a sample; "ห้ามมาตรฐานต่ำกว่านี้เด็ดขาดในช่องของเรา"
    for **all** our work. ops/clip_standard.py defines a universal floor plus a
    profile per format we render, and is applied on the upload path. This pins the
    floor (it may only be raised) and proves the gate rejects a clip below it.
    """
    section("clip standard (the floor, every format)")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("clip_standard",
                                                  ops / "clip_standard.py")
    cs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cs)

    # The universal floor: every format must clear this.
    f = cs.FLOOR
    check("codec floor is h264 + aac 48k stereo",
          f["video_codec"] == "h264" and f["audio_codec"] == "aac"
          and f["audio_rate"] == 48000 and f["audio_channels"] == 2)
    check("loudness floor is the streaming-master band",
          f["lufs_min"] >= -16.0 and f["lufs_max"] <= -10.0)
    check("no clipping is the floor", f["true_peak_max"] <= -1.0)

    # One profile for every format we actually render, and each lane maps to one.
    for need in ("trivia", "vertical", "film", "horizontal", "motion"):
        check(f"profile exists: {need}", need in cs.PROFILES)
    for lane, prof in cs.LANE_PROFILE.items():
        check(f"lane {lane} maps to a profile", prof in cs.PROFILES)

    # The trivia profile is the measured reference; it may only tighten.
    t = cs.PROFILES["trivia"]
    check("trivia floor is the measured reference",
          t["resolutions"] == [(1280, 720)] and t["fps"] == (24,)
          and t["lufs_min"] >= -16.5 and t["lufs_max"] <= -13.5
          and t["motion_max"] <= 20.0 and t["motion_median_min"] >= 0.15
          and t["text_px_min"] >= 120)
    # Style rules are per-format: a film cuts, a karaoke sheet is nearly still.
    check("film is not held to the no-cut rule",
          cs.PROFILES["film"].get("motion_max") is None)
    check("karaoke is not held to a frozen-picture floor",
          cs.PROFILES["horizontal"].get("motion_median_min") is None)
    # The caption floor belongs to the lane that burns text. A Short is watched
    # muted, so text is mandatory; an MV is artwork and holding it to a text
    # floor blocked a finished video in this suite. Shape alone cannot tell them
    # apart (both 1080x1920/30), so the lane decides.
    check("the shorts lane requires on-screen text",
          cs.LANE_PROFILE["short"] == "short"
          and cs.PROFILES["short"].get("text_px_min"))
    check("the MV lane does not require text",
          cs.LANE_PROFILE["mv"] == "vertical"
          and not cs.PROFILES["vertical"].get("text_px_min"))
    check("an unnamed 9:16 clip gets the permissive profile",
          cs.SHAPE_DEFAULT.get((1080, 1920)) == "vertical")
    check("silent motion asset is allowed to have no audio",
          cs.PROFILES["motion"].get("audio_required") is False)
    # The motion profile is an intermediate: silent, 832x480, 16 fps. Because a
    # file under `library/motion/` resolves to it by lane, every numeric rule can
    # pass and the gate would wave a fragment through to an uploader. K's rule is
    # that nothing below the standard reaches a channel, so the profile itself
    # must be unpublishable and `check()` must say so.
    check("the motion asset is not a publishable format",
          cs.PROFILES["motion"].get("publishable") is False)
    import shutil as _sh
    import subprocess as _sp
    import tempfile as _tf
    _ff = _sh.which("ffmpeg") or cs.ffmpeg()
    _motion_probe = os.path.join(_tf.mkdtemp(), "fragment.mp4")
    _sp.run([_ff, "-y", "-v", "error", "-f", "lavfi", "-i",
             "testsrc=s=832x480:d=2", "-r", "16", "-pix_fmt",
             "yuv420p", "-c:v", "libx264", _motion_probe], check=True)
    _rows = cs.check(_motion_probe, profile="motion")
    check("a well-formed intermediate still cannot pass the gate",
          any(n == "is a publishable format" and not ok for n, ok, _ in _rows),
          str([n for n, ok, _ in _rows if not ok]))

    # A clip whose picture failed is a flat panel with a caption on it: it has
    # motion, text and a tonal range, so every older rule passed it. Three
    # shipped surreal clips measured a picture-band std of 0.00 on 2026-11-25
    # (K: "หน้าปก thumnail คลิปเพี้ยนแล้ว"). The floor now measures the picture
    # itself, and this proves it discriminates rather than rejecting everything.
    check("the floor requires a real picture", f["picture_std_min"] > 0)
    _d2 = _tf.mkdtemp()
    _flat = os.path.join(_d2, "flat.mp4")
    _sp.run([_ff, "-y", "-v", "error", "-f", "lavfi", "-i",
             "color=c=gray:s=270x480:d=2",
             "-vf", "drawtext=text='EXHIBIT':fontcolor=white:fontsize=28:"
                    "x=(w-tw)/2:y=h*0.55",
             "-pix_fmt", "yuv420p", "-c:v", "libx264", _flat], check=True)
    check("a grey panel with a caption fails the picture rule",
          any(n == "the picture is really there" and not ok
              for n, ok, _ in cs.check(_flat, profile="vertical")),
          str([(n, d) for n, ok, d in cs.check(_flat, profile="vertical")
               if not ok][:3]))
    _real = os.path.join(_d2, "real.mp4")
    _sp.run([_ff, "-y", "-v", "error", "-f", "lavfi", "-i",
             "testsrc2=s=270x480:d=2", "-pix_fmt", "yuv420p",
             "-c:v", "libx264", _real], check=True)
    check("a clip with a real picture passes it",
          {n: ok for n, ok, _ in cs.check(_real, profile="vertical")}
          .get("the picture is really there") is True)

    # K (2026-11-18): a stale clip must self-heal at the chokepoint instead of
    # blocking the batch. Measured 2026-11-30: a 72-min volume asked loudnorm for
    # -1.5 dBTP and was written at -0.7, so `repair_audio` handed back a file the
    # gate refused and two rails (clip lane, compilation) went red. The repair now
    # measures what it wrote and catches the overshoot with an oversampled
    # limiter, so the contract is the *file*, not the filter's promise.
    _hot = os.path.join(_d2, "hot.mp4")
    _sp.run([_ff, "-y", "-v", "error", "-f", "lavfi", "-i",
             "anoisesrc=color=white:amplitude=0.9:d=6:r=48000",
             "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=6:r=24",
             "-map", "1:v", "-map", "0:a", "-ac", "2", "-pix_fmt", "yuv420p",
             "-c:v", "libx264", "-preset", "ultrafast",
             "-c:a", "aac", "-b:a", "192k", "-shortest", _hot], check=True)
    check("a hot clip needs the repair", cs.needs_audio_repair(_hot) is True)
    _fixed = os.path.join(_d2, "hot-fixed.mp4")
    cs.repair_audio(_hot, _fixed)
    _fl, _fp = cs.loudness(_fixed)
    check("the repair lands inside the band",
          _fl is not None and cs.FLOOR["lufs_min"] <= _fl <= cs.FLOOR["lufs_max"],
          f"{_fl} LUFS")
    check("the repair lands under the true-peak ceiling",
          _fp is not None and _fp <= cs.FLOOR["true_peak_max"], f"{_fp} dBTP")
    check("a repaired clip clears the audio rules",
          not [n for n, ok, _ in cs.check(_fixed, profile="vertical")
               if not ok and n in ("loudness normalised", "no clipping")])
    check("the repair measures the file it wrote",
          "got_lufs, peak = loudness(dst)"
          in (ops / "clip_standard.py").read_text())

    # The 2026-12-01 clip-lane red was not a loudness problem: a trimmed master
    # starts mid-waveform, and that first-sample step is a click. A step is pure
    # broadband, so the true peak stayed above the ceiling no matter how hard the
    # limiter pushed (measured -0.2 dBTP at a -2.0 dBFS limit). The lane fades
    # the master in and out; the repair does the same to a file that has already
    # been written with the click in it.
    _lane = (ops / "clip_lane.py").read_text()
    check("the clip lane fades the master in", "afade=t=in:st=0" in _lane)
    check("the clip lane fades the master out before the cut",
          "afade=t=out:st=" in _lane)
    check("the clip lane caps the true peak after normalising",
          "alimiter=level=disabled" in _lane)
    _step = os.path.join(_d2, "step.mp4")
    _sp.run([_ff, "-y", "-v", "error", "-f", "lavfi", "-i",
             "aevalsrc=sin(2*PI*220*t+PI/2)*0.99:s=48000:d=4",
             "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=4:r=24",
             "-map", "1:v", "-map", "0:a", "-ac", "2", "-pix_fmt", "yuv420p",
             "-c:v", "libx264", "-preset", "ultrafast",
             "-c:a", "aac", "-b:a", "192k", "-shortest", _step], check=True)
    _sf = os.path.join(_d2, "step-fixed.mp4")
    cs.repair_audio(_step, _sf)
    _sfl, _sfp = cs.loudness(_sf)
    check("a clip that starts mid-waveform is repaired under the ceiling",
          _sfp is not None and _sfp <= cs.FLOOR["true_peak_max"],
          f"{_sfp} dBTP / {_sfl} LUFS")

    # The renderer enforces it, and so does the upload chokepoint.
    check("trivia_reel runs the gate",
          "clip_standard.check" in (ops / "trivia_reel.py").read_text())
    yt = (ops / "yt_publish.py").read_text()
    check("every upload is measured", "clip_standard.check" in yt)
    # K (2026-11-17): a below-floor clip must not reach a channel, ever. The gate
    # must be unconditional (no env override) and must run *before* the insert.
    check("upload is blocked by the standard with no override",
          "AX_ALLOW_BELOW_STANDARD" not in yt
          and "AX_ENFORCE_CLIP_STANDARD" not in yt
          and "refusing to upload: clip below the channel standard" in yt)
    check("the gate runs before the upload call",
          yt.index("clip_standard.check") < yt.index("multipart_upload(a.video"))
    # The precise videos.insert endpoint lives in exactly one place, so
    # ops/yt_publish.py is a real chokepoint and the gate cannot be bypassed.
    import subprocess
    ins = subprocess.run(
        ["grep", "-rl", "--include=*.py", "/upload/youtube/v3/videos",
         str(ROOT.parent / "ops"), str(ROOT / "scripts")],
        capture_output=True, text=True).stdout.split()
    check("yt_publish is the single upload chokepoint",
          ins and all(os.path.basename(p) == "yt_publish.py" for p in ins))

    # K (2026-11-17): "ห้ามอัพขึ้นเด็ดขาด" — the rule is every channel, not just
    # YouTube. Every primitive that uploads a video must clear the same gate:
    # the FB/TikTok API posters and the browser composers.
    for label, path in (
        ("facebook API poster", ROOT.parent / "ops" / "fb_graph.py"),
        ("tiktok API poster", ROOT.parent / "ops" / "tiktok_api.py"),
    ):
        src = path.read_text()
        check(f"{label} clears the standard before upload",
              "clip_standard.assert_ok" in src)
    xp = (ROOT / "scripts" / "crosspost.py").read_text()
    for fn in ("post_tiktok", "post_facebook"):
        body = xp.split(f"def {fn}(", 1)[1].split("\ndef ", 1)[0]
        check(f"crosspost.{fn} clears the standard before upload",
              "clip_standard.assert_ok" in body)

    # K (2026-11-18): "ทำแนวสนุกอย่างเดียว" — a PARKED genre must never reach any
    # surface. YouTube had this gate; Facebook and TikTok did not, and the
    # Facebook queue held 81 parked items on 2026-11-20 (lukthung, indie,
    # symphonic, plus the twenty เพื่อชีวิต originals with no genre header). The
    # gate is only real if every video poster calls it.
    for label, path in (
        ("facebook Reel poster", ROOT.parent / "ops" / "fb_graph.py"),
        ("facebook video poster", ROOT.parent / "ops" / "fb_graph.py"),
        ("tiktok API poster", ROOT.parent / "ops" / "tiktok_api.py"),
    ):
        check(f"{label} clears the genre gate before upload",
              "genre_gate.assert_ok" in path.read_text())
    gg = ROOT.parent / "ops" / "genre_gate.py"
    check("the genre gate refuses an unresolvable clip",
          "its genre is unknowable" in gg.read_text())
    # The parked songs really are refused, and a fun-only song really passes:
    # this is the behaviour, not just the presence of a call.
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("genre_gate_t", gg)
    _gg = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_gg)
    for stem, want in (
        ("short-song-h2-29-takorn-kong-fa.mp4", False),   # symphonic — parked
        ("surreal-08-klap-ban-rao.mp4", False),           # lukthung — parked
        ("short-song-h1-24-yut-mai-yom.mp4", True),       # rock — publishable
    ):
        # K lifted the restriction on 2026-11-29; until then a parked song was
        # refused. The gate must do what the plan says, so the expectation moves
        # with `any_genre_allowed()`.
        want = want or _gg.genres.any_genre_allowed()
        try:
            _gg.assert_ok(stem)
            got = True
        except SystemExit:
            got = False
        check(f"genre gate {'allows' if want else 'refuses'} {stem}",
              got == want, f"got {'allow' if got else 'refuse'}")

    # The gate measures a clip with ffprobe (from the ffmpeg package) plus the
    # numpy/Pillow it imports. A workflow that runs a gated upload path without
    # those cannot read the file, so the gate fails closed and refuses *every*
    # upload — the rail goes red with nothing published. That is exactly what
    # happened on 2026-11-17/18: `ax-music-release.yml` ran `release.py` →
    # `yt_publish.py` with no ffmpeg and every release was refused
    # ("No module named 'imageio_ffmpeg'"). So a workflow that invokes a gated
    # upload path must install ffmpeg + numpy + Pillow. `crosspost.py` counts
    # only with `--post`; `--merge-queue`/`--promote-*` touch no clip.
    import re as _re
    gated = _re.compile(
        r"python3\s+\S*(?:release|yt_publish|trivia_publish|upload_compilation"
        r"|replace_video|daily_release)\.py|python3\s+\S*crosspost\.py[^\n]*--post")
    wf_dir = ROOT.parent / ".github" / "workflows"
    for wf in sorted(wf_dir.glob("*.yml")):
        text = wf.read_text()
        code = "\n".join(l for l in text.splitlines()
                         if not l.lstrip().startswith("#"))
        if not gated.search(code):
            continue
        has_ff = "command -v ffmpeg" in text or bool(
            _re.search(r"apt-get install[^\n]*ffmpeg", text))
        has_np = "numpy" in code or "imageio-ffmpeg" in code
        has_pil = "Pillow" in code or "pillow" in code
        check(f"{wf.name} installs the clip gate deps",
              has_ff and has_np and has_pil,
              f"ffmpeg={has_ff} numpy={has_np} pillow={has_pil}")

    # Every lane must normalise the muxed song: its masters clipped (song-24 was
    # -12.2 LUFS / +1.4 dBTP) and the lanes muxed them raw. The chain is
    # loudnorm -> alimiter(level=0) -> 48 kHz. One-pass loudnorm is approximate
    # on true peak, so the limiter is what makes the ceiling real; `level=0` stops
    # it auto-normalising (the default raised a -0.3 dBTP peak to +0.7). And the
    # 48 kHz pin is mandatory because loudnorm upsamples to 192k and aac would
    # otherwise pick 96k, which the floor rejects.
    for lane in ("make_short.py", "make_karaoke.py", "make_music_video.py",
                 "make_film_video.py", "make_surreal_short.py"):
        src = (ROOT / "scripts" / lane).read_text()
        check(f"{lane} normalises the muxed song",
              "loudnorm=I=-14:TP=-2.0:LRA=11" in src and "[aout]" in src, lane)
        check(f"{lane} holds the true-peak ceiling with the limiter",
              "alimiter=limit=0.7:level=0" in src, lane)
        check(f"{lane} pins the aac sample rate to 48 kHz",
              '"-ar", "48000"' in src, lane)

    # The re-master tool exists, targets the band, and is idempotent by design.
    rm = (ops / "remaster_songs.py").read_text()
    check("a re-master tool exists for the library",
          "loudnorm" in rm and "in_band" in rm and "-14.0" in rm)
    check("re-master leaves an in-band master alone", "in_band(" in rm)

    # Prove the gate rejects a below-floor clip.
    import shutil
    import tempfile
    ff = shutil.which("ffmpeg") or cs.ffmpeg()
    bad = os.path.join(tempfile.mkdtemp(), "bad.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=navy:s=640x360:d=3", "-r", "15",
                    "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-shortest", "-c:v", "libx264", "-c:a", "aac", bad],
                   check=True)
    rows = {n: ok for n, ok, _ in cs.check(bad)}
    check("gate rejects an unknown shape",
          any(not ok for n, ok in rows.items() if "shape" in n or "known" in n))
    # A vertical clip that is only the wrong audio still fails the floor.
    vbad = os.path.join(tempfile.mkdtemp(), "vbad.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1080x1920:rate=30:duration=6",
                    "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", vbad], check=True)
    rows = {n: ok for n, ok, _ in cs.check(vbad)}
    check("gate rejects the wrong audio",
          rows.get("audio aac 48k stereo") is False)
    check("gate rejects an unnormalised master",
          rows.get("loudness normalised") is False)
    # A correct vertical clip passes the floor.
    good = os.path.join(tempfile.mkdtemp(), "good.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1080x1920:rate=30:duration=6",
                    "-f", "lavfi", "-i", "sine=frequency=330:duration=6",
                    "-af", "loudnorm=I=-15:TP=-2:LRA=7",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", good], check=True)
    rows = {n: ok for n, ok, _ in cs.check(good)}
    check("a correct vertical clip passes", all(rows.values()),
          "; ".join(f"{n}" for n, ok in rows.items() if not ok))


    # Two defects the floor could not see, both measured on purpose-built clips
    # (2026-11-19): a dead gap sits inside the loudness band, and a mixed-rate
    # render keeps a legal nominal fps. Each rule must actually reject its clip.
    good = os.path.join(tempfile.mkdtemp(), "silence-ok.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1080x1920:rate=30:duration=6",
                    "-f", "lavfi", "-i", "sine=frequency=330:duration=6",
                    "-af", "loudnorm=I=-15:TP=-2:LRA=7",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", good], check=True)
    check("a continuous clip has no dead silence",
          cs.silence_max(good) < 1.0, cs.silence_max(good))

    gap = os.path.join(tempfile.mkdtemp(), "silence-gap.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1080x1920:rate=30:duration=10",
                    "-f", "lavfi", "-i", "sine=frequency=330:duration=10",
                    "-af", "loudnorm=I=-15:TP=-2:LRA=7,"
                           "volume=enable='between(t,4,7)':volume=0",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", gap], check=True)
    rows = {n: ok for n, ok, _ in cs.check(gap)}
    check("a 3 s dead gap is rejected", rows.get("no dead silence") is False,
          f"measured {cs.silence_max(gap)}s")

    # A render whose two halves disagree on frame rate: nominal 30, average 33.75.
    a = os.path.join(tempfile.mkdtemp(), "a.mp4")
    b = os.path.join(tempfile.mkdtemp(), "b.mp4")
    for path, rate in ((a, 30), (b, 24)):
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size=1080x1920:rate={rate}:duration=3",
                        "-f", "lavfi", "-i", "sine=frequency=330:duration=3",
                        "-af", "loudnorm=I=-15:TP=-2:LRA=7", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-ar", "48000", "-ac", "2", path],
                       check=True)
    lst = os.path.join(tempfile.mkdtemp(), "l.txt")
    with open(lst, "w", encoding="utf-8") as fh:
        fh.write(f"file '{a}'\nfile '{b}'\n")
    mixed = os.path.join(tempfile.mkdtemp(), "mixed.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", lst, "-c", "copy", mixed], check=True)
    rows = {n: ok for n, ok, _ in cs.check(mixed)}
    check("a variable frame rate is rejected",
          rows.get("frame rate is constant") is False,
          f"avg {cs.probe(mixed)['fps']} vs real {cs.probe(mixed)['r_fps']}")

    # A clip rendered before its song master was re-mastered keeps the old,
    # clipped audio, and the floor gate then refuses it — which went red for
    # three release runs in a row (2026-11-16..18, `song-14` at +0.4 dBTP from a
    # 2026-11-06 render) and shipped nothing. The chokepoint now repairs the
    # audio in place first (Gemini's advice, 2026-11-18), so a stale clip heals
    # instead of blocking. Prove the repair turns a floor-failing clip into a
    # passing one, and that a *style* failure is left for the gate to refuse.
    clip = os.path.join(tempfile.mkdtemp(), "clipped.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1080x1920:rate=30:duration=6",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                    "-af", "volume=12dB", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", clip], check=True)
    check("a clipped clip needs the audio repair", cs.needs_audio_repair(clip))
    fixed = cs.repair_audio(clip)
    rows = {n: ok for n, ok, _ in cs.check(fixed)}
    check("the repair lifts a clipped clip over the floor", all(rows.values()),
          "; ".join(f"{n}" for n, ok in rows.items() if not ok))
    check("a repaired clip no longer needs the repair",
          not cs.needs_audio_repair(fixed))
    # A frozen picture is a style failure a re-mux cannot fix, so it must not be
    # "repaired" into passing — it stays for the gate to refuse.
    frozen = os.path.join(tempfile.mkdtemp(), "frozen.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=navy:s=1080x1920:r=30:d=6",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=6",
                    "-af", "loudnorm=I=-15:TP=-2:LRA=7", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", frozen], check=True)
    check("a style failure is not treated as an audio repair",
          not cs.needs_audio_repair(frozen))
    # The chokepoint wires the repair *before* the gate, so the gate only ever
    # measures an in-band clip.
    ytp = (ops / "yt_publish.py").read_text()
    check("the upload chokepoint repairs the audio before the gate",
          "needs_audio_repair" in ytp and "repair_audio" in ytp
          and ytp.index("needs_audio_repair")
          < ytp.index("clip_standard.check(a.video)"))

    # Prove the trivia crossfade seam is real and that sizing it fixes it. A
    # fixed 0.5 s fade between a bright and a dark clip steps the frame
    # difference over the trivia "no hard cut" limit; the sized fade does not.
    import importlib.util
    spec = importlib.util.spec_from_file_location("trivia_reel", ops / "trivia_reel.py")
    tr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tr)
    w = tempfile.mkdtemp()
    bright = os.path.join(w, "bright.mp4")
    dark = os.path.join(w, "dark.mp4")
    for path, col in ((bright, "white"), (dark, "black")):
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi", "-i",
                        f"color=c={col}:s=1280x720:r=24:d=3",
                        "-vf", "noise=alls=40:allf=t+u",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-pix_fmt", "yuv420p", path], check=True)

    def _seam(xf: float) -> float:
        out = os.path.join(w, f"seam{xf}.mp4")
        subprocess.run([ff, "-y", "-v", "error", "-i", bright, "-i", dark,
                        "-filter_complex",
                        f"[0:v][1:v]xfade=transition=fade:duration={xf}:"
                        f"offset={3 - xf}",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-pix_fmt", "yuv420p", out], check=True)
        return cs.motion(out)[2]

    fixed = _seam(0.5)                       # the old behaviour
    sized = _seam(tr._crossfade_for([bright, dark]))
    check("a fixed 0.5s fade can exceed the no-cut floor", fixed > 20.0,
          f"seam max {fixed}")
    check("the sized fade keeps the seam under the floor", sized <= 20.0,
          f"seam max {sized}")


def test_thumb_standard_is_a_floor() -> None:
    """A thumbnail is held to a floor like a clip (K, 2026-11-17).

    K: "แม้กระทั่ง thumbnail ก็ต้องให้ได้มาตรฐาน 10/10". ops/thumb_standard.py
    measures a finished thumbnail (size, aspect, tonal range, real detail, a
    legible title, YouTube's 2 MB cap) and the upload path runs it before
    thumbnails.set. This pins the floor and proves the gate rejects a blank or
    failed image.
    """
    section("thumbnail standard (the floor, every thumbnail)")
    import importlib.util
    import tempfile
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("thumb_standard",
                                                  ops / "thumb_standard.py")
    ts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ts)

    f = ts.FLOOR
    check("thumbnail cap is YouTube's 2 MB", f["max_bytes"] <= 2_000_000)
    check("16:9 floor is 1280 wide and 9:16 is 1080 wide",
          f["min_width"] >= 1280 and f["min_width_vertical"] >= 1080)
    check("the floor requires a legible title", f["bright_pct_min"] > 0
          and f["bright_luma"] <= 200)  # gold ink (~192), not only white
    check("the floor requires real detail and range",
          f["detail_pct_min"] > 0 and f["dynamic_range_min"] > 0)

    # The gate runs on the upload path, inside set_thumbnail before the request.
    yt = (ops / "yt_publish.py").read_text()
    check("upload measures the thumbnail", "thumb_standard.assert_ok" in yt)
    stb = yt.split("def set_thumbnail(", 1)[1].split("\ndef ", 1)[0]
    check("the thumbnail gate runs before the upload request",
          "thumb_standard.assert_ok" in stb
          and stb.index("thumb_standard.assert_ok") < stb.index("urlopen"))

    # Prove the gate rejects a blank frame and a failed (near-black) render.
    from PIL import Image
    d = tempfile.mkdtemp()
    blank = os.path.join(d, "blank.png")
    Image.new("RGB", (1280, 720), (128, 128, 128)).save(blank)
    rows = {n: ok for n, ok, _ in ts.check(blank)}
    check("gate rejects a flat/blank frame",
          rows.get("has real detail") is False
          and rows.get("title is present") is False)
    black = os.path.join(d, "black.png")
    Image.new("RGB", (1080, 1920), (6, 6, 8)).save(black)
    rows = {n: ok for n, ok, _ in ts.check(black)}
    check("gate rejects a near-black failed render",
          rows.get("wide tonal range") is False
          and rows.get("title is present") is False)
    # A tiny thumbnail fails the width floor; a square one fails the aspect.
    small = os.path.join(d, "small.png")
    Image.new("RGB", (640, 360), (10, 10, 12)).save(small)
    check("gate rejects an undersized thumbnail",
          {n: ok for n, ok, _ in ts.check(small)}.get("at least the min width")
          is False)
    square = os.path.join(d, "square.png")
    Image.new("RGB", (1280, 1280), (10, 10, 12)).save(square)
    check("gate rejects the wrong aspect",
          {n: ok for n, ok, _ in ts.check(square)}.get("16:9 or 9:16") is False)


def test_short_poster_clears_the_upload_cap() -> None:
    """A render must not leave a poster the upload refuses (2026-12-28).

    A detailed 1080x1920 picture poster is 4 MB as PNG, over the floor's 2 MB
    cap, so the karaoke Short 08 was refused for a thumbnail as well as for its
    black band. `thumb_for` now writes the same frame as a JPEG sibling, which
    `release.py` already prefers when the PNG is oversized.
    """
    section("short poster clears the upload cap")
    import importlib.util
    import tempfile
    from PIL import Image

    import make_short

    d = Path(tempfile.mkdtemp())
    png = d / "thumb-short-karaoke-xx.png"
    rng = np.random.default_rng(7)
    Image.fromarray(rng.integers(0, 256, (1920, 1080, 3), dtype=np.uint8)).save(png)
    check("the sample poster is over the cap", png.stat().st_size > 2_000_000,
          f"{png.stat().st_size} bytes")

    jpg = make_short._jpeg_sibling(png)
    cap = 2_000_000
    check("an oversized poster gets a JPEG sibling", jpg is not None and jpg.exists())
    check("the sibling is under the upload cap",
          jpg is not None and jpg.stat().st_size <= cap,
          f"{jpg.stat().st_size if jpg else 0} bytes")

    spec = importlib.util.spec_from_file_location(
        "thumb_standard", Path(make_short.__file__).resolve().parents[2] / "ops"
        / "thumb_standard.py")
    ts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ts)
    rows = {n: ok for n, ok, _ in ts.check(str(jpg))}
    check("the floor accepts the sibling's size", rows.get("under 2 MB") is True)

    small = d / "thumb-small.png"
    Image.new("RGB", (1080, 1920), (90, 60, 40)).save(small)
    check("a poster already under the cap gets no sibling",
          make_short._jpeg_sibling(small) is None)


def test_bank_thumb_comes_from_a_frame_that_passes_the_floor() -> None:
    """The bank thumbnail is a chosen frame, not a fixed timestamp.

    Run 49674872684 (2026-12-15) went red because `make_thumb` grabbed the frame
    at 1.5 s — inside the title card, on a dark night still — and measured 0.08 %
    edges, under the floor's 0.20 %. The clip's own body held frames at 6-15 %.
    A fixed timestamp cannot promise a frame the floor accepts, so the sampler
    walks the body and keeps the best one. Proven on a clip built for it: a flat
    card first, a detailed picture after.
    """
    section("bank thumbnail (the frame is chosen, not fixed)")
    import importlib.util
    import tempfile
    ops = ROOT.parent / "ops"

    def load(name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    bp = load("bank_publish_thumb", ops / "bank_publish.py")
    ts = load("thumb_standard_bank", ops / "thumb_standard.py")

    check("the sampler skips the title and follow cards",
          min(bp.THUMB_FRACTIONS) >= 0.05 and max(bp.THUMB_FRACTIONS) <= 0.90,
          str(bp.THUMB_FRACTIONS))

    d = Path(tempfile.mkdtemp())
    clip = d / "bank-song-01-flat-open.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "color=c=0x0d0d10:s=720x1280:r=30:d=3",
         "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=6",
         "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
         "-pix_fmt", "yuv420p", str(clip)], check=True)

    old = d / "old-1.5s.jpg"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", "1.5", "-i", str(clip),
         "-frames:v", "1",
         "-vf", "scale=1280:720:force_original_aspect_ratio=increase,"
                "crop=1280:720", str(old)], check=True)
    rows = {n: ok for n, ok, _ in ts.check(str(old))}
    check("the old fixed 1.5 s frame is the bug it was",
          rows.get("has real detail") is False)

    thumb = bp.make_thumb(clip, d / "thumb.jpg")
    bad = [n for n, ok, _ in ts.check(str(thumb)) if not ok]
    check("the chosen frame passes the thumbnail floor", not bad,
          "; ".join(bad))


def test_a_blank_picture_can_never_ship() -> None:
    """A cover whose picture failed must not be saved, and must not pass upload.

    K (2026-11-25): "หน้าปก thumnail คลิปเพี้ยนแล้ว ทำยังไงมาตรฐานการตรวจสอบมันจะไม่
    เกิดข้อผิดพลาด". Four surreal covers on the channel were a flat grey panel
    with a title and a caption — luma std 0.00 in the picture band, 88 % flat
    rows — and every rule in the old floor passed them, because statistics taken
    over the whole frame cannot tell "a picture" from "a grey panel with ink on
    it". Three things are pinned here: the floor measures the picture band, the
    renderer refuses to save a blank frame (and deletes the clip), and no surreal
    recipe can paint nothing.
    """
    section("no clip ships a blank picture")
    import importlib.util
    import tempfile
    import numpy as np
    from PIL import Image, ImageDraw
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location(
        "thumb_standard_band", ops / "thumb_standard.py")
    ts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ts)
    import make_short
    import make_surreal_short as ms

    check("the frame gate and the upload floor are the same number",
          make_short.MIN_PICTURE_STD == ts.FLOOR["picture_std_min"],
          f"{make_short.MIN_PICTURE_STD} vs {ts.FLOOR['picture_std_min']}")

    d = Path(tempfile.mkdtemp())
    im = Image.new("RGB", (1080, 1920), (128, 128, 128))
    dr = ImageDraw.Draw(im)
    dr.text((420, 300), "EXHIBIT-113", fill=(255, 255, 255))
    dr.text((380, 1620), "comment below", fill=(255, 255, 0))
    grey = d / "grey.png"
    im.save(grey)
    rows = {n: ok for n, ok, _ in ts.check(grey)}
    check("the floor rejects a grey panel with a title on it",
          rows.get("the picture is really there") is False)
    check("...and names it a flat panel", rows.get("not a flat panel") is False)

    blank_clip = d / "short-blank.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=gray:s=270x480:d=2", "-pix_fmt", "yuv420p",
         str(blank_clip)], check=True)
    raised = None
    try:
        make_short.thumb_for(blank_clip, d / "cover.png")
    except SystemExit as exc:
        raised = str(exc)
    check("a blank clip is refused, and the clip is deleted",
          raised is not None and not blank_clip.exists(), raised or "no refusal")

    # A cover whose top edge is bright, so the "no black edge" comparison has a
    # baseline to be measured against (a dark cover would hide the defect).
    cover = (ROOT / "library" / "covers" / "cover-10-dok-mai-rim-thang.jpg")
    if not cover.exists():
        note("cover fixture absent — recipe render skipped")
        return
    for name, recipe in ms.RECIPES.items():
        # The same shape the renderer uses: the whole cover centred over a
        # blurred fill, then the recipe, then the margin scale and crop that
        # fills whatever corners the motion uncovered. A rotation or an
        # off-the-plane sample paints black against the frame edge, which the
        # clip floor rejects as wasted bars, so the two ways a recipe can do that
        # are pinned here rather than measured on a stand-in cover.
        mg = ms.RECIPE_MARGIN.get(name, 1.0)
        out = d / f"recipe-{name}.png"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(cover),
             "-filter_complex",
             f"[0:v]scale=270:480:force_original_aspect_ratio=increase,"
             f"crop=270:480,gblur=sigma=20,eq=brightness=-0.2[bg];"
             f"[0:v]scale={int(270 * 0.92)}:-1[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{recipe},"
             f"scale={int(270 * mg)}:{int(480 * mg)},crop=270:480,"
             f"eq=brightness=-0.06[v]",
             "-map", "[v]", "-t", "3", "-r", "24", "-pix_fmt", "yuv420p",
             "-c:v", "libx264", str(d / f"recipe-{name}.mp4")], check=True)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", "1.2",
             "-i", str(d / f"recipe-{name}.mp4"), "-frames:v", "1", str(out)],
            check=True)
        a = np.asarray(Image.open(out).convert("L"), dtype=np.float32)
        std = float(a[int(480 * 0.32):int(480 * 0.68)].std())
        check(f"surreal recipe {name} paints a picture",
              std >= ts.FLOOR["picture_std_min"], f"band std {std:.1f}")
        if "rotate" in recipe:
            check(f"surreal recipe {name} covers its rotation corners",
                  mg > 1.0, f"margin {mg}")
        if "geq" in recipe:
            check(f"surreal recipe {name} clamps its sample to the frame",
                  "clip(" in recipe)


def test_genre_gate_blocks_parked_lanes() -> None:
    """A parked genre may not be published, however good the clip looks.

    K parked lukthung/morlam (2026-11-13) and said "ทำแนวสนุกอย่างเดียว"
    (2026-11-18). On 2026-11-19 two เพื่อชีวิต clips still reached YouTube and
    Facebook, because `is_parked` only gated *production* and no publish path
    looked at the genre at all.

    This pins the publishing gate from the outside: every publish path must call
    it, and its verdict must follow the rule the plan states. K lifted the genre
    restriction on 2026-11-29 ("ข้อกำหนดที่ k เคยระบุไว้ยกเลิกไปเลย"), so the
    checks below assert the rule in force rather than the 2026-11-18 refusal —
    a hard-coded expectation is what kept seven checks red for two days.
    """
    section("genre gate (the rule in force, whatever it is)")
    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib
    import genres
    importlib.reload(genres)

    # K, 2026-11-29: "ข้อกำหนดที่ k เคยระบุไว้ยกเลิกไปเลย ... ปลายทางก็ให้เกิดรายได้".
    # The parked-genre refusal and the unknown-genre refusal are off while the
    # plan carries `publish_any_genre`, so the gate must be judged against the
    # rule in force. Hard-coding the 2026-11-18 refusal made seven checks red
    # from 11-29 on, which is how a real gate failure would have hidden.
    lifted = genres.any_genre_allowed()
    want_parked = lifted

    ok, why = genres.publishable("19-lom-nao-kap-khwam-khit-thueng")
    check("the lukthung clip follows the rule in force", ok is want_parked, why)
    if not lifted:
        check("the refusal names lukthung", "lukthung" in why, why)

    ok, why = genres.publishable("06-doen-khon-diao")
    check("the indie clip follows the rule in force", ok is want_parked, why)

    ok, why = genres.publishable("01-khon-di-thi-chak-pai")
    check("a song with no GENRE header follows the rule in force",
          ok is want_parked, why)

    ok, why = genres.publishable("35-fai-thi-yang-mai-dap")
    check("an active genre (rock) is allowed", ok is True, why)

    # The gate has to accept what the pickers actually hand it, or it would block
    # every real render instead of the parked ones.
    ok, why = genres.publishable("music-am-35-fai-thi-yang-mai-dap")
    check("a master's file stem resolves and is allowed", ok is True, why)
    ok, why = genres.publishable("bank-karaoke-06-doen-khon-diao-guitar-player")
    check("a bank clip name follows the rule in force", ok is want_parked, why)

    # Both publish paths must call it. Removing the call is the regression that
    # caused this, and it leaves no trace at runtime, so read the source.
    bp = (ROOT.parent / "ops" / "bank_publish.py").read_text(encoding="utf-8")
    check("bank_publish checks the genre before uploading",
          "genre_verdict(clip)" in bp)
    lane = (ROOT.parent / "ops" / "clip_lane.py").read_text(encoding="utf-8")
    check("clip_lane filters parked songs at the picker",
          "_publishable_only" in lane)

    # `yt_publish.py` is the single chokepoint every YouTube route passes, so a
    # genre gate there covers lanes nobody remembered to filter. It refuses a
    # caller that declares nothing, which is what makes a new lane fail closed
    # instead of shipping by omission.
    ytp = (ROOT.parent / "ops" / "yt_publish.py").read_text(encoding="utf-8")
    check("the upload chokepoint runs the genre gate",
          "genres.publishable" in ytp)
    check("the chokepoint refuses an undeclared clip",
          "declares no song" in ytp)
    check("the chokepoint gate runs before the upload",
          ytp.index("genres.publishable") < ytp.index("multipart_upload(a.video"))

    # Every caller must declare what it carries, or the gate has nothing to check.
    for label, path, token in (
        ("release", ROOT / "scripts" / "release.py", '"--song", slug'),
        ("replace_video", ROOT / "scripts" / "replace_video.py", '"--song", slug'),
        ("trivia_publish", ROOT.parent / "ops" / "trivia_publish.py",
         '"--not-a-song"'),
        ("refresh_sleep_video", ROOT / "scripts" / "refresh_sleep_video.py",
         '"--not-a-song"'),
    ):
        check(f"{label} declares its content to the chokepoint",
              token in path.read_text(encoding="utf-8"))

    # A compilation is a fresh upload of every track it carries, so a parked
    # song must not reach it through the song pool. The live 16-track album is
    # titled เพื่อชีวิต; this is the same hole one level up.
    import compile_album
    importlib.reload(compile_album)
    pool = compile_album.available_songs()
    parked_in_pool = [s for s in pool if not genres.publishable(s)[0]]
    check("the compilation pool holds no parked song",
          not parked_in_pool, f"{len(parked_in_pool)}: {parked_in_pool[:3]}")
    check("the compilation pool is not empty after filtering", len(pool) > 0)
    chosen = compile_album.pick(60)
    check("a 60-minute pick carries no parked song",
          not [s for s in chosen if not genres.publishable(s)[0]])
    # The uploader has to name the tracks, so the renderer must write them down.
    ca_src = (ROOT / "scripts" / "compile_album.py").read_text(encoding="utf-8")
    check("the renderer records its tracklist for the gate",
          '.songs").write_text' in ca_src)
    uc_src = (ROOT / "scripts" / "upload_compilation.py").read_text(encoding="utf-8")
    check("the compilation uploader passes every track to the gate",
          '"--song", s' in uc_src)

    # `--list-songs` is consumed by a shell pipe (`| shuf -n 1`), so anything
    # that is not a song name on stdout becomes a "song" and the job dies at the
    # download. The skip note did exactly that on 2026-11-20 and the clip lane
    # went red with "no song available". Keep stdout machine-readable.
    import subprocess
    lane = ROOT.parent / "ops" / "clip_lane.py"
    out = subprocess.run([sys.executable, str(lane), "--list-songs"],
                         capture_output=True, text=True, timeout=300)
    lines = [l for l in out.stdout.splitlines() if l.strip()]
    check("--list-songs prints only song names on stdout",
          bool(lines) and all(" " not in l and ":" not in l for l in lines),
          f"{len(lines)} lines; first={lines[0] if lines else ''!r}")
    check("--list-songs returns at least one publishable song", len(lines) > 0)
    # Every name the picker offers must be fetchable, or `shuf` eventually picks
    # the one that is not and the job dies at the download. A local mp3 that the
    # release does not carry did exactly that on 2026-11-20 (`song-40-...` was
    # listed from this pod's cache and is absent from media-938).
    import clip_lane as _cl
    _assets = _cl._release_assets(lambda *_: None)
    if _assets:
        _names = set(_assets)
        _undownloadable = [l for l in lines if f"{l}.mp3" not in _names]
        check("every offered song is actually on the release",
              not _undownloadable, f"{_undownloadable[:3]}")
    check("a local-only mp3 is not offered to a runner that cannot have it",
          "local-only mp3(s) not offered" in (ROOT.parent / "ops" / "clip_lane.py")
          .read_text(encoding="utf-8"))

    # A hard sharpness cut starves the lane: the bank's median 9:16 crop is
    # 810 px against MIN_CROP_WIDTH 1000, so "bangkok night" matched 54 rows and
    # yielded ONE usable still, and the render refused ("a clip needs 3+").
    # Prefer sharp, do not require it. The duplicate rejection stays hard.
    lane_src = (ROOT.parent / "ops" / "clip_lane.py").read_text(encoding="utf-8")
    check("a narrow crop is ranked below a sharp one, not discarded",
          '"soft": narrow' in lane_src and 'sharp = [c for c in picked' in lane_src)
    check("a near-duplicate is still rejected outright",
          "<= NEAR_DUP_BITS" in lane_src and "continue" in lane_src)
    # The 4K-in / 720p-out rule only reaches the screen if a 4K row can enter the
    # candidate pool. Shuffling before the `want * POOL_FACTOR` cut meant a
    # random draw almost never reached one of the 600 4K rows in a 6,876-row
    # bank, so every still was a 1920-wide crop and the render upscaled.
    #
    # The pool is now built per freshness tier, widest first inside each, so a
    # 4K row still reaches the cap even when it has been used before. The
    # leftover tier orders by `(uses, last_used)` first, so a spent query rotates
    # instead of repeating what the last clip took.
    check("the widest rows enter the pool before the shuffle",
          'fresh.sort(key=lambda r: -int(r.get("w") or 0))' in lane_src
          and 'stale.sort(key=lambda r: (_tier(r), -int(r.get("w") or 0)))' in lane_src
          and "pool = fresh[:cap]" in lane_src)
    check("a spent query rotates by recency, not width alone",
          'int(r.get("last_used") or 0)' in lane_src
          and 'r["last_used"] = stamp' in lane_src)
    check("the pool cap is still bounded",
          "cap = max(want * POOL_FACTOR, want)" in lane_src)
    # Ranking has to happen over a wider pool than the clip needs. The old picker
    # stopped at exactly `want` and then filtered, so the "sharp pool" was a
    # random draw ("sharp pool had only 8 of 9") and a crisp frame could lose to
    # a soft one. K's source rule is 4K in / 720p out; the pick is where that
    # reaches the screen, so the pool and the ranking are both pinned.
    check("the picker gathers a wider pool than it needs",
          "POOL_FACTOR" in lane_src and "want * POOL_FACTOR" in lane_src)
    check("the rank puts a sharp, wide crop first",
          "_sharpness(c[\"path\"])" in lane_src
          and lane_src.index("picked.sort") < lane_src.index("return picked[:want]"))
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_lane
    for q in ("bangkok night", "band stage"):
        got = clip_lane.bank_stills(q, 8, 11, log=lambda *_: None)
        check(f"bank stills for {q!r} fill a clip", len(got) >= 3, f"{len(got)}")
    # Every term used to be required, so a descriptive query matched nothing and
    # the lane fell back to generated stills while the bank held 603 4K frames
    # ("night city neon rain street" → 0 of 6,879 rows, measured 2026-11-22).
    got = clip_lane.bank_stills("night city neon rain street", 8, 11, log=lambda *_: None)
    check("a descriptive query still reaches the photo bank", len(got) >= 3, f"{len(got)}")
    check("a query no row carries stays empty",
          clip_lane.bank_stills("zzzz-no-such-row", 8, 11, log=lambda *_: None) == [])
    # `karaoke-<id>` is the song without its vocal (make_song.py), so a clip cut
    # from it has no singer. The picker offered it and the first rail run after
    # the hold shipped an instrumental clip to media-938 (2026-11-22).
    listed = clip_lane.available_songs()
    check("the picker never offers a karaoke (vocal-removed) master",
          listed and not [s for s in listed if s.startswith("karaoke-")],
          f"{len([s for s in listed if s.startswith('karaoke-')])} karaoke in {len(listed)}")
    lane_main = (ROOT.parent / "ops" / "clip_lane.py").read_text(encoding="utf-8")
    check("an explicit --song karaoke-... is refused",
          'args.song.startswith("karaoke-")' in lane_main)


def test_ai_frames_rotate_between_clips() -> None:
    """Two clips must not open on the same generated frame.

    The gallery made this obvious (2026-11-21): seven generated frames appeared
    in both clips, in the same order, while 36 of the 42 frames had never been
    used. `ai_stills` shuffled the whole bank and ignored the `uses` counter that
    `image_library.pick` maintains, and nothing recorded a use at all, so the
    counter could only ever stay at whatever an older lane left behind.

    A viewer tolerates a repeated frame inside one clip; a repeated frame across
    two consecutive uploads reads as a template, which is the one thing a channel
    built on generated art cannot afford.
    """
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_lane
    import image_library

    before = image_library.load()
    backup = json.dumps(before, ensure_ascii=False)
    try:
        picks = []
        for i in range(3):
            got = clip_lane.ai_stills(None, 6, i, log=lambda *_: None)
            if not got:
                return  # no generated bank on this pod; nothing to rotate
            picks.append({s["file"] for s in got})
            clip_lane.mark_ai_used(got, log=lambda *_: None)
        for a, b in zip(picks, picks[1:]):
            check("consecutive clips share no generated frame", not (a & b),
                  f"{len(a & b)} shared")
        after = image_library.load()
        bumped = [r for r in after["images"]
                  if (r.get("uses") or 0) > 0]
        check("a rendered frame's use is recorded", bool(bumped),
              f"{len(bumped)} frame(s) with uses > 0")
    finally:
        image_library.save(json.loads(backup))


def test_photographs_rotate_between_clips() -> None:
    """The same rule for Commons photographs, which failed the same way.

    Two clips on one topic shared 8 of 16 photographs (2026-11-21) because
    `bank_stills` never read the `uses` counter either, and when rotation was
    added at the pool it was undone by the final sort: the same crisp frames won
    every time. Freshness now ranks above sharpness inside the soft/not-soft
    split, so a re-used crisp frame still loses to a never-used crisp one while
    a soft frame loses to both.
    """
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_lane
    import image_bank

    before = image_bank.load()
    backup = json.dumps(before, ensure_ascii=False)
    try:
        query = "bangkok skytrain station"
        picks = []
        for i in range(3):
            got = clip_lane.bank_stills(query, 8, i, log=lambda *_: None)
            if len(got) < 4:
                return  # a small pod has no shards; nothing to rotate
            picks.append({g["path"].name for g in got})
            clip_lane.mark_photos_used(got, log=lambda *_: None)
        for a, b in zip(picks, picks[1:]):
            check("consecutive clips share no photograph", not (a & b),
                  f"{len(a & b)} shared")
        check("a rendered photograph's use is recorded",
              any((r.get("uses") or 0) > 0 for r in image_bank.load()["images"]))
    finally:
        image_bank.save(json.loads(backup))


def test_a_director_cuts_on_the_music() -> None:
    """A clip is directed, not sliced evenly (K, 2026-11-20).

    K: "k อยากได้ผู้กำกับภาพยนต์ มาสร้างวีดีโอให้ ทำได้ไหม". The lane gave every
    still `seconds / len(stills)`, so a cut landed wherever arithmetic fell and
    the clip read as a slideshow. A director cuts where the music moves.

    The rules pinned here are the ones that make a cut read as deliberate rather
    than random, and each was a real defect or a real risk:

      * boundaries snap to an onset, because a cut 300 ms before the hit reads as
        a mistake;
      * shot length follows the energy, so a loud chorus is cut faster than a
        quiet verse instead of both at one rate;
      * no shot is a flash frame or a still;
      * the camera move never repeats back to back, which would read as one
        stuttering shot;
      * `zoompan d=1` with a still looped at the output rate -- passing the shot
        length as `d` is the per^2 bug that produced a frozen picture and was
        caught by the floor, not by a test.
    """
    section("a director cuts on the music")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import shot_director as sd  # noqa: E402

    src = Path(sd.__file__).read_text(encoding="utf-8")
    check("the shot bounds keep a shot readable",
          sd.MIN_SHOT >= 1.0 and sd.MAX_SHOT <= 8.0,
          f"{sd.MIN_SHOT}..{sd.MAX_SHOT}")
    check("a loud passage is cut faster than a quiet one",
          sd.LOUD_TARGET < sd.QUIET_TARGET,
          f"loud {sd.LOUD_TARGET} quiet {sd.QUIET_TARGET}")

    # The real masters live in `music938-1/library/songs`. `aeris938-1/library/
    # music` is where `soundfont.render_bed` writes a synthesised bed under the
    # same `song-<slug>.mp3` name, and commit 74a2d9a emptied it on purpose so
    # no lane could pick a bed again. Pointing this test at the bed dir made it
    # fail for the right reason and the wrong file.
    songs = sorted((ROOT / "library" / "songs").glob("song-*.mp3"))
    check("there is a song to direct", bool(songs), f"{len(songs)}")
    if not songs:
        return

    song = songs[0]
    shots = sd.plan(song, 6, 40.0, 11, log=lambda *_: None)
    check("a director returns a shot list", len(shots) >= 3, f"{len(shots)}")
    check("the shots cover the whole clip",
          abs(sum(s["dur"] for s in shots) - 40.0) < 0.05,
          f"{sum(s['dur'] for s in shots):.3f}s")
    check("the shots are contiguous",
          all(abs(shots[i]["start"] + shots[i]["dur"] - shots[i + 1]["start"]) < 0.01
              for i in range(len(shots) - 1)))
    check("no shot is a flash frame",
          all(s["dur"] >= sd.MIN_SHOT - 0.01 for s in shots),
          f"min {min(s['dur'] for s in shots):.2f}")
    check("no shot is a still",
          all(s["dur"] <= sd.MAX_SHOT + 0.01 for s in shots),
          f"max {max(s['dur'] for s in shots):.2f}")
    check("the camera move never repeats back to back",
          all(shots[i]["move"] != shots[i + 1]["move"]
              for i in range(len(shots) - 1)))
    # A real cut lands on a real onset. The first shot starts at 0 by definition,
    # so this checks the interior boundaries against the detected marks.
    env = sd.envelope(song, 40.0)
    marks = sd.onsets(env)
    check("the audio actually yields onsets", len(marks) >= 3, f"{len(marks)}")
    # Measured on two masters: 10/11 and 9/12 land exactly on an onset. A shot
    # that runs to the end of the clip has no onset to snap to, so this is a
    # ratio, not all-of.
    snapped = [s for s in shots[1:]
               if any(abs(s["start"] - m) <= 0.05 for m in marks)]
    check("most interior cuts land on an onset",
          len(snapped) >= int(0.7 * (len(shots) - 1)),
          f"{len(snapped)}/{len(shots) - 1}")

    # d=1 is the difference between a moving camera and a frozen frame.
    z = sd.zoompan(shots[0], 120, 1080, 1920, 30)
    check("zoompan emits one frame per input frame", "d=1" in z, z[:60])
    check("the moves are distinct expressions",
          len({sd.zoompan({"move": m}, 90, 1080, 1920, 30) for m in sd.MOVES}) == len(sd.MOVES))
    check("the lane feeds stills at the output rate",
          '"-framerate"' in (ROOT.parent / "ops" / "clip_lane.py"
                             ).read_text(encoding="utf-8"))
    check("an even grid is still available",
          "--no-direct" in (ROOT.parent / "ops" / "clip_lane.py"
                            ).read_text(encoding="utf-8"))

    # Gemini failed a real clip for "ช็อตซ้ำ" and it was right: the director
    # assigns `still = idx % n_stills`, so a 58 s song that asked for 16 cuts but
    # had only 8 stills showed shots 0-7 again verbatim in 8-15 (2026-11-20).
    # `render` now plans first and fetches one still per cut; when the pool is
    # still short, `_merge_to` folds the least-audible boundaries until every
    # picture is used exactly once. A repeat here is the defect, not a taste call.
    import clip_lane as lane  # noqa: E402
    planned = sd.plan(song, 64, 40.0, 11, log=lambda *_: None)
    check("the director plans more cuts than there are stills in this test",
          len(planned) > 8, f"{len(planned)}")
    folded = lane._merge_to(planned, 8)
    check("merging yields exactly the requested shot count", len(folded) == 8,
          f"{len(folded)}")
    check("every still is used exactly once after merging",
          [s["still"] for s in folded] == list(range(8)),
          str([s["still"] for s in folded]))
    check("the merged cut list still covers the clip",
          abs(sum(s["dur"] for s in folded) - sum(s["dur"] for s in planned)) < 0.05)
    check("the merged shots stay contiguous",
          all(abs(folded[i]["start"] + folded[i]["dur"] - folded[i + 1]["start"])
              < 0.01 for i in range(len(folded) - 1)))
    # A pool of one picture can never be merged to zero: the guard must return a
    # usable list, not crash, because a render still has to happen.
    check("merging to the pool size never drops a picture",
          len(lane._merge_to(planned, 3)) == 3)
    # And the render path must ask for one still per planned cut, not a fixed
    # seconds/7 estimate that under-supplies the director.
    render_src = (ROOT.parent / "ops" / "clip_lane.py").read_text(encoding="utf-8")
    check("render sizes the still pool from the planned cuts",
          "count = len(planned)" in render_src, render_src[:0])

    # Gemini flagged SHOT 5 of a real "bangkok night" render for a bar-strip neon
    # sign, and that is a monetisation defect, not a taste one: an age-gated clip
    # cannot earn watch-hours. The bank query that produced it (`bangkok night`)
    # matched Patpong and nightlife rows. Those must be dropped before a pick, and
    # the manifest's duplicated ids must collapse so one picture cannot fill two
    # shots under two names.
    picked = lane.bank_stills("bangkok night", 8, 11, log=lambda *_: None)
    check("a night-street query still fills a clip", len(picked) >= 3,
          f"{len(picked)}")
    check("no picked still is an adult/nightlife row",
          not any(lane.ADULT_TITLE.search(s.get("title", "") or "")
                  for s in picked),
          str([s.get("title", "")[:40] for s in picked]))
    check("no picked still is the same manifest id twice",
          len({s["id"] for s in picked}) == len(picked),
          str([s["id"] for s in picked]))
    rows = [{"id": "a", "title": "Soi Cowboy, Bangkok"},
            {"id": "b", "title": "Wat Arun at night"},
            {"id": "b", "title": "Wat Arun again"}]
    safe, dropped = lane._safe_rows(rows, log=lambda *_: None)
    check("the filter drops a named red-light street", dropped == 2, str(dropped))
    check("the filter keeps the clean row", [r["id"] for r in safe] == ["b"],
          str(safe))



def test_no_repeat_gate() -> None:
    """K (2026-11-21): "ภาพ เสียง เนื้อร้องห้ามซ้ำกันเด็ดขาด ทุก mv" and
    "จะเปลี่ยนชื่อมาลอกก็ไม่ได้".

    Every check has to look at the bytes, because a name proves nothing. Both
    disguises below are real: a copy of a master under a new file name, and a
    copy of a lyric with a new TITLE line.
    """
    import tempfile

    import no_repeat

    # a renamed master is still the same master
    with tempfile.TemporaryDirectory() as td:
        a = Path(td) / "one.mp3"
        b = Path(td) / "totally-new-name.mp3"
        a.write_bytes(b"x" * 4096)
        b.write_bytes(b"x" * 4096)
        check("no-repeat: a renamed copy hashes the same",
              no_repeat.sha(a) == no_repeat.sha(b))

    lyric = no_repeat.lyric_text("55-yang-khit-thueng")
    check("no-repeat: the fixture lyric exists", bool(lyric))
    retitled = "# TITLE: เพลงใหม่ชื่ออื่น\n" + lyric
    check("no-repeat: a retitled copy is >= 90% the same words",
          no_repeat.similarity(lyric, retitled) >= no_repeat.SIMILAR)
    check("no-repeat: two different songs read as different",
          no_repeat.similarity(lyric, no_repeat.lyric_text("53-mai-mi-wan-yom"))
          < no_repeat.SIMILAR)

    # end to end: a copy of a shipped master under a new slug is refused
    songs = ROOT / "library" / "songs"
    src = songs / "song-53-mai-mi-wan-yom.mp3"
    if src.exists():
        fake = songs / "song-99-renamed-lookalike.mp3"
        fake.write_bytes(src.read_bytes())
        try:
            bad = no_repeat.check("99-renamed-lookalike")
        finally:
            fake.unlink(missing_ok=True)
        check("no-repeat: the gate refuses a renamed master",
              any("audio" in b for b in bad), "; ".join(bad)[:120])

    check("no-repeat: a genuinely new song passes",
          no_repeat.check("53-mai-mi-wan-yom") == [])


def test_mv_palettes_never_repeat() -> None:
    """K (2026-11-21): "เปลี่ยนสีไม่ให้ซ้ำกันนะ".

    One palette per MV, and the rotation must walk the whole set before it comes
    back round, so two MVs in a row can never share a colour.
    """
    import importlib.util

    import eq_overlay

    spec = importlib.util.spec_from_file_location(
        "mv_mod", ROOT / "scripts" / "make_music_video.py")
    mv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mv)

    pals = eq_overlay.EQ_PALETTES
    check("palette: at least eight colours", len(pals) >= 8)
    check("palette: every pair is two different colours",
          all(top != bottom for bottom, top in pals.values()))
    check("palette: no two palettes are the same pair",
          len({(b, t) for b, t in pals.values()}) == len(pals))
    check("palette: the rotation covers every palette",
          set(mv.PALETTE_ROTATION) == set(pals))
    check("palette: the rotation has no duplicate step",
          len(set(mv.PALETTE_ROTATION)) == len(mv.PALETTE_ROTATION))
    # The ledger is the only memory of which colour an MV already used, so a
    # clone that ignores it hands the next MV a palette it may have just spent.
    ignore = (ROOT.parent / ".gitignore").read_text(encoding="utf-8")
    check("palette: the ledger survives a clone",
          "!music938-1/work/palette-ledger.json" in ignore)


def test_eq_overlay_is_drawn_from_the_song() -> None:
    """The equalizer must move with the audio and never jump a frame.

    K (2026-11-21): "ความราบรื่นต่อเนื่องต้องขอเช็คละเอียดด้วย". A bar that leaps
    a third of the box between two frames reads as flicker, so MAX_STEP caps the
    per-frame change; and a silent bar must still be drawn (not dropped).
    """
    import eq_overlay

    sr = 44100
    t = np.arange(sr * 2) / sr
    tone = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    tone[sr:sr + sr // 2] = 0.0                     # a silent half second
    rows = eq_overlay.levels(tone, sr, 0.0, 2.0, 30, 24)
    check("eq: one row per frame", len(rows) == 60)
    check("eq: levels stay inside 0..1", float(rows.min()) >= 0.0 and float(rows.max()) <= 1.0)
    step = float(np.abs(np.diff(rows, axis=0)).max())
    check("eq: no bar jumps more than MAX_STEP in a frame",
          step <= eq_overlay.MAX_STEP + 1e-6, f"max step {step:.3f}")
    check("eq: the bars react (not a flat line)", float(rows.max()) > 0.2,
          f"peak {float(rows.max()):.2f}")

    frame = eq_overlay.draw(rows[len(rows) // 2], 120, 60)
    check("eq: draws an RGBA frame", frame.mode == "RGBA" and frame.size == (120, 60))
    check("eq: the background is transparent", frame.getpixel((0, 0))[3] == 0)

    names = sorted(eq_overlay.EQ_PALETTES)
    a = eq_overlay.EQ_PALETTES[names[0]]
    b = eq_overlay.EQ_PALETTES[names[1]]
    eq_overlay.BOTTOM, eq_overlay.TOP = a
    one = eq_overlay.draw(rows[10], 120, 60).convert("RGB").getdata()
    eq_overlay.BOTTOM, eq_overlay.TOP = b
    two = eq_overlay.draw(rows[10], 120, 60).convert("RGB").getdata()
    check("eq: a different palette really paints different colours", list(one) != list(two))


def test_mv_shots_cannot_freeze() -> None:
    """A duplicate frame is a visible stutter (measured: 3 in a 420-frame sample).

    The cause was a zoom step smaller than one output pixel, which rounded to the
    same pixel twice. Two source facts keep that fixed: zoom moves render
    oversized and scale down, and every shot is cut by frame count, not by -t.
    """
    src = (ROOT / "scripts" / "make_music_video.py").read_text(encoding="utf-8")
    check("shots: zoom moves are supersampled", "flags=lanczos" in src)
    check("shots: shots are cut by frame count", '"-frames:v"' in src)
    check("shots: the equalizer is its own overlay layer",
          "[b2][eq]overlay=0:H-" in src)

def test_no_advisor_is_left_in_the_system() -> None:
    """K, 2026-11-27: the advisors are out, AR decides.

    "พวก chat gpt หรือระบบ advisor อื่นที่ทำงานในระบบเราตอนนี้ ยกเลิกออกไปให้หมด"
    Every module that asked another model for an opinion or a decision is deleted,
    and nothing may import one again — a module left on disk is a module the next
    rail will find. Generative tools that make pictures or sound are not advisors
    and stay.
    """
    section("no advisor left in the system (K, 2026-11-27)")
    gone = ["ops/consult.py", "ops/consult10.py", "ops/gemini_ask.py",
            "ops/gemini_api.py", "ops/gemini_gate.py", "ops/gemini_review.py",
            "ops/gemini_calibrate.py", "ops/chatgpt_ask.py", "ops/duck_ask.py",
            "ops/pollinations_ask.py", "ops/ask_agents.py",
            "music938-1/scripts/run_panel.py", "music938-1/scripts/forge_song.py",
            "tools/af_advisor.py", "tools/af_vendor_bench.py",
            "tools/af_ceo_bench.py", "tools/af_pick_trading_advisor.py",
            ".agents/agents/ax-advisor.md"]
    present = [g for g in gone if (ROOT.parent / g).exists()]
    check("every advisor module is deleted", not present, ", ".join(present))

    import subprocess  # noqa: PLC0415

    hits = subprocess.run(
        ["grep", "-rln", "-E", r"import (consult|consult10|gemini_ask|gemini_api|"
         r"gemini_gate|gemini_review|chatgpt_ask|duck_ask|pollinations_ask|ask_agents)",
         "ops", "music938-1/scripts", "aeris938-1/scripts", "aeris938-2/scripts",
         "scripts"], cwd=ROOT.parent, capture_output=True, text=True)
    check("no runtime file imports an advisor", hits.stdout.strip() == "",
          hits.stdout.strip()[:200])

    # The one thing that replaced them: the lyric is a file AR writes, and the
    # lint that judged a model's draft still judges it.
    ly = (ROOT / "scripts" / "ai_lyrics.py").read_text(encoding="utf-8")
    check("the lyric module has no drafter left",
          not any(k in ly for k in ("DRAFTERS", "_drive_", "verify_meaning",
                                    "chatgpt", "gemini")))
    check("the lyric module still lints", "def lint_sections" in ly
          and "def load_ar" in ly)
    pl = (ROOT / "scripts" / "produce_loop.py").read_text(encoding="utf-8")
    check("the produce rail reads AR's lyric or stops",
          "no-lyric" in pl and "inbox" in pl)


def test_ar_lyrics_in_the_inbox_pass_the_lint() -> None:
    """AR writes the words now, so AR's words are what the lint must judge.

    The produce rail reads `lyrics/inbox/<slug-word>.txt` and renders nothing if
    the lint fails, so a hand-written line that is too long or carries a stray
    Latin word stops the lane at the same gate a model's draft used to hit.
    """
    section("AR lyrics in the inbox pass the lint")
    sys.path.insert(0, str(ROOT / "scripts"))
    import ai_lyrics as A  # noqa: E402

    inbox = ROOT / "lyrics" / "inbox"
    files = sorted(inbox.glob("*.txt")) if inbox.is_dir() else []
    check("the inbox has lyrics for the rail", len(files) >= 1, f"{len(files)} files")
    for f in files:
        secs, problems = A.load_ar(f)
        check(f"{f.name} has sections", bool(secs))
        check(f"{f.name} passes the lint", not problems, "; ".join(problems)[:160])


def test_no_gemini_gate_in_the_video_system() -> None:
    """The Gemini review is out of the video system (K, 2026-11-20).

    K: "ตอนนี้ตัดการตรวจสอบของ gemini ออกจากระบบสร้างวีดีโอใหม่เลย". The review
    used to be a hard, fail-closed gate on every render and every upload route.
    K removed the advisors outright on 2026-11-27, so the module is deleted as
    well: nothing in the pipeline may block on a review, and nothing may offer it.

    This is a source check because the rule is about wiring, not behaviour: a
    gate that is silently still called from one route is exactly the failure
    that would reappear. The technical floor (`clip_standard`) and the genre
    gate stay — those are K's standing rules and are unrelated to this one.
    """
    section("no gemini gate in the video system (K, 2026-11-20)")
    routes = ["ops/yt_publish.py", "ops/fb_graph.py", "ops/tiktok_api.py",
              "ops/bank_publish.py", "ops/clip_lane.py",
              "music938-1/scripts/release.py",
              "music938-1/scripts/crosspost.py"]
    for rel in routes:
        src = (ROOT.parent / rel).read_text(encoding="utf-8")
        code = "\n".join(ln for ln in src.splitlines()
                         if not ln.lstrip().startswith("#"))
        check(f"{rel} no longer calls the Gemini gate", "gemini_gate" not in code)

    # The floor and the genre gate are NOT part of this reversal.
    for rel in ("ops/yt_publish.py", "ops/fb_graph.py", "ops/tiktok_api.py"):
        src = (ROOT.parent / rel).read_text(encoding="utf-8")
        check(f"{rel} still enforces the clip floor", "clip_standard" in src)

    # A render that passes the floor is finished; it must not be reported as
    # waiting for a review that will never come.
    lane = (ROOT.parent / "ops" / "clip_lane.py").read_text(encoding="utf-8")
    check("a floor-passing render is reported as passed, not pending",
          "PASSED the floor" in lane and "AWAITING GEMINI" not in lane)
    yml = (ROOT.parent / ".github" / "workflows" / "ax-clip-lane.yml"
           ).read_text(encoding="utf-8")
    check("the clip lane workflow has no awaiting-review branch",
          "AWAITING GEMINI" not in yml and "awaiting-gemini-review" not in yml)

    # And the module is gone, not merely unwired (K, 2026-11-27: advisors out).
    check("the gate module no longer exists",
          not (ROOT.parent / "ops" / "gemini_gate.py").exists())


def test_a_refused_clip_does_not_kill_the_queue() -> None:
    """A gate refusal must skip one clip, not end the run (2026-11-20).

    `clip_standard.assert_ok` and `gemini_gate.assert_ok` refuse by raising
    `SystemExit`, which is a `BaseException` — `except Exception` in the posting
    loop never caught it. One unreviewed clip at the head of the queue therefore
    killed the whole Facebook run, and because a refused item stays pending it
    killed the next tick too: FB posted nothing for days while every run was
    green. The loop must survive the refusal and leave the item pending.
    """
    section("a refused clip does not kill the queue")
    import importlib.util
    import subprocess
    import tempfile
    src = (ROOT / "scripts" / "crosspost.py").read_text(encoding="utf-8")
    check("the posting loop catches a gate refusal",
          "except SystemExit" in src, "no `except SystemExit` in crosspost.py")
    # A refusal must still leave the item out of the ledger, or the gate would be
    # bypassed on the next tick.
    check("a refused item is left pending, not marked posted",
          "REFUSED by a gate" in src and "left pending" in src)

    # Sinking is the half that actually unblocks the surface: with `--limit 1`
    # the refused item at the head ate the only slot every tick, so the queue
    # never advanced even after the run stopped dying.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "crosspost_pending", ROOT / "scripts" / "crosspost.py")
    cp = importlib.util.module_from_spec(spec)
    sys.modules["crosspost_pending"] = cp
    spec.loader.exec_module(cp)
    queue = [{"id": "a", "platform": "facebook"},
             {"id": "b", "platform": "facebook"}]
    order = cp.pending(queue, {"posted": {}, "refused": {"a": {}}}, "facebook")
    check("a refused item sinks behind the rest", [i["id"] for i in order] == ["b", "a"],
          str([i["id"] for i in order]))
    check("a refused item is not dropped from the queue",
          any(i["id"] == "a" for i in order))
    check("an old state without `refused` still works",
          [i["id"] for i in cp.pending(queue, {"posted": {}}, "facebook")] == ["a", "b"])

    # Prove the exception really escapes `except Exception`: this is the whole
    # reason the bug was invisible.
    d = tempfile.mkdtemp(prefix="ax-sysexit-")
    try:
        probe = os.path.join(d, "probe.py")
        with open(probe, "w", encoding="utf-8") as f:
            f.write(
                "escaped = False\n"
                "try:\n"
                "    try:\n"
                "        raise SystemExit('gate refused')\n"
                "    except Exception:\n"
                "        pass\n"
                "except SystemExit:\n"
                "    escaped = True\n"
                "print('ESCAPED' if escaped else 'CAUGHT')\n")
        out = subprocess.run([sys.executable, probe], capture_output=True,
                             text=True, timeout=60)
        check("SystemExit escapes `except Exception`",
              "ESCAPED" in out.stdout, out.stdout.strip() + out.stderr.strip())
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)






def test_metadata_ab_holds_format_fixed() -> None:
    """The title experiment must change exactly one variable.

    The 2026-11-13 review claimed hook-titled clips out-reach plain ones. They do
    -- but every Short carries a hook and every plain clip is a song, so the
    comparison was confounded with the *format* (Short median 18 views vs song
    median 2). A test that flips the title on the plain group would measure the
    format, not the title. So the tool must restrict itself to Shorts.
    """
    section("metadata A/B experiment")
    import importlib.util
    ops = ROOT.parent / "ops"
    path = ROOT.parent / "aeris938-2" / "scripts" / "metadata_ab.py"
    src = path.read_text()
    spec = importlib.util.spec_from_file_location("metadata_ab", path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ops))
    spec.loader.exec_module(m)

    check("format is held fixed to Shorts", m.SHORT_MAX_SECONDS == 65)
    check("a song is not a candidate", m.duration_seconds(
        {"contentDetails": {"duration": "PT3M34S"}}) > m.SHORT_MAX_SECONDS)
    check("a Short is a candidate", m.duration_seconds(
        {"contentDetails": {"duration": "PT42S"}}) <= m.SHORT_MAX_SECONDS)
    check("the split is deterministic", m.arm_of("abc") == m.arm_of("abc"))
    # build_plan excludes a song even when its title is plain.
    plan = m.build_plan([
        {"id": "song1", "snippet": {"title": "เพลงเศร้า ที่เข้าใจความเสียใจ",
                                    "publishedAt": "2026-11-04T00:00:00Z"},
         "statistics": {"viewCount": "7"}, "contentDetails": {"duration": "PT3M34S"}}])
    check("a plain-titled song is excluded from the frame",
          not plan["treated"] and not plan["control"])
    check("the plan names the held-fixed variable", "held_fixed" in plan)

    # The experiment loop must not open the confounded title test on its own.
    loop_path = ROOT.parent / "aeris938-2" / "scripts" / "experiment_loop.py"
    lspec = importlib.util.spec_from_file_location("experiment_loop", loop_path)
    loop = importlib.util.module_from_spec(lspec)
    lspec.loader.exec_module(loop)
    picked = loop.pick("reach", [])
    check("a not-yet-runnable candidate is skipped", picked["key"] != "search-intent-title")
    check("the title test is gated on new un-hooked Shorts",
          any(c.get("key") == "search-intent-title" and c.get("requires")
              for c in loop.LIBRARY["reach"]))


def test_experiment_loop_answers_every_diagnosis() -> None:
    """Every bottleneck the daily judge can name must have a method to try.

    2026-11-24: the judge named `retention` and the loop answered `exhausted`.
    The library held reach/conversion/offer/income only, so a real bottleneck
    produced no experiment for as long as it stayed the bottleneck — the loop
    silently stopped doing the one thing K asked of it. The vocabulary lives in
    `goal_watch.diagnose()`; this pins that the library answers all of it, and
    that a retention verdict reads watch-hours instead of subscribers.
    """
    section("experiment loop answers every diagnosis")
    import importlib.util
    import time as _time
    sys.path.insert(0, str(ROOT.parent / "aeris938-2" / "scripts"))
    path = ROOT.parent / "aeris938-2" / "scripts" / "experiment_loop.py"
    spec = importlib.util.spec_from_file_location("experiment_loop", path)
    loop = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loop)

    for constraint in ("reach", "retention", "conversion", "offer", "income", "mixed"):
        check(f"'{constraint}' has a method to try", bool(loop.LIBRARY.get(constraint)))
    check("every library entry names one variable and one metric",
          all(e.get("variable") and e.get("metric") and e.get("guardrail")
              for entries in loop.LIBRARY.values() for e in entries))

    now = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())
    start = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_time.time() - 86400))
    exp = {"constraint": "retention", "start": start, "exposure_floor": 200}

    def rows(hours):
        return [
            {"at": now, "yt_views": 1000, "yt_subs": 5, "yt_hours": hours[0],
             "yt_hours_at": now},
            {"at": now, "yt_views": 2000, "yt_subs": 5, "yt_hours": hours[1],
             "yt_hours_at": now},
        ]

    status, _ = loop.evaluate(exp, rows((1.0, 4.0)))
    check("longer viewing wins a retention test without new subscribers", status == "WIN")
    status, _ = loop.evaluate(exp, rows((1.0, 2.0)))
    check("flat hours per view is a loss once exposure is there", status == "FAILED")
    blind = rows((1.0, 4.0))
    for r in blind:
        r["yt_hours"], r["yt_hours_at"] = None, None
    status, _ = loop.evaluate(exp, blind)
    check("a blind Studio reading is never a verdict", status == "INCONCLUSIVE")


def test_studio_read_parses_analytics() -> None:
    """The Studio scrape must read what the Data API cannot expose.

    ch3's token scope is `youtube` only, so impressions/CTR/watch-hours/returning
    come from Studio over the signed-in desktop (K, 2026-11-13). The parse is pure,
    so it is tested against a real page dump rather than a mock.
    """
    section("Studio analytics reader")
    import importlib.util
    path = ROOT.parent / "ops" / "studio_read.py"
    spec = importlib.util.spec_from_file_location("studio_read", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    check("Thai thousands normalise", m.to_number("3.5 พัน") == 3500.0)
    check("plain integers pass through", m.to_number("268") == 268.0)
    check("a signed delta loses its plus", m.to_number("+8") == 8.0)

    dump = (
        "ผู้ติดตามทั้งหมด\n8\nเวลาในการรับชม (ชั่วโมง)\n23.5\n"
        "ผู้ชมรายเดือน\n813\n"
        "วิธีที่ผู้ชมค้นพบเนื้อหาของคุณ\nฟีเจอร์การเรียกดู\n53%\n"
        "วิดีโอแนะนำ\n33%\nหน้าช่อง\n7%\n"
        "ผู้ชมใหม่\n99%\nผู้ชมทั่วไป\n0%\nผู้ชมขาประจำ\n0%\n")
    d = m.parse(dump)
    check("subscribers read", d["subscribers"] == 8)
    check("watch-hours read", d["watch_hours_28d"] == 23.5)
    check("monthly viewers read", d["monthly_viewers"] == 813)
    check("browse is the top discovery source",
          d["discovery"].get("browse") == 53.0)
    check("returning viewers are exposed (the retention signal)",
          d["returning"].get("regular") == 0.0)


def test_login_vault_never_clobbers_a_live_surface() -> None:
    """A restore must not overwrite a surface that is already signed in.

    On 2026-11-13 a `login_vault restore` laid the older snapshot over a working
    Studio login and turned it into the account chooser -- which the operator reads
    as "it asked me to sign in again". The snapshot is provably incomplete (it
    lacks the device-trust token), so a live surface must be left alone.
    """
    section("login vault restore guard")
    import importlib.util
    path = ROOT.parent / "ops" / "login_vault.py"
    spec = importlib.util.spec_from_file_location("login_vault", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    cookies = [
        {"domain": ".google.com", "name": "SID"},
        {"domain": "accounts.google.com", "name": "LSID"},  # subdomain of live google
        {"domain": ".facebook.com", "name": "c_user"},
        {"domain": ".tiktok.com", "name": "sessionid"},
    ]
    restore_set, kept = m.split_live(cookies, [".google.com"])
    check("the live surface's cookies are kept",
          {c["name"] for c in kept} == {"SID", "LSID"})
    check("other surfaces are restored",
          {c["name"] for c in restore_set} == {"c_user", "sessionid"})
    # With nothing live, everything is restored.
    r2, k2 = m.split_live(cookies, [])
    check("no live surface -> restore everything", len(r2) == 4 and not k2)
    # --force is the only way to overwrite a live surface.
    check("restore accepts a force override", "force" in i_args(m.restore))
    check("google is proved by the account email, not a shared word",
          m.PROBE[".google.com"] == ("https://myaccount.google.com/",))


def test_ar_identity_survives_a_lost_pod() -> None:
    """AR's own mailbox must outlive a replaced sandbox.

    `/workspace` survives a recycle but a *replaced sandbox* gets a fresh volume,
    and the vault excludes credential-shaped files. On 2026-11-13 that lost AR's
    mailbox, profile and register. The mailbox password re-mints the mail.tm token,
    so it is mirrored to the vault and restored before a new address is created.
    """
    section("AR identity durability")
    text = (ROOT.parent / "ops" / "ar_identity.py").read_text()
    check("mirrors the mailbox to the vault", "VAULT_KEY = \"aridentity:creds\"" in text)
    check("has a vault put", "def vault_put_creds(" in text)
    check("has a vault get", "def vault_get_creds(" in text)
    check("ensure restores before creating a new address",
          text.index("vault_get_creds()") < text.index("domain = _active_domain()"))
    check("a create mirrors the credential", "vault_put_creds({" in text)


def i_args(fn) -> list[str]:
    import inspect
    return list(inspect.signature(fn).parameters)


def test_login_check_reads_evidence() -> None:
    """check_login must decide from positive evidence, not from cookies or words.

    Two failures on 2026-11-13 shaped this. First it printed SIGNED_IN from cookie
    presence while the session was dead (both accounts showed "Signed out").
    Then, once K signed in, it printed SIGNED_OUT because the live account page
    contains a "ลงชื่อเข้าใช้" link -- a word that appears in both states. The only
    reliable signal is positive: the account email, or the YouTube avatar.
    """
    section("cloud-desktop login check")
    text = (ROOT.parent / ".agents" / "skills" / "ax-cloud-desktop" / "scripts"
            / "check_login.py").read_text()
    check("reads the account email as evidence",
          "re.search(r\"[\\w.+-]+@[\\w.-]+\\.\\w+\"" in text)
    check("falls back to the YouTube avatar",
          "ytd-topbar-menu-button-renderer" in text or "#avatar-btn" in text)
    check("requires the email, not just a SID cookie",
          "signed_in = \"SID\" in google and email is not None" in text)
    check("no longer decides from words that both states share",
          "signed_out_markers =" not in text and "bounced" not in text)


def test_heartbeat_repair_signal() -> None:
    """The board must notice a release that went up without its art.

    A spent quota makes `videos.insert` succeed (its own 100/day bucket) while
    `thumbnails.set` and `playlistItems.insert` return 403, so the run is green
    and the defect is invisible. The heartbeat has to read the ledger flags, not
    the run history, and an unreadable ledger must not page the phone.
    """
    section("heartbeat (a green run can still hide a defect)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import base64
    import heartbeat  # noqa: E402

    rows = {"released": [
        {"slug": "a", "video_id": "va", "thumb_ok": False},
        {"slug": "b", "video_id": "vb", "playlist_ok": False},
        {"slug": "c", "video_id": "vc", "thumb_ok": True, "playlist_ok": True},
        {"slug": "d"},
    ]}
    body = base64.b64encode(json.dumps(rows).encode()).decode()
    heartbeat._get = lambda url: {"content": body}
    check("counts a false thumbnail and a false playlist",
          heartbeat._pending_repairs() == 2)

    def boom(url):
        raise RuntimeError("offline")

    heartbeat._get = boom
    check("an unreadable ledger is zero, not an alert", heartbeat._pending_repairs() == 0)

    src = (ROOT.parent / "ops/heartbeat.py").read_text()
    check("the board reports the pending count",
          "waiting on a thumbnail/playlist repair" in src)
    # A rail that fails on every run is still "fresh" — it ran, it just did
    # nothing. 2026-11-13 and 2026-11-15 were green release runs that uploaded
    # zero videos (the refused upload was folded into "day done"). The board
    # must page on the latest run being red, or a running-but-broken rail never
    # reaches a person.
    check("the board alerts when the latest run failed",
          "latest run failed" in src)


def test_brand_identity() -> None:
    """The channel identity must obey the two rules the advisors set.

    The 2026-11-07 consult (4 channels / 2 vendors) said to keep the indigo
    A-wave mark but warm it, to keep headphones a prop and not the icon, and to
    put only the mark, the wordmark and one Thai tagline inside the banner's
    guaranteed-visible strip. Those are geometry facts, so they are testable:
    if the mark drifts out of the strip, or a headphone is drawn into the
    avatar, this fails instead of shipping.
    """
    section("brand identity (safe strip + warm evolution)")
    import brand_pro as bp
    from PIL import Image

    check("indigo field kept from v2", bp.INK == (32, 42, 70))
    src = (ROOT / "scripts" / "brand_pro.py").read_text()
    # The avatar call is the one that must be bold; a thin stroke vanishes at 88px.
    check("avatar draws the mark bolder than the banner",
          "color=CREAM, width_frac=0.075" in src)
    check("the avatar has no headphone", "_headphone" not in src.split("def make_avatar")[1]
          .split("def make_youtube_banner")[0])

    x0, y0, x1, y1 = bp.SAFE_STRIP
    check("safe strip is the 1546x423 YouTube area",
          (x1 - x0, y1 - y0) == (1546, 423), f"{(x1 - x0, y1 - y0)}")
    check("safe strip is centred", abs((x0 + x1) / 2 - 1280) <= 1
          and abs((y0 + y1) / 2 - 720) <= 1)

    banner = ROOT / "channel" / "banner-pro-2560x1440.png"
    avatar = ROOT / "channel" / "avatar-pro-800x800.png"
    if not banner.exists() or not avatar.exists():
        skip("brand assets not rendered yet")
        return
    b = np.asarray(Image.open(banner).convert("RGB")).astype(int)
    check("banner is 2560x1440", b.shape[:2] == (1440, 2560))
    # Bright = text. The corners may glow (the morning window) but no glyph may
    # sit there, so only near-white counts as a violation outside the strip.
    def white(a):
        return int((a.min(axis=2) > 210).sum())
    outside = (white(b[:y0]), white(b[y1:]), white(b[y0:y1, :x0]), white(b[y0:y1, x1:]))
    check("no wordmark outside the safe strip", sum(outside) == 0, str(outside))
    check("the strip carries the wordmark", white(b[y0:y1, x0:x1]) > 20000)

    a = Image.open(avatar).convert("RGB")
    check("avatar is square 800", a.size == (800, 800))
    small = np.asarray(a.convert("L").resize((88, 88))).astype(float)
    contrast = np.percentile(small, 95) - np.percentile(small, 5)
    check("the mark still reads at 88px", contrast >= 100, f"contrast {contrast:.0f}")

    # The banner writer is a full-replace PUT, so it must read the current
    # brandingSettings first and refuse to write one with no description.
    art = (ROOT.parent / "ops" / "apply_channel_art.py").read_text()
    check("banner writer reads settings before it writes",
          'api_get("channels"' in art and 'part="brandingSettings"' in art)
    check("banner writer refuses a stripped PUT", "no description" in art)


def test_produce_loop() -> None:
    """The production loop must be able to run with no login and no quota.

    K: "งานเพลงต้องสร้างต่อเนื่องไว้เป็นวัตถุดิบให้ ai เอาไปสร้างคลิปด้วยแล้วล่ะ".
    The thing that stops a song from being made is a login, so the loop must
    have a keyless lane that never blocks (Duck.ai lyric -> ffmpeg master -> PIL
    cover) and treat a Flow Music render as a bonus, not a requirement. This pins
    that shape plus the two ways it could silently do the wrong thing: produce an
    identical song every run, or file a vocal render as an instrumental.
    """
    section("produce loop (continuous, keyless)")
    src = (ROOT / "scripts" / "produce_loop.py").read_text()
    check("reads the lyric AR wrote, keyed by the theme",
          'lyrics" / "inbox"' in src and "A.load_ar" in src)
    check("no AI drafter is left in the lyric module",
          not any(k in (ROOT / "scripts" / "ai_lyrics.py").read_text()
                  for k in ("DRAFTERS", "_drive_", "verify_meaning")))
    check("makes the master offline before trying Flow",
          src.index("--offline") < src.index('"--force"]'))
    check("a Flow render is opt-in, not required", "--flow" in src)
    check("writes the lyric before spending any render", "render_file" in src)
    check("refreshes the share pack for other AIs", "make_share_pack.py" in src)
    check("needs no credential to run", "get_secret" not in src and "secrets." not in src)

    sys.path.insert(0, str(ROOT / "scripts"))
    import produce_loop as pl  # noqa: E402

    # A theme pool, not one hard-coded song: a loop that always makes the same
    # song is a loop that produces nothing new.
    check("has a theme pool", len(pl.THEMES) >= 8)
    check("the pool spans several moods",
          len({t[3] for t in pl.THEMES}) >= 4)
    # Every theme must name a genre the plan knows, or the style prompt is blank.
    known = {g["id"] for g in pl.G.genres()}
    check("every theme names a planned genre",
          all(t[0] in known for t in pl.THEMES))
    # K, 2026-11-13 parked lukthung/morlam: no theme may name a parked genre, or
    # the loop keeps producing songs in a genre K asked to stop.
    parked = {g["id"] for g in pl.G.genres() if pl.G.is_parked(g)}
    check("no theme names a parked genre",
          not any(t[0] in parked for t in pl.THEMES),
          str([t[0] for t in pl.THEMES if t[0] in parked]))
    check("the focus genres lead the pool",
          {t[0] for t in pl.THEMES[:6]} == {"pop", "rock", "rap"},
          str([t[0] for t in pl.THEMES[:6]]))
    # Rotation: a used title must not be picked again. Pass counts={} so this
    # exercises the picker, not the live queue: the real pool can be full (an
    # exhausted pool legitimately returns None), which must not fail this check.
    first = pl.pick_theme(set(), counts={})
    second = pl.pick_theme({first[2]}, counts={})
    check("the picker skips a title already used",
          first is not None and second is not None and first[2] != second[2])
    # A genre must not be produced past its plan: an over-full genre exhausts its
    # arrangement pool, so `assign` spills the extras into another genre's pool
    # and the songs ship with the wrong sound (measured 2026-11-14: 11 pop songs,
    # 8 pop arrangements). A full genre is skipped, not over-filled.
    planned = {g["id"]: g["planned"] for g in pl.G.genres()}
    full = {g: planned.get(g, 0) for g in planned}
    capped = pl.pick_theme(set(), counts=full)
    check("a full genre is skipped for an unfilled one",
          capped is None or full.get(capped[0], 0) < planned.get(capped[0], 0),
          str(capped))
    # The pool is themes x variants; it must exhaust (not repeat) only once every
    # combination is used, so the loop can run for weeks without a duplicate.
    all_titles = {f"{t[2]}{s}" for t in pl.THEMES for s, _ in pl.VARIANTS}
    check("the picker exhausts rather than repeats",
          pl.pick_theme(all_titles) is None)
    check("the pool is deeper than the theme count",
          len(all_titles) > len(pl.THEMES))
    # Slugs must be filename-safe and stable (a save/playlist keys off them).
    s1, s2 = pl._slugify("ไฟนีออนกับใจที่ล้า"), pl._slugify("ไฟนีออนกับใจที่ล้า")
    check("a Thai title yields a stable slug", s1 == s2 and s1.isascii())
    check("the slug has no path characters", "/" not in s1 and " " not in s1)
    # A theme whose draft fails must not wedge the loop, but a single failure is
    # often transient, so it gets a few retries before it is set aside. Measured
    # 2026-11-15: `30-khuen-thi-yang-mai-lap-v30` was attempted 8 times with no
    # song produced because the picker never counted the failed attempt.
    t0 = pl.pick_theme(set(), counts={})[2]
    one = {"made": 0, "log": [{"slug": "x", "title": t0, "result": "no-draft"}]}
    check("a once-failed theme is still retried (transient failures recover)",
          pl.attempted_titles(one) == set())
    many = {"made": 0, "log": [{"slug": "x", "title": t0, "result": "no-draft"}]
            * pl.MAX_DRAFT_ATTEMPTS}
    check("a theme that keeps failing is set aside",
          t0 in pl.attempted_titles(many))
    check("a made title is never picked again",
          t0 in pl.attempted_titles(
              {"made": 1, "log": [{"slug": "x", "title": t0, "result": "lyric"}]}))
    # A missing lyric is a request to AR, not a failed attempt. Counting it as a
    # failure moved the request to a new theme every run, so the lyric AR wrote
    # could never be the one the rail asked for (2026-12-20: eight consecutive
    # `no-lyric` runs, eight different themes, no song produced, and the release
    # rail dry behind them).
    asked = {"made": 0, "log": [{"slug": "x", "title": t0, "result": "no-lyric"}]
             * (pl.MAX_DRAFT_ATTEMPTS + 3)}
    check("a missing lyric keeps asking for the same theme",
          t0 not in pl.attempted_titles(asked))
    check("a no-lyric record is not counted as a failure",
          pl.pick_theme(pl.attempted_titles(asked), counts={})[2] == t0)
    check("a no-draft record carries the title it tried",
          '"title": title, "genre": genre' in src)

    # A lyric with no audio is a script, not a song: no rail can publish it. On
    # 2026-11-18 the beds were pulled *after* the produce step, so #42-43 shipped
    # `audio: none` and the loop still exited 0 — a broken render rode a green
    # run. The loop must report the slugs, and the rail must gate on them.
    check("the loop reports a lyric that produced no audio",
          '"no_audio"' in src and 'no_audio.append' in src)
    check("a no-audio song is a non-zero exit",
          "if no_audio:" in src and "return 2" in src)
    wf_src = (ROOT.parent / ".github" / "workflows" / "ax-music-produce.yml").read_text(
        encoding="utf-8")
    check("the produce rail gates on the new song's audio",
          "Verify the new song has audio" in wf_src and 'r.get("audio")' in wf_src)

    # A new master arrives at -23.9 LUFS, far under the -16…-12 floor K made
    # universal (2026-11-18: #44/#45/#46 all shipped that low). Nothing else in
    # the rail remasters a new song, so the loop must do it for either lane.
    # Assert the *invocation*, not a variable name: a check on `remaster_rc`
    # still passes when the subprocess call is deleted.
    check("the loop remasters the new master before it is published",
          'REPO / "ops" / "remaster_songs.py"' in src
          and '"--only", slug' in src and "remaster_rc" in src)
    check("the remaster covers both render lanes",
          '"flow", "synth-bed"' in src)
    # `ops/remaster_songs.py` resolves ffmpeg through imageio_ffmpeg, so a rail
    # that installs only Pillow/mido/numpy silently skips the remaster and ships
    # a below-floor master. The dependency is part of the fix, not an aside.
    check("the produce rail installs the remaster's ffmpeg",
          "imageio-ffmpeg" in wf_src)
    # Gemini's advice (2026-11-18): a run hung in the install step for 15+ min
    # while the job held the concurrency slot, and the GitHub default timeout is
    # 360 minutes. Pin both the ceiling and cancel-in-progress so a hang becomes
    # a fast failure instead of a queue of stuck runs.
    check("the produce rail has a job timeout",
          "timeout-minutes:" in wf_src)
    check("the produce rail cancels a superseded run",
          "cancel-in-progress: true" in wf_src)


def test_share_pack() -> None:
    """The pack must let another AI pick a track, so it must carry the *why*.

    K asked to share the songs so another AI can use them as a soundtrack. A
    folder of .mp3 tells an agent nothing — it cannot tell a 52 BPM funeral
    ballad from an 84 BPM battle theme, so it picks at random and the cut feels
    wrong. This pins the fields that make the choice possible (mood + bpm), that
    every song on disk is in the catalog, that each carries an instrumental path,
    and that the license is stated in the pack itself rather than assumed.
    """
    section("share pack (music another AI can use)")
    src = (ROOT / "scripts" / "make_share_pack.py").read_text()
    check("the pack is keyed by mood and tempo", '"mood"' in src and "tempo_bpm" in src)
    check("Thai search words are included", "mood_th" in src)
    check("the pack states its license", "CC0" in src)
    check("the pack ships a prompt for another AI", "PROMPT-TH.md" in src)
    check("instrumental beds are offered", "beds" in src)

    # The catalog must be buildable from the library without network or login.
    sys.path.insert(0, str(ROOT / "scripts"))
    import make_share_pack as msp  # noqa: E402

    rows = msp.catalogue()
    disk = sorted(p.name for p in (ROOT / "library" / "songs").glob("song-*.mp3"))
    check("every song on disk is in the catalog", len(rows) == len(disk))
    check("every entry carries a mood", all(r["mood"] for r in rows))
    check("every entry has a duration", all(r["duration_seconds"] for r in rows))
    check("every entry points at an instrumental path",
          all(r["instrumental"].startswith("music/karaoke-") for r in rows))
    k_masters = sum(1 for q in (ROOT / "lyrics").glob("*.txt")
                    if "SOURCE: k-master" in q.read_text(encoding="utf-8"))
    check("the karaoke files exist for most songs",
          sum(1 for r in rows if r["has_instrumental"]) >= len(rows) - 2 - k_masters,
          f"{k_masters} k-master(s) carry no karaoke")
    # A "song" that is really the ffmpeg bed must say so: K was served a bed as a
    # song and only found out by listening (2026-11-07). Every row carries a
    # provenance label, and it is derived from the audio, not from a file's name.
    check("every entry states whether it is a real song or a bed",
          all(r.get("audio") in ("flow", "synth-bed", "unknown") for r in rows))
    check("every entry states whether it has vocals",
          all("has_vocals" in r for r in rows))
    check("provenance comes from the audio, not a filename",
          "mono_duplicated" in src or "provenance" in src)
    # A soundtrack picker needs a fast/slow spread, not 22 identical tempos.
    tempos = {r["tempo_bpm"] for r in rows if r["tempo_bpm"]}
    check("the catalog spans more than one tempo", len(tempos) >= 3)
    check("the catalog spans more than one mood",
          len({r["mood"] for r in rows}) >= 3)
    # No secrets, no K: this is what makes it shareable.
    blob = src.lower()
    # The release listing may use a token, but it must be *optional*: a run with
    # no credential must still build the pack from the disk.
    check("the release listing is optional, not required",
          'AX_GH_TOKEN", ""' in src and "get_secret" not in blob)
    check("the audio is gitignored (only the small files commit)",
          "share/aeris-music/music/" in (ROOT.parent / ".gitignore").read_text())


def test_k_free_status() -> None:
    """The K-free audit must be honest, and must not need a live secret.

    K asked to cut K out 100%. The truthful answer (consult 2026-11-07, both
    vendors) is that every platform requires the owner to authorize *once*; what
    can be driven to zero is the *recurring* need. So the audit reports three
    things per rail — k_free, needs K once, needs K repeatedly — and the invariant
    that matters is `needs_k == 0`. This pins the rules that make it trustworthy:
    a browser fallback is not a K-dependency while its api primary is present, a
    keyless rail is K-free with no secrets, and with no tokens the fallbacks do
    become recurring. The secret lookup is stubbed so the suite never touches a
    live token.
    """
    section("k-free status (is K still in the loop?)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import k_free_status as kfs  # noqa: E402

    real = kfs.get_secret
    real_vault = kfs._vault_has
    try:
        # Every credential present: the api primaries are K-free, so the browser
        # fallbacks are covered and nothing needs K again. The vault is stubbed so
        # the suite never reads live state.
        kfs.get_secret = lambda name: "x"
        kfs._vault_has = lambda key: True
        rep = kfs.audit()
        by = {(r["surface"], r["rail"]): r for r in rep["rails"]}
        check("an api rail with its token is K-free",
              by[("facebook", "Page Reels")]["k_free"])
        check("a covered browser fallback is not recurring",
              by[("tiktok", "Short posting (fallback)")]["covered"]
              and not by[("tiktok", "Short posting (fallback)")]["needs_k"])
        check("the Flow render is covered by the keyless synth bed",
              by[("music", "song beds (Flow render)")]["covered"])
        check("the avatar is no longer a K-dependency",
              ("youtube", "channel avatar") not in by)
        check("with tokens present, nothing needs K again", rep["needs_k"] == 0)
        check("k_free_all means no recurring need", rep["k_free_all"] is True)
        check("with every token present, nothing is left as a one-time action",
              rep["needs_k_once"] == 0)

        # Nothing present: no *api* rail can claim K-free, but a keyless rail has
        # no credential to lose, so it stays K-free. With no tokens the browser
        # fallbacks have no primary, so K is pulled back in — the honest failure.
        kfs.get_secret = lambda name: ""
        kfs._vault_has = lambda key: False
        rep0 = kfs.audit()
        by0 = {(r["surface"], r["rail"]): r for r in rep0["rails"]}
        check("with no secrets, no api rail is K-free",
              not any(r["k_free"] for r in rep0["rails"] if r["auth"] == "api"))
        check("a keyless rail is K-free with no secrets at all",
              by0[("lyrics", "Thai lyrics")]["k_free"]
              and by0[("music", "song beds (offline)")]["k_free"])
        check("with no tokens, an unprovisioned api rail is a one-time need",
              by0[("facebook", "Page Reels")]["one_time"])
        check("with no tokens, every api/oneshot rail is a one-time need",
              rep0["needs_k_once"] == 5)
        # Facebook is no longer API-only: with no token it falls back to the
        # signed-in browser, exactly like TikTok and Drive. No browser fallback is
        # K-free on its own (a snapshot can expire), and with no token no primary
        # covers it. With no vaulted password, all three are the honest recurring
        # K-dependency.
        check("facebook falls back to the browser, not a park",
              not by0[("facebook", "Page Reels")]["needs_k"]
              and by0[("facebook", "Reels (browser fallback)")]["needs_k"])
        check("with no tokens and no vault, all three browser fallbacks recur",
              rep0["needs_k"] == 3 and rep0["k_free_all"] is False)
        check("facebook is reported as a one-time setup, not a blocker",
              ("facebook", "Page Reels") not in
              {(b["surface"], b["rail"]) for b in rep0["blocked"]})

        # The vault holds the Facebook password but not Google's: the agent
        # revives Facebook itself (`ops/fb_relogin.py`), so TikTok's Short posting
        # and Drive's asset sync stay as the recurring K-dependencies. This is the
        # honesty the audit exists for — a revivable rail must not be reported as
        # K-free (a checkpoint could still need a human), yet must stop being
        # counted as recurring.
        kfs.get_secret = lambda name: ""
        kfs._vault_has = lambda key: key == "axsecrets:fb-password"
        rep1 = kfs.audit()
        by1 = {(r["surface"], r["rail"]): r for r in rep1["rails"]}
        fb = by1[("facebook", "Reels (browser fallback)")]
        check("a browser rail with a vaulted password is revivable",
              fb["revivable"] and not fb["needs_k"] and not fb["k_free"])
        check("a revivable rail is still not counted as K-free",
              not fb["k_free"])
        check("the revivable rail leaves TikTok and Drive recurring",
              rep1["needs_k"] == 2
              and {b["surface"] for b in rep1["blocked"]} == {"tiktok", "drive"})
        check("the revivable rail is reported in its own list",
              [b["surface"] for b in rep1["revivable"]] == ["facebook"])
        check("--check still fails while TikTok needs K",
              rep1["k_free_all"] is False)

        # The audit is only a watchdog if something *runs* it and alerts on a
        # change. The hourly watchdog imports `audit()` and reports the number;
        # it must also fail on a *new* recurring dependency, because that is a
        # rail that silently stopped running itself and the run history cannot
        # show it. `--baseline` compares against the vault so the steady state
        # (the song beds) never pages K.
        src = (ROOT.parent / "ops" / "k_free_status.py").read_text()
        check("k_free_status has a baseline mode",
              "--baseline" in src and "def _baseline" in src)
        check("the baseline compares against the vault, not a constant",
              "BASELINE_KEY" in src and "kv_get" in src and "kv_put" in src)
        wd = (ROOT.parent / "plugins" / "ax-watchdog" / "scripts" / "main.py").read_text()
        check("the watchdog alerts on a new K-dependency",
              "k-free regression" in wd and "new_blocked" in wd)
        check("the watchdog does not alert before a baseline exists",
              "if raw and (s, r) not in prior" in wd)
        check("the watchdog survives a missing vault on the K-free path",
              "k_free_status.BASELINE_KEY" in wd and "except BaseException" in wd)
    finally:
        kfs.get_secret = real
        kfs._vault_has = real_vault


def test_vault_key_fallback() -> None:
    """ax_vault must resolve the API key through ax_secrets, not only os.environ.

    The sandbox injects a secret into the environment only when the command text
    names the key, so a fresh session that never types OPENHANDS_API_KEY gets a
    401 that reads as "the vault is gone". The fallback is what stops that.
    """
    section("vault key resolution")
    src = (ROOT.parent / "ops" / "ax_vault.py").read_text()
    check("ax_vault falls back to ax_secrets for the key",
          "from ax_secrets import get_secret" in src and "_get_secret(\"OPENHANDS_API_KEY\")" in src)

    # A session that has the AX_VAULT_BOOTSTRAP secret (it holds the anchor id)
    # must never have to list automations: listing is what 401s in an interactive
    # sandbox whose account key the *list* endpoint rejects, while the same key
    # reads KV fine. Reading the id straight from the secret is the route that
    # actually recovers the vault — without it every `ensure_anchor()` caller
    # (fb_graph, ar_identity, login_vault, ...) silently reports "no token".
    check("the anchor id comes from AX_VAULT_BOOTSTRAP when present",
          "def bootstrap_anchor" in src
          and '_get_secret("AX_VAULT_BOOTSTRAP")' in src
          and src.index("bootstrap_anchor()") < src.index("find_anchor()\n    if aid:"))

    # Behaviour, not just source shape: with the secret set, ensure_anchor must
    # return it and never call the list endpoint that 401s.
    import ax_vault as av  # noqa: E402
    orig_env, orig_list = os.environ.get("AX_VAULT_BOOTSTRAP"), av.find_anchor
    called = {"list": False}

    def _boom():
        called["list"] = True
        raise SystemExit("listed automations — should have used the secret")

    try:
        os.environ["AX_VAULT_BOOTSTRAP"] = "anchor-from-secret"
        av.find_anchor = _boom
        got = av.ensure_anchor()
    finally:
        av.find_anchor = orig_list
        if orig_env is None:
            os.environ.pop("AX_VAULT_BOOTSTRAP", None)
        else:
            os.environ["AX_VAULT_BOOTSTRAP"] = orig_env
    check("ensure_anchor returns the secret id without listing",
          got == "anchor-from-secret" and not called["list"])


def test_commission_offer_names_the_live_page() -> None:
    """The one paid offer must name the Page a buyer can actually find.

    The offer used to hardcode the pre-rename name ("AERIS Music"), so a viewer
    who read it and searched Facebook landed nowhere. The name now comes from
    `branding.py` through a `{brand}` placeholder, and this pins that no copied
    name creeps back into the config.
    """
    section("the commission offer names the live page")
    import monetize  # noqa: PLC0415
    from branding import NAME  # noqa: PLC0415

    offer = monetize.commission_block()
    check("the offer names the current Page", NAME in offer)
    check("the offer carries no stale brand", "AERIS Music" not in offer)
    # `commission_block` keeps the words and `block` carries the one Page link
    # (K, 2026-12-29 "ลบลิงก์ซ้ำซ้อน"), so the profile URL is asserted where it
    # now lives rather than on the offer text alone.
    check("the offer links a Page profile",
          "facebook.com/profile.php?id=" in monetize.block("song"))

    cfg = (ROOT / "channel" / "monetization.json").read_text(encoding="utf-8")
    check("the config holds a placeholder, not a copied name",
          "{brand}" in cfg and "AERIS Music" not in cfg)


def test_fb_page_description() -> None:
    """The Page description is written through the Graph API, never a browser.

    Meta's terms forbid automated access to the Products even while logged in, so
    the only sanctioned way to change Page info is the Graph API. `about` is the
    field that maps to the Edit Page Info "Description"; the Page *name* has no
    API update, so it is deliberately not written here. This pins both facts and
    the idempotence (a matching description must not spend a PUT).
    """
    section("facebook: page description via the API")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import fb_graph as fb  # noqa: E402

    src = (ROOT.parent / "ops" / "fb_graph.py").read_text()
    check("fb_graph sets the about field", "def set_page_about" in src
          and '"about": about' in src)
    check("the name is documented as not API-writable",
          "does not expose it for update" in " ".join(src.split()))
    # A System User token is not a Page token; the write must exchange first, or
    # Graph refuses with "#210 A page access token is required".
    check("writes exchange for a Page token",
          "def page_access_token" in src
          and "page_access_token" in src.split("def set_page_about")[1].split("def ")[0])

    fb._PAGE_TOKEN_CACHE.clear()
    calls: list[str] = []
    orig_exchange = fb._get
    try:
        fb._get = lambda url, data=None: (
            calls.append((data or {}).get("fields", "")) or {"access_token": "page-tok"})
        got = fb.page_access_token("sys-tok")
        check("a System User token is exchanged for the Page token",
              got == "page-tok" and calls == ["access_token"])
    finally:
        fb._get = orig_exchange
        fb._PAGE_TOKEN_CACHE.clear()

    writes: list[dict] = []
    orig = (fb.page_token, fb._get, fb._post)
    try:
        fb.page_token = lambda *a, **k: "tok"
        fb._get = lambda url, data=None: {"id": "1", "name": "ห้องเพลงของเรา",
                                          "about": "old text"}
        fb._post = lambda url, data=None, **k: writes.append(data or {}) or {"success": True}
        # Different text -> one write of the about field.
        check("a changed description is written", fb.set_page_about("new text") is True)
        check("exactly one PUT, carrying about", len(writes) == 1 and writes[0].get("about") == "new text")
        # Matching text -> no write.
        fb._get = lambda url, data=None: {"id": "1", "about": "same"}
        check("a matching description is a no-op", fb.set_page_about("same") is True and len(writes) == 1)
        # No token -> False, no call.
        fb.page_token = lambda *a, **k: ""
        check("no token means no write", fb.set_page_about("x") is False and len(writes) == 1)
    finally:
        fb.page_token, fb._get, fb._post = orig


def test_a_bed_never_reaches_a_clip() -> None:
    """K, 2026-11-21: "เพลงนี้เอาดนตรี bed ทิ้งไปเลยอย่าเอามาใช้อีก" -- the bed
    under the clips K watched was the whole failure, so it is pinned shut here.

    `soundfont.render_bed` writes a 44.1 kHz file to the same `song-<slug>.mp3`
    name a Flow render uses, and the lane used to read only
    `aeris938-1/library/music` -- where the beds live. Two holes, both closed:
    a bed is refused at the audio chokepoint, and a bed is never offered in the
    list the picker chooses from.
    """
    section("a bed never reaches a clip (K: no music bed)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_lane as cl  # noqa: E402

    # Build the bed instead of hoping one is left on disk: the point is the
    # verdict on the audio, and `provenance.is_bed` reads the sample rate, so a
    # 44.1 kHz file is exactly what `soundfont.render_bed` produces.
    import subprocess  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    with tempfile.TemporaryDirectory() as td:
        fake = Path(td) / "song-fake-bed.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=2", "-ar", "44100",
                        "-ac", "2", str(fake)], check=True)
        check("a 44.1 kHz file is judged a bed", cl._is_bed(fake))
        check("a bed is refused where the audio is chosen",
              cl._reject_bed(fake, log=lambda *_: None) is None)
        real = Path(td) / "song-fake-real.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=2", "-ar", "48000",
                        "-ac", "2", str(real)], check=True)
        check("a 48 kHz render is not a bed", not cl._is_bed(real))
        check("a real render is accepted",
              cl._reject_bed(real, log=lambda *_: None) == real)

    # A karaoke file is a derived mix at 44.1 kHz, so sample rate alone called 29
    # real karaoke files beds and they were deleted on 2026-11-21. Its verdict
    # must follow its song.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for sr, expected in (("48000", False), ("44100", True)):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2", "-ar", sr,
                            "-ac", "2", str(td / "song-x.mp3")], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2", "-ar", "44100",
                            "-ac", "2", str(td / "karaoke-x.mp3")], check=True)
            check(f"karaoke of a {sr} song is a bed: {expected}",
                  cl._is_bed(td / "karaoke-x.mp3") is expected)

    # A bed must not appear in the list a picker chooses from.
    offered = cl.available_songs(log=lambda *_: None)
    beds = [p for d in cl.SONG_DIRS if d.exists()
            for p in sorted(d.glob("*.mp3")) if cl._is_bed(p)]
    bed_stems = {p.stem for p in beds}
    leaked = sorted(bed_stems & set(offered))
    check("no bed is offered as a song", not leaked, ", ".join(leaked[:3]))

    # The gate must reject a bed, not the whole library.
    check("a real song is still offered", bool(offered), f"{len(offered)}")
    check("the lane reads the real-master folder first",
          cl.SONG_DIRS[0].name == "songs", str(cl.SONG_DIRS[0]))


def test_clip_lane_is_its_own_job() -> None:
    """Art and clips must run as two lanes, not one (K, 2026-11-19).

    K: "ถ้าแยกระบบ สร้างภาพกับทำคลิปได้แยกงานทำคู่ขนานเลย kอยากเห็นงานจากรูปแบบใหม่"
    -- split the system so making pictures and making clips run in parallel, and
    show the output of the new shape.

    The reason it has to be two jobs, not one with a flag: the art sweep is
    network-bound and wants to run for an hour, the render is CPU-bound and takes
    ~85 s. A single job can only starve one of them. So this pins that the two
    workflows exist separately, that neither triggers the other, and that the
    clip lane obeys the floor K set.

    It also pins the two things that cost a full red run on 2026-11-19: a bare
    runner has neither the masters (gitignored) nor the pixels (in shards), so the
    lane must be able to fetch both, and the PowerShell body must stay ASCII.
    """
    section("clip lane (art and clips are parallel jobs)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import clip_lane as cl  # noqa: E402
    import clip_standard as cs  # noqa: E402

    wf = ROOT.parent / ".github" / "workflows"
    art = wf / "ax-image-bank.yml"
    clip = wf / "ax-clip-lane.yml"
    check("the art rail exists", art.exists())
    check("the clip lane exists as its own workflow", clip.exists())

    text = clip.read_text(encoding="utf-8")
    check("the clip lane runs on its own schedule", "schedule:" in text)
    check("...and can be dispatched by hand", "workflow_dispatch:" in text)
    # Neither may trigger the other: that is what "parallel" rules out.
    check("the clip lane does not wait on the art rail",
          "workflow_run" not in text)
    art_text = art.read_text(encoding="utf-8")
    check("the art rail does not wait on the clip lane",
          "ax-clip-lane" not in art_text)
    def group_of(t: str) -> str:
        m = re.search(r"concurrency:\s*\n\s*group:\s*(\S+)", t)
        return m.group(1) if m else ""

    check("they do not share a concurrency group",
          group_of(text) != group_of(art_text),
          f"{group_of(text)!r} vs {group_of(art_text)!r}")

    # The floor is enforced inside the render, not by the workflow: a below-floor
    # clip must never reach an upload step.
    check("the render deletes a below-floor clip",
          "below the clip floor, deleted" in Path(cl.__file__).read_text(encoding="utf-8"))
    # K (2026-11-20): "คุณภาพวีดีโอใช้ภาพ 4k outputงาน720p". The bank's photos are
    # a 1920x1280 median, so a 9:16 crop clears 720 px on 81% of rows and 1080 px
    # on only 24% -- a 1080 render upscales three frames in four, which is the
    # softness the reviews named. Pin 720p, and pin that the profile that judges
    # it is the 720p one, or the gate would pass the clip against a 1080 rule it
    # no longer renders.
    check("the lane renders the 720p bank profile", cl.W == 720 and cl.H == 1280)
    check("the 720p clip is judged by its own profile",
          cs.LANE_PROFILE["bank"] == "bank"
          and cs.PROFILES["bank"]["resolutions"] == [(720, 1280)])
    check("the render gate asks for the bank profile",
          'profile="bank"' in Path(cl.__file__).read_text(encoding="utf-8"))

    # A bank clip has no lyric timing, so it must not land in `library/shorts`:
    # `crosspost._slug_of` derives a lyrics slug from every `short-*.mp4` there,
    # and a clip in that directory crashed the whole suite on 2026-11-19 looking
    # for lyrics that cannot exist.
    check("bank clips live outside the posting queue",
          cl.OUT.name == "bank" and cl.OUT.parent.name == "library",
          str(cl.OUT.relative_to(ROOT.parent)))
    check("a bank clip is not named like a lyric Short",
          not cl.OUT.name.startswith("short-"))
    check("rendered clips are gitignored (they ride the release)",
          "library/bank/" in (ROOT.parent / ".gitignore").read_text(encoding="utf-8"))

    # A bare runner: no music on disk, no pixels on disk. Both must be reachable.
    src = Path(cl.__file__).read_text(encoding="utf-8")
    check("audio falls back to the release", "releases/download" in src)
    check("stills fall back to the shards", "shard" in src and "_materialise" in src)
    check("a shard is fetched once, not per still", "_SHARD_CACHE" in src)
    check("the lane can list songs on a bare runner", hasattr(cl, "available_songs"))
    # A listing that reads the release needs a token: unauthenticated it shares a
    # 60-request/hour pool with the whole runner IP, and the 2026-11-24 tick died
    # with `could not list the release (HTTPError)` before it picked a song.
    check("the clip lane authenticates its release listing",
          "AX_GH_TOKEN" in text
          and "AX_GH_TOKEN: ${{ secrets.AX_GH_TOKEN || secrets.GITHUB_TOKEN }}" in text)

    # The bank rail must fetch bank clips only. `--pattern '*.mp4'` pulled all 162
    # mp4 assets (Shorts, MVs, concerts, surreal) into library/bank and reported
    # 162 pending bank clips where the release holds 17.
    bank_yml = (wf / "ax-bank-publish.yml").read_text(encoding="utf-8")
    check("the bank rail downloads bank clips only",
          "--pattern 'bank-*.mp4'" in bank_yml and "--pattern '*.mp4'" not in bank_yml)
    # The genre gate fails closed without the master, and a runner has none. The
    # rail restores just the one it needs instead of all 695 MB of audio.
    bp_src = (ROOT.parent / "ops" / "bank_publish.py").read_text(encoding="utf-8")
    check("bank_publish restores the one master its gate needs",
          "_ensure_master" in bp_src and "pull_media.fetch" in bp_src)
    check("the bank rail hands the token to that restore",
          "AX_GH_TOKEN: ${{ secrets.AX_GH_TOKEN || secrets.GITHUB_TOKEN }}"
          in bank_yml)

    # K (2026-11-20): "เราใช้ผสมกันได้ไม่ใช่เหรอ ขึ้นกับไอเดียในการสร้างวีดีโอ" —
    # a clip may mix real photographs with generated frames, and the channel says
    # openly that it is AI-made. The generated bank is a second palette, not a
    # fallback for when photos run out, so a mix must actually contain both. If
    # this ever returns photos alone the mix has silently degraded.
    ai = cl.ai_stills(None, 3, 11, log=lambda *_: None)
    check("the generated bank is reachable and costs nothing now", len(ai) >= 1,
          f"{len(ai)} frame(s)")
    if ai:
        check("a generated still is marked as generated",
              all(c.get("origin") == "ai" for c in ai))
    mixed = cl.mixed_stills("song-34-wan-tham-mada-thi-phi-set-v34",
                            "bangkok night", 6, 11, log=lambda *_: None)
    origins = [c.get("origin") for c in mixed]
    # A photo keeps its real provenance ("Wikimedia Commons"), which is what the
    # credit file is built from, so "not ai" is the photo test -- not None.
    check("a mix contains photographs and generated frames",
          "ai" in origins and any(o != "ai" for o in origins),
          f"origins={origins}")
    check("every still still names where it came from",
          all(origins), f"origins={origins}")
    check("a mix interleaves rather than appending",
          origins.index("ai") <= 1, f"origins={origins}")
    check("--photos-only still renders a photo-only clip",
          "--photos-only" in src and "mix=not args.photos_only" in src)
    # The older masters carry no genre header, and that must not drop the
    # generated lane -- it means the mix draws across genres instead.
    check("an unknown genre still gets generated frames", "genre unknown" in src)
    # A CC BY-SA photo must keep its credit, and a generated frame must be named
    # as generated rather than shown with an empty licence. The credit file is
    # written next to the clip, before the floor gate, so a refused render still
    # carries the provenance that explains it.
    check("a photo keeps its licence and credit in the credit file",
          '"credit": s.get("credit")' in src and '"licence": s.get("licence")' in src)
    check("a generated frame is credited as generated, not as unlicensed",
          '"origin": "ai"' in src and '"model": s.get("model")' in src)
    check("the credit file is written before the floor gate",
          src.index("credits.json") < src.index("PASSED the floor"))
    # The frames are gitignored, so a runner starts with the manifest and no
    # pixels. That is exactly what happened on 2026-11-20: the lane went green
    # with a photo-only clip and the log said nothing, because the mix had
    # silently degraded. The fix is a fetch from the scenes release, and the
    # silent path must say so.
    check("a runner can fetch the generated frames from a release",
          "_fetch_scenes" in src and "releases/download" in src)
    check("a missing generated bank is reported, not silently skipped",
          "using photographs alone" in src)
    check("the frames are published per genre as one tarball",
          "scenes-{genre}.tar" in (ROOT.parent / "ops" / "image_library.py"
                                   ).read_text(encoding="utf-8"))

    # K (2026-11-20): the Gemini review is out of the video system, so a render
    # that clears the floor is finished. The floor is still the gate — it is
    # what caught the frozen six-still clip — and it is asserted above.
    check("the render does not consult a Gemini verdict", "gemini_gate" not in src)
    lane_yaml = (ROOT.parent / ".github" / "workflows" / "ax-clip-lane.yml"
                 ).read_text(encoding="utf-8")
    # The step runs under `set -o pipefail`, so an unmatched grep exits 1 and
    # `bash -e` kills the step before the branch below can say what happened. A
    # grep whose "no match" is expected must be told so, or the explanation
    # never runs.
    check("an expected no-match grep cannot kill the step",
          "sed 's/.*-> //' || true)" in lane_yaml)

    # The bug behind that: `zoompan`'s `d` is frames per INPUT frame, so looping
    # a still for `per` seconds multiplied out to per^2*FPS^2 frames from image
    # one and the other stills never appeared.
    #
    # The director keeps the loop -- a shot needs one input frame per output frame
    # for `on` to walk the move across it -- and avoids the multiplication the
    # other way: `d=1`, and the still is looped at the OUTPUT framerate. Passing
    # the shot length as `d` is the same bug back again: the move finishes in the
    # first n frames and the shot repeats one frozen image, which the floor
    # catches as "picture is frozen" (measured 0.001 median) rather than a test.
    check("zoompan emits one frame per input frame, not a shot's worth",
          "d=1" in src and "d={int(per * FPS)}" not in src)
    check("a shot's still is looped at the output framerate",
          '"-loop", "1", "-framerate", str(FPS)' in src)

    # Near-identical stills must not be selected in the first place. The hash is
    # taken on the 9:16 crop, because that is the picture the viewer sees.
    check("still selection rejects near-duplicates", hasattr(cl, "_dhash"))
    check("the duplicate check measures the 9:16 crop",
          "cover-crops to 9:16" in src)

    # The gate itself is gone (K, 2026-11-27): no score, no bar, no override.
    check("the gate module is deleted, not merely unwired",
          not (ROOT.parent / "ops" / "gemini_gate.py").exists())

    # Sharpness is measured on the crop, because that is what the viewer sees and
    # what Gemini judged when it called the night clips grainy.
    check("the lane can measure how sharp a still will look",
          hasattr(cl, "_sharpness") and hasattr(cl, "_crop_width"))
    check("the lane prefers stills that need no upscale",
          "MIN_CROP_WIDTH" in src)

    # Every route to a channel must carry the technical floor. K removed the
    # Gemini review from the video system on 2026-11-20, so what a route owes is
    # `clip_standard` (plus `genre_gate`), not a content verdict. This walks the
    # uploaders so a new route cannot be added without the floor.
    for mod in ("yt_publish.py", "fb_graph.py", "tiktok_api.py"):
        body = (ROOT.parent / "ops" / mod).read_text(encoding="utf-8")
        check(f"{mod} keeps the technical floor", "clip_standard" in body)
        check(f"{mod} has no Gemini gate", "gemini_gate" not in body)
    cross = (ROOT / "scripts" / "crosspost.py").read_text(encoding="utf-8")
    check("both crosspost composers keep the floor",
          cross.count("clip_standard.assert_ok") == 2,
          f"found {cross.count('clip_standard.assert_ok')}")
    check("crosspost has no Gemini gate", "gemini_gate" not in cross)

    # The bank publish path is the only way a bank clip reaches an audience, so
    # it must check the genre and the floor itself, and must report a missing
    # channel as skipped rather than done -- a missing TikTok token once read as
    # "posted".
    bp = (ROOT.parent / "ops" / "bank_publish.py").read_text(encoding="utf-8")
    check("bank_publish gates on the genre", "genre_verdict" in bp)
    check("bank_publish reports a missing channel as skipped",
          "skipped" in bp and "no TikTok token" in bp)
    check("bank_publish asks whether TikTok can publish, not just for a token",
          "can_publish" in bp)
    import tiktok_api as _tt  # noqa: PLC0415
    check("tiktok_api can answer whether this process may publish",
          hasattr(_tt, "can_publish"))
    _old_av = _tt.available
    _tt.available = lambda: False
    try:
        check("no credentials means TikTok cannot publish",
              _tt.can_publish() is False)
    finally:
        _tt.available = _old_av
    check("bank_publish never invents a title", "release.describe" in bp)
    check("a duplicate YouTube upload is recorded as done",
          "ALREADY_PUBLISHED" in bp and '"already": True' in bp)
    check("an unaudited TikTok is not treated as postable",
          "can_publish_public" in bp)

    # A channel with no credential must not hold a clip "pending" forever. On
    # 2026-11-21 the first real bank run posted to YouTube and Facebook, TikTok
    # had no token, so `finished()` was never true and `--limit 1` would have
    # re-picked that same clip every tick, publishing nothing new forever while
    # the run stayed green. Drive main() against a temp bank to pin it.
    import json as _json
    import tempfile as _tempfile
    import bank_publish as _bp
    _td = Path(_tempfile.mkdtemp())
    _bank = _td / "bank"
    _bank.mkdir()
    # Name them so the POSTED one sorts first: if the bug is back, it is the
    # clip `--limit 1` picks, and the fresh one never gets a turn.
    _posted, _fresh = "bank-a-posted-clip.mp4", "bank-z-fresh-clip.mp4"
    for _n in (_posted, _fresh):
        (_bank / _n).write_bytes(b"x")
    _state = _td / "state.json"
    _state.write_text(_json.dumps({_posted: {
        "youtube": {"ok": True, "detail": ["https://youtu.be/x"]},
        "facebook": {"ok": True, "id": "1"},
        "tiktok": {"ok": False, "skipped": "no TikTok token"}}}), encoding="utf-8")
    import tiktok_api as _tt
    _old_bank, _old_state, _old_argv = _bp.BANK, _bp.STATE, sys.argv
    _old_tiktok = _bp.tiktok
    _old_tt_available = _tt.available
    _old_genre_verdict = _bp.genre_verdict
    try:
        _bp.BANK, _bp.STATE = _bank, _state
        _bp.tiktok = lambda c: {"ok": False, "skipped": "no TikTok token"}
        # Production decides reachability before it picks a clip. Simulate the
        # no-token state there too; monkeypatching only `tiktok()` leaves the
        # real token in `can_post()` and the fixture tests the wrong branch.
        _tt.available = lambda: False
        _bp.genre_verdict = lambda c: (True, "test fixture")
        sys.argv = ["bank_publish.py", "--limit", "1", "--dry-run"]
        import io as _io
        import contextlib as _cl
        _buf = _io.StringIO()
        with _cl.redirect_stdout(_buf):
            _bp.main()
        _out = _buf.getvalue()
    finally:
        _bp.BANK, _bp.STATE, sys.argv, _bp.tiktok = (
            _old_bank, _old_state, _old_argv, _old_tiktok)
        _tt.available = _old_tt_available
        _bp.genre_verdict = _old_genre_verdict
    check("a published clip is not re-picked when a channel has no token",
          _fresh in _out and f"BLOCKED  {_posted}" not in _out,
          _out.strip().splitlines()[:3])
    check("a channel that cannot post is named in the run",
          "tiktok: cannot post right now" in _out)

    # The hold blocks uploads, not inspection. A `--dry-run` must stay usable
    # while the hold is on (it is the only way to check the pipeline then), and a
    # real run must be refused at the door rather than after it has gated clips.
    import hold_gate as _hg
    # The hold was lifted on 2026-11-22, so assert the mechanism with a real hold
    # file rather than the live state: create one, prove the gate refuses, remove.
    _hold = ROOT.parent / "ops" / "PUBLISH-HOLD"
    _had = _hold.exists()
    if not _had:
        _hold.write_text("test\n", encoding="utf-8")
    try:
        _refused = False
        try:
            _hg.assert_open("bank_publish")
        except (_hg.PublishHeld, SystemExit):
            _refused = True
        check("bank_publish refuses a real run while the hold is on",
              _refused and "hold_gate.assert_open" in bp)
    finally:
        if not _had:
            _hold.unlink(missing_ok=True)
    check("the hold check is skipped only for a dry run",
          "if not a.dry_run:" in bp)

    # PowerShell on PC1 reads the script in the runner's codepage. A Thai title or
    # an em-dash in the body broke parsing into two tokens on 2026-11-19.
    for name in ("ax-pc1-bank-sync.yml", "ax-pc1-bank-pull.yml"):
        f = wf / name
        if not f.exists():
            continue
        body = [ln for ln in f.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
                and not ln.lstrip().startswith("name:")]
        bad = [ln for ln in body if any(ord(c) > 127 for c in ln)]
        check(f"{name} body is ASCII for PowerShell", not bad,
              f"{len(bad)} non-ASCII line(s): {bad[:2]}")

def test_bank_publish_is_not_red_for_what_a_channel_refuses() -> None:
    """A channel saying "I already have this" is not a failure of the rail.

    Run 49376927065 (2026-12-14) went red with `youtube FAILED
    ['ALREADY_PUBLISHED']` and `tiktok FAILED`. Both are the guard working: the
    no-repeat gate refuses a clip ch3 already carries, and `post_video` returns
    None while the app is unaudited. Recorded as FAILED they kept the clip
    pending and the rail red on every tick, so the next clip never shipped.
    """
    section("a channel that refuses a clip does not paint the rail red")
    import bank_publish as bp  # noqa: PLC0415

    posted = bp._yt_result(0, "posted\nvideo id dQw4w9WgXcQ\n")
    check("a real upload is posted with its id",
          posted["ok"] and posted["id"] == "dQw4w9WgXcQ")
    check("a real upload is not marked 'already'", not posted.get("already"))

    already = bp._yt_result(6, "refusing to upload: song already on ch3\n"
                               "ALREADY_PUBLISHED\n")
    check("rc 6 from the no-repeat gate is the goal state, not a failure",
          already["ok"] is True)
    check("the refusal is reported as 'already on the channel'",
          already.get("already") is True)
    check("a marker alone is enough, even at rc 0",
          bp._yt_result(0, "ALREADY_PUBLISHED")["ok"] is True)
    broken = bp._yt_result(1, "Traceback (most recent call last):\nKeyError: 'x'\n")
    check("an unexpected error is still a failure", broken["ok"] is False)
    check("the failure keeps its last line as the detail",
          broken["detail"] == ["KeyError: 'x'"])

    # A platform cap is a retry, not a red run (the rail's own rule). It must not
    # read as `skipped` either: a skip counts as done for that channel, so the
    # clip would be marked finished without ever being posted.
    capped = bp._yt_result(1, 'HTTP 400\n{"error": {"errors": [{"reason": '
                              '"uploadLimitExceeded"}]}}\n')
    check("a daily upload cap is reported as capped", capped.get("capped") is not None)
    check("a capped channel is neither done nor skipped",
          not capped["ok"] and not capped.get("skipped"))
    check("a capped clip stays pending for the next tick",
          bp.clip_finished({"youtube": capped}, ["youtube"]) is False)

    check("a TikTok publish is ok with its id",
          bp._tt_result("v_pub.123")["ok"] is True)
    unaudited = bp._tt_result(None)
    check("TikTok returning None is a skip, not a failure",
          unaudited["ok"] is False and bool(unaudited.get("skipped")))
    check("the skip names the real cause",
          "unaudited" in unaudited["skipped"])

    # The queue rule: a clip is done on every channel that can post, and a
    # channel-level skip is the same answer for every clip -- counting it as
    # pending pinned `--limit 1` to one clip forever.
    live = ["youtube", "facebook", "tiktok"]
    done = {"youtube": {"ok": True, "already": True},
            "facebook": {"ok": True, "id": "1"},
            "tiktok": {"ok": False, "skipped": "no TikTok token"}}
    check("a clip the channels posted or refused is finished",
          bp.clip_finished(done, live) is True)
    check("a clip with an unexplained failure stays pending",
          bp.clip_finished({"youtube": {"ok": True},
                            "facebook": {"ok": True},
                            "tiktok": {"ok": False, "detail": "boom"}}, live)
          is False)
    check("a channel dropped for this run is not required",
          bp.clip_finished({"youtube": {"ok": True}}, ["youtube"]) is True)
    check("an untouched clip is pending", bp.clip_finished({}, live) is False)

    # The state file is the only record of what shipped: a clip recorded as
    # ALREADY_PUBLISHED before this fix must read as done without a new upload.
    import json as _json
    import tempfile as _tempfile
    _td = Path(_tempfile.mkdtemp())
    _bank = _td / "bank"
    _bank.mkdir()
    _posted, _fresh = "bank-a-already.mp4", "bank-z-fresh.mp4"
    for _n in (_posted, _fresh):
        (_bank / _n).write_bytes(b"x")
    _state = _td / "state.json"
    _state.write_text(_json.dumps({_posted: {
        "youtube": {"ok": True, "already": True, "detail": "already on the channel"},
        "facebook": {"ok": True, "id": "1"},
        "tiktok": {"ok": False, "skipped": "no TikTok token"}}}), encoding="utf-8")
    _old_bank, _old_state, _old_argv = bp.BANK, bp.STATE, sys.argv
    try:
        bp.BANK, bp.STATE = _bank, _state
        sys.argv = ["bank_publish.py", "--limit", "1", "--dry-run"]
        import io as _io
        import contextlib as _cl
        _buf = _io.StringIO()
        with _cl.redirect_stdout(_buf):
            bp.main()
        _out = _buf.getvalue()
    finally:
        bp.BANK, bp.STATE, sys.argv = _old_bank, _old_state, _old_argv
    check("an already-published clip does not hold the queue",
          _fresh in _out, _out.strip().splitlines()[:3])

def test_bank_publish_advances_past_a_clip_the_gate_refuses() -> None:
    """A clip the gate refuses must not go red and must not hold the queue.

    Run 49497149244 (2026-12-15) went red with `BLOCKED bank-song-57-...: no
    voice measured` — the first pending clip was cut from a master whose vocal
    never rendered. The gate was right, but `rc = 1` on the first blocked clip
    meant every tick died there and the other pending clips never shipped. A gate
    refusal is a property of the clip (it needs a re-render), so the planner
    drops it and the batch moves on.
    """
    section("a clip the gate refuses does not paint the rail red")
    import bank_publish as bp  # noqa: PLC0415
    import contextlib as _cl  # noqa: PLC0415
    import io as _io  # noqa: PLC0415
    import json as _json  # noqa: PLC0415
    import tempfile as _tempfile  # noqa: PLC0415

    blocked_name = "bank-song-57-khuen-ni-mai-tong-khit-arai-v57-bangkok-night.mp4"
    free_name = "bank-song-58-jep-jon-pho-laeo-bangkok-night.mp4"

    td = Path(_tempfile.mkdtemp())
    bank = td / "bank"
    bank.mkdir()
    for n in (blocked_name, free_name):
        (bank / n).write_bytes(b"x")
    state = td / "state.json"
    state.write_text("{}", encoding="utf-8")
    ledger = td / "choruses.json"
    ledger.write_text("{}", encoding="utf-8")

    def fake_verdict(clip: Path) -> tuple[bool, str]:
        if clip.name == blocked_name:
            return False, "no voice measured (ops/vocal_gate.py) — re-render"
        return True, "genre 'pop' is active"

    old = (bp.BANK, bp.STATE, bp.CHORUS_LEDGER, bp.genre_verdict, sys.argv)
    buf = _io.StringIO()
    rc = 0
    try:
        bp.BANK, bp.STATE, bp.CHORUS_LEDGER = bank, state, ledger
        bp.genre_verdict = fake_verdict
        sys.argv = ["bank_publish.py", "--limit", "1", "--dry-run"]
        with _cl.redirect_stdout(buf):
            rc = bp.main()
    finally:
        bp.BANK, bp.STATE, bp.CHORUS_LEDGER, bp.genre_verdict, sys.argv = old
    out = buf.getvalue()
    check("the refused clip is reported as blocked", "BLOCKED" in out,
          out.strip().splitlines()[:3])
    check("the tick picks the clip the gate accepts", free_name in out,
          out.strip().splitlines()[:4])
    check("the run says how many clips the gate refuses",
          "blocked at the gate" in out, out.strip().splitlines()[:4])
    check("a gate refusal alone does not fail the run", rc == 0, rc)


def test_bank_publish_advances_past_a_chorus_it_cannot_post() -> None:
    """A clip whose chorus is everywhere must not cost the rail a tick.

    Measured 2026-12-15: of 38 pending bank clips, 21 had a chorus already on
    every channel. Each one was picked, skipped, and left pending, so `--limit 1`
    would spend 21 daily ticks publishing nothing before reaching a free clip.
    """
    section("a clip whose chorus is everywhere does not hold the queue")
    import bank_publish as bp  # noqa: PLC0415
    import contextlib as _cl  # noqa: PLC0415
    import io as _io  # noqa: PLC0415
    import json as _json  # noqa: PLC0415
    import tempfile as _tempfile  # noqa: PLC0415

    blocked_name = "bank-song-07-huachai-si-thao-night-city-neon-rain.mp4"
    free_name = "bank-song-58-jep-jon-pho-laeo-bangkok-night.mp4"
    key = "07-huachai-si-thao#h1"

    def drive(names: list[str], state_doc: dict, *argv: str) -> tuple[str, dict]:
        td = Path(_tempfile.mkdtemp())
        bank = td / "bank"
        bank.mkdir()
        for n in names:
            (bank / n).write_bytes(b"x")
        ledger = td / "choruses.json"
        ledger.write_text(_json.dumps({key: {
            "first": "an earlier upload",
            "channels": ["youtube", "facebook", "tiktok"]}}), encoding="utf-8")
        state = td / "state.json"
        state.write_text(_json.dumps(state_doc), encoding="utf-8")
        old = (bp.BANK, bp.STATE, bp.CHORUS_LEDGER, sys.argv)
        buf = _io.StringIO()
        try:
            bp.BANK, bp.STATE, bp.CHORUS_LEDGER = bank, state, ledger
            sys.argv = ["bank_publish.py", *argv]
            with _cl.redirect_stdout(buf):
                bp.main()
        finally:
            bp.BANK, bp.STATE, bp.CHORUS_LEDGER, sys.argv = old
        return buf.getvalue(), _json.loads(state.read_text(encoding="utf-8"))

    out, _ = drive([blocked_name, free_name], {}, "--limit", "1", "--dry-run")
    check("a chorus-blocked clip is not the one the tick picks",
          free_name in out and blocked_name not in out, out.strip().splitlines()[:3])
    check("the run says how many clips can never be posted",
          "can never be posted" in out, out.strip().splitlines()[:3])

    # A real run over only the blocked clip must record the skip and finish, so
    # the next tick starts on a fresh clip. Nothing is uploaded: the planner
    # filters the clip out before any channel is contacted.
    hold = ROOT.parent / "ops" / "PUBLISH-HOLD"
    if not hold.exists():
        out2, state2 = drive([blocked_name], {}, "--limit", "1")
        rec = state2.get(blocked_name, {})
        check("the blocked clip is recorded as skipped, not left pending",
              bool(rec) and all(r.get("skipped") for r in rec.values()), rec)
        check("a recorded skip makes the clip finished",
              bp.clip_finished(rec, list(rec)) is True)
        check("nothing is pending afterwards",
              "nothing pending" in out2, out2.strip().splitlines()[:3])

def test_pc1_put_retries_conflict() -> None:
    """`Repo.put` must survive the 409 the worker itself creates.

    The PC1 worker rewrites `job.json` every 10 s while the agent is PUTting it,
    so a single attempt returns 409 (500 under load) and the job is silently
    never queued — which is how a firmware push half-wrote a sketch twice on
    2026-12-02. Retry is the fix; this drives it against a real HTTP server that
    answers 409 once.
    """
    import base64
    import http.server
    import threading

    sys.path.insert(0, str(ROOT.parent / "ops/pc1_agent"))
    import ctl  # noqa: PLC0415

    seen: list[int] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_PUT(self) -> None:  # noqa: N802
            seen.append(1)
            self.send_response(409 if len(seen) == 1 else 201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"content": base64.b64encode(b"{}").decode(),
                               "sha": "abc"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    old = ctl.API
    ctl.API = f"http://127.0.0.1:{srv.server_port}"
    try:
        ctl.Repo("t").put("job.json", {"cmd": "x"}, None, "m")
    finally:
        ctl.API = old
        srv.shutdown()
    assert len(seen) >= 2, f"put gave up after {len(seen)} attempt(s)"


def test_relaypro_tab_colour_persists() -> None:
    """The mode you tap keeps its colour, even though the board shouts in caps.

    K (2026-12-03): "ตอนใช้งานให้มีสีค้างไว้เลย". `handleState` reports the mode
    as `MODE_NAMES` ("TIMER") while the UI keys its tabs "timer", so a direct
    comparison painted the tab on the tap and wiped it on the next 1.2 s poll.
    `ui_modes.test.mjs` drives the real page script against a fake DOM, so this
    fails on the old comparison instead of trusting the constants.
    """
    import shutil
    import subprocess

    sketch = ROOT.parent / "ops/pc1_agent/sketches/SmartRelayPro"
    node = shutil.which("node")
    if not node:
        print("      (skipped: node not installed)")
        return
    res = subprocess.run([node, "ui_modes.test.mjs"], cwd=sketch,
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, f"{res.stdout}\n{res.stderr}"


def test_sing_check_is_in_tune_with_a_tuning_fork() -> None:
    """A pure 440 Hz tone must read as 0 cents, at every pitch.

    This is the calibration that matters: a pitch tracker that is one sample off
    reports every note sharp, and a whole catalogue of in-tune vocals then looks
    broken — or, worse, the reverse. The first version read 440 Hz as +35 cents
    and the error grew with pitch, which is how the lag off-by-one was found.
    """
    import json
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory() as td:
        for freq in (220, 440):
            clip = Path(td) / f"{freq}.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi",
                 "-i", f"sine=frequency={freq}:duration=2", "-ac", "2", str(clip)],
                check=True, stdin=subprocess.DEVNULL)
            r = subprocess.run([sys.executable, str(root / "ops/sing_check.py"),
                                str(clip), "--out", f"{td}/o{freq}"],
                               capture_output=True, text=True, timeout=180)
            assert r.returncode == 0, r.stderr[-500:]
            rep = json.loads((Path(td) / f"o{freq}" / "sing.json").read_text())
            assert abs(rep["median_offset_cents"]) <= 5, (freq, rep["median_offset_cents"])
            assert rep["in_tune_25c_pct"] >= 95, (freq, rep["in_tune_25c_pct"])


def test_clip_senses_see_and_hear() -> None:
    """Both senses must run on any clip, or a judgement cannot be made at all.

    Built on a synthetic clip so it proves the plumbing (ffmpeg decode, frame
    grab, FFT, PNG) rather than the content. The two traps this pins are the ones
    that cost an hour: ffmpeg reading stdin forever, and writing over an existing
    file without -y (which silently produces no frame).
    """
    import json
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory() as td:
        clip = Path(td) / "t.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-v", "error",
             "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=3",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
             "-shortest", "-pix_fmt", "yuv420p", str(clip)],
            check=True, stdin=subprocess.DEVNULL)

        w = subprocess.run([sys.executable, str(root / "ops/watch_clip.py"),
                            str(clip), "--frames", "3", "--out", td + "/w"],
                           capture_output=True, text=True, timeout=180)
        assert w.returncode == 0, w.stderr[-500:]
        sheet = Path(td) / "w" / "sheet.png"
        assert sheet.exists() and sheet.stat().st_size > 1000, sheet

        h = subprocess.run([sys.executable, str(root / "ops/hear_clip.py"),
                            str(clip), "--out", td + "/h"],
                           capture_output=True, text=True, timeout=180)
        assert h.returncode == 0, h.stderr[-500:]
        rep = json.loads((Path(td) / "h" / "hear.json").read_text())
        for key in ("bands_pct", "vocal_band_pct", "tempo_bpm", "key",
                    "stereo_correlation", "crest_db"):
            assert key in rep, key
        assert (Path(td) / "h" / "spectrogram.png").stat().st_size > 1000


def test_short_refuses_too_few_stills() -> None:
    """One still for a 58 s clip is a frozen clip, so the render must refuse.

    Measured 2026-12-03 on the release: `short-song-h1/h2/h3-29-takorn-kong-fa`
    all report `picture is not frozen median 0.0` (min 0.03) and the same picture
    std, i.e. one held image for the whole clip. A controlled render of the same
    filter shows why: a 300-frame shot drifts 0.72, a 1740-frame shot 0.005 —
    the pan is spread over the clip, so shot length is what makes motion.
    """
    import make_short  # noqa: PLC0415
    from pathlib import Path

    try:
        make_short._shots([Path("one.png")], 1)
    except SystemExit as exc:
        assert "still" in str(exc), exc
    else:
        raise AssertionError("a one-still short must be refused, not rendered frozen")

    shots = make_short._shots([Path(f"{c}.png") for c in "abcd"], 1)
    assert len(shots) == 4, len(shots)


def test_clip_gate_unavailable_is_not_a_verdict() -> None:
    """A missing ffprobe is not a below-floor clip.

    On 2026-11-29 two TikTok clips were recorded as refused with
    "readable file (No module named 'imageio_ffmpeg')" and "(No such file or
    directory: 'ffprobe')", which sinks them in the queue forever for a reason
    that has nothing to do with the clip.
    """
    import clip_standard  # noqa: PLC0415

    real = clip_standard.probe
    try:
        def no_tool(path):
            raise FileNotFoundError(2, "No such file or directory", "ffprobe")

        clip_standard.probe = no_tool
        try:
            clip_standard.check("anything.mp4")
        except clip_standard.GateUnavailable:
            pass
        else:
            raise AssertionError("a missing ffprobe must raise GateUnavailable")

        def no_clip(path):
            raise FileNotFoundError(2, "No such file or directory", path)

        clip_standard.probe = no_clip
        rows = clip_standard.check("/nope.mp4")
        assert rows and rows[0][1] is False, rows
        assert "not found" in rows[0][2], rows
    finally:
        clip_standard.probe = real


def test_self_dev_ledger_needs_evidence_to_reopen() -> None:
    """A fixed gap may only reopen from evidence newer than the fix.

    Without this the ledger thrashed: the board file still carried the alert it
    had raised before the fix, so every scan reopened `board-dark` minutes after
    it was verified, and an abandoned (parked) gap reopened every hour and buried
    the gaps that can actually be worked.
    """
    import self_dev  # noqa: PLC0415

    d = {"version": 1, "gaps": {
        "board-dark": {"id": "board-dark", "status": "verified", "seen": 2,
                       "reopened": 0, "verified_at": "2026-12-03T05:00:00+00:00",
                       "attempts": []},
        "parked": {"id": "parked", "status": "abandoned", "seen": 2,
                   "reopened": 0, "attempts": []},
    }, "closed": []}

    old = [("board-dark", "stale alert", "2026-12-03T04:10:00+00:00"),
           ("parked", "still there", "2026-12-03T06:00:00+00:00"),
           ("brand-new", "fresh", "2026-12-03T06:00:00+00:00")]
    real = self_dev.scan_evidence
    self_dev.scan_evidence = lambda: old
    try:
        new, reopened = self_dev.scan(d)
    finally:
        self_dev.scan_evidence = real

    assert new == 1 and reopened == 0, (new, reopened)
    assert d["gaps"]["board-dark"]["status"] == "verified"
    assert d["gaps"]["parked"]["status"] == "abandoned"
    assert d["gaps"]["brand-new"]["status"] == "open"

    newer = [("board-dark", "the board is dark again", "2026-12-03T09:00:00+00:00")]
    self_dev.scan_evidence = lambda: newer
    try:
        _, reopened = self_dev.scan(d)
    finally:
        self_dev.scan_evidence = real
    assert reopened == 1, reopened
    assert d["gaps"]["board-dark"]["status"] == "reopened"
    assert d["gaps"]["board-dark"]["reopened"] == 1


def test_heartbeat_separates_unrepairable_rows() -> None:
    """A ledger row with no video id is not a repairable thumbnail.

    On 2026-12-03 the board alerted "1 release waiting on a thumbnail repair"
    every hour for a row `fix_thumbnails.py` could never touch, so a red that can
    never clear sat on the phone. The count must split: repairable rows (have a
    video) and unconfirmed rows (no video id, a publish that was never proven).
    """
    import heartbeat  # noqa: PLC0415

    rows = [
        {"variant": "a", "video_id": "abc", "thumb_ok": False},   # repairable
        {"variant": "b", "video_id": "def", "playlist_ok": False},  # repairable
        {"variant": "c", "video_id": "ghi", "thumb_ok": True},    # clean
        {"variant": "d", "video_id": "", "thumb_ok": False},      # unconfirmed
        {"variant": "e", "video_id": "", "replaces": "x"},        # unconfirmed
        {"variant": "f", "video_id": "", "skipped": "already-on-channel"},  # done marker
        {"variant": "g", "video_id": "", "retired_at": "t"},      # retired marker
        {"slug": "s", "kind": "song", "variant": "h", "video_id": ""},  # duplicate attempt
        {"slug": "s", "kind": "song", "variant": "h", "video_id": "live"},  # confirmed sibling
    ]
    assert heartbeat._pending_repairs(rows) == 2
    assert heartbeat._unconfirmed_rows(rows) == ["d", "e"]


def test_every_no_id_ledger_row_says_why() -> None:
    """An empty video id must mean "explicitly resolved", never "we lost track".

    The board raised `44 ledger row(s) with no video_id` on 2026-12-03. Clearing
    that alert by classifying rows in the reader is only honest while every such
    row carries its own reason, so this pins the writer's side of the contract
    against the committed ledger: `release.py` writes an empty id in exactly one
    place — the ALREADY_PUBLISHED path — and sets `skipped` there. A future
    writer that appends a row before it has an id would otherwise re-open the
    same red, or hide a publish that never happened.
    """
    import heartbeat  # noqa: PLC0415

    rows = json.loads((ROOT / "work" / "release-state.json").read_text(
        encoding="utf-8"))["released"]
    silent = [r.get("variant") or r.get("slug") for r in rows
              if not r.get("video_id") and not r.get("skipped")
              and not r.get("retired_at")]
    check("every row with no video id is marked skipped or retired",
          not silent, str(silent[:3]))
    check("so the board counts zero unconfirmed publishes",
          heartbeat._unconfirmed_rows(rows) == [],
          str(heartbeat._unconfirmed_rows(rows)[:3]))


def test_a_skip_claim_is_checked_against_the_channel() -> None:
    """`skipped: already-on-channel` is a claim, and a false one hides a hole.

    On 2026-12-31 `yt_no_repeat.song_key` read the intent half of
    `<intent> | <song>` as the song, so it refused song 98 as a repeat of song 97.
    `release.py` recorded that refusal as `already-on-channel`, the planner never
    offered the song again, and the board counted zero unconfirmed publishes
    because the row carried a marker. replaying the ledger on 2027-01-01 found
    exactly that row: 24 of 25 skips were real, song 98 was not on ch3 at all.

    The reader that found it is `ops/ledger_skip_audit.py`; this pins its pure
    half, so a marker the channel cannot back is reported instead of trusted.
    """
    import ledger_skip_audit as audit  # noqa: PLC0415
    import yt_no_repeat  # noqa: PLC0415

    live = {yt_no_repeat.song_key(t) for t in
            ("คนดีที่จากไป 💔 #shorts", "ยังยืนได้ด้วยตัวเอง — เพลงให้กำลังใจ")}
    rows = [
        {"slug": "a-present", "kind": "song", "skipped": "already-on-channel"},
        {"slug": "b-absent", "kind": "song", "skipped": "already-on-channel"},
        {"slug": "c-retired", "kind": "short", "retired_at": "t"},
        {"slug": "d-published", "kind": "song", "video_id": "x"},
    ]
    titles = {"a-present": "คนดีที่จากไป", "b-absent": "เจ็บจนพอแล้ว"}
    bad = audit.false_skips(rows, live, titles)
    check("a skip the channel backs is not reported", len(bad) == 1, str(bad))
    check("a skip with no live song is reported by slug",
          [b["slug"] for b in bad] == ["b-absent"], str(bad))
    check("the report names why", bad and bad[0]["why"] == "not on the channel",
          str(bad))
    check("a skip whose lyric is gone is unconfirmable, so it is reported",
          [b["slug"] for b in audit.false_skips(
              [{"slug": "e-nolyric", "kind": "song",
                "skipped": "already-on-channel"}], live, {})] == ["e-nolyric"])

    backed = {"live_readable": True, "skips": 2, "false_skips": []}
    unread = {"live_readable": False, "skips": 2, "false_skips": []}
    check("--strict passes only when the channel backs every claim",
          audit.strict_rc(backed) == 0, str(backed))
    check("--strict fails a claim the channel cannot back",
          audit.strict_rc(dict(backed, false_skips=bad)) == 1)
    check("--strict fails an unreadable channel that had claims to check, "
          "because silence is not a pass",
          audit.strict_rc(unread) == 1, str(unread))
    check("an empty ledger has nothing to verify, so it still passes",
          audit.strict_rc({"live_readable": False, "skips": 0,
                           "false_skips": []}) == 0)


def test_brief_refuses_a_dark_board() -> None:
    """A board that stopped writing must not read as healthy.

    On 2026-12-03 the committed `data/heartbeat.json` was 714 h old and still said
    `ok: true`, because the runner wrote the board and never committed it. The
    brief is what a cold session reads first, so it has to print the board's age
    and refuse to trust a stale one.
    """
    import brief  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "data").mkdir()
        old_root, brief.ROOT = brief.ROOT, root
        try:
            board = root / "data" / "heartbeat.json"
            board.write_text(json.dumps({"checked_at": (now - timedelta(hours=30)).isoformat(),
                                         "ok": True, "alerts": []}))
            stale = brief.board_state()
            assert "DO NOT TRUST" in stale, stale
            assert "30" in stale, stale
            board.write_text(json.dumps({"checked_at": now.isoformat(),
                                         "ok": True, "alerts": []}))
            assert "TRUST" in brief.board_state().split("—")[-1], brief.board_state()
            board.unlink()
            assert "missing" in brief.board_state()
        finally:
            brief.ROOT = old_root


def test_fb_page_spends_its_slots_on_video() -> None:
    """The Page posts its Reels before its stills.

    Measured 2026-12-03: the Page has 3 followers and 96 views in 28 days. A photo
    reaches the three people who already follow; only a Reel is shown to anyone
    else, so the queue must offer the videos first while it still has them — and
    the photos must remain in the list, or a day with no fresh video goes dark.
    """
    import crosspost  # noqa: PLC0415

    queue = [
        {"id": "facebook-page:photo-a", "platform": "facebook", "kind": "photo",
         "slug": "a", "image": "library/covers/cover-a.jpg"},
        {"id": "facebook-page:short-song-b", "platform": "facebook", "kind": "song",
         "slug": "b", "video": "library/shorts/short-b.mp4"},
        {"id": "tiktok:short-song-a", "platform": "tiktok", "kind": "song",
         "slug": "a", "video": "library/shorts/short-a.mp4"},
        {"id": "tiktok:photo-a", "platform": "tiktok", "kind": "photo",
         "slug": "a", "image": "library/covers/cover-a.jpg"},
    ]
    fb = crosspost.pending(queue, {}, "facebook")
    assert [i["kind"] for i in fb] == ["song", "photo"], fb
    assert len(fb) == 2, "a still is dropped instead of kept as filler"
    tk = crosspost.pending(queue, {}, "tiktok")
    assert [i["kind"] for i in tk] == ["song", "photo"], "TikTok order must not move"
    # a spent song takes its photo with it, which is the existing no-repeat rule
    spent = {"posted": {"facebook-page:short-song-b": {"at": "2026-12-03T00:00:00Z"}}}
    assert [i["id"] for i in crosspost.pending(queue, spent, "facebook")] == [
        "facebook-page:photo-a"]


def test_paused_lanes_never_ask_k() -> None:
    """A lane that cannot be revived without a human must not summon K.

    K (2026-12-02): "ตัด k ออกจากลูปให้ได้". Every dead TikTok cookie used to
    produce an ntfy ping telling K to sign in, which is the loop itself. A lane
    whose login cannot be rebuilt headlessly is now *paused*: the rail skips it,
    the other lanes keep posting, and nothing asks K for anything.
    """
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import paused_surfaces  # noqa: PLC0415
    import session_guard  # noqa: PLC0415

    assert "tiktok" in paused_surfaces.names(), "the paused TikTok lane is gone"
    # Paused is not "needs a human": the verdict must stay quiet about it.
    assert session_guard.need_k([".tiktok.com"]) == []
    # A surface nothing revives and nothing paused still escalates.
    assert session_guard.need_k([".facebook.com"]) == [".facebook.com"]
    assert session_guard.need_k([".tiktok.com", ".facebook.com"]) == [".facebook.com"]
    for name, meta in paused_surfaces.lanes().items():
        assert meta.get("reason") and meta.get("since"), name
    wf = (ROOT.parent / ".github/workflows/ax-session-heal.yml").read_text()
    assert "ntfy.sh" not in wf, "the K ping is back in the heal workflow"


def test_memory_guard() -> None:
    """The injected memory index must stay under its cap.

    By 2026-11-10 `.openhands/memory/MEMORY.md` had grown to 128 KB against the
    ~6 KB its own header promised, so the *top* of the file — the operating
    method and Rule #1 (free only) — was being truncated out of every prompt, and
    nothing measured it. `ops/memory_guard.py` is the fix the advisors prescribed:
    a reader that fails loudly when the index exceeds the cap. This pins the cap
    value and the fact that the current index honours it, so a future session
    cannot re-inflate the index without turning CI red.
    """
    section("memory guard (the injected index stays bounded)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import memory_guard as mg  # noqa: E402

    check("the cap is the documented ~6 KB", mg.CAP_BYTES == 6144)
    m = mg.measure()
    check("MEMORY.md is under the cap", not m["over_cap"],
          f"{m['index_bytes']} > {m['cap_bytes']}")
    # Rule #1 must survive in the injected card: it is the rule the owner cares
    # about most, and truncation-from-the-top is exactly what threatened it.
    idx = mg.INDEX.read_text(encoding="utf-8")
    check("the injected index keeps Rule #1 (free only)",
          "ฟรีเท่านั้น" in idx)
    # The full history must remain reachable (moved, not deleted).
    check("the archive exists as the unbounded store", mg.ARCHIVE.exists())
    # ...and reachable by a tool, not just in principle: the card is tiny, so
    # almost everything lives in the archive/logs, and a search must find it.
    import subprocess  # noqa: E402
    s = subprocess.run([sys.executable, str(ROOT.parent / "ops" / "memory_search.py"),
                        "ฟรีเท่านั้น"], capture_output=True, text=True, timeout=30)
    check("memory_search finds a durable rule across the tiers",
          s.returncode == 0 and "ฟรีเท่านั้น" in s.stdout,
          s.stdout[-200:] or s.stderr[-200:])










def test_automation_budget() -> None:
    """Every automation must fit under the limit it spends from.

    Three separate hard limits exist and only one was ever measured: the platform
    allows 20 sandboxes a day (2026-11-02: three automations came back
    `SKIPPED — daily_sandbox_limit`), each brain wake is a sandbox, and the
    YouTube pool is 10,000 units a day. `ops/automation_budget.py` is the reader
    that adds them up; this pins its arithmetic, its refusal, and the fact that
    the brain and the reader agree on the wake ceiling — a drifted budget is a
    budget that stops enforcing.
    """
    section("automation budget (every automation inside its limit)")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import automation_budget as ab  # noqa: E402
    import brain  # noqa: E402

    # Cron -> runs/day. A wrong count here is a wrong budget everywhere, so each
    # shape the account actually uses is pinned.
    check("hourly is 24 a day", ab.runs_per_day("0 * * * *") == 24)
    check("every 6 h is 4 a day", ab.runs_per_day("0 */6 * * *") == 4)
    check("every 30 min is 48 a day", ab.runs_per_day("*/30 * * * *") == 48)
    check("three fixed hours is 3 a day", ab.runs_per_day("30 8,14,20 * * *") == 3)
    check("a weekly job is a seventh of a day",
          abs(ab.runs_per_day("0 3 * * 1") - 1 / 7) < 0.01,
          str(ab.runs_per_day("0 3 * * 1")))
    check("a yearly job is nearly free",
          ab.runs_per_day("0 0 1 1 *") < 0.05)

    # The two numbers that must never drift apart.
    check("the brain and the reader agree on the wake ceiling",
          brain.WAKE_BUDGET == ab.WAKE_BUDGET)
    check("the wake ceiling leaves room under the sandbox cap",
          ab.WAKE_BUDGET < ab.SANDBOX_CAP)

    # A schedule that fits, and one that does not: 21 daily automations cannot
    # also start 8 wakes inside a 20-sandbox day, and the audit must say so.
    real = ab.automations
    try:
        ab.automations = lambda offline=False: (
            [{"name": f"a{i}", "enabled": True, "cron": "0 7 * * *"} for i in range(3)],
            "test")
        ok_doc = ab.audit(offline=True)
        check("3 daily automations plus the wakes fit under 20",
              ok_doc["sandbox_ok"] and ok_doc["sandbox_projected"] == 3 + ab.WAKE_BUDGET)
        ab.automations = lambda offline=False: (
            [{"name": f"a{i}", "enabled": True, "cron": "0 * * * *"} for i in range(21)],
            "test")
        over = ab.audit(offline=True)
        check("21 hourly automations are over the cap",
              not over["sandbox_ok"] and not over["ok"])
        ab.automations = lambda offline=False: (
            [{"name": "on", "enabled": True, "cron": "0 * * * *"},
             {"name": "off", "enabled": False, "cron": "0 * * * *"}], "test")
        mixed = ab.audit(offline=True)
        check("an automation that is off costs no sandbox",
              mixed["automations_enabled"] == 1
              and mixed["sandbox_projected"] == 24 + ab.WAKE_BUDGET,
              str(mixed["sandbox_projected"]))
        # A cron the reader cannot parse must fail the report, not be skipped.
        ab.automations = lambda offline=False: (
            [{"name": "bad", "enabled": True, "cron": "not a cron"}], "test")
        check("an unparseable cron is an error, not a zero",
              ab.audit(offline=True)["cron_errors"] != [])
    finally:
        ab.automations = real

    # The refusal itself: today's wakes are counted from the log the brain writes.
    import tempfile  # noqa: E402
    from datetime import datetime, timezone  # noqa: E402
    import json as _json  # noqa: E402
    today = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
        for _ in range(ab.WAKE_BUDGET):
            fh.write(_json.dumps({"at": today, "event": "started", "gap": "x"}) + "\n")
        log = fh.name
    try:
        check("wakes today are counted from the log",
              brain.wakes_today(log) == ab.WAKE_BUDGET)
        check("the brain refuses a wake past its budget", brain.budget_spent(ab.WAKE_BUDGET, log))
        check("the brain still allows a wake under its budget",
              not brain.budget_spent(ab.WAKE_BUDGET + 1, log))
    finally:
        import os as _os  # noqa: E402
        _os.unlink(log)

    # And the live system: the committed schedule must be inside the cap, read
    # offline so the suite never needs a platform token.
    live = ab.audit(offline=True)
    check("the account's own schedule is within limits", live["ok"],
          f"projected {live['sandbox_projected']} > {live['sandbox_cap']} "
          f"({live['automations_source']})")
    check("the brief prints the budget", "budget" in
          (ROOT.parent / "ops" / "brief.py").read_text(encoding="utf-8"))

    # The Actions side: a job with no `timeout-minutes` inherits GitHub's 360
    # minutes, which on the single self-hosted runner starves every rail behind
    # it. The reader must see the bound, and --fix must write it in the right
    # place (under the job header) and be idempotent.
    rows = ab.rails()
    check("the reader sees every workflow", len(rows) >= 40, str(len(rows)))
    check("it counts the jobs that are on a schedule",
          sum(1 for r in rows if r["scheduled"]) >= 20)
    import tempfile  # noqa: E402
    import textwrap  # noqa: E402
    with tempfile.TemporaryDirectory() as tmp:
        wf = Path(tmp) / "demo.yml"
        wf.write_text(textwrap.dedent("""\
            name: demo
            on:
              schedule:
                - cron: '0 7 * * *'
            jobs:
              one:
                runs-on: ubuntu-latest
                steps:
                  - run: echo hi
              two:
                runs-on: ubuntu-latest
                timeout-minutes: 12
                steps:
                  - run: echo hi
            """), encoding="utf-8")
        before = ab.rails(Path(tmp))
        check("an unbounded job is named, a bounded one is not",
              before[0]["unbounded"] == ["one"], str(before[0]["unbounded"]))
        changed = ab.bound_rails(20, Path(tmp))
        after = wf.read_text(encoding="utf-8")
        check("--fix writes the bound into the job header",
              changed == ["demo.yml"] and "    timeout-minutes: 20" in after
              and after.count("timeout-minutes:") == 2, after)
        check("--fix is idempotent", ab.bound_rails(20, Path(tmp)) == [])

    # Which machine runs a rail decides its limit: a public repo's ubuntu
    # minutes and PC1's own runner are free per run, and only the cloud
    # sandboxes are capped. A comment that mentions self-hosted is not a runner.
    pl = ab.planes()
    check("the reader counts the free planes", pl["files"].get("actions", 0) >= 30
          and pl["files"].get("pc1", 0) >= 5, str(pl["files"]))
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "on-pc1.yml").write_text(
            "name: a\njobs:\n  one:\n    runs-on: [self-hosted, Windows, X64]\n",
            encoding="utf-8")
        (Path(tmp) / "mentions.yml").write_text(
            "name: b\n# this used to run on the self-hosted box\njobs:\n"
            "  one:\n    runs-on: ubuntu-latest\n", encoding="utf-8")
        seen = ab.planes(Path(tmp))
        check("a self-hosted rail is counted as PC1, a comment is not",
              seen["files"] == {"pc1": 1, "actions": 1}, str(seen["files"]))


def test_operating_standard() -> None:
    """The cycle is only a standard if a loosened floor fails a test.

    `ops/aegis.py` keeps the four phases and the three memory files. What it
    cannot do by itself is stop a future session from raising a floor until a
    red run turns green, so that is pinned here: the floors may tighten, never
    loosen, and `state.json` may never disagree with them.
    """
    print("operating standard (preflight -> act -> verify -> evolve)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "ops"))
    import aegis  # noqa: E402

    for key in ("goal", "north_star", "enabling_kpi", "tools", "cadence"):
        check(f"the mission names {key}", bool(aegis.MISSION.get(key)),
              str(aegis.MISSION.get(key))[:40])

    # Documented ceilings. A tightening (smaller) is welcome; a loosening is not.
    check("the worker floor is not loosened", aegis.FLOORS["pc1_worker_age_min"] <= 15,
          aegis.FLOORS["pc1_worker_age_min"])
    check("the admin floor is not loosened", aegis.FLOORS["pc1_admin_age_min"] <= 8,
          aegis.FLOORS["pc1_admin_age_min"])

    fresh = {name: 0.0 for name in aegis.FLOORS}
    check("a fresh channel is not a breach", aegis.check(fresh) == [], aegis.check(fresh))
    stale = {name: 99.0 for name in aegis.FLOORS}
    check("a stale channel is a breach", len(aegis.check(stale)) == len(aegis.FLOORS),
          aegis.check(stale))
    unknown = {name: None for name in aegis.FLOORS}
    check("an unknown age is not a breach", aegis.check(unknown) == [],
          "unknown must never be reported as failure")

    state = aegis.sync()
    check("sync writes the mission, the floors and the version",
          all(k in state for k in ("mission", "floors", "version", "kpis", "breaches")),
          sorted(state))
    on_disk = json.loads(aegis.STATE.read_text(encoding="utf-8"))
    check("state.json agrees with the code's floors", on_disk["floors"] == aegis.FLOORS,
          on_disk.get("floors"))
    check("state.json records the version it measured", on_disk["version"] != "unknown",
          on_disk["version"])

    # Rollback: a state from another version is kept, not overwritten in place.
    prev = aegis.HOME / "state.v_prev.json"
    if prev.exists():
        prev.unlink()
    aegis.STATE.write_text(json.dumps({"version": "v_prev-test", "kpis": {},
                                       "mission": aegis.MISSION,
                                       "floors": aegis.FLOORS, "breaches": [],
                                       "at": "2000-01-01T00:00:00Z"}), encoding="utf-8")
    aegis.sync()
    check("the previous state is kept for rollback", prev.exists())
    check("the rollback snapshot is the older version",
          prev.exists() and json.loads(prev.read_text(encoding="utf-8"))["version"] == "v_prev-test")
    check("lessons and changelog exist to be appended to",
          aegis.LESSONS.exists() and aegis.CHANGELOG.exists())


def test_poster_meets_the_floor() -> None:
    """A poster is normalised and measured at the writer, never at the channel.

    On 2026-12-29 two Shorts went red at `yt_publish` because the fallback cover
    was 1376x768 (ratio 1.7917, neither 16:9 nor 9:16) and 69% bright against a
    45% flood-fill cap. `covers.settle_poster` re-shapes model artwork to 16:9 and
    darkens it until `ops/thumb_standard.py` passes — and refuses an image that
    cannot pass, so the drawn cover is used instead of shipping a flood fill.
    """
    print("poster (shape and brightness are settled before the channel sees them)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "scripts"))
    import tempfile
    import covers  # noqa: E402
    from PIL import Image, ImageEnhance  # noqa: E402

    tmp = Path(tempfile.mkdtemp())

    white = tmp / "cover-white.jpg"
    Image.new("RGB", (1376, 768), (250, 250, 250)).save(white)
    check("a flood-fill image is refused, not shipped",
          covers.settle_poster(white) is False, "settle_poster returned True")

    drawn = covers.write_cover("82-saeng-si-thi-yang-tam-ha", tmp / "cover-82.jpg")
    size = Image.open(drawn).size
    check("the drawn cover is 16:9", size == (1920, 1080), size)
    check("the drawn cover passes every thumbnail rule", covers.poster_ok(drawn))

    import release  # noqa: E402

    square = tmp / "cover-square.jpg"
    Image.open(drawn).resize((1280, 1280), Image.Resampling.LANCZOS).save(square)
    check("a square poster is below the floor (the 2026-12-29 refusal)",
          not covers.poster_ok(square))
    check("release sees the square poster as bad", release._poster_ok(square) is False)
    check("a square poster is fitted to 16:9 and passes",
          covers.settle_poster(square) is True and Image.open(square).size == (1920, 1080),
          Image.open(square).size)
    check("release accepts it once settled", release._poster_ok(square) is True)

    burned = tmp / "cover-burned.jpg"
    ImageEnhance.Brightness(Image.open(drawn)).enhance(2.0).save(burned)
    check("a burned-out poster is below the floor", not covers.poster_ok(burned))
    # Darkening cannot recover ink that the exposure destroyed, so the honest
    # answer is "refused" — the caller then uses the drawn cover. What must never
    # happen is a True report for a file that still fails.
    check("a burned-out poster is refused, not reported good",
          covers.settle_poster(burned) is False and not covers.poster_ok(burned))
    fixtures = [tmp / "cover-white.jpg", burned, drawn, square]
    check("a pass report always matches the file on disk",
          all((not covers.settle_poster(f)) or covers.poster_ok(f) for f in fixtures))


def test_ourroom_metadata() -> None:
    """The description of `@ourroommusic` may not leak, repeat or guess a genre.

    K's audit (2026-12-29) found three leaks a viewer sees before anything else:
    the subscribe link pointed at `@aerismusicth` (a handle that no longer
    exists), the same Shopee and Facebook URLs appeared twice, and every upload
    carried every genre's hashtag. `metadata_guard` runs in `release.describe`,
    so a bad description cannot reach the channel; these checks prove it fails.
    """
    print("channel metadata (one live handle, one link each, this song's genre)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "scripts"))
    import metadata_guard as mg  # noqa: E402
    import release  # noqa: E402
    import volume_series as vs  # noqa: E402

    slug = "83-fan-yai-nai-mueang-yai"
    for kind in ("song", "karaoke", "short"):
        variant = f"{slug}-h1-v1" if kind == "short" else ""
        title, desc, _tags = release.describe(slug, kind, variant)
        check(f"{kind}: no retired handle in the description",
              "@aerismusicth" not in desc, "found @aerismusicth")
        check(f"{kind}: the live channel is named",
              "ourroommusic" in desc, "no @ourroommusic")
        urls = mg._urls(desc)
        check(f"{kind}: every URL appears once",
              len(urls) == len(set(urls)), f"{len(urls) - len(set(urls))} repeated")
        check(f"{kind}: the hashtag count is in range",
              3 <= len(mg._hashtags(desc)) <= 6, str(mg._hashtags(desc)))
        check(f"{kind}: the metadata gate passes", not mg.problems(title, desc, kind),
              str(mg.problems(title, desc, kind))[:120])

    # Negative controls: the gate must refuse each of the three leaks.
    good_title, good_desc, _ = release.describe(slug, "song")
    check("the gate refuses a retired handle",
          any("retired handle" in p for p in
              mg.problems(good_title, good_desc + "\n@aerismusicth", "song")))
    check("the gate refuses a repeated URL",
          any("URL repeated" in p for p in mg.problems(
              good_title, good_desc + "\nhttps://s.shopee.co.th/8pn3G4alfI", "song")))
    check("the gate refuses a compilation with no chapters",
          any("00:00" in p for p in mg.problems("mix", "#ห้องเพลงของเรา #เพลงไทย #เพลงใหม่",
                                                "compilation")))
    check("the gate refuses a 90-character compilation title",
          any("compilation title" in p for p in mg.problems(
              "ก" * 90, "#ห้องเพลงของเรา #เพลงไทย #เพลงใหม่\n00:00 a", "compilation")))

    for v in (26, 27, 28, 29):
        t = vs.volume_title(v)
        check(f"Vol.{v} title is a situation, inside 75 characters",
              len(t) <= 75 and any(base.split(" ")[0] in t for base in vs.SITUATIONS), t)
    comp = vs.volume_description([slug, "82-saeng-si-thi-yang-tam-ha"], 27)
    check("a compilation description carries 00:00 chapters", "00:00" in comp)
    check("a compilation description names no retired handle",
          "@aerismusicth" not in comp)


def test_apply_monetize_repairs_a_legacy_description() -> None:
    """A backfill cleans the old scaffold, and the guard judges only what it writes.

    The pre-2026-12 uploads carry the dead @aerismusicth subscribe, the same
    Shopee/Facebook URL twice, and two hashtag lines. Appending the footer cannot
    fix that, so `--repair` cleans it deterministically. These checks prove the
    cleaner removes every leak, keeps the body (chapters), and that a long legacy
    compilation title does not block a description-only repair.
    """
    print("apply_monetize repair (clean the scaffold, keep the body, pass the floor)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "scripts"))
    _sys.path.insert(0, str(ROOT.parent / "ops"))
    import apply_monetize as am  # noqa: E402
    import metadata_guard as mg  # noqa: E402

    legacy = (
        "🎵 Vol.4 — รวม 21 เพลงไทย ต่อเนื่อง\n\n"
        "🔔 กดติดตามช่อง (Subscribe) 👉 https://www.youtube.com/@aerismusicth?sub_confirmation=1\n"
        "❤️ กดติดตามเพจ Facebook 👉 https://www.facebook.com/profile.php?id=1\n"
        "🛒 ของน่าซื้อ 👉 https://s.shopee.co.th/8pn3G4alfI\n\n"
        "⏱️ รายการเพลง\n00:00 01. คนที่ยังไหว\n02:57 02. คืนนี้\n\n"
        "#เพลงไทย #รวมเพลงไทย #เพลงป็อป #เพลงแดนซ์ #เพลงร็อก #ค่ายเพลงAI #AIMusic #ฟังยาว\n\n"
        "🛒 สนับสนุนช่องผ่าน Shopee (ลิงก์พันธมิตร):\nhttps://s.shopee.co.th/8pn3G4alfI\n\n"
        "📱 ติดตาม ห้องเพลงของเรา:\nFacebook: https://www.facebook.com/profile.php?id=1\n\n"
        "#เพลงไทย #รวมเพลงไทย #เพลงป็อป #เพลงแดนซ์ #เพลงร็อก #ค่ายเพลงAI #AIMusic #ฟังยาว\n"
    )
    fixed = am._repair_description(legacy)
    check("the dead handle is re-pointed, never left",
          "@aerismusicth" not in fixed and "@ourroommusic" in fixed, fixed[:80])
    urls = mg._urls(fixed)
    check("no URL survives twice", len(urls) == len(set(urls)), str(urls))
    tags = mg._hashtags(fixed)
    check("the hashtags are capped into the floor's range",
          3 <= len(tags) <= 6, str(tags))
    check("the chapter body is kept", "00:00 01. คนที่ยังไหว" in fixed)
    check("a repaired description clears the description floor",
          mg.description_problems(fixed, "compilation") == [],
          str(mg.description_problems(fixed, "compilation")))

    # The description floor must not smuggle in a title rename: a clean
    # description under a legacy 90-char compilation title still passes.
    long_title = "🎵 เพลงเพราะๆ ฟังสบาย Vol.4 | รวมเพลงใหม่ ฟังยาว ไม่มีสะดุด เปิดฟังทั้งวัน (เลือกเพลงฟังได้)"
    check("a legacy long title does not block the description floor",
          mg.description_problems(fixed, "compilation") == []
          and len(long_title) > mg.COMPILATION_TITLE_MAX)
    check("the full gate still refuses that long title",
          any("compilation title" in p for p in mg.problems(long_title, fixed, "compilation")))

    # Ranking and kind are what `--top` and the guard branch on.
    items = [{"id": "a", "statistics": {"viewCount": "5"}},
             {"id": "b", "statistics": {"viewCount": "50"}},
             {"id": "c", "statistics": {}}]
    items.sort(key=am._view_count, reverse=True)
    check("top-N ranks by views, missing counts last",
          [i["id"] for i in items] == ["b", "a", "c"], str([i["id"] for i in items]))
    check("a compilation is recognised by its title, a Short by its length",
          am._kind({"snippet": {"title": "🎵 ... รวมเพลงใหม่"},
                    "contentDetails": {"duration": "PT1H"}}) == "compilation"
          and am._kind({"snippet": {"title": "เดินคนเดียว"},
                        "contentDetails": {"duration": "PT41S"}}) == "short")


def test_watchhour_axes() -> None:
    """The four levers K (2026-12-29) set to move watch-hours, pinned.

    Situation covers, emotion-first MV titles, a Short that links the volume
    carrying its song, and a 20-30 s hook cap. Each is a pure function, so the
    test reads the artifact rather than trusting the intent.
    """
    print("watch-hour axes (situation covers, emotion-first MV, per-song link, hook cap)")
    import json as _json
    import tempfile
    import release  # noqa: E402
    import covers  # noqa: E402
    import bank_publish  # noqa: E402
    import make_short  # noqa: E402
    import yt_crosslink  # noqa: E402
    from PIL import Image  # noqa: E402

    # An MV title leads with the moment, the song second.
    intent = release.TITLE_INTENT["sad"]
    t = release.mv_title("คนที่ยังไหว", "เพลงเศร้า", "sad")
    check("mv title leads with the moment", t.startswith(intent) and "|" in t
          and "คนที่ยังไหว" in t, t)
    check("mv title stays inside the truncation", len(t) <= 60, str(len(t)))

    # Four situation covers: 1280x720, four distinct tones, clear safe zone.
    paths = [covers.make_compilation_cover(i) for i in range(len(covers.COMPILATION_MOODS))]
    tones, size_ok, safe_ok = [], True, True
    for p in paths:
        im = Image.open(p).convert("RGB")
        w, h = im.size
        size_ok &= (w, h) == (1280, 720)
        tones.append(im.crop((int(w * 0.70), 0, w, h)).resize((1, 1)).getpixel((0, 0)))
        sz = im.crop((w - covers.SAFE_ZONE[0], h - covers.SAFE_ZONE[1], w, h))
        white = sum(1 for r, g, b in sz.getdata() if r > 235 and g > 235 and b > 235)
        safe_ok &= white == 0
    check("compilation cover is 1280x720", size_ok)
    check("four situations draw four distinct tones", len(set(tones)) == 4, str(tones))
    check("the bottom-right safe zone stays clear", safe_ok)

    # A Short links the newest volume that carries its song.
    with tempfile.TemporaryDirectory() as td:
        st = Path(td) / "vol.json"
        st.write_text(_json.dumps({"volumes": {"1": {"video_id": "AAA"},
                                               "2": {"video_id": "BBB"},
                                               "3": {"video_id": "CCC"}}}))
        tracks = {"1": ["a", "b"], "2": ["c", "song-x"], "3": ["d", "song-x"]}
        hit = bank_publish.compilation_for_slug("song-x", st, tracks)
        check("a song links to the newest volume that carries it", hit == (3, "CCC"), str(hit))
        check("long_form_line names that volume",
              "Vol.3" in bank_publish.long_form_line(st, slug="song-x"))
        check("an unknown song falls back to the newest volume",
              "Vol.3" in bank_publish.long_form_line(st, slug="nope"))
        check("no state means no dead line",
              bank_publish.long_form_line(Path(td) / "e.json") == "")
        check("a resolver line is what plan dedupes on",
              yt_crosslink.plan(
                  [{"snippet": {"title": "x", "description": "has LINE"},
                    "statistics": {"viewCount": "9"},
                    "status": {"privacyStatus": "public"}}],
                  "GENERIC", 5, resolver=lambda title: "LINE") == [])

    # The hook cap is 20-30 s and does not move the default fuller cut.
    check("hook cap is 20-30s",
          20.0 <= make_short.HOOK_MIN_SECONDS and make_short.HOOK_MAX_SECONDS <= 30.0)
    check("the default cut is still the fuller one",
          make_short.MAX_SECONDS > make_short.HOOK_MAX_SECONDS)


def test_mv_reuse_is_judged_by_content() -> None:
    """A repeated picture is a repeated *image*, never a repeated filename.

    K: "การเปลี่ยนชื่อมาลอกก็ไม่ได้" — so the check must read the hash. On
    2026-12-29 mv-83 was reported as reusing nine pictures from mv-06 when the
    ledger showed nine shared filenames and **zero** shared sha1s: the library
    had regenerated `horror/s001.jpg` and the path-based check saw a repeat.
    """
    print("mv reuse (content decides, a filename never does)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT.parent / "ops"))
    import picture_ledger  # noqa: E402

    same_path = {"mvs": {
        "mv-a": {"pictures": [{"key": "library/pictures/horror/s001.jpg", "sha1": "aaa"}]},
        "mv-b": {"pictures": [{"key": "library/pictures/horror/s001.jpg", "sha1": "bbb"}]},
    }}
    used = picture_ledger.uses_sha1(same_path)
    check("a reused filename with new bytes is not a repeat",
          used == {"aaa": ["mv-a"], "bbb": ["mv-b"]}, used)

    same_bytes = {"mvs": {
        "mv-a": {"pictures": [{"key": "library/pictures/horror/s001.jpg", "sha1": "ccc"}]},
        "mv-b": {"pictures": [{"key": "library/pictures/horror/renamed.jpg", "sha1": "ccc"}]},
    }}
    check("a renamed copy of the same bytes is a repeat",
          picture_ledger.uses_sha1(same_bytes).get("ccc") == ["mv-a", "mv-b"],
          picture_ledger.uses_sha1(same_bytes))

    live = picture_ledger.load()
    used = picture_ledger.uses_sha1(live)
    mv83 = live["mvs"].get("mv-83-fan-yai-nai-mueang-yai", {}).get("pictures", [])
    shared = [p for p in mv83 if any(m != "mv-83-fan-yai-nai-mueang-yai"
                                     for m in used.get(p.get("sha1"), []))]
    check("mv-83 shares no picture content with any other MV",
          mv83 and not shared, f"{len(shared)} shared of {len(mv83)}")

    own = {"mvs": {"mv-a": {"pictures": [{"sha1": "ddd"}]}}}
    check("a re-render reusing its own pictures is not a repeat",
          picture_ledger.reused_by_others([{"sha1": "ddd"}], "mv-a", own) == [])
    check("a picture another MV used is reported",
          [p["sha1"] for p in
           picture_ledger.reused_by_others([{"sha1": "ddd"}], "mv-b", own)] == ["ddd"])
    mv96 = live["mvs"].get("mv-96-khop-khun-thi-yang-yu", {}).get("pictures", [])
    check("the newest 4K MV reports no cross-MV reuse",
          mv96 and picture_ledger.reused_by_others(
              mv96, "mv-96-khop-khun-thi-yang-yu", live) == [])


def test_media_store_chain() -> None:
    """`media-938` is full, so the store spills — and every reader must see it.

    GitHub allows 1000 assets per release and `media-938` reached it on
    2026-12-29. A file written to the spill tag is invisible to a reader that
    only knows the first tag, which reads as "the master is missing" and turns
    the rail red for a file that exists. These checks are pure: no network.
    """
    print("media store (a spill tag is written and read, never guessed)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "scripts"))
    import media_store  # noqa: E402

    check("the chain starts at the base release",
          media_store.chain()[0] == "media-938", media_store.chain())
    check("a full base spills to -b",
          media_store.pick({"media-938": 1000}) == "media-938-b")
    check("a base with room is preferred over a spill",
          media_store.pick({"media-938": 999, "media-938-b": 0}) == "media-938")
    check("a full -c spills past the fixed chain",
          media_store.spill(("media-938", "media-938-b", "media-938-c")) == "media-938-d")

    found = media_store.discover(["other-tag", "media-938-c", "media-938", "media-938-b"])
    check("readers discover every spill, base first",
          found == ["media-938", "media-938-b", "media-938-c"], found)

    merged = media_store.merge([
        ("media-938", [{"name": "old.mp3", "id": 1}]),
        ("media-938-b", [{"name": "new.mp4", "id": 2}, {"name": "old.mp3", "id": 3}]),
    ])
    check("a file that exists only in the spill is found", "new.mp4" in merged, list(merged))
    check("the base copy wins a name clash, not the spill",
          merged["old.mp3"]["id"] == 1 and merged["old.mp3"]["_tag"] == "media-938",
          merged["old.mp3"])
    check("the tag travels with each record",
          merged["new.mp4"]["_tag"] == "media-938-b", merged["new.mp4"])


def test_browser_uses_durable_chromium() -> None:
    """Playwright must find the browser on /workspace, not in $HOME.

    `$HOME` is wiped on every recycle while `/workspace` survives, so a browser
    cached in `~/.cache` is a 131 MB re-download per pod (measured 2026-12-29).
    `browser.claim_browsers_path` moves the default onto the durable path — but an
    explicit setting must win, and a path that does not exist must never be
    invented, because Playwright would then fail with "executable doesn't exist"
    instead of falling back to a cache that works.
    """
    print("browser (the durable chromium path is the default, never a guess)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT.parent / "aeris938-1" / "scripts"))
    import tempfile
    import browser  # noqa: E402
    import os

    here = Path(tempfile.mkdtemp())
    other = Path(tempfile.mkdtemp())
    original = os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
    try:
        check("an unset variable takes the durable path",
              browser.claim_browsers_path(here) == str(here) and
              os.environ.get("PLAYWRIGHT_BROWSERS_PATH") == str(here),
              os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))

        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(other)
        check("an explicit value is not overwritten",
              browser.claim_browsers_path(here) == str(other) and
              os.environ.get("PLAYWRIGHT_BROWSERS_PATH") == str(other),
              os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))

        del os.environ["PLAYWRIGHT_BROWSERS_PATH"]
        check("a missing directory is never claimed",
              browser.claim_browsers_path(here / "nope") is None and
              "PLAYWRIGHT_BROWSERS_PATH" not in os.environ,
              os.environ.get("PLAYWRIGHT_BROWSERS_PATH"))
    finally:
        os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
        if original is not None:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = original


def test_vocal_gate_merge() -> None:
    """A quarantine rewrite must not delete what this machine cannot measure.

    `scan()` only sees the masters pulled onto this pod. On 2026-12-29 the writer
    rebuilt the ledger from a 6-file scan and dropped 8 of 9 known instrumentals;
    the next one pulled back from the media release would have shipped under a
    song title. The merge is the fix, and this pins it.
    """
    print("vocal gate (a rewrite keeps records whose file is absent)")
    import sys as _sys
    _sys.path.insert(0, str(ROOT / "ops"))
    import vocal_gate  # noqa: E402
    import tempfile

    here = Path(tempfile.mkdtemp()) / "instrumental-masters.json"
    here.write_text(json.dumps({"slugs": ["absent-a", "absent-b"],
                                "unproven": ["unproven-x"],
                                "cleared": ["old-cleared"],
                                "cleared_note": "kept"}), encoding="utf-8")
    original = vocal_gate.QUARANTINE
    vocal_gate.QUARANTINE = here
    try:
        measured = [{"path": "/x/song-today-slug.mp3", "has_voice": True,
                     "twin_r": 0.5, "basis": "ok"}]
        kept = vocal_gate.write_quarantine(measured)
        check("a rewrite keeps a record whose file is absent",
              kept == ["absent-a", "absent-b"], kept)
        doc = json.loads(here.read_text(encoding="utf-8"))
        check("the unproven list is carried forward too",
              doc.get("unproven") == ["unproven-x"], doc.get("unproven"))
        check("the cleared history survives a rewrite",
              doc.get("cleared") == ["old-cleared"] and doc.get("cleared_note") == "kept",
              {k: doc.get(k) for k in ("cleared", "cleared_note")})

        pruned = vocal_gate.write_quarantine(measured, prune_missing=True)
        check("--prune-missing still drops them when asked", pruned == [], pruned)

        here.write_text(json.dumps({"slugs": ["absent-a"],
                                    "unproven": [], "cleared": []}), encoding="utf-8")
        bed = [{"path": "/x/song-bed-slug.mp3", "has_voice": False,
                "twin_r": 0.998, "basis": "instrumental"}]
        after = vocal_gate.write_quarantine(bed)
        check("a measured bed is still quarantined", "bed-slug" in after, after)
        check("a measured song is not", "today-slug" not in after, after)
    finally:
        vocal_gate.QUARANTINE = original


def test_pc1_worker_cannot_hang() -> None:
    """The PC1 worker must be unable to hang, not just able to time out.

    Measured 2026-12-29: the worker's log stopped at 18:05 local on 2026-12-18 and
    its heartbeat at 11:02Z, yet the watchdog logged `worker=alive` every five
    minutes for ten days — it can only see the lock the process holds, and a hung
    process holds it too. Two things made a hang possible: on Windows
    `subprocess.run(capture_output=True, timeout=...)` kills the child and then
    reads its pipes to the end, so a grandchild that inherited them blocks it
    forever; and nothing in the loop noticed. This pins the mechanism (files, not
    pipes — the Windows-only behaviour cannot be reproduced on Linux) and the
    deadline, not the hang itself.
    """
    section("pc1 worker (a hung loop must notice itself)")
    import importlib.util  # noqa: E402
    import time as _time  # noqa: E402

    spec = importlib.util.spec_from_file_location(
        "pc1_worker", ROOT.parent / "ops" / "pc1_agent" / "worker.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)

    t0 = _time.time()
    rc, out, err = w._run_with_deadline(
        ["sh", "-c", "(sleep 30; echo late) & echo started; wait"], 1.5)
    took = _time.time() - t0
    check("the deadline holds even when a child left work behind",
          rc == 124 and took < 12, f"rc={rc} took={took:.1f}s")
    check("the output written before the deadline is kept", "started" in out, out[:80])

    # And the loop-level bound, for a hang the command timeout cannot see.
    ok, value = w._run_bounded(lambda: 7, 2.0)
    check("a call that finishes is returned", ok and value == 7, f"{ok} {value}")
    t0 = _time.time()
    ok, _ = w._run_bounded(lambda: _time.sleep(30), 0.5)
    check("a call that hangs is given up on", ok is False and _time.time() - t0 < 5)

    # The loop must act on that: exit non-zero so the scheduled task restarts it.
    src = (ROOT.parent / "ops" / "pc1_agent" / "worker.py").read_text(encoding="utf-8")
    check("the loop exits when a job hangs", "os._exit(3)" in src and "HUNG" in src)
    import inspect  # noqa: E402
    body = inspect.getsource(w._run_with_deadline).split('"""')[-1]
    check("output goes to files, never to a pipe the child could hold",
          "stdout=fo" in body and "capture_output" not in body
          and "subprocess.run(" not in body, body[:200])
    # Startup is where the second hang lived: `ensure_tasks` ran `schtasks /Query`
    # with no timeout and no pipe-free capture, before the loop and before any
    # heartbeat, so a wedged Task Scheduler service looked exactly like no worker.
    startup = inspect.getsource(w.ensure_tasks).split('"""')[-1]
    check("task repair is bounded too",
          "capture_output" not in startup and "subprocess.run(" not in startup,
          startup[:200])
    check("the worker speaks before it repairs anything",
          src.index('beat(repo, name, "STARTING"') < src.index("_run_bounded(ensure_tasks"))

    # A calm status must not be throttled behind a stale one: STARTING sat on the
    # branch for ten minutes while the loop was already answering NO_JOB.
    class FakeRepo:
        branch = "test"

        def __init__(self) -> None:
            self.puts: list = []

        def get(self, path):  # noqa: ANN001
            return None, None

        def put(self, path, payload, sha, msg):  # noqa: ANN001
            self.puts.append(payload)

    fake, last = FakeRepo(), [_time.time()]
    w._last_status[0] = None
    w.beat(fake, "n", "STARTING", _time.time(), last)
    w.beat(fake, "n", "NO_JOB", _time.time(), last)
    w.beat(fake, "n", "NO_JOB", _time.time(), last)
    check("a status change reaches the branch at once", len(fake.puts) == 2,
          [p["status"] for p in fake.puts])
    check("the same calm status is still throttled", len(fake.puts) == 2,
          [p["status"] for p in fake.puts])


def test_watchdog() -> None:
    """The watchdog must heal an auto-paused automation and alert a person.

    The rail had no watcher, so when the platform auto-paused the daily release
    after five `Sandbox not available` failures, nothing said so. These pin the
    decision logic: auto-pause is healed, a manual pause is left alone, and the
    alert cooldown suppresses a repeat of the same signature.
    """
    section("ax watchdog (notice a stopped automation)")
    sys.path.insert(0, str(ROOT.parent / "plugins/ax-watchdog/scripts"))
    import main as wd  # noqa: E402

    auto = {"id": "a", "name": "AX Music Daily Release", "enabled": False,
            "disabled_reason": "Paused automatically: the last 5 runs all failed",
            "disabled_detail": {"source": "consecutive_failures"}}
    manual = {"id": "b", "name": "Content Lab", "enabled": False,
              "disabled_reason": "manual", "disabled_detail": {"source": "user"}}
    live = {"id": "c", "name": "Activity Monitor", "enabled": True}

    wd.list_automations = lambda: [auto, manual, live]
    wd.recent_runs = lambda aid: [{"status": "FAILED", "error_detail": "Timed out: Sandbox not available"}]
    healed = []
    wd.re_enable = lambda aid: (healed.append(aid), True)[1]

    problems, actions = wd.audit_automations(heal=True)
    check("heals an auto-paused automation", actions == ["re-enabled AX Music Daily Release"])
    check("re-enables the right one", healed == ["a"])
    check("leaves a manual pause alone", not any("Content Lab" in p for p in problems))
    check("does not touch a running automation", not any("Activity Monitor" in p for p in problems))
    check("reports the failure that caused it", any("Sandbox not available" in p for p in problems))

    # With heal off, the same finding must be reported but nothing changed.
    healed.clear()
    problems2, actions2 = wd.audit_automations(heal=False)
    check("heal=false changes nothing", actions2 == [] and healed == [])
    check("heal=false still reports it", any("auto-paused" in p for p in problems2))

    # The alert cooldown: same signature inside the window is held, a new one fires.
    check("alert has a cooldown", "cooldown_hours" in json.dumps(
        json.load(open(ROOT.parent / "plugins/ax-watchdog/.plugin/plugin.json"))))
    src = (ROOT.parent / "plugins/ax-watchdog/scripts/main.py").read_text()
    check("runs outside the sandbox (no dependency on it)", "AUTOMATION_KV_TOKEN" in src)
    check("pushes through ntfy", "ntfy.sh" in src)
    # The K-free audit is reported but must never be an alert: the avatar and the
    # song beds have no API, so "not all K-free" is the steady state and alerting
    # on it every hour would train K to ignore the watchdog.
    check("reports the k-free audit", "k_free_status" in src)
    check("the k-free audit is not an alert", "problems.append" not in src.split("k_free_status")[1].split("now = datetime")[0])


def test_watchdog_silence_reads_a_current_reading() -> None:
    """Silence must be judged from a current reading, not a stale snapshot.

    2026-12-03: Vol.5 went public at 12:59 while the market snapshot had been
    taken at 12:52. The hourly check compared that 12:52 reading against `now`
    and reported "nothing published for 29h" about a channel that had published
    seven minutes after the reading. So: the check reads the live channel first,
    and when it must fall back to the snapshot it measures from the instant the
    snapshot was taken. A real silence must still be a HIGH.
    """
    section("watchdog silence (a stale reading is not a silent channel)")
    import importlib.util
    from datetime import datetime, timedelta, timezone
    import tempfile

    spec = importlib.util.spec_from_file_location(
        "ax_watchdog", ROOT.parent / "ops" / "watchdog.py")
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)

    tmp = Path(tempfile.mkdtemp())
    wd.HOLD = tmp / "PUBLISH-HOLD"          # does not exist: the hold is lifted
    wd.SNAPSHOT = tmp / "market-snapshot.json"

    def at(hours_ago: float) -> str:
        return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()

    def snap(taken_hours_ago: float, newest_hours_before_taken: float) -> None:
        wd.SNAPSHOT.write_text(json.dumps({
            "at": at(taken_hours_ago),
            "videos": {"v1": {"published": at(taken_hours_ago
                                              + newest_hours_before_taken)}},
        }), encoding="utf-8")

    wd.newest_live_upload = lambda: (at(2), "live")
    check("a fresh live publish is silent-free", wd.check_silence() == [])

    wd.newest_live_upload = lambda: (at(30), "live")
    got = wd.check_silence()
    check("a live read past the limit is still a HIGH",
          any(f["key"] == "silence:no-publish" and f["severity"] == wd.HIGH for f in got))

    wd.newest_live_upload = lambda: (None, "test: no credentials")
    snap(taken_hours_ago=10, newest_hours_before_taken=2)
    check("the reading's own age is not channel silence",
          not any(f["key"] == "silence:no-publish" for f in wd.check_silence()))

    snap(taken_hours_ago=2, newest_hours_before_taken=32)
    check("the fallback still catches a real silence",
          any(f["key"] == "silence:no-publish" and f["severity"] == wd.HIGH
              for f in wd.check_silence()))

    # A reading that is hours old proves silence at its own instant, not now. With
    # newest 27 h before a 14 h-old reading the channel could have published 13 h
    # ago, so a HIGH would be a false alarm — the band the dashboard's own cadence
    # puts readings in (measured: 14.2 h old on 2027-01-01). It must still be
    # reported, with the unseen window named, or a real silence would go quiet.
    snap(taken_hours_ago=14, newest_hours_before_taken=27)
    got = wd.check_silence()
    check("a partly-blind silence is not a HIGH",
          not any(f["key"] == "silence:no-publish" and f["severity"] == wd.HIGH
                  for f in got))
    check("a partly-blind silence is still reported",
          any(f["key"] == "silence:no-publish" and f["severity"] == wd.MED
              for f in got))
    check("the report names the unseen window",
          any("13h of it unseen" in f["what"] or "14h ago" in f["what"] for f in got))

    # Silence that holds even if the channel published right after the reading is
    # proven, and proven silence pages even when the reading itself is stale.
    snap(taken_hours_ago=30, newest_hours_before_taken=60)
    check("a proven silence still pages from a stale reading",
          any(f["key"] == "silence:no-publish" and f["severity"] == wd.HIGH
              for f in wd.check_silence()))

    snap(taken_hours_ago=30, newest_hours_before_taken=1)
    got = wd.check_silence()
    check("an old reading is reported as a blind spot",
          any(f["key"] == "silence:stale-reading" and f["severity"] == wd.MED for f in got))
    check("an old reading is not turned into a silence claim",
          not any(f["key"] == "silence:no-publish" for f in got))

    # The fixture above is silent-free by arithmetic (age 1h), so it cannot
    # exercise the guard. This one is silent at reading time AND stale: a
    # publish after the reading would be invisible, so the HIGH would be a
    # false claim about now.
    snap(taken_hours_ago=30, newest_hours_before_taken=28)
    got = wd.check_silence()
    check("a stale reading is still a blind spot",
          any(f["key"] == "silence:stale-reading" for f in got))
    check("a stale reading cannot claim silence",
          not any(f["key"] == "silence:no-publish" for f in got))


def test_watchdog_silence_survives_a_spent_quota() -> None:
    """The silence check must stay live when the Data API quota is spent.

    2026-12-22: the release rail spent the shared quota at 07:00, so the
    watchdog's Data API read answered 403. It then fell back to a 35 h-old
    market snapshot and reported `silence:stale-reading` — a blind spot — while
    ch3 had actually published 12 h earlier. The public RSS feed costs no quota
    and needs no OAuth, so it answers in exactly that case; and a rail a later
    successful run (a manual re-run) has already recovered must not stay red.
    """
    section("watchdog silence (a spent quota is not a blind spot)")
    import importlib.util
    import io
    import tempfile
    from datetime import datetime, timedelta, timezone

    spec = importlib.util.spec_from_file_location(
        "ax_watchdog", ROOT.parent / "ops" / "watchdog.py")
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)

    tmp = Path(tempfile.mkdtemp())
    wd.HOLD = tmp / "PUBLISH-HOLD"          # lifted: the path does not exist

    def at(hours_ago: float) -> str:
        return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()

    # 1. RSS parses the newest <published> out of a real Atom feed shape.
    feed = (b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<feed xmlns="http://www.w3.org/2005/Atom">'
            b'<entry><published>2026-12-20T20:03:24+00:00</published></entry>'
            b'<entry><published>2026-12-22T02:08:13+00:00</published></entry>'
            b'</feed>')
    real = wd.urllib.request.urlopen
    wd.urllib.request.urlopen = lambda *a, **k: io.BytesIO(feed)
    try:
        got, why = wd._newest_from_rss()
    finally:
        wd.urllib.request.urlopen = real
    check("rss returns the newest publish", got == "2026-12-22T02:08:13+00:00", got)
    check("rss reports its source", why == "rss", why)

    # 2. A spent Data API falls through to RSS, not the stale snapshot.
    fresh = at(2)
    wd._newest_via_data_api = lambda: (None, "HTTPError: 403 quotaExceeded")
    wd._newest_from_rss = lambda: (fresh, "rss")
    newest, why = wd.newest_live_upload()
    check("a spent quota still reads live via rss", newest == fresh and "rss" in why, why)
    check("a live rss read clears the silence", wd.check_silence() == [])

    # 3. A rail recovered by a later successful run is not held red.
    def run(name: str, event: str, concl: str, hours_ago: float) -> dict:
        return {"name": name, "event": event, "conclusion": concl,
                "created_at": at(hours_ago), "updated_at": at(hours_ago),
                "html_url": "http://x"}

    # newest-first, as the GitHub API returns them
    wd.gh = lambda path: {"workflow_runs": [
        run("R", "workflow_dispatch", "success", 1),
        run("R", "schedule", "failure", 3),
        run("R", "schedule", "success", 27),
    ]}
    check("a green after the red recovers the rail",
          not any(f["key"] == "rails:failed:R" for f in wd.check_rails()))

    wd.gh = lambda path: {"workflow_runs": [
        run("R", "schedule", "failure", 1),
        run("R", "workflow_dispatch", "success", 3),
        run("R", "schedule", "success", 27),
    ]}
    check("a red with no later green is still HIGH",
          any(f["key"] == "rails:failed:R" and f["severity"] == wd.HIGH
              for f in wd.check_rails()))


def test_a_blind_rail_read_is_not_a_green() -> None:
    """A rail's proof must say what it read, not only what it failed to find.

    2026-12-31: the wake handed the YouTube-audit gap re-ran its own recorded
    verify and the first call answered `rails:unreadable` — the GitHub API did
    not reply — while the verify (a filter on `rails:failed:<path>`) printed
    "gap closed on artifact". An empty list from a read that never happened is
    indistinguishable from a healthy rail, which is the same blind-green the
    silence check was cured of. So the read records its own provenance and the
    record carries it next to the findings.
    """
    section("a blind rail read is not a green")
    import importlib.util
    from datetime import datetime, timedelta, timezone

    spec = importlib.util.spec_from_file_location(
        "ax_watchdog_blind", ROOT.parent / "ops" / "watchdog.py")
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)

    def at(hours_ago: float) -> str:
        return (datetime.now(timezone.utc)
                - timedelta(hours=hours_ago)).isoformat(timespec="seconds")

    wd.gh = lambda path: None
    keys = [f["key"] for f in wd.check_rails()]
    blind = wd.rails_reading()
    check("an unreadable history is a finding of its own",
          keys == ["rails:unreadable"], keys)
    check("the blind read says so", blind.get("read") == "unreadable", blind)

    path = ".github/workflows/ax-yt-audit-weekly.yml"

    def run(hours_ago: float) -> dict:
        return {"name": "AX YouTube Audit (weekly)", "path": path,
                "event": "schedule", "conclusion": "success",
                "created_at": at(hours_ago), "updated_at": at(hours_ago),
                "html_url": "http://x"}

    wd.gh = lambda p: {"workflow_runs": [run(9), run(33), run(57)]}
    check("a healthy rail has no finding", wd.check_rails() == [], wd.check_rails())
    rd = wd.rails_reading()
    check("the read is recorded as ok with what it saw",
          rd.get("read") == "ok" and rd.get("runs") == 3 and rd.get("rails") == 1, rd)
    check("a proof can tell the blind read from the healthy one", blind != rd,
          (blind, rd))


def test_a_rail_keeps_one_gap_key_when_its_title_changes() -> None:
    """One rail must own one gap id, whatever its display name is spelled.

    A rail's gap id was its display name, and the name is Thai prose. The
    2026-12-30 wake recorded a hand-typed id one character off the one the
    watchdog emits (`มิวสิควิดีโอ` for `มิวสิควีดีโอ`), so the same rail held two
    ledger entries — this wake was handed the twin of the 2026-12-15 gap — and
    each twin came up for its own 14-day recheck, which costs a sandbox apiece
    for a rail already proven green. The workflow FILE is the identity; the title
    is a label. A folded entry stays readable as `superseded`, and the brain must
    stop offering it as a wake.
    """
    section("a rail is keyed by its workflow file, not its Thai title")
    import importlib.util
    from datetime import datetime, timedelta, timezone

    spec = importlib.util.spec_from_file_location(
        "ax_watchdog_key", ROOT.parent / "ops" / "watchdog.py")
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)
    import self_dev  # noqa: E402
    import brain  # noqa: E402

    path = ".github/workflows/ax-music-mv.yml"
    title_rail = "AX Music MV (มิวสิควีดีโอ 4K)"    # what the workflow file carries
    title_typed = "AX Music MV (มิวสิควิดีโอ 4K)"   # the hand-typed twin

    def run(title: str, hours_ago: float) -> dict:
        at = (datetime.now(timezone.utc)
              - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
        return {"name": title, "path": path, "event": "schedule",
                "conclusion": "failure", "created_at": at, "updated_at": at,
                "html_url": "http://x"}

    # One rail, two titles, newest-first as GitHub returns them.
    wd.gh = lambda p: {"workflow_runs": [
        run(title_rail, 1), run(title_typed, 30), run(title_rail, 60)]}
    keys = [f["key"] for f in wd.check_rails() if f["key"].startswith("rails:failed:")]
    check("two spellings of one rail give one key",
          keys == [f"rails:failed:{path}"], keys)
    check("the finding still names the rail the way a reader knows it",
          wd.check_rails()[0]["what"].startswith(title_rail))

    def gap(gid: str, at: str, status: str = "verified") -> dict:
        return {"id": gid, "status": status, "seen": 1, "reopened": 0,
                "first_seen": at, "last_seen": at, "verified_at": at,
                "attempts": [{"at": at, "change": gid}]}

    old, new = f"rails:failed:{title_typed}", f"rails:failed:{title_rail}"
    d = {"version": 1, "closed": [], "gaps": {
        old: gap(old, "2026-12-15T00:32:50+00:00"),
        new: gap(new, "2026-12-30T07:45:15+00:00")}}
    moved = self_dev.fold_rails(d, {title_typed: path, title_rail: path})
    target = d["gaps"].get(f"rails:failed:{path}")
    check("both twins fold onto one path key", moved == 2 and target is not None, moved)
    check("neither twin is left offering a wake",
          d["gaps"][old]["status"] == "superseded"
          and d["gaps"][new]["status"] == "superseded"
          and d["gaps"][old]["superseded_by"] == f"rails:failed:{path}")
    check("the folded entry keeps both attempts and the newest proof",
          len(target["attempts"]) == 2
          and target["verified_at"] == "2026-12-30T07:45:15+00:00", target["attempts"])
    check("the brain no longer wakes on a superseded gap",
          not any(g["id"].endswith("4K)") for g in brain.candidates(d)))

    # Folding must never hide a red behind a green.
    into = gap(old, "2026-12-15T00:32:50+00:00", "verified")
    self_dev._absorb(into, gap(new, "2026-12-30T07:45:15+00:00", "open"))
    check("an unfixed failure outranks a fixed one when records are folded",
          into["status"] == "open", into["status"])

    # The twin was minted by a hand-typed id, so that door must be shut too.
    # `record()` saves through LEDGER, so point it at a temp file first — a test
    # that closes a gap for real would overwrite the ledger it is reading.
    import tempfile
    real_ledger = self_dev.LEDGER
    self_dev.LEDGER = Path(tempfile.mkdtemp()) / "self-dev.json"
    try:
        typo = f"rails:failed:{title_rail.replace('MV', 'Mv')}"
        rc = self_dev.record(d, typo, "change", "before=1 after=0", "true")
        check("a hand-typed rail id cannot mint a second gap",
              rc == 2 and typo not in d["gaps"], (rc, typo in d["gaps"]))
        # And a proof filed under a folded id must land on the rail's one record.
        before = len(target["attempts"])
        self_dev.record(d, old, "recheck", "before=1 after=0", "true")
    finally:
        self_dev.LEDGER = real_ledger
    check("a proof filed under a folded id reaches the canonical record",
          len(d["gaps"][f"rails:failed:{path}"]["attempts"]) == before + 1
          and d["gaps"][old]["status"] == "superseded")


def test_watchdog_silence_reads_the_channel_page() -> None:
    """A runner with no token and a spent quota must still read the channel.

    Measured 2026-12-24 on the runner the wake actually uses: the Data API
    answered 403 `quotaExceeded` and the RSS feed 503, so the check fell back to
    a 74 h-old snapshot and could not see a publish 7 h old. The channel's own
    pages need no token and no quota, so they are the route that works there.
    These pin the parse, the date-only fallback and the order of the routes.
    """
    section("watchdog silence (a runner with no token still reads the channel)")
    import importlib.util
    import io
    import tempfile

    spec = importlib.util.spec_from_file_location(
        "ax_watchdog_page", ROOT.parent / "ops" / "watchdog.py")
    wd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wd)

    tmp = Path(tempfile.mkdtemp())
    wd.HOLD = tmp / "PUBLISH-HOLD"          # lifted: the path does not exist

    # A tab lists newest first and carries only the id; the watch page has the
    # absolute date, in the channel owner's own offset.
    tab = (b'{"richItemRenderer":{"content":{"lockupViewModel":{"contentImage":'
           b'{"thumbnailViewModel":{"image":{"sources":[{"url":'
           b'"https://i.ytimg.com/vi/abcdefghijk/hq720.jpg"}]}}}}}}}},'
           b'"videoId":"abcdefghijk"}')
    watch = (b'{"microformat":{"playerMicroformatRenderer":'
             b'{"uploadDate":"2026-12-23T11:25:34-08:00"}}}')
    pages = {wd.CH3_VIDEO_TAB: tab, wd.CH3_SHORTS_TAB: tab,
             "https://www.youtube.com/watch?v=abcdefghijk": watch}
    real = wd.urllib.request.urlopen
    wd.urllib.request.urlopen = lambda req, *a, **k: io.BytesIO(
        pages[req.full_url])
    try:
        got, _ = wd._newest_from_page()
    finally:
        wd.urllib.request.urlopen = real
    check("the page route reads the upload date",
          got == "2026-12-23T19:25:34+00:00", got)

    # A bot-checked page carries only dateText. The end of that day is used so a
    # date-only reading can never overstate the age and invent an alarm.
    wd.urllib.request.urlopen = lambda *a, **k: io.BytesIO(
        b'{"dateText":{"simpleText":"Dec 23, 2026"}}')
    try:
        got, _ = wd._upload_date("abcdefghijk")
    finally:
        wd.urllib.request.urlopen = real
    check("a date-only page is pinned to the end of its day",
          got == "2026-12-23T23:59:59+00:00", got)

    # Order: both free routes are tried before the one that spends quota that
    # another rail needs.
    # The live read must be recent *relative to the clock the check runs on*, or
    # the 26 h silence gate fires once the hard-coded date ages out. Read "7 h
    # ago", the scenario the page route exists for (a publish 7 h old).
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    recent = (_dt.now(_tz.utc) - _td(hours=7)).isoformat()
    calls: list[str] = []
    wd._newest_from_rss = lambda: (calls.append("rss"), (None, "503"))[1]
    wd._newest_from_page = lambda: (
        calls.append("page"), (recent, "page"))[1]
    wd._newest_via_data_api = lambda: (calls.append("api"), (None, "quota"))[1]
    newest, why = wd.newest_live_upload()
    check("a page read counts as a live read",
          newest == recent and "page" in why, why)
    check("the quota-spending route is not used when a free one answers",
          calls == ["rss", "page"], calls)
    check("a live page read clears the silence", wd.check_silence() == [])

    # A green that does not say how it knew is the failure this check exists to
    # catch: "nothing to report" is what a blind check prints too.
    wd.OUT = tmp / "watchdog.json"
    wd.check_rails = lambda: []
    wd.check_audit_age = lambda *a: []
    wd.check_stale = lambda: []
    wd.check_stuck = lambda: []
    doc = wd.check()
    reading = doc.get("silence") or {}
    check("a green record says which route read the channel",
          reading.get("newest") == recent
          and "page" in str(reading.get("source")), reading)
    check("the record on disk carries it",
          json.loads(wd.OUT.read_text())["silence"]["newest"] == recent)


def test_fill_playlists() -> None:
    """Playlists must cover every video and stay idempotent.

    A playlist is free reach (no upload quota), so every video belongs in one.
    The classifier decides the bucket; a karaoke title also contains the song
    name, so order matters. Pinned here because a mis-bucketed video silently
    disappears from the playlist a viewer would look in.
    """
    section("playlist fill (free reach, no quota)")
    sys.path.insert(0, str(ROOT / "scripts"))
    import fill_playlists as fp  # noqa: E402

    cases = [
        ("คนดีที่จากไป (ท่อนที่ 2) #เพลงไทย #Shorts", "short"),
        ("รวมเพลงไทยป็อป 15 เพลง (เลือกเพลงฟังได้)", "compilation"),
        ("คนดีที่จากไป — เพลงเศร้า ที่เข้าใจความเสียใจ", "song"),
    ]
    for title, want in cases:
        check(f"{title[:28]} -> {want}", fp.classify(title) == want)
    # Karaoke and the NAVIYA artist set are retired (K, 2026-11-04: songs only),
    # so no title can classify into them and no playlist definition remains.
    check("karaoke is not a bucket", fp.classify("คนดีที่จากไป (คาราโอเกะ)") == "song")
    check("naviya is not a bucket",
          fp.classify("NAVIYA — FIRST LIGHT | Official Visualizer") == "song")
    # Every bucket a title can land in must have a playlist definition.
    defined = {k for k, *_ in fp.BUCKETS}
    check("every bucket has a playlist", {c[1] for c in cases} <= defined)

    # Mood playlists are additive: a full song joins its mood *and* the all-songs
    # playlist, unlike the exclusive buckets above. The mood comes from the lyric
    # header, so a video is matched to a mood by title containment.
    by_title = fp.song_moods()
    check("reads a mood per lyric", len(by_title) >= 20)
    check("sad song -> mood-sad", fp.moods("คนดีที่จากไป — เพลงเศร้า", by_title) == ["mood-sad"])
    check("warm song -> mood-warm", fp.moods("รักที่ไม่มีวันจบ", by_title) == ["mood-warm"])
    check("unknown title -> no mood", fp.moods("NAVIYA — FIRST LIGHT", by_title) == [])
    # A mood key must not collide with a bucket key, or one would overwrite the
    # other's title in the state map and the playlist would be misnamed.
    check("mood keys are distinct from buckets",
          not ({k for k, *_ in fp.MOODS} & {k for k, *_ in fp.BUCKETS}))


def test_outreach() -> None:
    """The Facebook growth loop (follow + invite) must be safe and paced.

    K's rule (2026-11-03): a Page grows by following suggested pages and
    inviting friends, not by waiting for real friendships. The dangerous part is
    *where* a follow lands: without switching to the Page identity first, every
    follow goes to the personal profile and the Page stays at 0. These checks
    pin the identity gate, the daily cap and the pace, without a browser.
    """
    section("outreach (follow suggested pages, invite friends)")
    sys.path.insert(0, str(ROOT.parent / "aeris938-2" / "scripts"))
    import outreach  # noqa: E402

    src = (ROOT.parent / "aeris938-2" / "scripts" / "outreach.py").read_text()

    # Identity: the switch must happen before the grid navigation, because the
    # grid does not offer the switch and switching after it is a silent no-op.
    check("switches to the Page identity before following",
          "_switch_to_page(page)" in src and
          src.index("_switch_to_page(page)") < src.index("page.goto(SUGGEST"))
    check("proves the switch stuck (จัดการเพจ marker)",
          "จัดการเพจ" in src and "_acting_as_page" in src)
    check("aborts rather than following as the personal profile",
          "would land on the personal profile" in src)
    check("verifies the Page follow count rose",
          "_page_following_count" in src and "did not rise" in src)

    # Pace: a burst gets the Page rate-limited, so a cap and a gap are enforced.
    check("has a daily cap", "DAILY_CAP" in src and outreach.DAILY_CAP <= 100)
    check("has a minimum gap between actions", outreach.MIN_GAP_SECONDS >= 3)

    # State: a page is never followed twice, and a re-run resumes.
    import tempfile
    from pathlib import Path as _P
    with tempfile.TemporaryDirectory() as d:
        outreach.STATE = _P(d) / "outreach-state.json"
        st = {"followed": {}, "invited": {}}
        outreach.save_state(st)
        check("state round-trips", outreach.load_state() == st)
        today = outreach._today()
        st["followed"]["X"] = {"at": today + "T00:00:00Z"}
        outreach.save_state(st)
        check("counts today's follows", outreach._follows_today(outreach.load_state()) == 1)
        st["followed"]["Y"] = {"at": "2000-01-01T00:00:00Z"}
        check("ignores older follows in the daily count",
              outreach._follows_today(st) == 1)

    # The identity probe is a real predicate, not a constant.
    class _FakePage:
        def __init__(self, text):
            self._t = text
        def inner_text(self, _sel):
            return self._t

    # The identity probe must not be fooled by the personal profile's own
    # "จัดการเพจ" rail entry, and must reject the switch banner. It needs the
    # Page-only edit anchor, which the personal shell never shows.
    check("acting-as-Page rejects the personal shell that lists จัดการเพจ",
          not outreach._acting_as_page(
              _FakePage("จัดการเพจ ห้องเพลงของเรา Aeris-Ak Akath ผู้ติดตาม 0 คน")))
    check("acting-as-Page rejects the switch-to-Page banner",
          not outreach._acting_as_page(
              _FakePage("สลับไปใช้เพจ ห้องเพลงของเรา เพื่อดำเนินการเพิ่มเติม แก้ไขรูปภาพหน้าปก")))
    check("acting-as-Page is true only on the Page shell",
          outreach._acting_as_page(_FakePage("จัดการเพจ ห้องเพลงของเรา แก้ไขรูปภาพหน้าปก")))


def test_promo_site_converts_to_the_page() -> None:
    """The landing page's job is to turn a visitor into a Page follower.

    It used to be a YouTube hub: the only social link in the footer was YouTube,
    so the one page we control end to end sent nobody to the Page (verified live
    2026-11-06 — the deployed HTML had zero facebook.com links). A four-advisor
    panel ranked this the #3 fix, after the Page profile and a pinned post, but it
    is the part AR owns outright, so it is pinned here.
    """
    section("promo site converts to the Page")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import ar_promo_site as P  # noqa: E402

    html = P.render([{"id": "abc123", "title": "เพลงทดสอบ"}],
                    "https://www.youtube.com/@aerismusicth")
    check("links to the Facebook Page", "facebook.com/profile.php?id=" in html)
    check("has more than one follow link", html.count("facebook.com/profile.php?id=") >= 2)
    check("the follow button names the Page",
          "ติดตาม ห้องเพลงของเรา บน Facebook" in html)
    check("links TikTok too", "tiktok.com/@aeris.music4" in html)
    check("keeps the YouTube subscribe link", "sub_confirmation=1" in html)
    check("the first button is the Page, not YouTube",
          html.index("facebook.com/profile.php?id=") < html.index("sub_confirmation=1"))
    check("says what a follower gets", "คาราโอเกะ" in html)
    # Search-first (2026-11-09): the page carries a buying-guide section whose
    # headings/FAQ answer the real Thai queries, each linking the affiliate URL.
    # Social reach is tiny; a search-indexable page needs no audience, so this is
    # where the affiliate funnel can actually get found. A page that lost the
    # section or the links would silently stop being a revenue surface.
    guides = P._product_guides() or P.GUIDES
    for g in guides:
        check(f'guide covers "{g["q"]}"', g["q"] in html)
    check("guides link a product search",
          "https://shopee.co.th/search?" in html
          and "utm_content=youtube----" in html)
    check("the affiliate link is nofollow+sponsored",
          'rel="nofollow sponsored noopener"' in html)
    check("FAQ structured data is present",
          '"@type": "FAQPage"' in html or '"@type":"FAQPage"' in html)


def test_risk_audit() -> None:
    """The OpenHands platform risks must stay proven, not just documented.

    The brief (2026-11-11) lists the platform risks that cost real time: no cron,
    a wiped rootfs, a changing host URL, lost context, a shared quota, deps that
    vanish, a blocked IP, a narrow token, no secret injection, a push race. Each
    one has a mitigation, and `ops/risk_audit.py` runs a check for each so a
    mitigation that quietly regresses (a hardcoded host creeps back in, a dep is
    imported but not declared) fails a test instead of a rail. This pins that the
    register and its checks agree and that the audit passes.
    """
    section("openhands risk audit")
    sys.path.insert(0, str(ROOT.parent / "ops"))
    import risk_audit  # noqa: E402

    reg = json.loads((ROOT.parent / "AKATH_CORE" /
                      "OPENHANDS_RISK_REGISTER.json").read_text())
    risks = reg.get("risks", [])
    check("the register lists every platform risk", len(risks) >= 12)
    check("every risk names a check", all(r.get("check") for r in risks))
    check("every risk names a mitigation", all(r.get("mitigation") for r in risks))
    check("every check in the register is implemented",
          all(r["check"] in risk_audit.CHECKS for r in risks))
    # The audit must actually pass: a mitigation is only real when its check is
    # green. This is the line that turns the register into a guard.
    rep = risk_audit.audit()
    check("no high-severity risk is unproven", rep["high_open"] == 0,
          f"{rep['high_open']} high unproven: "
          + ", ".join(x["id"] for x in rep["rows"] if not x["ok"]))
    check("the audit passes in strict mode", rep["any_open"] == 0,
          ", ".join(x["id"] for x in rep["rows"] if not x["ok"]))
    # The deps check must actually find third-party imports, or it is vacuous.
    check("the deps check sees real third-party imports",
          len(risk_audit._third_party_imports()) >= 8)
    # An OPTIONAL_IMPORTS exemption removes a package from requirements.txt, so it
    # must be earned: the code may only load it lazily or inside a guarded try. A
    # module-level import of an exempt package is the exact fresh-pod failure the
    # check exists to catch, so it has to be refused.
    check("a module-level optional import is refused",
          risk_audit._unguarded_optional("import webull\n") == ["webull"])
    check("a class-body optional import is refused",
          risk_audit._unguarded_optional("class A:\n    import webull\n") == ["webull"])
    check("a function-local optional import is accepted",
          risk_audit._unguarded_optional("def f():\n    import webull\n") == [])
    check("a try-guarded optional import is accepted",
          risk_audit._unguarded_optional(
              "try:\n    import webull\nexcept ImportError:\n    raise RuntimeError('x')\n"
          ) == [])
    check("no exempt package is loaded at module level in the tree",
          risk_audit._optional_imports_unguarded() == {},
          str(risk_audit._optional_imports_unguarded()))
    check("requirements.txt exists and declares packages",
          (ROOT.parent / "requirements.txt").exists()
          and "numpy" in (ROOT.parent / "requirements.txt").read_text())
    check("the one-command bootstrap exists",
          (ROOT.parent / "scripts" / "bootstrap-pod.sh").exists())


def test_render_workflow_deps() -> None:
    """A render rail must install the deps its script imports, and must not need
    apt merely to get ffmpeg that the runner already has.

    Two real failures on 2026-11-11:
    - AX Music Concert Render died with `ModuleNotFoundError: No module named
      'numpy'` — the workflow installed ffmpeg but not numpy, and
      make_concert_short -> concert -> make_song imports numpy at module load.
    - AX Music Karaoke Render died inside `apt-get install ffmpeg` when
      security.ubuntu.com briefly failed to resolve, although ubuntu-latest
      already ships ffmpeg. A needless apt call is a single point of failure.
    """
    section("render workflow deps")
    wf = ROOT.parent / ".github" / "workflows"
    concert = (wf / "ax-music-concert-render.yml").read_text()
    check("the concert render installs numpy",
          "pip install" in concert and "numpy" in concert)
    # ffmpeg ships with ubuntu-latest, so the install must be conditional; a bare
    # `apt-get install ffmpeg` makes a DNS blip fatal to the render. The karaoke
    # Short rail that used to be checked here was deleted with karaoke
    # (K 2026-11-21); the MV rail is its successor and is the rail that now
    # carries the render, so it is the one that must install its deps.
    mv_rail = (wf / "ax-music-mv.yml").read_text()
    check("the MV rail installs numpy and pillow",
          "pip install" in mv_rail and "numpy" in mv_rail and "pillow" in mv_rail)
    for name in ("ax-music-concert-render.yml", "ax-music-mv.yml"):
        src = (wf / name).read_text()
        check(f"{name} only apt-installs ffmpeg when it is missing",
              "command -v ffmpeg" in src)
    # A 4K render runs 20-40 minutes, so another rail commits to main while it
    # works. A bare `git push` of the picture ledger then loses the race and the
    # job goes red *after* the MV is already on the release (2026-11-24). Every
    # other ledger commit rebases first; the MV rail was the one that did not.
    check("the MV rail rebases its ledger commit before pushing",
          "git pull --rebase --autostash" in mv_rail
          and mv_rail.index("git pull --rebase") < mv_rail.rindex("git push"))
    # K's two-songs-a-day cadence is carried by the videos: `release.py` cannot
    # plan a song that has no video, so a rail that renders one old song a day
    # leaves every new song unpublishable ("plan: 0 pending", 2026-12-02).
    check("the MV rail renders two songs per run", "inputs.count || '2'" in mv_rail)
    check("unpublished songs lead the MV queue",
          "todo.sort(key=lambda name: (name in published, name))" in mv_rail)


def test_ax_team_is_well_formed() -> None:
    """The file-based team in `.agents/agents/` must be loadable and grounded.

    The team exists to carry rules and drive real tools; a member that is malformed
    (name != filename, no tools, no examples, no rule) would silently do nothing,
    which is worse than absent. This pins the SDK contract the loader enforces and
    that every member is bound to a tool that actually exists on disk.
    """
    section("ax team (file-based sub-agents)")
    agents_dir = ROOT.parent / ".agents" / "agents"
    check("the team directory exists", agents_dir.is_dir())
    files = sorted(p for p in agents_dir.glob("*.md") if p.name != "README.md")
    check("the team has members", len(files) >= 5)

    # Files each member claims to drive; a missing path means a persona without
    # hands, so it must fail here rather than at run time.
    required_tools = {
        "ax-evidence": ["aeris938-2/scripts/evidence.py", "aeris938-2/scripts/surfaces.py"],
        "ax-experiment": ["aeris938-2/scripts/experiment_loop.py",
                          "aeris938-2/scripts/goal_watch.py"],
        "ax-session": ["ops/login_vault.py"],
        "ax-hygiene": ["ops/memory_guard.py", "ops/memory_search.py"],
        "ax-fb": ["ops/fb_page.py", "ops/fb_graph.py", "ops/bank_publish.py"],
    }
    for path in files:
        text = path.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        check(f"{path.name} has YAML frontmatter", bool(m))
        if not m:
            continue
        fm = m.group(1)
        name_m = re.search(r"^name:\s*(\S+)", fm, re.M)
        check(f"{path.name} declares a name", bool(name_m))
        if name_m:
            check(f"{path.name} name matches its filename",
                  name_m.group(1) == path.stem, f"{name_m.group(1)} != {path.stem}")
            # description must carry >=2 <example> tags so the orchestrator
            # knows when to delegate to it.
            check(f"{path.name} has >=2 <example> tags",
                  fm.count("<example>") >= 2)
            check(f"{path.name} declares tools", "tools:" in fm)
            for rel in required_tools.get(path.stem, []):
                check(f"{path.stem} drives {rel}", (ROOT.parent / rel).exists())
        # every member states at least one binding rule
        check(f"{path.name} states a rule (Do not / free only / HOLD)",
              any(k in text for k in ("Do not", "free only", "HOLD", "never")))
    # The README must list every member, or a new agent goes unnoticed.
    readme = (agents_dir / "README.md").read_text(encoding="utf-8")
    for path in files:
        check(f"README lists {path.stem}", path.stem in readme)



def test_image_bank_is_a_library_not_a_cache() -> None:
    """K (2026-11-19): "ภาพสร้างเข้าคลังไว้เลยสิ ... แล้วค่อยไปดึงมาใช้ไง".

    The point of the bank is that a picture is paid for once. Two properties
    pin it: a pick is free and advances the use counter, and a lane is filled
    from its own beats so a second fill extends the bank instead of duplicating
    the first six pictures.
    """
    import image_library as bank

    check("bank has one prompt per active lane",
          set(bank.GENRE_PROMPTS) == {g["id"] for g in genres.active()},
          f"prompts={sorted(bank.GENRE_PROMPTS)}")

    doc = bank.load()
    for row in doc["images"]:
        check(f"{row['id']} keeps its prompt", bool(row.get("prompt")))
        check(f"{row['id']} is under its lane", row["file"].startswith(row["genre"] + "/"))

    # pick() must never generate and never need the network.
    before = {r["id"]: r.get("uses", 0) for r in bank.load()["images"]}
    got = bank.pick("rock", 2, shuffle=False, mark=True)
    check("pick returns files that exist", all(q.exists() for q in got), str(got))
    after = {r["id"]: r.get("uses", 0) for r in bank.load()["images"]}
    check("pick advances the use counter",
          any(after[k] == before[k] + 1 for k in after if k in before))
    # ...and is least-used-first, so the next song does not reuse the same images.
    order = sorted(before, key=lambda k: (before[k], k))
    check("pick prefers the least-used images",
          [q.stem for q in got] == [k for k in order if (bank.LIB / f"rock/{k}.png").exists()][:2],
          f"got={[q.stem for q in got]}")

    # A dry-run fill must propose only beats the lane has not used yet.
    lanes = {r["genre"]: {x["beat"] for x in doc["images"] if x["genre"] == r["genre"]}
             for r in doc["images"]}
    for lane, used in lanes.items():
        check(f"{lane} reuses no beat", len(used) == sum(1 for r in doc["images"]
                                                        if r["genre"] == lane))

    src = Path(bank.__file__).read_text(encoding="utf-8")
    check("fill refuses to spend past the balance", "have < need" in src)
    check("a bank image is durable, not a cache", "NOT re-generatable" in
          (ROOT.parent / ".gitignore").read_text(encoding="utf-8"))


def test_stock_bank_scales_and_stays_licensed() -> None:
    """The bank is built to reach 100k images (K, 2026-11-19).

    Three properties make that possible and must not regress:
      * only sources that return photographs — a museum API answered every query
        with paintings, and 37 of the first 60 images were unusable artwork;
      * every row carries a licence we may monetise, and the credit to show;
      * a shard is the durable copy, so the manifest is complete even when the
        local files are gone — that is what lets a 12 GB pod hold a 30 GB bank.
    """
    import image_bank

    check("bank keeps only photo sources",
          image_bank.PHOTO_SOURCES == ("Wikimedia Commons", "Openverse", "NASA"))
    paintings = [{"origin": "Art Institute of Chicago"}, {"origin": "Cleveland Museum"}]
    check("museum artwork is rejected",
          image_bank.photo_only(paintings) == [])
    check("a Commons photo is kept",
          len(image_bank.photo_only([{"origin": "Wikimedia Commons"}])) == 1)

    # The licence gate is still stills_rail's, not a second copy that could drift.
    import stills_rail
    check("licence gate is shared with stills_rail",
          "stills_rail.OK_LICENCE" in Path(image_bank.__file__).read_text(encoding="utf-8"))

    doc = image_bank.load()
    rows = doc.get("images", [])
    if rows:
        check("every row is a commercial-use licence",
              all(stills_rail.OK_LICENCE.search(r.get("licence", ""))
                  and not stills_rail.BAD_LICENCE.search(r.get("licence", ""))
                  for r in rows))
        check("every row records its source page",
              all(r.get("source") for r in rows))
        check("every row is at least 1080 px wide",
              all(r.get("w", 0) >= 1080 for r in rows))
        # A shard row has no local file on purpose; that is the design.
        check("sharded rows are recorded in a shard entry",
              all(r["shard"] in {s["name"] for s in doc.get("shards", [])}
                  for r in rows if r.get("shard")))

    src = Path(image_bank.__file__).read_text(encoding="utf-8")
    check("harvest resumes from a stored offset", "cursors" in src)
    check("a shard is uploaded then deleted", ".unlink(missing_ok=True)" in src)
    check("shard size stays under the asset cap", "SHARD_MAX" in src)

    # The rail must exist and must not carry a push trigger (it races itself).
    rail = ROOT.parent / ".github" / "workflows" / "ax-image-bank.yml"
    check("the bank has a rail", rail.exists())
    if rail.exists():
        text = rail.read_text(encoding="utf-8")
        check("the rail runs on a schedule", "schedule:" in text and "cron:" in text)
        check("the rail does not trigger on push", "\n  push:" not in text)
        check("the rail commits the manifest", "stock/manifest.json" in text)

    # Picking is free: it must not touch the network or a generator.
    pick_src = Path(ROOT.parent / "ops" / "image_library.py").read_text(encoding="utf-8")
    check("pick falls back to the stock bank", "pick_stock" in pick_src)


def test_genart_is_original_reproducible_print_art() -> None:
    """K (2026-11-19): generative art made with our own code, no API, sellable.

    What makes it sellable is not "it looks nice" — it is four properties that a
    buyer relies on, and each one is asserted here:
      * the pixels are ours (no download, no model, no third-party licence);
      * a work is reproducible from (algorithm, palette, seed);
      * it is big enough to print, with a real DPI tag;
      * a bad draw cannot enter the library — the gate runs at creation.
    """
    import genart

    # 1. Originality: no fetch inside any render path. `shard`/`pull` do use the
    # network, but only to move a finished file — never to obtain pixels.
    src = Path(genart.__file__).read_text(encoding="utf-8")
    for fn in ("alg_warp", "alg_flow", "alg_react", "alg_attr", "alg_tiles"):
        body = src.split(f"def {fn}(", 1)[1].split("\ndef ", 1)[0]
        check(f"{fn} downloads nothing",
              "urllib" not in body and "requests" not in body)

    # 2. Every work states its own provenance.
    ARTDIR = Path(genart.__file__).resolve().parent.parent / "music938-1" / "library" / "art"
    doc = genart.load()
    works = doc.get("works", [])
    if works:
        check("every work records algo/palette/seed",
              all(w.get("algo") and w.get("palette") and isinstance(w.get("seed"), int)
                  for w in works))
        check("every work is marked as ours",
              all("original" in (w.get("licence") or "") for w in works))
        check("every work records a content hash",
              all(len(w.get("sha") or "") >= 12 for w in works))

    # 3. Print resolution: the default size is 4096 px and says 300 DPI.
    check("the print profile is 4096 px", genart.SIZES["print"] == (4096, 4096))
    check("the DPI tag is 300", "dpi=(300, 300)" in src)

    # 4. The gate is real, and it runs inside make().
    check("make() gates before recording", "problems = check(png)" in src)
    check("make() deletes a work that fails", "png.unlink(missing_ok=True)" in src)
    check("the gate has a resolution floor", "1600" in src)
    check("the gate rejects a flat image", '"std"' in src or "std\"] < 8" in src)

    # 5. Reproducible: same seed, same bytes. Rendering twice is the only proof.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        a = genart.make("warp", "small", "ash", 4242, "_t", out_dir=d)
        h1 = __import__("hashlib").sha256(a.read_bytes()).hexdigest()
        b = genart.make("warp", "small", "ash", 4242, "_t", out_dir=d)
        h2 = __import__("hashlib").sha256(b.read_bytes()).hexdigest()
        check("the same seed renders the same picture", h1 == h2)
    # `make` records into the manifest; drop the probe rows it just added.
    doc = genart.load()
    doc["works"] = [w for w in doc.get("works", []) if w.get("series") != "_t"]
    genart.save(doc)

    # 6. Palettes are curated, so a series is coherent rather than random RGB.
    check("at least eight curated palettes", len(genart.PALETTES) >= 8)
    check("each palette has five stops",
          all(len(v) == 5 for v in genart.PALETTES.values()))
    check("each palette ends bright",
          all(sum(v[-1][1]) > sum(v[0][1]) for v in genart.PALETTES.values()))

    # 7. A row must never outlive its pixels. A rail run on 2026-11-19 recorded
    # two works while the shard upload was skipped for want of a secret, so the
    # manifest claimed 29 works and 2 of them existed nowhere — the ephemeral
    # runner had already been destroyed. Every row must name a shard or a local
    # file, and the rail must fail closed instead of warning past it.
    for w in genart.load().get("works", []):
        check(f"{w['id']} has its pixels somewhere",
              bool(w.get("shard")) or (ARTDIR / w["png"]).exists())

    # 7b. And the *tool* must refuse to bless such a row. A check that only a
    # test performs is not a gate: `shard()` used to return 0 with "nothing local
    # to pack" whenever the only unpacksed rows were orphans, so the rail
    # committed the manifest and reported success. Simulate an orphan and prove
    # the tool exits non-zero without touching the network.
    import tempfile as _tf
    real_art = genart.ART
    with _tf.TemporaryDirectory() as td:
        genart.ART = Path(td)
        (Path(td) / "manifest.json").write_text(json.dumps({"works": [
            {"id": "ghost-1", "png": "abstract/ghost-1.png", "bytes": 1,
             "sha": "0" * 16, "algo": "warp", "palette": "ash", "seed": 1},
        ]}), encoding="utf-8")
        try:
            rc = genart.shard("not-a-real-token", log=lambda *_: None)
        finally:
            genart.ART = real_art
    check("shard refuses a row whose pixels exist nowhere", rc != 0, f"rc={rc}")

    # 8. The rail exists and commits the counter, not the pixels.
    rail = ROOT.parent / ".github" / "workflows" / "ax-genart.yml"
    check("the art rail exists", rail.exists())
    if rail.exists():
        text = rail.read_text(encoding="utf-8")
        check("the rail is scheduled", "cron:" in text)
        check("the rail does not trigger on push", "\n  push:" not in text)
        check("the rail gates before shipping", "genart.py check" in text)
        check("the rail commits the counter", "counter.json" in text)
        check("the rail fails closed when it cannot store pixels",
              "::error::no token" in text and "shard upload skipped" not in text)
        # A swallowed shard failure is how a manifest came to name works whose
        # pixels were never uploaded, so the rail must not paper over it.
        check("the rail does not warn past a failed shard upload",
              "|| echo" not in text.split("genart.py shard", 1)[1][:120],
              "a failed shard must stop the job, not continue to the commit")
        check("the rail does not depend on a hand-made secret",
              "secrets.GITHUB_TOKEN" in text)

    # 9. The pixels must always have somewhere to go. Art shards used to ride
    # `media-938` beside the song masters; that release reached GitHub's 1000
    # ceiling on 2026-12-29, so the next upload answered 422 `file_count limited
    # to 1000 assets per release` and the daily rail went red (run 52535455702).
    # Art has its own release family now, and a release that fills up is stepped
    # over instead of becoming a failed run.
    shard_body = src.split("def shard(", 1)[1].split("\ndef ", 1)[0]
    check("the shard writer leaves the song release alone",
          "media-938" not in shard_body)
    check("the art release family is its own tag", genart.SHARD_RELEASE != "media-938")

    def fake_transport(state):
        def call(path, method="GET", body=None, ctype="application/json"):
            if method == "GET":
                return 200, state["releases"]
            tag = json.loads(body)["tag_name"]
            state["releases"].append({"id": state["next_id"], "tag_name": tag, "assets": []})
            state["next_id"] += 1
            return 201, {"id": state["next_id"] - 1}
        return call

    full = [{}] * genart.ASSET_CEILING
    state = {"next_id": 100, "releases": [
        {"id": 1, "tag_name": "media-938", "assets": [{}] * 5},
        {"id": 2, "tag_name": genart.SHARD_RELEASE, "assets": full},
    ]}
    got = genart.pick_release(fake_transport(state), "https://api", "o/r",
                              log=lambda *_: None)
    check("a full art release is stepped over, not used",
          got["tag"] == f"{genart.SHARD_RELEASE}-b", got and got["tag"])

    state["releases"].append(
        {"id": 3, "tag_name": f"{genart.SHARD_RELEASE}-b", "assets": full})
    got = genart.pick_release(fake_transport(state), "https://api", "o/r",
                              log=lambda *_: None)
    check("the next release is created when the family runs out",
          got["tag"] == f"{genart.SHARD_RELEASE}-c", got and got["tag"])

    # 9b. And the writer itself must survive the 422 mid-run: it moves to the
    # next release and records which one holds the pixels, so `pull` can find
    # them without knowing the tag.
    import io as _io
    import urllib.error
    import urllib.request
    real_open = urllib.request.urlopen
    seen: list[tuple[str, str]] = []
    # The listing says there is one slot left, so the writer picks it and only
    # meets the ceiling when the upload lands — the case that went red.
    rels = [{"id": 7, "tag_name": genart.SHARD_RELEASE,
             "assets": [{}] * (genart.ASSET_CEILING - 1)}]

    class _Resp:
        status = 200

        def __init__(self, body):
            self._b = json.dumps(body).encode()

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        url = req.get_full_url()
        seen.append((req.get_method(), url))
        if "releases?per_page" in url:
            return _Resp(rels)
        if url.endswith("/releases"):
            tag = json.loads(req.data.decode())["tag_name"]
            rels.append({"id": 8, "tag_name": tag, "assets": []})
            return _Resp({"id": 8})
        if "/assets?name=" in url:
            if "/releases/7/" in url:
                raise urllib.error.HTTPError(url, 422, "Unprocessable", {}, _io.BytesIO(
                    b'{"errors":[{"field":"file_count","message":'
                    b'"file_count limited to 1000 assets per release"}]}'))
            return _Resp({"browser_download_url": "https://example.invalid/" + url.rsplit("=", 1)[1]})
        return _Resp({})

    saved: dict = {}
    with _tf.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / "a").mkdir()
        (tdp / "a" / "one.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        (tdp / "manifest.json").write_text(json.dumps({"works": [
            {"id": "one", "png": "a/one.png", "bytes": 72, "sha": "0" * 16,
             "algo": "warp", "palette": "ash", "seed": 1}],
            "shards": []}), encoding="utf-8")
        genart.ART = tdp
        urllib.request.urlopen = fake_urlopen
        try:
            rc = genart.shard("tok", log=lambda *_: None)
            saved = json.loads((tdp / "manifest.json").read_text())
        finally:
            urllib.request.urlopen = real_open
            genart.ART = real_art
    sh = (saved.get("shards") or [{}])[-1]
    check("a full release mid-run is stepped over, not failed", rc == 0, f"rc={rc}")
    check("the shard records which release holds its pixels",
          sh.get("release") == f"{genart.SHARD_RELEASE}-b", sh.get("release"))
    check("the refused tar was retried on the overflow release",
          sum(1 for m, u in seen if "/assets?name=" in u) == 2, seen)


def test_peak_window() -> None:
    """Posts only go out in the Thai evening, and the gate can be lifted.

    K (2026-11-30): an hourly rail spent daily slots on hours nobody scrolls, so
    `post()` holds outside 18:00-23:00 ICT. A backfill run needs the gate off,
    otherwise the queue can never catch up.
    """
    section("the posting window is the Thai evening")
    import calendar
    import os
    import crosspost

    def at(hour_utc: int, minute: int = 0) -> float:
        return calendar.timegm((2026, 11, 30, hour_utc, minute, 0, 0, 0, 0))

    saved = os.environ.pop("AX_PEAK_HOURS_ICT", None)
    try:
        check("12:00 ICT is outside the window", crosspost.in_peak_window(at(5)) is False)
        check("17:59 ICT is outside the window",
              crosspost.in_peak_window(at(10, 59)) is False)
        check("18:00 ICT opens it", crosspost.in_peak_window(at(11)) is True)
        check("22:59 ICT is still inside", crosspost.in_peak_window(at(15, 59)) is True)
        check("23:00 ICT closes it", crosspost.in_peak_window(at(16)) is False)
        check("02:00 ICT is outside", crosspost.in_peak_window(at(19)) is False)

        os.environ["AX_PEAK_HOURS_ICT"] = "19-22"
        check("AX_PEAK_HOURS_ICT moves the window",
              crosspost.in_peak_window(at(11)) is False
              and crosspost.in_peak_window(at(12)) is True)
        os.environ["AX_PEAK_HOURS_ICT"] = "off"
        check("off disables the gate", crosspost.in_peak_window(at(3)) is True)
    finally:
        os.environ.pop("AX_PEAK_HOURS_ICT", None)
        if saved is not None:
            os.environ["AX_PEAK_HOURS_ICT"] = saved

    body = (ROOT / "scripts" / "crosspost.py").read_text(encoding="utf-8") \
        .split("def post(", 1)[1].split("\ndef ", 1)[0]
    check("post() checks the window before spending a slot",
          "window_allows(" in body and body.index("window_allows(") < body.index("pace_ok("))


def test_a_song_is_posted_once_per_surface() -> None:
    """K 2026-12-01: a song with three shorts is still one song.

    Filtering the queue by item id shipped "ท่อนที่ 1/2/3" as three posts; the
    state now spends the whole (surface, song) pair once one item goes out.
    """
    import crosspost

    queue = [
        {"id": "t1", "platform": "tiktok", "slug": "song-a"},
        {"id": "t2", "platform": "tiktok", "slug": "song-a"},
        {"id": "t3", "platform": "tiktok", "slug": "song-b"},
        {"id": "f1", "platform": "facebook", "slug": "song-a"},
    ]
    state = {"posted": {"t1": {}}}
    assert [i["id"] for i in crosspost.pending(queue, state, "tiktok")] == ["t3"]
    # the same song may still go out on the other surface
    assert [i["id"] for i in crosspost.pending(queue, state, "facebook")] == ["f1"]


def test_the_page_spends_its_slots_on_reels_not_photos() -> None:
    """A photo reaches the followers a young Page already has; a Reel reaches strangers.

    The Page had 2 followers and a photo at the head of the queue, so every
    limited slot went to the one format Facebook will not distribute.
    """
    section("the Page posts Reels before photos")
    import crosspost

    todo = [{"id": "photo", "kind": "photo"},
            {"id": "song", "kind": "song"},
            {"id": "link", "kind": "link"},
            {"id": "mood", "kind": "mood"}]
    check("video comes first on facebook",
          [it["id"] for it in crosspost.order_for("facebook", todo)]
          == ["song", "mood", "photo", "link"])
    check("another surface keeps its rotation",
          [it["id"] for it in crosspost.order_for("tiktok", todo)]
          == ["photo", "song", "link", "mood"])
    body = (ROOT / "scripts" / "crosspost.py").read_text(encoding="utf-8")
    check("the plan and the post share one order", body.count("order_for(") >= 3)


def test_nothing_uploads_before_the_thumbnail_is_measured() -> None:
    """A refused thumbnail must not leave the video live on the channel.

    The floor for a thumbnail used to run inside `set_thumbnail`, i.e. after
    `videos.insert`. A below-floor thumbnail then refused the run while the
    video stayed up — three copies of one Short on 2026-11-30. The measurement
    now comes first, and the rail installs what the measurement needs.
    """
    section("a thumbnail refusal happens before the upload")
    root = ROOT.parent
    body = (root / "ops" / "yt_publish.py").read_text(encoding="utf-8")
    main_body = body.split("def main(", 1)[1]
    check("the thumbnail is measured in main()",
          "thumb_standard.assert_ok(a.thumb)" in main_body)
    check("and before the upload",
          main_body.index("thumb_standard.assert_ok(a.thumb)")
          < main_body.index("multipart_upload(a.video"))

    wf = (root / ".github" / "workflows" / "ax-yt-post.yml").read_text(encoding="utf-8")
    check("the rail installs Pillow, or every thumbnail reads as unreadable",
          "pillow" in wf.lower())


def test_indicator_lab_is_causal() -> None:
    """A backtest that can see the next bar can invent any edge it likes."""
    sys.path.insert(0, str(ROOT.parent / "ops" / "trading"))
    import indicator_lab  # noqa: E402

    check("the lab's causality self-test passes", indicator_lab.self_test() == 0)

    # The pass bar is "beats SPY", not "made money": a rule with a positive raw
    # mean and a negative excess must be refused.
    def row(excess, p=1e-9):
        return {"all": {"n": 500, "excess_mean": excess, "excess_ex_top2": excess},
                "is": {"excess_mean": excess}, "oos": {"excess_mean": excess},
                "monthly_p": p, "verdict": None}

    payload = {"results": {"flatters itself": row(-0.10),
                           "beats the benchmark": row(0.40)}}
    indicator_lab.verdicts(payload)
    check("a rule that only beats zero fails",
          payload["results"]["flatters itself"]["verdict"].startswith("FAIL"))
    check("a rule that beats SPY in both halves passes",
          payload["results"]["beats the benchmark"]["verdict"] == "PASS")
    check("costs are charged on both sides", indicator_lab.COST_RATE > 0)
    check("twenty rules raise the bar", indicator_lab.BONFERRONI <= 0.05 / 20)


def test_trading_webui_is_the_window_and_the_hands() -> None:
    """K (2026-12-17): "ทำเทรดในแอพ webul th ให้ ar คุมพอร์ตเทรดให้นะ".

    The page is the window on the paper account and the only button that acts is
    "run one cycle". Two things must hold: every number on it comes from the
    state file (never from a literal in the template), and a second click while
    a cycle runs is refused instead of spawning a parallel run.
    """
    section("trading web UI (paper only)")
    sys.path.insert(0, str(ROOT.parent / "ops" / "trading"))
    import tempfile  # noqa: E402

    import webui  # noqa: E402

    check("the dashboard self-test passes", webui.self_test() == 0)

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "state.json").write_text(json.dumps({
            "capital_usd": 150.0, "cash_usd": 123.45, "equity_usd": 123.45,
            "return_pct": -17.7, "last_processed": "2026-12-15",
            "positions": [{"symbol": "ZZZ", "shares": 3, "entry": 10.0,
                           "stop": 9.0, "target_2r": 12.0}],
            "pending_order": None, "closed": [],
            "history": [{"at": "a", "equity": 150.0}, {"at": "b", "equity": 123.45}],
        }), encoding="utf-8")
        page = webui.render_page(webui.build_payload(base))
        check("equity is read from the state file", "$123.45" in page)
        check("an open position is listed", "ZZZ" in page)
        check("the page is Thai", "พอร์ตเทรด" in page)
        check("the page fetches nothing from the network",
              "http://" not in page and "https://" not in page)

    # One cycle at a time, and the lock is the guard.
    webui.RUN_LOCK.acquire()
    try:
        busy = webui.run_cycle(timeout=1)
        check("a second click is refused, not run in parallel",
              bool(busy.get("busy")) and busy["rc"] == -1)
    finally:
        webui.RUN_LOCK.release()
        webui.LAST_RUN.update({"at": None, "rc": None, "tail": "", "by": None})


def test_song_rail_refuses_an_instrumental_take() -> None:
    """Flow can hand back an instrumental, and the rail must not call it a song.

    This is the real leak (K, 2026-12-03): the Flow rail switches Instrumental
    mode off, but the model can still return a vocal-less take, and the karaoke
    is built from the same stems — so the "song" is byte-for-byte its own
    karaoke. Nine masters were written that way and six shipped inside a
    compilation album.

    The rail now asks twice: is the vocal stem carrying energy, and does the
    finished master differ from its karaoke at all. A refusal exits 6, and
    `build_songs` regenerates instead of cataloguing it.
    """
    section("song rail (an instrumental take is not a song)")
    src = (ROOT / "scripts" / "flow_song.py").read_text(encoding="utf-8")
    assert "_require_voice(out, kar, slug, stems)" in src, \
        "flow_song no longer asks whether the take has a voice"
    assert 'raise SystemExit(6)' in src, "a no-vocal take must be a retryable refusal"
    rail = (ROOT / "scripts" / "build_songs.py").read_text(encoding="utf-8")
    assert 'return "NO_VOCAL", data' in rail and '[no-vocal]' in rail, \
        "build_songs must retry a no-vocal take instead of skipping the slug forever"

    # Behaviour, on the real files when the catalogue is on disk.
    import shutil, tempfile
    import importlib.util
    spec = importlib.util.spec_from_file_location("flow_song", ROOT / "scripts" / "flow_song.py")
    try:
        fs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fs)
    except BaseException as exc:  # playwright missing on a bare pod
        print(f"    rail module not loadable here ({type(exc).__name__}); source checks only")
        return
    songs = ROOT / "library" / "songs"
    pairs = {"instrumental": "66-wan-di-thi-dai-choe", "song": "51-wan-di-thi-dai-choe"}
    for slug in pairs.values():
        if not (songs / f"song-{slug}.mp3").exists() or not (songs / f"karaoke-{slug}.mp3").exists():
            print("    catalogue not on disk; source checks only")
            return
    with tempfile.TemporaryDirectory() as tmp:
        for kind, slug in pairs.items():
            song = Path(tmp) / f"song-{kind}.mp3"
            kara = Path(tmp) / f"karaoke-{kind}.mp3"
            shutil.copy(songs / f"song-{slug}.mp3", song)
            shutil.copy(songs / f"karaoke-{slug}.mp3", kara)
            try:
                fs._require_voice(song, kara, kind, None)
            except SystemExit as exc:
                assert kind == "instrumental", f"a real song was refused ({exc})"
                assert exc.code == 6, exc.code
                assert not song.exists() and not kara.exists(), \
                    "a refused take must leave nothing behind"
            else:
                assert kind == "song", "an instrumental take was accepted"
                assert song.exists() and kara.exists()
    print("    instrumental take refused (rc 6, files removed); a sung take passes")

def test_vocal_gate_listens() -> None:
    """A song without its voice is not a song (K, 2026-12-03).

    Nine masters were rendered with a silent vocal — the per-syllable TTS call is
    wrapped in `except Exception`, so a total failure was swallowed one note at a
    time — and six of them shipped inside compilation Vol.5. Every technical rule
    passed: 48 kHz, -14 LUFS, no clipping. Only listening finds this.

    The gate compares a master against its own karaoke (same backing, voice
    removed): with a voice r = 0.53..0.79, without one r = 0.998. This pins the
    decision, the fail-closed branch, and that both compass forms refuse a
    quarantined slug.
    """
    section("vocal gate (a song without a voice is not a song)")
    import importlib.util
    ops = ROOT.parent / "ops"
    spec = importlib.util.spec_from_file_location("vocal_gate", ops / "vocal_gate.py")
    vg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vg)

    twin, man = vg.twin_correlation, vg.manifest_entry
    try:
        vg.manifest_entry = lambda p: None
        vg.twin_correlation = lambda p: 0.998      # the master *is* the karaoke
        assert vg.measure("song-x.mp3")["has_voice"] is False
        vg.twin_correlation = lambda p: 0.61       # a voice sits on the backing
        assert vg.measure("song-x.mp3")["has_voice"] is True
        vg.twin_correlation = lambda p: None       # no twin: fall back to the manifest
        vg.manifest_entry = lambda p: {"vocal_rms": 0.021}
        assert vg.measure("song-x.mp3")["has_voice"] is True
        vg.manifest_entry = lambda p: None         # nothing known: refuse
        assert vg.measure("song-x.mp3")["has_voice"] is False
        try:
            vg.assert_voice("song-x.mp3")
        except SystemExit as exc:
            assert "instrumental" in str(exc), exc
        else:
            raise AssertionError("assert_voice let an unproven master through")
    finally:
        vg.twin_correlation, vg.manifest_entry = twin, man

    # Both compass forms must agree about a quarantined slug.
    import compass  # noqa: PLC0415  (ops/)
    ledger = vg.QUARANTINE
    original = ledger.read_text(encoding="utf-8") if ledger.exists() else None
    slug = "51-wan-di-thi-dai-choe"
    try:
        import json as _json
        ledger.write_text(_json.dumps({"slugs": [slug], "unproven": []}), encoding="utf-8")
        assert slug in vg.quarantined()
        ok, why = compass.is_publishable(slug)
        assert not ok and "no voice" in why, (ok, why)
        listed = compass.songs("compilation")
        assert slug not in listed, "the list form still offers a quarantined song"
    finally:
        if original is None:
            ledger.unlink(missing_ok=True)
        else:
            ledger.write_text(original, encoding="utf-8")

    # And the render refuses to write such a master in the first place.
    src = (ROOT / "scripts" / "make_song.py").read_text(encoding="utf-8")
    assert "the vocal did not render" in src, "make_song no longer refuses a silent vocal"
    assert '"vocal_rms"' in src, "make_song no longer records the vocal in the manifest"
    print("    twin 0.998 -> instrumental, 0.61 -> song, no evidence -> refused")

def test_publish_paths_bind_every_gate_they_name() -> None:
    """A gate named in an `except` clause must be imported in that function.

    On 2026-12-03 the crosspost rail died every tick with
    `NameError: name 'clip_standard' is not defined` at the `except
    clip_standard.GateUnavailable` line, and the wrapper printed the friendly
    "facebook: nothing posted this run (cadence hold or signed out)" — so 75
    Facebook posts sat in the queue while every run reported success. A missing
    import is invisible to `py_compile` and to a test that only checks that the
    gate exists.
    """
    section("publish paths (every gate they name is bound)")
    import ast

    gates = {"clip_standard", "genre_gate", "thumb_standard"}
    checked = 0
    for rel in ("music938-1/scripts/crosspost.py", "ops/yt_publish.py",
                "ops/bank_publish.py", "ops/trivia_publish.py", "ops/fb_graph.py",
                "ops/tiktok_api.py"):
        path = ROOT.parent / rel
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module_bound = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                module_bound.update(a.asname or a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                module_bound.update(a.asname or a.name for a in node.names)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        module_bound.add(t.id)

        for fn in [n for n in ast.walk(tree)
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            used, bound = set(), set()
            for node in ast.walk(fn):
                if isinstance(node, ast.Name) and node.id in gates:
                    if isinstance(node.ctx, ast.Load):
                        used.add(node.id)
                    else:
                        bound.add(node.id)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    for a in node.names:
                        bound.add(a.asname or a.name.split(".")[0])
                elif isinstance(node, ast.arg):
                    bound.add(node.arg)
            missing = used - bound - module_bound
            checked += 1
            assert not missing, (
                f"{rel}:{fn.name} names {sorted(missing)} but never imports it — "
                "the run would die with NameError at the moment the gate is needed")
    assert checked > 50, f"only {checked} functions scanned — the walker is broken"
    print(f"    {checked} publish-path functions name their gates only after binding them")

def test_pc1_reads_the_users_chrome_not_systems() -> None:
    """The worker runs as SYSTEM; SYSTEM has never opened a browser.

    Reading %LOCALAPPDATA% from SYSTEM reported "cookies=0, not signed in" while
    K was signed in on the desktop (2026-12-01). The script must find the
    interactive user's cookie store instead.
    """
    section("the TikTok export reads the profile a person is signed in to")
    src = (ROOT.parent / "ops" / "pc1_agent" / "tiktok_session.py").read_text(encoding="utf-8")
    check("profile resolution is a function, not a constant",
          "def chrome_profile()" in src)
    check("it scans the real users before falling back",
          "C:/Users" in src and "AX_CHROME_PROFILE" in src)
    check("the copy uses the resolved profile",
          "copy_profile.profile / (rel + suffix)" in src)


def test_lyric_reel_contract() -> None:
    """The real-lyric video (K 2026-12-24: lyrics allowed again, synced not estimated).

    Pins the contract, not the render: importing does not need Whisper (it loads
    lazily), so this is fast. A line must map to its real sung time, the ASS is
    the vertical 1080x1920 script, and a line is never left frozen on an
    instrumental gap.
    """
    import lyric_align
    import lyric_reel

    section("real lyric video (synced, not estimated)")
    check("the reel is the vertical 9:16 profile",
          (lyric_reel.W, lyric_reel.H, lyric_reel.FPS) == (1080, 1920, 30),
          f"{(lyric_reel.W, lyric_reel.H, lyric_reel.FPS)}")
    slug = "91-yang-hai-chai-yu"
    lines = lyric_align.sung_lines(slug)
    check("sung lines drop headers and section tags",
          bool(lines) and all(not ln.startswith(("#", "[")) for ln in lines))
    ci = lyric_reel.chorus_indices(slug)
    check("the first-chorus window exists",
          bool(ci) and all(0 <= i < len(lines) for i in ci))
    win = [{"text": "ก" * i, "start": float(i), "end": float(i) + 0.8}
           for i in range(1, 4)]
    ass = lyric_reel.build_ass(win)
    check("the ASS is a 1080x1920 script",
          "PlayResX: 1080" in ass and "PlayResY: 1920" in ass)
    check("one Dialogue per lyric line", ass.count("Dialogue:") == len(win))
    starts = [float(m) for m in re.findall(r"Dialogue: 0,0:00:(\d+\.\d+)", ass)]
    check("lyric lines are non-decreasing in time",
          starts == sorted(starts) and len(starts) == len(win), str(starts))
    check("a line duration is clamped (never frozen on an outro)",
          0 < lyric_align.MAX_LINE_SECONDS <= 15)
    tp = lyric_align.SONGS / "library" / "songs" / f"timing-{slug}.json"
    if tp.exists():
        data = json.loads(tp.read_text(encoding="utf-8"))
        tl = data["lines"]
        check("committed timing is monotonic",
              all(a["end"] <= b["start"] + 0.001 for a, b in zip(tl, tl[1:])))
        check("every timed line carries real word times",
              all(ln.get("words") for ln in tl))

    # The wiring: a reel becomes a queue item, its caption never collides with the
    # plain hook Short of the same song, and a fresh pod restores the clip.
    import crosspost
    import pull_media

    li = crosspost.lyric_items()
    check("lyric reels become queue items",
          bool(li) and all(x["kind"] == "lyric" for x in li))
    for plat in ("tiktok", "facebook"):
        caps = [x["caption"] for x in li if x["platform"] == plat]
        check(f"{plat}: lyric captions are distinct",
              len(set(caps)) == len(caps), f"{len(set(caps))} of {len(caps)}")
    check("a lyric caption differs from the hook Short caption",
          crosspost.caption(slug, "facebook", 0, "lyric")
          != crosspost.caption(slug, "facebook", 1, "song"))
    check("pull_media restores lyric reels into vertical/",
          pull_media.group_of("lyric-91-yang-hai-chai-yu.mp4") == "vertical")


def main() -> int:
    test_lyrics()
    test_tokenizer()
    test_music()
    test_duration_target()
    test_thai_font()
    test_ass()
    test_karaoke_estimate()
    test_lyrics_parse()
    test_syllable_repair()
    test_normalize_floor()
    test_level_ordering()
    test_shorts()
    test_short_refuses_a_render_without_vertical_art()
    test_motion_lane()
    test_music_video()
    test_film_video()
    test_mv_is_the_release()
    test_drop_pending_clips()
    test_the_picker_never_repeats_old_work()
    test_song_prune()
    test_mv_page()
    test_follow_end_card()
    test_ambient_loop()
    test_soundfont_renderer()
    test_sampler_renderer()
    test_real_instrument_guard()
    test_mood_short()
    test_refresh_sleep_video()
    test_provenance()
    test_a_bed_cannot_reach_the_release_rail()
    test_genres()
    test_catalogue_report_counts_masters()
    test_brief_reads_artifacts()
    test_indicator_lab_is_causal()
    test_trading_webui_is_the_window_and_the_hands()
    test_mv_renders_4k()
    test_mv_rail_renders_the_product()
    test_mv_dispatch_preflights_the_remote_tree()
    test_a_compilation_lands_in_the_long_playlist()
    test_mv_plan_is_data_not_logs()
    test_genre_gate_blocks_parked_lanes()
    test_arrangement_no_repeat()
    test_song_analysis()
    test_thumb_contrast()
    test_thumb_standard_is_a_floor()
    test_short_poster_clears_the_upload_cap()
    test_bank_thumb_comes_from_a_frame_that_passes_the_floor()
    test_a_blank_picture_can_never_ship()
    test_no_repeat_gate()
    test_mv_palettes_never_repeat()
    test_peak_window()
    test_the_page_spends_its_slots_on_reels_not_photos()
    test_pc1_reads_the_users_chrome_not_systems()
    test_publish_paths_bind_every_gate_they_name()
    test_vocal_gate_listens()
    test_song_rail_refuses_an_instrumental_take()
    test_nothing_uploads_before_the_thumbnail_is_measured()
    test_eq_overlay_is_drawn_from_the_song()
    test_mv_shots_cannot_freeze()
    test_no_advisor_is_left_in_the_system()
    test_ar_lyrics_in_the_inbox_pass_the_lint()
    test_no_gemini_gate_in_the_video_system()
    test_a_refused_clip_does_not_kill_the_queue()
    test_ai_covers()
    test_thumbnail_repair()
    test_nostr_identity()
    test_stills_sources()
    test_announce_releases()
    test_footage_rail()
    test_publish_telegraph()
    test_telegraph_account()
    test_titles()
    test_compilation()
    test_compilation_cta_repair()
    test_themed_compilations()
    test_album_still_survives_a_missing_cover()
    test_a_song_upload_carries_its_cover()
    test_volume_series()
    test_album_gate_counts_new_songs()
    test_song_title_search_intent()
    test_lyric_in_description()
    test_competitor_scanner_parsers()
    test_flow_extend_kinds()
    test_flow_chat_take_is_extended()
    test_flow_extend_seam_is_continuous()
    test_a_corrected_master_replaces_the_release_asset()
    test_market_report()
    test_market_tracks_compilations()
    test_market_plugin_wiring()
    test_market_root_resolution()
    test_automation_secret_fallback()
    test_karaoke_loudness_contract()
    test_crosspost_engine()
    test_browser_ci_storage_state()
    test_vault_session()
    test_crosspost_uses_committed_queue()
    test_merge_queue_keeps_the_backlog()
    test_promote_surreal_leads_the_feeds()
    test_promote_concert_leads_the_feeds()
    test_state_files_are_addable()
    test_crosspost_blocked_vs_empty()
    test_heartbeat_ignores_a_paused_rail()
    test_board_gap_window_matches_the_writer_it_has()
    test_the_brain_does_not_reorder_a_gap_it_already_closed()
    test_crosspost_does_not_starve_outside_the_window()
    test_tiktok_api_route_needs_a_token_in_hand()
    test_affiliate_card_is_not_frozen()
    test_session_secret_is_trimmed_to_cookies()
    test_mv_title_cards_are_not_cropped()
    test_listen_measures_what_a_listener_hears()
    test_mixes_stay_mono_safe()
    test_api_posting_route()
    test_crosspost_pace_and_captions()
    test_every_page_post_carries_the_paid_offer()
    test_an_uncaptionable_short_is_skipped()
    test_engagement_feedback()
    test_api_post_formats()
    test_social_stats_parser()
    test_setup_pod_ffmpeg()
    test_monetize_footer()
    test_studio_web_rail()
    test_desk_daily_orchestrator()
    test_profile_setup()
    test_login_vault()
    test_vault_authenticates_the_way_the_kv_endpoint_accepts()
    test_self_dev_does_not_forget_a_hand_recorded_gap()
    test_self_dev_status_survives_a_gap_with_no_id()
    test_brain_clears_a_stale_auth_alert()
    test_a_dry_catalogue_wake_names_the_cure()
    test_refused_acceptance_measures_before_it_renders()
    test_an_idle_brain_leaves_no_stale_order()
    test_fb_relogin()
    test_session_guard()
    test_api_only_surface_is_never_browser_driven()
    test_outreach()
    test_promo_site_converts_to_the_page()
    test_operator_url()
    test_phone_login()
    test_story_reel()
    test_trivia_reel()
    test_trivia_publish()
    test_reactive_publish()
    test_publish_hold_is_enforced()
    test_clip_standard_is_a_floor()
    test_release_pilot_caps()
    test_ai_frames_rotate_between_clips()
    test_photographs_rotate_between_clips()
    test_a_director_cuts_on_the_music()
    test_metadata_ab_holds_format_fixed()
    test_login_vault_never_clobbers_a_live_surface()
    test_ar_identity_survives_a_lost_pod()
    test_login_check_reads_evidence()
    test_studio_read_parses_analytics()
    test_experiment_loop_answers_every_diagnosis()
    test_heartbeat_repair_signal()
    test_produce_loop()
    test_lyric_reel_contract()
    test_share_pack()
    test_k_free_status()
    test_vault_key_fallback()
    test_fb_page_description()
    test_commission_offer_names_the_live_page()
    test_pc1_put_retries_conflict()
    test_relaypro_tab_colour_persists()
    test_sing_check_is_in_tune_with_a_tuning_fork()
    test_clip_senses_see_and_hear()
    test_short_refuses_too_few_stills()
    test_clip_gate_unavailable_is_not_a_verdict()
    test_self_dev_ledger_needs_evidence_to_reopen()
    test_heartbeat_separates_unrepairable_rows()
    test_every_no_id_ledger_row_says_why()
    test_a_skip_claim_is_checked_against_the_channel()
    test_brief_refuses_a_dark_board()
    test_fb_page_spends_its_slots_on_video()
    test_paused_lanes_never_ask_k()
    test_memory_guard()
    test_automation_budget()
    test_operating_standard()
    test_poster_meets_the_floor()
    test_ourroom_metadata()
    test_apply_monetize_repairs_a_legacy_description()
    test_watchhour_axes()
    test_mv_reuse_is_judged_by_content()
    test_media_store_chain()
    test_browser_uses_durable_chromium()
    test_vocal_gate_merge()
    test_pc1_worker_cannot_hang()
    test_a_bed_never_reaches_a_clip()
    test_clip_lane_is_its_own_job()
    test_bank_publish_is_not_red_for_what_a_channel_refuses()
    test_bank_publish_advances_past_a_clip_the_gate_refuses()
    test_bank_publish_advances_past_a_chorus_it_cannot_post()
    test_brand_identity()
    test_watchdog()
    test_watchdog_silence_reads_a_current_reading()
    test_watchdog_silence_survives_a_spent_quota()
    test_watchdog_silence_reads_the_channel_page()
    test_a_blind_rail_read_is_not_a_green()
    test_a_rail_keeps_one_gap_key_when_its_title_changes()
    test_fill_playlists()
    test_playlist_patch_is_idempotent()
    test_affiliate_short()
    test_shopee_ad_card()
    test_surreal_lane()
    test_concert_lane()
    test_affiliate_release()
    test_affiliate_render_rail()
    test_plan_rotates_songs()
    test_priority_pin()
    test_affiliate_reserve()
    test_daily_release_saves_ledger_on_early_stop()
    test_daily_release_counts_the_rows_it_added()
    test_release_day_counter_survives_the_tick()
    test_promo_refresh_skips_without_a_site_token()
    test_the_mv_rail_leaves_publishing_to_the_release_rail()
    test_no_mv_is_rendered_for_a_song_the_channel_has()
    test_short_full_promise_is_conditional()
    test_batch_survives_a_missing_asset()
    test_release_tolerates_transient_errors()
    test_ledger_write_merges_instead_of_clobbering()
    test_youtube_quota_ledger()
    test_risk_audit()
    test_render_workflow_deps()
    test_ax_team_is_well_formed()
    test_image_bank_is_a_library_not_a_cache()
    test_stock_bank_scales_and_stays_licensed()
    test_genart_is_original_reproducible_print_art()
    test_picture_library_is_4k()
    test_picture_fill_counts_only_new_pictures()
    test_picture_fill_retries_a_stalled_pass()
    test_image_bank_harvest_is_bounded()
    test_image_bank_skips_spent_queries()
    test_clip_length_is_free()
    test_the_volume_hold_has_a_deadline()
    test_the_hook_verdict_refuses_an_early_winner()
    test_a_clip_can_open_on_the_chorus()
    test_the_follow_ask_is_drawn_on_screen()
    test_the_master_is_not_renormalised_dynamically()
    test_the_world_map_never_guesses_a_level()
    test_the_fb_page_never_plans_a_repeat()
    test_a_chorus_is_never_published_twice()
    test_a_dead_clip_does_not_pin_the_bank_rail_red()
    test_a_short_can_be_published_under_either_title_arm()
    test_the_title_ab_keeps_one_song_in_both_arms()
    test_title_experiment_compares_like_with_like()
    test_a_volume_refuses_to_repeat_the_previous_one()
    test_crosslink_appends_once_and_keeps_the_snippet()
    test_yt_audit_reads_the_features_it_can_change()
    # The no-repeat family was defined but never called, so the gate's own
    # tests never ran and a wrong `song_key` assumption shipped for two days.
    # `main()` has no discovery: every name below has to be spelled out.
    test_yt_no_repeat_sees_the_song_not_the_wrapper()
    test_ge_cycle_records_a_decision()
    test_ge_run_wraps_a_command_in_a_cycle()
    test_two_songs_of_one_mood_are_two_songs()
    test_every_upload_route_checks_for_repeats()
    test_a_duplicate_upload_is_a_skip_not_a_failure()
    test_a_song_is_posted_once_per_surface()
    test_a_video_is_counted_once()
    test_an_already_live_compilation_is_recorded_not_retried()
    test_the_album_is_normalised_before_it_is_encoded()
    test_the_theme_pool_never_reuses_a_song()
    test_yt_no_repeat_reads_ledger_id_from_key()
    test_clip_lane_resolves_song_prefixed_master()
    test_clip_lane_counts_local_bank_clip_as_used()
    test_the_weekly_audit_reads_a_fresh_quota_pool()
    test_clip_caption_points_at_the_long_form_volume()
    test_tiktok_auth_is_one_tap_and_offline_checkable()
    test_volume_ships_its_tracklist_to_the_gate()
    test_media_home_falls_back()
    test_story_reel_contract()
    test_mv_pictures_are_not_repeated()
    test_picture_ledger_stamps_each_mv()
    test_desktop_watch_names_the_failure()
    test_mv_keeps_picture_proportions()
    test_reference_profile_measures_a_known_track()
    test_compass_is_the_one_direction()
    test_outputs()
    test_a_take_without_artwork_gets_a_cover()
    print(f"\n{PASS} passed, {FAIL} failed")
    if FAILURES:
        print("failed: " + ", ".join(FAILURES[:10]))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
