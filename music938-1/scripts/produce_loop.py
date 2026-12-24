#!/usr/bin/env python3
"""Produce new songs continuously as raw material for other AIs to make clips.

K (2026-11-07): "งานเพลงต้องสร้างต่อเนื่องไว้เป็นวัตถุดิบให้ ai เอาไปสร้างคลิปด้วย
แล้วล่ะ" — keep producing songs as material for other AIs to build clips from.

The bottleneck is not taste, it is the login. Flow Music renders a real vocal but
has no API, burns ~2-3 free credits a day, and its browser session dies. So this
job runs in two lanes:

  * **keyless lane (the one that never stops).** Duck.ai drafts the lyric (no
    login), `flow_song.py --offline` synthesises the master with ffmpeg, and the
    cover is drawn with PIL. No credential, no quota — it can run every hour, all
    night, on a pod with nothing configured. These are instrumentals/synth
    masters, which is exactly what a clip wants as a bed.
  * **quality lane (opportunistic).** When the Flow Music session is alive, a
    song from the front of the queue is upgraded to a real vocal render. It is
    never *required*: if Flow is down, the keyless master already exists.

One run produces at most `--count` songs (default 1, so an hourly cron cannot
flood), appends them to the share pack, and — with `--push` — uploads the media
to the public `media-938` release and commits the refreshed catalog, so any AI
can fetch the new songs without a login.

    python3 scripts/produce_loop.py --count 1              # one keyless song
    python3 scripts/produce_loop.py --count 3 --push       # + publish to the release
    python3 scripts/produce_loop.py --flow                 # also try a Flow render
    python3 scripts/produce_loop.py --plan                 # what it would make next
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# ffmpeg is not in the image; setup-pod.sh installs a static build under
# /workspace/ax-tools/bin (survives a recycle) but it is not on PATH by default.
_BIN = "/workspace/ax-tools/bin"
if Path(_BIN, "ffmpeg").exists() and _BIN not in os.environ.get("PATH", ""):
    os.environ["PATH"] = _BIN + os.pathsep + os.environ.get("PATH", "")

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT / "scripts"))

import ai_lyrics as A  # noqa: E402
import genres as G  # noqa: E402

QUEUE = ROOT / "work" / "produce-queue.json"

# A theme pool, one row per (genre, angle, title seed). The advisor panel
# (2026-11-07) named this "theme-pool + seed rotator": a small curated list keeps
# the catalogue coherent, and the queue rotates through it instead of asking a
# model for a fresh idea each run (which drifts and duplicates). K, 2026-11-13
# parked lukthung/morlam and set the focus to pop / dance / rock, so those three
# lead the pool and the morlam row is gone.
THEMES = [
    ("pop", "รักในวันที่ธรรมดา", "วันธรรมดาที่พิเศษ", "warm", "wan-tham-mada-thi-phi-set"),
    ("pop", "รักที่เต้นได้ในวันธรรมดา", "หัวใจเต้นตามจังหวะ", "hopeful", "huachai-ten-tam-jang-wa"),
    ("rock", "สู้ต่อแม้ไม่มีใครเชื่อ", "ไฟที่ยังไม่ดับ", "epic", "fai-thi-yang-mai-dap"),
    ("rock", "ลุกขึ้นยืนอีกครั้ง", "ไม่ยอมแพ้ใครอีก", "epic", "mai-yom-phae-khrai-ik"),
    ("rap", "ปลุกใจก่อนออกไปสู้", "ลุกขึ้นแล้วไป", "epic", "luk-khuen-laeo-pai"),
    ("rap", "ปล่อยใจไปกับจังหวะ", "คืนนี้ไม่ต้องคิดอะไร", "hopeful", "khuen-ni-mai-tong-khit-arai"),
    ("hiphop", "ปาร์ตี้คืนนี้ไม่หยุด", "คืนนี้มันส์สุด", "hopeful", "party-khuen-ni-mai-yut"),
    ("hiphop", "ลุยไม่หยุด", "จัดเต็มทุกบาร์", "epic", "luai-mai-yut"),
    ("alternative", "วันดีที่ได้เจอ", "ใจดีมีสไตล์", "warm", "wan-di-thi-dai-choe"),
    ("pop", "ความฝันวัยหนุ่มสาว", "แสงสีที่ยังตามหา", "hopeful", "saeng-si-thi-yang-tam-ha"),
    ("hiphop", "แก๊งค์เราไม่ทิ้งกัน", "เพื่อนกันตลอด", "hopeful", "kaeng-rao-mai-thing-kan"),
    ("alternative", "ฝันใหญ่ในเมืองใหญ่", "จากศูนย์สู่ร้อย", "mystic", "fan-yai-nai-mueang-yai"),
    ("alternative", "หนีเมืองไปทะเล", "ลมทะเลกับใจเรา", "calm", "ni-mueang-pai-thale"),
    ("rap", "แดนซ์ทั้งคืน", "ยกมือขึ้น", "hopeful", "dance-thang-khuen"),
    # 2026-12-16: the first pool (14 x 5) is exhausted. Extend it with the same
    # five active genres, not a parked one, so the produce lane keeps making
    # material without repeating a title.
    ("pop", "ยังรักเธอเหมือนเดิม", "ใจยังจำ", "warm", "yang-rak-thoe-muean-doem"),
    ("rock", "ตะโกนใส่ฟ้า", "เสียงที่ไม่มีใครได้ยิน", "epic", "takon-sai-fa"),
    ("rap", "เมืองไม่เคยหลับ", "ชีวิตเลือกเอง", "epic", "mueang-mai-khoei-lap"),
    ("hiphop", "เงินเดือนหมดแต่ฝันยังอยู่", "ลุยจนเช้า", "hopeful", "ngoen-duean-mot-tae-fan-yang-yu"),
    ("alternative", "แสงไฟในห้องเช่า", "ความเหงาในเมืองใหญ่", "mystic", "saeng-fai-nai-hong-chao"),
    ("pop", "กลับบ้านในคืนฝน", "ทางเดิมที่คุ้นเคย", "calm", "klap-ban-nai-khuen-fon"),
    # 2026-12-23: hiphop still had two arrangement slots free (8 arranged, 6 used)
    # while every other active genre was at its cap. Two themes fill them without
    # spilling into another genre's sound; after these the pool is at its planned
    # size and needs new arrangements, not more titles.
    ("hiphop", "ลุกขึ้นสู้ในวันที่แย่", "ไม่ยอมจำนน", "epic", "mai-yom-chamnon"),
    ("hiphop", "ใจยังไหวในเมืองใหญ่", "ยังหายใจอยู่", "hopeful", "yang-hai-chai-yu"),
]

# Each theme yields several songs before the pool runs dry. The variant is a
# distinct angle on the same theme, not a repeat: 20 themes x 5 variants = 100
# songs, which is months at one per 4h, and the slug stays readable because the
# variant only touches the title.
VARIANTS = [
    ("", "variation 0"),
    ("อีกครั้ง", "variation 1"),
    ("ในฝัน", "variation 2"),
    ("ยามเช้า", "variation 3"),
    ("ยามค่ำ", "variation 4"),
]

MOOD_KEY = {"sad": "Am", "calm": "C", "warm": "G", "hopeful": "D",
            "mystic": "Em", "epic": "Am"}
MOOD_TEMPO = {"sad": "68", "calm": "72", "warm": "78", "hopeful": "96",
              "mystic": "84", "epic": "124"}


def existing_slugs() -> set[str]:
    return {f.stem for f in (ROOT / "lyrics").glob("*.txt")}


def next_number() -> int:
    nums = []
    for s in existing_slugs():
        m = re.match(r"(\d+)-", s)
        if m:
            nums.append(int(m.group(1)))
    return (max(nums) + 1) if nums else 1


def load_queue() -> dict:
    if QUEUE.exists():
        return json.loads(QUEUE.read_text(encoding="utf-8"))
    return {"made": 0, "log": []}


def save_queue(q: dict) -> None:
    QUEUE.parent.mkdir(parents=True, exist_ok=True)
    QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=2), encoding="utf-8")


MAX_DRAFT_ATTEMPTS = 3


def lyric_titles() -> set[str]:
    """Titles of every song that actually exists, read from the lyric files.

    The log alone is not the catalogue. Measured 2026-11-20: the queue log named
    29 titles while `lyrics/` held 47, so 23 songs that had already been written
    were invisible to the picker and their themes were chosen again — `วันธรรมดา
    ที่พิเศษ` shipped 5 times and `ลุกขึ้นแล้วไป` 4 times. Reading the files makes
    the picker's view of "already done" match the songs on disk.
    """
    titles: set[str] = set()
    for f in (ROOT / "lyrics").glob("*.txt"):
        try:
            head = f.read_text(encoding="utf-8").splitlines()[:10]
        except OSError:
            continue
        for line in head:
            if line.startswith("# TITLE:"):
                titles.add(line.split(":", 1)[1].strip())
                break
    return titles


def attempted_titles(q: dict) -> set[str]:
    """Titles the picker must skip: the ones already made, and the ones that have
    failed to draft too many times.

    A `no-draft` record used to carry only the slug, so the picker — which keys
    off `title` — never saw the attempt and re-picked the same theme on every
    run. Measured 2026-11-15: `30-khuen-thi-yang-mai-lap-v30` was attempted 8
    times in a row with no song produced, and the loop never reached the other
    ~60 themes. But a single failure is often transient (a pollinations 400, a
    draft that one retry fixes — origin's log shows `32-...-v32` failing once
    then succeeding), so a theme is retried up to `MAX_DRAFT_ATTEMPTS` times
    before it is set aside: transient failures recover, a persistent one cannot
    wedge the loop.

    The log is a partial record, so the caller that picks a theme uses
    `taken_titles`, which adds the songs that already exist on disk. This function
    stays about the log alone so a single transient failure is still retried.

    A `no-lyric` record is not a failed attempt: it means AR has not written that
    theme's lyric yet, so the theme is waiting on an input, not on a retry.
    Counting it burned one theme per run, so the rail asked for a *different*
    lyric every tick and the one AR wrote could never be the one it wanted
    (measured 2026-12-20: eight consecutive `no-lyric` runs, eight different
    themes, no song produced, and the release rail dry behind them).
    """
    made: set[str] = set()
    fails: dict[str, int] = {}
    for rec in q.get("log", []):
        title = rec.get("title")
        if not title:
            continue
        if rec.get("result") == "lyric":
            made.add(title)
        elif rec.get("result") == "no-lyric":
            continue
        else:
            fails[title] = fails.get(title, 0) + 1
    return made | {t for t, n in fails.items() if n >= MAX_DRAFT_ATTEMPTS}


def _song_key(title: str) -> str:
    """The base title, with no version/ท่อน/hashtag wrapper (see ops/yt_no_repeat).

    Matching the pool on the exact string is what shipped "วันดีที่ได้เจอ" five
    times: every take carried a new suffix, so `full in used` never fired.
    """
    try:
        sys.path.insert(0, str(ROOT.parent / "ops"))
        import yt_no_repeat
        return yt_no_repeat.song_key(title)
    except Exception:
        return title.strip().lower()


def taken_titles(q: dict) -> set[str]:
    """Every title the picker must not choose: the log's record plus the songs on
    disk.

    Measured 2026-11-20: the log named 29 titles while `lyrics/` held 47, so 23
    finished songs were invisible and their themes were chosen again —
    `วันธรรมดาที่พิเศษ` shipped 5 times, `ลุกขึ้นแล้วไป` 4 times. K: "ก็ไปวนเอาของ
    เก่ามาทำ". A song that exists is done, whether or not this queue made it.
    """
    return attempted_titles(q) | lyric_titles()


def pick_theme(used: set[str], counts: dict[str, int] | None = None,
               only: str | None = None) -> tuple[str, str, str, str, str, str] | None:
    """The first (theme, variant) not yet attempted, inside a genre's plan.

    `used` holds the titles already in the log. A theme with no variant left is
    skipped rather than repeated, so the pool never runs dry at 12 songs.

    A genre is capped at its `planned` song count. Without the cap the pool
    produced the first genre to its last variant before touching the second, so a
    long run filled `pop` past its plan while `edm` stayed at zero — and, worse,
    an over-full genre runs out of arrangements (`channel/arrangements.json` holds
    one per planned song), so `arrangement.assign` spilled the extra songs into
    another genre's pool and the songs shipped with the wrong sound (measured
    2026-11-14: 11 pop songs, 8 pop arrangements).
    """
    counts = counts if counts is not None else G.counts()
    used_keys = {_song_key(t) for t in used}
    for genre, angle, title, mood, slug_word in THEMES:
        if only and slug_word != only:
            continue
        cap = G.by_id().get(genre, {}).get("planned")
        if cap is not None and counts.get(genre, 0) >= cap:
            continue
        # The pool glues the variant onto the title with no separator
        # ("วันดีที่ได้เจอ" + "ยามค่ำ"), so an exact key compare misses it. If any
        # existing song's key overlaps this base, the whole theme is spent.
        base = _song_key(title)
        if any(base in uk or uk in base for uk in used_keys if uk):
            continue
        for suffix, label in VARIANTS:
            full = f"{title}{suffix}"
            # The song, not the label: a new take of a song that already exists
            # is the repeat K rejected, so the base title decides.
            if full in used or _song_key(full) in used_keys:
                continue
            return genre, angle, full, mood, slug_word, suffix
    return None


def make_one(theme: tuple[str, str, str, str, str, str], *, flow: bool) -> dict:
    genre, angle, title, mood, slug_word, suffix = theme
    n = next_number()
    slug = f"{n:02d}-{slug_word or _slugify(title)}"
    if suffix:  # keep the slug unique without romanising the Thai variant
        slug += f"-v{n:02d}"
    meta = {"TITLE": title, "SUBTITLE": f"เพลงที่ {n} · {G.by_id().get(genre, {}).get('name_th', genre)}",
            "GENRE": genre, "MOOD": mood, "TEMPO": MOOD_TEMPO.get(mood, "80"),
            "KEY": MOOD_KEY.get(mood, "C"), "VOICE": "female"}

    print(f"[{slug}] {title} ({genre}/{mood}) — reading AR's lyric…", flush=True)
    # AR writes the lyric (K, 2026-11-27: advisors out). The file is keyed by the
    # theme's slug word so the rail knows which words belong to which song, and
    # the same lint that used to judge a model's draft still judges AR's text.
    inbox = ROOT / "lyrics" / "inbox" / f"{slug_word or _slugify(title)}.txt"
    if not inbox.exists():
        print(f"  no lyric at {inbox.relative_to(ROOT)} — AR has to write it",
              flush=True)
        return {"slug": slug, "title": title, "genre": genre, "mood": mood,
                "result": "no-lyric", "needs": str(inbox.relative_to(ROOT))}
    secs, problems = A.load_ar(inbox)
    if not secs or problems:
        print(f"  lyric rejected by the lint: {problems[:3]}", flush=True)
        return {"slug": slug, "title": title, "genre": genre, "mood": mood,
                "result": "no-lyric", "problems": problems[:3]}
    (ROOT / "lyrics" / f"{slug}.txt").write_text(A.render_file(meta, secs), encoding="utf-8")
    print(f"  lyric written: lyrics/{slug}.txt ({sum(len(l) for _, l in secs)} lines)", flush=True)

    # Cover art is PIL, no login.
    subprocess.run([sys.executable, str(ROOT / "scripts" / "covers.py"),
                    "--only", slug], cwd=ROOT, capture_output=True, text=True)

    rec = {"slug": slug, "title": title, "genre": genre, "mood": mood,
           "result": "lyric", "flow": False, "audio": "none"}

    # A Flow render is a real sung take; the ffmpeg synth is a bed. Try Flow
    # first — the desktop is signed in nearly all the time — and keep the synth
    # only as the fallback, so a share pack never ships a bed as a song while the
    # real rail is available. K noticed a "song" that was a bed (2026-11-07):
    # the loop was synth-only, so nothing it published was ever a real song.
    if flow:
        r2 = subprocess.run([sys.executable, str(ROOT / "scripts" / "flow_song.py"),
                             slug, "--force"],
                            cwd=ROOT, capture_output=True, text=True, timeout=1800)
        rec["flow_rc"] = r2.returncode
        rec["flow"] = r2.returncode == 0
        if rec["flow"]:
            rec["audio"] = "flow"
        print(f"  flow render: rc={r2.returncode} "
              f"{(r2.stdout or r2.stderr or '').strip()[-160:]}", flush=True)

    if not rec["flow"]:
        # Keyless master, so the song still exists when Flow is down. It is a bed,
        # and it is labelled as one.
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "flow_song.py"),
                            slug, "--offline", "--force"],
                           cwd=ROOT, capture_output=True, text=True, timeout=900)
        rec["offline_rc"] = r.returncode
        rec["audio"] = "synth-bed" if r.returncode == 0 else "none"
        print(f"  keyless master: rc={r.returncode} "
              f"{(r.stdout or r.stderr or '').strip()[-120:]}", flush=True)

    # The masterer targets -14 LUFS, but both lanes arrive far under the floor
    # (-23.9 LUFS measured 2026-11-18) and nothing else in the rail remasters a
    # new song, so every one of them shipped below the clip floor K forbade.
    # `remaster_songs` is free and idempotent, so run it for either lane here.
    if rec.get("audio") in ("flow", "synth-bed"):
        rm = subprocess.run([sys.executable, str(REPO / "ops" / "remaster_songs.py"),
                             "--only", slug],
                            cwd=REPO, capture_output=True, text=True, timeout=900)
        rec["remaster_rc"] = rm.returncode
        print(f"  remaster: rc={rm.returncode} "
              f"{(rm.stdout or rm.stderr or '').strip()[-140:]}", flush=True)

    # The remaster above re-encodes at 48 kHz, which is the rate a Flow render
    # arrives at, so `provenance.is_bed` can no longer tell this bed from a song.
    # Record the truth here, where the lane knows it, or the MV lane renders a 4K
    # video for an instrumental and the release rail ships it as a song (the
    # 2026-11-07 bug; song-82 was caught by hand on 2026-12-20). A Flow take
    # clears the record so a re-render can ship.
    sys.path.insert(0, str(REPO / "ops"))
    import vocal_gate  # noqa: PLC0415 — ops/ is only on the path for this step
    if rec["audio"] == "synth-bed":
        vocal_gate.mark([slug], "the produce lane rendered it keyless (no vocal)")
        rec["quarantined"] = True
        print("  recorded as a bed: no lane may list it as a song", flush=True)
    elif rec["audio"] == "flow":
        vocal_gate.unmark([slug])
        rec["quarantined"] = False

    # flow_song --offline already writes `karaoke-<slug>.mp3` beside the master
    # (the synth bed has no vocal, so it *is* the instrumental). A Flow render has
    # a vocal, so its karaoke is a separate stem and must not be overwritten.
    rec["instrumental"] = (ROOT / "library" / "songs" / f"karaoke-{slug}.mp3").exists()
    return rec


def _slugify(title: str) -> str:
    """A romanised, filename-safe slug. Thai has no ASCII, so fall back to a hash
    when there is nothing to transliterate; a stable slug is what a save and a
    playlist key off, so it must not change between runs."""
    ascii_words = re.findall(r"[a-z0-9]+", title.lower())
    if ascii_words:
        return "-".join(ascii_words)[:40]
    import hashlib
    return "thai-" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]


def publish(pack_only: bool) -> int:
    """Refresh the share pack and (optionally) push the media to the release."""
    rc = subprocess.run([sys.executable, str(ROOT / "scripts" / "make_share_pack.py"),
                         "--no-songs", "--beds"], cwd=ROOT).returncode
    if pack_only:
        return rc
    pub = REPO / "music938-1" / "scripts" / "publish_media.py"
    r = subprocess.run([sys.executable, str(pub)], cwd=ROOT)
    return rc | r.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=1, help="songs to produce this run")
    ap.add_argument("--flow", dest="flow", action="store_true", default=True,
                    help="render a real vocal with Flow Music first (the default)")
    ap.add_argument("--no-flow", dest="flow", action="store_false",
                    help="synth bed only; use when the desktop is not signed in")
    ap.add_argument("--push", action="store_true",
                    help="publish the new media to the public media-938 release")
    ap.add_argument("--pack-only", action="store_true",
                    help="refresh the share pack but do not upload media")
    ap.add_argument("--plan", action="store_true", help="show the next themes, make nothing")
    ap.add_argument("--theme", help="only this theme slug_word (one specific song)")
    args = ap.parse_args()

    q = load_queue()
    used = taken_titles(q)
    if args.plan:
        # Advance the picker the way main() does, so N planned rows are N
        # *distinct* songs. The old form only excluded the base title of the
        # first i themes, so it printed the same theme six times.
        seen = set(used)
        sim = dict(G.counts())
        for _ in range(args.count):
            t = pick_theme(seen, counts=sim, only=args.theme)
            if not t:
                print("  (pool exhausted)")
                break
            print("  next:", t)
            seen.add(t[2])
            sim[t[0]] = sim.get(t[0], 0) + 1
        print(f"built so far: {len(existing_slugs())} lyrics, {q['made']} produced by this loop")
        return 0

    made = []
    no_audio = []
    for _ in range(max(1, args.count)):
        used = taken_titles(q)
        theme = pick_theme(used, only=args.theme)
        if not theme:
            print("theme pool exhausted — every planned genre is at its cap (or "
                  "all variants are used). A new THEMES entry alone is skipped by "
                  "the cap: add an arrangement in channel/arrangements.json and "
                  "raise that genre's `planned`.")
            break
        rec = make_one(theme, flow=args.flow)
        q["log"].append(rec)
        # The bed record must ride this file: the workflow commits the queue, not
        # work/instrumental-masters.json, so a record kept only there is lost.
        if "quarantined" in rec:
            beds = set(q.get("beds") or [])
            q["beds"] = sorted(beds | {rec["slug"]} if rec["quarantined"]
                               else beds - {rec["slug"]})
        if rec.get("result") == "lyric":
            q["made"] += 1
            made.append(rec)
            # A lyric with no audio is a script, not a song: no rail can publish
            # it. Keep it as raw material, but report it — otherwise a broken
            # render rides a green run (2026-11-18: the beds were pulled *after*
            # the produce step, so #42-43 shipped `audio: none` and nobody saw it).
            if rec.get("audio") in (None, "none"):
                no_audio.append(rec["slug"])
        save_queue(q)

    if made and (args.push or args.pack_only):
        publish(args.pack_only)

    print(json.dumps({"produced": [m["slug"] for m in made],
                      "no_audio": no_audio,
                      "total_made": q["made"]}, ensure_ascii=False))
    # The first CI run produced nothing (every drafter failed) and still exited 0,
    # so the workflow went green and no song appeared. A requested song that was
    # not produced is a failure the caller must see.
    if no_audio:
        return 2
    return 0 if made else 1


if __name__ == "__main__":
    raise SystemExit(main())
