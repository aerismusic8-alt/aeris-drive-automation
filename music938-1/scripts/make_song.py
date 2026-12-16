"""Build one song from a lyric file: melody, sung vocal, backing, master.

The vocal is synthesised syllable by syllable (Piper), pitch-shifted to each note
and stretched to the note's length (ffmpeg rubberband). Because every note is
placed by this script, the exact start/end of every syllable is known, which is
what the karaoke track later consumes.

Run:  python3 scripts/make_song.py 01-khon-di-khon-diao [--force]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import audio  # noqa: E402
import common  # noqa: E402
import music  # noqa: E402
import tts  # noqa: E402
from common import SR  # noqa: E402

SECTIONS = ("verse", "chorus", "bridge")

# Loudness target for the finished song. -14 LUFS is the streaming norm and sits
# above the -17 used for the narration pipeline, because a song is not competing
# with speech.
MONO_MIN_CORR = 0.2   # below this a mix thins out on a mono speaker
TARGET_LUFS = -14.0
# The karaoke backing sits this far under the song, so a singer's voice has room.
KARAOKE_OFFSET_DB = 3.0


# --- lyric parsing ---------------------------------------------------------

def parse_lyrics(path: Path) -> dict:
    """Parse a lyric file into metadata plus the section list, in written order.

    The file defines the real structure: `[verse]`, `[chorus]`, `[bridge]`,
    `[outro]` headings in the order they are sung. Nothing is shuffled, because
    a lyric is written to be sung in that order.
    """
    text = Path(path).read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    sections: list[dict] = []
    current: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^#\s*([A-Z_]+)\s*:\s*(.+)$", line)
        if m:
            meta[m.group(1).strip().lower()] = m.group(2).strip()
            continue
        m = re.match(r"^\[([\w\- ]+)\]$", line)
        if m:
            current = {"name": m.group(1).strip().lower(), "lines": []}
            sections.append(current)
            continue
        if current is None:
            current = {"name": "verse", "lines": []}
            sections.append(current)
        current["lines"].append(line)
    sections = [s for s in sections if s["lines"] or s["name"] in ("intro", "outro")]
    if not any(s["lines"] for s in sections):
        raise ValueError(f"{path} has no lyric lines")
    meta["sections"] = sections
    return meta


# --- pitch / stretch -------------------------------------------------------

def _tokenize(line: str) -> list[dict]:
    """Split a lyric line into singable tokens, keeping spaces.

    Spaces are carried as their own silent token so the sung syllable count and
    the karaoke token count are the same number. That one-to-one mapping is what
    lets the ASS karaoke tags line up with the vocal without a second alignment.

    Segmentation is validated against Piper (see tts.syllabify), and the Thai
    repeat mark `ๆ` is dropped because the voice has no phoneme for it and it
    carries no sound of its own.
    """
    out: list[dict] = []
    for chunk in line.split(" "):
        chunk = chunk.strip("ๆ").strip()
        if not chunk:
            continue
        for syl in tts.syllabify(chunk):
            if not syl.strip():
                continue
            out.append({"text": syl, "space": False})
        out.append({"text": " ", "space": True})
    if out and out[-1]["space"]:
        out.pop()
    return out


def _syllable_cache_dir() -> Path:
    d = common.WORK / "_pitch-cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def pitched(syllable: str, semitones: float, target_s: float) -> np.ndarray:
    """Pitch-shift and time-stretch one syllable, returning mono float samples.

    The pitch shift moves the note; the tempo change fits the note's length. Both
    are one rubberband call. The stretch is clamped, because past ~1.7x the voice
    turns robotic; any shortfall is filled with silence at the caller.
    """
    src = tts.synth_syllable(syllable)
    import wave
    with wave.open(str(src)) as wf:
        sr_in = wf.getframerate()
        natural = wf.getnframes() / sr_in
    ratio = 2.0 ** (semitones / 12.0)
    stretch = target_s / natural if natural > 0 else 1.0
    stretch = max(0.55, min(1.75, stretch))

    out = _syllable_cache_dir() / f"{tts.cache_key(syllable)}-{semitones:+06.1f}-{stretch:.3f}.wav"
    if not out.exists() or out.stat().st_size == 0:
        common.ffmpeg(["-i", str(src),
                       "-af", f"rubberband=pitch={ratio:.6f}:tempo={stretch:.6f}:formant=preserved",
                       "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(out)])
    with wave.open(str(out)) as wf:
        sr = wf.getframerate()
        x = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if sr != SR:  # paranoia; ffmpeg was asked for SR
        idx = np.linspace(0, len(x) - 1, int(len(x) * SR / sr))
        x = np.interp(idx, np.arange(len(x)), x).astype(np.float32)
    return x


# --- song assembly ---------------------------------------------------------

def build(lyric_path: Path, *, force: bool = False, seed: int | None = None) -> dict:
    # A machine that cannot sing must not render a song at all. Without this the
    # per-syllable failure below is swallowed and the master is written as the
    # backing alone — nine did, and six reached a compilation album.
    ok, why = tts.available()
    if not ok:
        raise SystemExit(f"{lyric_path.stem}: REFUSED before rendering — {why}")

    meta = parse_lyrics(lyric_path)
    slug = lyric_path.stem
    key = meta.get("key", "Am")
    mood = meta.get("mood", "calm").lower()
    if mood not in music.MOODS:
        mood = "calm"
    tempo = float(meta.get("tempo") or music.MOODS[mood]["tempo"])
    title = meta.get("title", slug)
    subtitle = meta.get("subtitle", "")
    voice = meta.get("voice", "female").lower()

    seed = seed if seed is not None else int(common.sha256_file(lyric_path)[:8], 16)
    rng = np.random.default_rng(seed & 0xFFFFFFFF)
    prng = __import__("random").Random(seed)

    root_midi, scale = music.parse_key(key)
    plan = meta["sections"]

    spb = 60.0 / tempo
    n_lines = sum(len(s["lines"]) for s in plan) or 1
    # One lyric line spans `line_beats`; pick the value that lands the song in the
    # 3.5-5 minute window for this lyric's length and tempo.
    line_beats = float(meta.get("line_beats") or _auto_line_beats(n_lines, spb))
    bars_per_line = line_beats / 4.0

    # Lay out every section on the time grid, in beats.
    sections = []
    t_beats = 0.0
    for sec in plan:
        nb = len(sec["lines"]) * line_beats if sec["lines"] else 16.0
        sections.append({"name": sec["name"], "start_beats": t_beats,
                         "beats": nb, "lines": sec["lines"]})
        t_beats += nb
    total = t_beats * spb + 2.0  # tail for the last release

    # One chord per bar over the whole song.
    total_bars = int(t_beats // 4) + 1
    chords = music.progression(root_midi, scale, music.MOODS[mood]["prog"], total_bars)

    # --- vocal + timing ---
    vocal = np.zeros(int((total + 1) * SR), dtype=np.float32)
    timing_lines = []
    prev_degree: int | None = None

    for sec in sections:
        for li, line in enumerate(sec["lines"]):
            tokens = _tokenize(line)
            if not tokens:
                continue
            line_start = (sec["start_beats"] + li * line_beats) * spb
            bar_index = int((sec["start_beats"] + li * line_beats) // 4)
            chord = chords[min(bar_index, len(chords) - 1)]
            notes, last_deg = music.melody_for_line(prng, root_midi, scale, chord,
                                                    len(tokens), line_beats, prev_degree)
            prev_degree = last_deg
            cursor = line_start
            tok_rows = []
            for (midi, beats), tok in zip(notes, tokens):
                note_dur = beats * spb
                tok_rms = 0.0
                if not tok["space"]:
                    semis = midi - 64.0  # 64 = E4, the voice's median F0
                    try:
                        clip = pitched(tok["text"], semis, note_dur * 0.92)
                    except Exception:
                        clip = np.zeros(0, dtype=np.float32)
                    if clip.size:
                        audio.add_at(vocal, clip, int(cursor * SR))
                        tok_rms = round(float(np.sqrt((clip.astype(np.float64) ** 2).mean())), 4)
                    else:
                        tok_rms = 0.0
                tok_rows.append({"text": tok["text"], "space": tok["space"],
                                 "start": round(cursor, 3), "end": round(cursor + note_dur, 3),
                                 "midi": midi, "rms": tok_rms})
                cursor += note_dur
            timing_lines.append({"section": sec["name"], "text": line,
                                 "start": round(line_start, 3),
                                 "end": round(cursor, 3), "tokens": tok_rows})

    # A silent vocal must never reach a master. Each syllable's synthesis is
    # wrapped in `except Exception` (a missing Piper model, a bad phoneme), so a
    # total failure used to be swallowed one note at a time and the song shipped
    # as an instrumental — nine masters did, and six of them went out inside a
    # compilation album before anyone heard it (K, 2026-12-03).
    sung = [t for ln in timing_lines for t in ln["tokens"] if not t["space"]]
    voiced = [t for t in sung if t["rms"] > 0.0]
    vocal_rms = float(np.sqrt((vocal.astype(np.float64) ** 2).mean()))
    if not sung:
        raise SystemExit(f"{slug}: the lyric produced no notes — nothing to sing")
    if vocal_rms < 1e-4 or len(voiced) < 0.5 * len(sung):
        raise SystemExit(
            f"{slug}: REFUSED — the vocal did not render "
            f"({len(voiced)}/{len(sung)} syllables voiced, rms {vocal_rms:.2e}).\n"
            "  A song without its voice is an instrumental, not a song. Fix the "
            "TTS (Piper voice/model present?) and render again.")

    # --- backing ---
    backing = _backing(sections, chords, spb, total, mood, rng)

    # --- mix ---
    n = max(len(vocal), len(backing))
    vocal = np.pad(vocal, (0, n - len(vocal)))
    backing = np.pad(backing, (0, n - len(backing)))
    # The vocal is sparse (one note per syllable) while the backing is
    # continuous, so normalise the vocal on its own loud parts: an overall RMS
    # target would under-power the notes that are actually there.
    vocal = audio.normalize(vocal, 0.30, floor=True)
    backing = audio.normalize(backing, 0.11)
    # The drum hits can push the backing over full scale; clamp before it is
    # written to 16-bit, or the instrumental clips on its own.
    bpeak = float(np.abs(backing).max())
    if bpeak > 0.95:
        backing = (backing * (0.95 / bpeak)).astype(np.float32)
    # Duck the backing under the voice so the lyric always sits on top.
    ducked = _duck(backing, vocal)
    mix = np.stack([ducked + 1.05 * vocal, ducked + 1.05 * vocal], axis=1).astype(np.float32)
    # The vocal peaks well above the backing, so the sum can exceed full scale
    # and clip when written to 16-bit, which distorts the voice and makes the
    # loudness meter read nonsense. Scale the whole mix down if it would clip;
    # the ratio is unchanged, and loudnorm sets the final level afterwards.
    peak = float(np.abs(mix).max())
    if peak > 0.95:
        mix = (mix * (0.95 / peak)).astype(np.float32)

    work = common.WORK / slug
    work.mkdir(parents=True, exist_ok=True)
    mix_wav = work / "mix.wav"
    audio.write_wav(mix_wav, mix, SR)

    # The instrumental is the same backing without the lead vocal, used by the
    # karaoke render and available as a bonus track.
    inst_wav = work / "instrumental.wav"
    audio.write_wav(inst_wav, np.stack([backing, backing], axis=1).astype(np.float32), SR)

    song_wav = common.LIBRARY / "songs" / f"song-{slug}.wav"
    song_mp3 = common.LIBRARY / "songs" / f"song-{slug}.mp3"
    song_wav.parent.mkdir(parents=True, exist_ok=True)
    # Two-pass loudnorm: measure, then apply linearly, so the level is exact.
    measured = _measure_loudnorm(mix_wav)
    _apply_loudnorm(mix_wav, song_wav, measured)

    # The karaoke is the same backing with the lead vocal removed. It is mastered
    # to its own target, a little under the song, because a singer adds the top
    # line: at full song level the backing would bury them. Measuring the
    # instrumental on its own (rather than reusing the song's gain) keeps a
    # standalone karaoke track at a normal listening level; the -3 LU offset
    # guarantees it stays under the song at every sung moment.
    kara_target = TARGET_LUFS - KARAOKE_OFFSET_DB
    kara_wav = common.LIBRARY / "songs" / f"karaoke-{slug}.wav"
    kara_mp3 = common.LIBRARY / "songs" / f"karaoke-{slug}.mp3"
    km = _measure_loudnorm(inst_wav, target=kara_target)
    _apply_loudnorm(inst_wav, kara_wav, km, target=kara_target)
    # 320 kbps, not 192: a 192k encode lowpasses at 16 kHz (measured on the whole
    # library, 2026-12-05 — energy above 16 kHz was digital silence), so every MV
    # and Short muxed from it was capped there. 320k keeps the band to ~20 kHz.
    # A phone speaker plays the mono sum. Measured on the library (2026-12-05),
    # 16 of 92 masters sat at -0.11..0.07 correlation and song-57 lost 3.4 dB in
    # mono; this path builds a dual-mono mix, so the guard is the tripwire for
    # any future widening stage rather than a check on today's output.
    corr = audio.mono_correlation(np.asarray(mix, dtype=np.float32))
    if corr < MONO_MIN_CORR:
        raise SystemExit(
            f"mix cancels in mono: L/R correlation {corr:.2f} (need >= "
            f"{MONO_MIN_CORR}). Narrow the stereo width before rendering {slug}.")
    print(f"  mono correlation {corr:.2f}")
    common.ffmpeg(["-i", str(song_wav), "-c:a", "libmp3lame", "-b:a", "320k", str(song_mp3)])
    common.ffmpeg(["-i", str(kara_wav), "-c:a", "libmp3lame", "-b:a", "320k", str(kara_mp3)])

    # Last line of defence: listen to the two files that were just written. The
    # karaoke is this same backing with the voice removed, so a master that
    # matches it has no voice in it, whatever the code above believes.
    sys.path.insert(0, str(common.ROOT / "ops"))
    import vocal_gate  # noqa: PLC0415

    twin = vocal_gate.twin_correlation(song_mp3)
    if twin is not None and twin > vocal_gate.LIMITS["twin_max"]:
        for leftover in (song_mp3, kara_mp3, song_wav, kara_wav):
            Path(leftover).unlink(missing_ok=True)
        raise SystemExit(
            f"{slug}: REFUSED — the written master is the karaoke "
            f"(correlation {twin:.3f}); it has no voice. Nothing was kept.")

    timing = {
        "slug": slug, "title": title, "subtitle": subtitle, "key": key, "mood": mood,
        "tempo": tempo, "voice": voice, "seed": seed,
        "duration": round(common.duration(song_mp3), 3),
        "lines": timing_lines,
    }
    common.write_json(work / "timing.json", timing)

    cover = None
    try:
        import covers
        cover = covers.make_cover(slug, title, subtitle, mood)
    except Exception as exc:  # a cover is nice-to-have, never a build blocker
        print(f"cover failed: {exc}", file=sys.stderr)

    entry = {
        "id": f"song-{slug}", "file": str(song_mp3.relative_to(common.ROOT)),
        "bytes": song_mp3.stat().st_size, "sha256": common.sha256_file(song_mp3),
        "duration_seconds": timing["duration"], "title": title, "key": key,
        "mood": mood, "tempo": tempo, "voice": voice,
        "integrated_lufs": common.integrated_lufs(song_mp3),
        "source": "offline-engine", "seed": seed,
        "vocal_rms": round(vocal_rms, 6),
        "syllables_sung": len(voiced), "syllables": len(sung),
        "karaoke_file": str(kara_mp3.relative_to(common.ROOT)),
        "cover_file": str(cover.relative_to(common.ROOT)) if cover else None,
    }
    _record(entry)
    return {"status": "CREATED", "entry": entry, "timing": str(work / "timing.json")}


def _auto_line_beats(n_lines: int, spb: float) -> float:
    """Pick beats-per-line so the song lasts 3.5-5 minutes.

    Consider whole-bar values and take the one whose total duration is closest to
    the middle of the window, so the harmony stays aligned to the grid.
    """
    target = 250.0
    best, best_err = 6.0, None
    # Multiples of two beats, so a line can also start on the half-bar. Candidates
    # that push the song past 5 minutes are rejected outright. The ceiling is 32,
    # not 16: a fast song (rock at 140 BPM) needs more beats per line than a slow
    # one to reach the same 3.5-minute floor, and a 16 cap left it stuck at 185 s.
    for beats in range(2, 34, 2):
        total = n_lines * beats * spb + 34.0  # + intro/outro
        if total > 298.0:
            continue
        err = abs(total - target)
        if best_err is None or err < best_err:
            best, best_err = float(beats), err
    return best


def _duck(backing: np.ndarray, vocal: np.ndarray, amount: float = 0.42) -> np.ndarray:
    """Side-chain style ducking with a smoothed vocal envelope."""
    win = int(0.05 * SR)
    env = np.abs(vocal)
    kernel = np.ones(win, dtype=np.float32) / win
    smooth = np.convolve(env, kernel, mode="same")
    peak = smooth.max() or 1.0
    gain = 1.0 - amount * np.clip(smooth / peak * 3.0, 0, 1)
    return (backing * gain).astype(np.float32)


def _backing(sections, chords, spb, total, mood, rng) -> np.ndarray:
    """The instrument bed: a real-instrument SoundFont render of the chords.

    K (2026-11-09): the additive ffmpeg synth that used to build this "sounds
    fake — stop using it, find a program that makes realistic sound." `soundfont`
    renders the song's own progression through fluidsynth, so every voice is a
    recording of a real instrument (piano, nylon guitar, harp, plucked bass, a
    real drum kit). The section levels stay here so an intro/outro still sits
    under the verse.
    """
    import soundfont  # noqa: PLC0415  (imported here so --help needs no sampler)

    feel = music.MOODS[mood]["feel"]
    bed = soundfont.render_backing(mood, chords, spb=spb, total=total + 1.0,
                                   feel=feel).astype(np.float32)
    n = len(bed)
    if not sections:
        return bed
    env = np.ones(n, dtype=np.float32)
    bar = 4 * spb
    for sec in sections:
        if sec["name"] not in ("intro", "outro"):
            continue
        n_bars = int(sec["beats"] // 4)
        for b in range(n_bars):
            i0 = int((sec["start_beats"] * spb + b * bar) * SR)
            i1 = int((sec["start_beats"] * spb + (b + 1) * bar) * SR)
            if 0 <= i0 < n:
                env[i0:min(i1, n)] = 0.6
    return bed * env


def _measure_loudnorm(src: Path, *, target: float = TARGET_LUFS) -> dict:
    res = common.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(src),
                      "-af", f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json",
                      "-f", "null", "-"], check=False)
    blob = res.stderr[res.stderr.rfind("{"):]
    blob = blob[:blob.rfind("}") + 1]
    try:
        return json.loads(blob)
    except Exception:
        return {}


def _apply_loudnorm(src: Path, dst: Path, m: dict, *,
                    target: float = TARGET_LUFS) -> None:
    if m:
        filt = (f"loudnorm=I={target}:TP=-1.5:LRA=11:linear=true:"
                f"measured_I={m.get('input_i')}:measured_TP={m.get('input_tp')}:"
                f"measured_LRA={m.get('input_lra')}:measured_thresh={m.get('input_thresh')}:"
                f"offset={m.get('target_offset', 0)}")
    else:
        filt = f"loudnorm=I={target}:TP=-1.5:LRA=11"
    common.ffmpeg(["-i", str(src), "-af", filt, "-ar", str(SR), "-ac", "2",
                   "-c:a", "pcm_s16le", str(dst)])


def _record(entry: dict) -> None:
    man = common.LIBRARY / "songs" / "manifest.json"
    data = common.read_json(man) if man.exists() else {"entries": []}
    data["entries"] = [e for e in data.get("entries", []) if e.get("id") != entry["id"]]
    data["entries"].append(entry)
    common.write_json(man, data)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--retired-engine", action="store_true",
                    help="run the Piper synthesis pipeline K rejected; see README")
    args = ap.parse_args()
    if not args.retired_engine:
        # The voice here is a Piper TTS voice pitch-shifted onto a melody, which
        # K ordered destroyed: a TTS melody is not singing. It silently rebuilt
        # songs 10-20 on 2026-11-01, so the default is now to refuse. Flow Music
        # (scripts/flow_song.py, driven by build_songs.py) is the only allowed
        # voice source.
        print("make_song.py is the RETIRED Piper synthesis pipeline. Its output is\n"
              "a TTS voice reshaped to a melody, which K rejected\n"
              "(\"งานเพลงแบบนี้คือล้มเหลวมากๆ\"). Use scripts/build_songs.py (Flow\n"
              "Music). To run it anyway for a diagnostic, pass --retired-engine.",
              file=sys.stderr)
        return 2
    path = common.LYRICS / f"{args.slug}.txt"
    if not path.exists():
        print(f"no lyric file {path}", file=sys.stderr)
        return 2
    res = build(path, force=args.force)
    print(json.dumps(res["entry"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
