#!/usr/bin/env python3
"""Take a song K hands over (a WAV with its words in the tags) into the library.

  python3 ops/k_song_ingest.py work/refs/k2/คนที่ยังไหว.wav \
      --slug 59-khon-thi-yang-wai --genre pop --mood hopeful --key C

What it does, in order: reads `title` and `lyrics-eng` out of the file's INFO
tags (that is where the Flow Music masters carry them), writes the project's
lyric file, transcodes a 192k mp3 next to the other songs, and builds the cover
and the thumbnail. It prints the lyric summary so the caller can see the section
map before spending ten minutes on an MV.

The lyric file is a *rendering* of what is in the WAV, not a rewrite: section
headings are lowercased into the names the rails know, and lines that are stage
directions rather than sung Thai are dropped (the voice is Thai-only, and an
English parenthetical is neither singable nor captionable).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SONGS = ROOT / "music938-1"
LYRICS = SONGS / "lyrics"
AUDIO = SONGS / "library" / "songs"

# Section names as the tags spell them -> the names the rails know.
SECTIONS = {
    "intro": "intro", "outro": "outro", "verse": "verse", "verse 1": "verse",
    "verse 2": "verse", "verse 3": "verse", "pre-chorus": "prechorus",
    "prechorus": "prechorus", "pre chorus": "prechorus", "chorus": "chorus",
    "hook": "chorus", "bridge": "bridge", "rap": "verse", "rap verse": "verse",
    "instrumental": "instrumental", "break": "break", "end": "outro",
    "solo": "instrumental",
}
THAI = re.compile(r"[\u0e00-\u0e7f]")


def tags(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration:format_tags", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    data = json.loads(out).get("format", {})
    t = {k.lower(): v for k, v in (data.get("tags") or {}).items()}
    t["duration"] = float(data.get("duration") or 0.0)
    return t


def lyric_text(tag: dict) -> tuple[str, list[tuple[str, int]]]:
    """The lyric file body plus a section summary, from the tag's own words."""
    raw = tag.get("lyrics-eng") or tag.get("lyrics") or ""
    if not raw.strip():
        raise SystemExit("this file carries no lyrics tag — nothing to caption")
    lines: list[str] = []
    summary: list[tuple[str, int]] = []
    current = ""
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = re.match(r"^[\[(](.+?)[\])]$", line)
        if m and len(line) < 40:
            name = SECTIONS.get(m.group(1).strip().lower().replace("_", " "))
            if name:
                current = name
                lines.append(f"[{name}]")
                summary.append((name, 0))
            continue
        if not THAI.search(line) or line.startswith("("):
            continue
        lines.append(line)
        if summary:
            summary[-1] = (summary[-1][0], summary[-1][1] + 1)
    body = "\n".join(lines)
    body = re.sub(r"\n{2,}", "\n", body).strip()
    return body, summary



def subs_lines(path: Path) -> list[str]:
    """The words of a lyric video, in order, from its first subtitle track.

    A Flow Music video carries its lyric as `mov_text` cues that grow by one line
    per cue (the karaoke style), so the song's lines are the *new* text of each
    cue, not the whole cue.
    """
    srt = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:s:0",
                          "-f", "srt", "-"], capture_output=True, text=True).stdout
    if not srt.strip():
        return []
    lines: list[str] = []
    prev: list[str] = []
    for block in re.split(r"\n\s*\n", srt.strip()):
        body = [ln.strip() for ln in block.splitlines() if ln.strip()
                and not re.match(r"^\d+$", ln.strip()) and "-->" not in ln]
        text = [re.sub(r"[♪♪]", "", ln).strip() for ln in body]
        text = [t for t in text if t and THAI.search(t)]
        new = [t for t in text if t not in prev]
        if not new and text:
            new = [text[-1]]
        for t in new:
            if not lines or lines[-1] != t:
                lines.append(t)
        prev = text
    return lines


def sections_from_lines(lines: list[str]) -> str:
    """Split a flat list of sung lines into verse/chorus blocks by repetition.

    A chorus is the block that comes back. Everything before its first return is
    a verse, the returning block is the chorus, and whatever follows the last
    chorus is a bridge. No lyric is invented and no line is dropped.
    """
    n = len(lines)
    best = (0, 0, 0)  # (length, start, repeat_at)
    for length in range(2, n // 2 + 1):
        for i in range(0, n - 2 * length + 1):
            block = lines[i:i + length]
            for j in range(i + length, n - length + 1):
                if lines[j:j + length] == block:
                    if length > best[0]:
                        best = (length, i, j)
                    break
    if best[0] == 0:
        half = max(2, n // 2)
        return "[verse]\n" + "\n".join(lines[:half]) + "\n[chorus]\n" + "\n".join(lines[half:])
    length, start, again = best
    out = []
    if start:
        out.append("[verse]\n" + "\n".join(lines[:start]))
    chorus = lines[start:start + length]
    out.append("[chorus]\n" + "\n".join(chorus))
    middle = lines[start + length:again]
    if middle:
        out.append("[verse]\n" + "\n".join(middle))
    out.append("[chorus]\n" + "\n".join(lines[again:again + length]))
    tail = lines[again + length:]
    if tail:
        out.append("[bridge]\n" + "\n".join(tail))
    return "\n\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--title", help="default: the file's title tag")
    ap.add_argument("--genre", default="pop")
    ap.add_argument("--mood", default="sad")
    ap.add_argument("--key", default="C")
    ap.add_argument("--tempo", default="84")
    ap.add_argument("--voice", default="female")
    ap.add_argument("--subs", action="store_true",
                    help="take the words from the video's subtitle track")
    ap.add_argument("--no-cover", action="store_true")
    a = ap.parse_args()

    src = Path(a.wav)
    if not src.exists():
        raise SystemExit(f"no such file: {src}")
    t = tags(src)
    title = a.title or t.get("title") or src.stem
    if a.subs or not (t.get("lyrics-eng") or t.get("lyrics")):
        lines = subs_lines(src)
        if not lines:
            raise SystemExit("no lyrics tag and no subtitle track — no words to caption")
        body = sections_from_lines(lines)
        summary = [(m.group(1), m.group(2).count("\n") + 1)
                   for m in re.finditer(r"\[(\w+)\]\n((?:[^\[].*\n?)*)", body + "\n")]
    else:
        body, summary = lyric_text(t)
    header = "\n".join([
        f"# TITLE: {title}",
        f"# SUBTITLE: เพลงที่ {a.slug.split('-')[0]} · {a.genre}",
        f"# GENRE: {a.genre}",
        f"# MOOD: {a.mood}",
        f"# TEMPO: {a.tempo}",
        f"# KEY: {a.key}",
        f"# VOICE: {a.voice}",
        "# SOURCE: k-master",
        "",
    ])
    LYRICS.mkdir(parents=True, exist_ok=True)
    (LYRICS / f"{a.slug}.txt").write_text(header + body + "\n", encoding="utf-8")

    AUDIO.mkdir(parents=True, exist_ok=True)
    mp3 = AUDIO / f"song-{a.slug}.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
                    "-codec:a", "libmp3lame", "-b:a", "192k", str(mp3)], check=True)

    print(f"title  : {title}")
    print(f"length : {t['duration']:.1f}s")
    print(f"sections: " + ", ".join(f"{n}x{c}" for n, c in summary))
    print(f"lyric  : {LYRICS / (a.slug + '.txt')}")
    print(f"audio  : {mp3} ({mp3.stat().st_size // 1024} KB)")

    if not a.no_cover:
        r = subprocess.run([sys.executable, str(SONGS / "scripts" / "covers.py"),
                            "--only", a.slug], cwd=str(SONGS),
                           capture_output=True, text=True)
        print((r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr) else "")
        if r.returncode != 0:
            return r.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
