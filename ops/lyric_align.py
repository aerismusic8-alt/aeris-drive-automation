#!/usr/bin/env python3
"""Align a song's known lyric lines to its isolated vocal stem.

K (2026-12-24) repealed the "songs only / no text on song" order and allowed a
real lyric video. The reason lyrics were rejected before was that the on-screen
line drifted from the sung line: the old sweep was *estimated* from song length.
This aligns the KNOWN lyric text to the vocal stem with stable-ts forced
alignment (free, local, CTranslate2 — no torch, no cloud), so each line lands at
its real sung time. That is what makes a lyric video honest instead of a guess.

  python3 ops/lyric_align.py 91-yang-hai-chai-yu            # -> timing-<slug>.json
  python3 ops/lyric_align.py 91-yang-hai-chai-yu --model medium

Input : music938-1/lyrics/<slug>.txt           the known words
        music938-1/library/songs/stems-<slug>/vocals.m4a   the isolated vocal
Output: music938-1/library/songs/timing-<slug>.json
        {"slug", "lines":[{"text","start","end"}...]}   (monotonic, in seconds)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SONGS = ROOT / "music938-1"

# A sung line is a few seconds; anything longer is a token that swallowed the
# instrumental gap after it. Clamp so a lyric never freezes on screen.
MAX_LINE_SECONDS = 10.0


def sung_lines(slug: str) -> list[str]:
    """The words actually sung: drop `# header` and `[section]` marker lines."""
    text = (SONGS / "lyrics" / f"{slug}.txt").read_text(encoding="utf-8")
    out: list[str] = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            continue
        out.append(s)
    return out


def _decode(vocals: Path) -> "object":
    """16 kHz mono float32 samples, decoded by ffmpeg (faster-whisper's PyAV is
    version-mismatched here, so we never hand it a path)."""
    import numpy as np  # noqa: PLC0415

    with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as fh:
        raw = fh.name
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(vocals),
         "-f", "f32le", "-ac", "1", "-ar", "16000", raw], check=True)
    return np.fromfile(raw, dtype=np.float32)


def _line_index(pos: int, ranges: list[tuple[int, int]]) -> int:
    for i, (a, b) in enumerate(ranges):
        if a <= pos < b:
            return i
    return len(ranges) - 1


def align(slug: str, model_name: str = "small") -> dict:
    import stable_whisper  # noqa: PLC0415

    lines = sung_lines(slug)
    if not lines:
        raise SystemExit(f"{slug}: no sung lines in lyrics/{slug}.txt")
    vocals = SONGS / "library" / "songs" / f"stems-{slug}" / "vocals.m4a"
    if not vocals.exists():
        raise SystemExit(f"{slug}: missing {vocals} (need the vocal stem)")

    audio = _decode(vocals)
    model = stable_whisper.load_faster_whisper(
        model_name, device="cpu", compute_type="int8")
    result = model.align(audio, "\n".join(lines), language="th")

    # Map char-level word tokens back to the line each one belongs to. The tokens
    # are the *known* text (forced alignment), so walking `full` in order keeps
    # them in sync; whitespace is skipped on both sides.
    full = "".join(lines)
    ranges: list[tuple[int, int]] = []
    c = 0
    for ln in lines:
        ranges.append((c, c + len(ln)))
        c += len(ln)

    spans: list[list[tuple[float, float, str]]] = [[] for _ in lines]
    p = 0
    for w in result.all_words():
        tok = "".join(ch for ch in w.word if not ch.isspace())
        if not tok:
            continue
        while p < len(full) and full[p].isspace():
            p += 1
        spans[_line_index(p, ranges)].append((w.start, w.end, tok))
        p += len(tok)

    timed = []
    for ln, sp in zip(lines, spans):
        if not sp:  # a line the model could not place — skip rather than guess
            continue
        start = min(s for s, _, _ in sp)
        end = max(e for _, e, _ in sp)
        # A trailing line whose last token absorbs the instrumental outro can span
        # tens of seconds (measured: 116.8->160.7 on song 91). No sung line lasts
        # that long, so clamp to a plausible line length rather than show one line
        # frozen for the whole outro.
        end = min(end, start + MAX_LINE_SECONDS)
        timed.append({
            "text": ln,
            "start": round(start, 3),
            "end": round(end, 3),
            # char-level tokens with real times, for a word-by-word highlight
            "words": [{"w": tok, "start": round(ws, 3), "end": round(we, 3)}
                      for ws, we, tok in sp],
        })
    # Monotonic non-overlap guard: a lyric must not start before the prior ends.
    for a, b in zip(timed, timed[1:]):
        if b["start"] < a["end"]:
            b["start"] = a["end"]
    return {"slug": slug, "lines": timed}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("slug")
    ap.add_argument("--model", default="small",
                    help="faster-whisper model size (small/medium/...); bigger = "
                         "slower on CPU but tighter on Thai")
    ap.add_argument("--out")
    a = ap.parse_args()

    data = align(a.slug, a.model)
    out = Path(a.out) if a.out else (
        SONGS / "library" / "songs" / f"timing-{a.slug}.json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.slug}: {len(data['lines'])} timed lines -> {out}")
    for t in data["lines"]:
        print(f"  {t['start']:7.2f}-{t['end']:7.2f}  {t['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
