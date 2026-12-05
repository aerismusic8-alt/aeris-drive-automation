#!/usr/bin/env python3
"""Look at every deliverable and listen to it — not just trust the metadata.

K (2026-12-05): "งานเราต้อง ภาพและเสียงคุณภาพระดับ4k ไม่มีงานซ้ำกัน และต้องใช้ตา
ดู หูฟัง ตรวจสอบงานทุกงาน" — the standard is 4K picture and 4K-grade sound, no
repeat work, and every piece has to be inspected by eye and ear.

A probe alone cannot answer that. `ffprobe` reports 3840x2160 for an upscaled
720p still, a blurred frame and a sharp one alike, and a "4K" clip whose audio
was cut at 8 kHz reads exactly like a full-band master. So each file is measured
from its own pixels and samples:

  eyes   resolution, sharpness (Laplacian variance), frozen frames, black bars,
         pixel aspect, and a contact sheet written to `work/sensory/<stem>.png`
         so a person (or an agent that can open an image) actually looks at it.
  ears   integrated loudness, true peak, longest silence, and the share of energy
         above 15 kHz — a lowpassed track is the signature of fake quality.
  repeat  SHA-256 of the decoded mono audio and an 8x8 average hash per frame,
         compared pairwise, so a re-encode or a re-used picture is caught by
         content rather than by filename.

    python3 ops/sensory_review.py --all                 # every video in library/
    python3 ops/sensory_review.py --dir shorts --limit 5
    python3 ops/sensory_review.py --json work/sensory.json --markdown work/sensory.md

Exit 1 when an item fails the floor. The thresholds are the ones K named: 4K for
the picture, the clip floor for the sound (`ops/clip_standard.py`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "music938-1" / "library"
OUT = ROOT / "music938-1" / "work" / "sensory"

# K's picture floor: a short side of 2160 px, either orientation.
MIN_SIDE = 2160
# A sharp frame has structure; a blurred or upscaled one does not. Measured on
# our own library: 4K stills with a camera move sit at 300+, a soft 720p upscale
# under 60.
SHARP_MIN = 60.0
# Consecutive frames closer than this are the same picture (0-255 scale).
FROZEN_DIFF = 1.2
# Fraction of spectral energy above 15 kHz. A true 4K-grade master keeps > 0.5%;
# a track cut at 8-10 kHz is under 0.05%.
BAND_MIN = 0.005
# Repeat detection: average-hash bits that differ. Kept tight (4 of 64) because
# an 8x8 average hash collapses dark concert frames and flat cards onto each
# other — a loose threshold reported 222 "repeats" that were only dark frames.
# The authoritative picture gate is `ops/no_repeat.py` (SHA-1 of the file against
# the ledger); this is the cheap cross-check for a re-encode under a new name.
HASH_DUP = 4


_BIN: tuple[str, str] | None = None


def bins() -> tuple[str, str]:
    """The ffmpeg/ffprobe pair, whichever the sandbox can supply.

    `static_ffmpeg.add_paths()` only rewrites PATH for the calling process, and
    the system images here ship neither binary, so the paths are resolved once
    and passed explicitly.
    """
    global _BIN
    if _BIN is None:
        import shutil  # noqa: PLC0415

        f = shutil.which("ffmpeg")
        p = shutil.which("ffprobe")
        if not (f and p):
            from static_ffmpeg import run  # noqa: PLC0415

            f, p = run.get_or_fetch_platform_executables_else_raise()
        _BIN = (f, p)
    return _BIN


def ffmpeg() -> str:
    return bins()[0]


def probe(path: Path) -> dict:
    out = subprocess.run(
        [bins()[1], "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), {})
    num, _, den = (v.get("avg_frame_rate") or "0/1").partition("/")
    fps = float(num) / float(den) if float(den or 0) else 0.0
    return {
        "w": int(v.get("width") or 0), "h": int(v.get("height") or 0),
        "fps": round(fps, 2), "vcodec": v.get("codec_name", ""),
        "pix": v.get("pix_fmt", ""), "sar": v.get("sample_aspect_ratio", ""),
        "acodec": a.get("codec_name", ""), "ar": int(a.get("sample_rate") or 0),
        "ch": int(a.get("channels") or 0),
        "duration": round(float(d["format"].get("duration") or 0), 1),
    }


def grab(path: Path, at: float, width: int = 480) -> np.ndarray | None:
    """One frame as an RGB array, or None when the seek lands past the end."""
    cmd = [ffmpeg(), "-v", "error", "-ss", f"{at:.2f}", "-i", str(path),
           "-frames:v", "1", "-vf", f"scale={width}:-1", "-f", "image2pipe",
           "-vcodec", "png", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode or not p.stdout:
        return None
    import io  # noqa: PLC0415

    return np.asarray(Image.open(io.BytesIO(p.stdout)).convert("RGB"))


def sharpness(img: np.ndarray) -> float:
    g = img.astype(np.float32).mean(axis=2)
    lap = (4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1]
           - g[1:-1, :-2] - g[1:-1, 2:])
    return float(lap.var())


def ahash(img: np.ndarray) -> int:
    small = np.asarray(Image.fromarray(img).convert("L").resize((8, 8),
                                                               Image.LANCZOS))
    return int("".join("1" if px > small.mean() else "0"
                       for px in small.flatten()), 2)


def black_bars(path: Path, at: float) -> str:
    cmd = [ffmpeg(), "-v", "info", "-ss", f"{at:.2f}", "-t", "2", "-i", str(path),
           "-vf", "cropdetect=24:2:0", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    m = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err)
    return m[-1] if m else ""


def audio_pass(path: Path) -> tuple[dict, float]:
    """Loudness and the longest silence from one decode, not two."""
    cmd = [ffmpeg(), "-v", "info", "-nostats", "-i", str(path),
           "-af", "loudnorm=print_format=json,silencedetect=n=-50dB:d=1.5",
           "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    loud = ({k: float(json.loads(m.group(0))[k])
             for k in ("input_i", "input_tp", "input_lra")} if m else {})
    quiet = max((float(x) for x in re.findall(r"silence_duration: ([\d.]+)", err)),
                default=0.0)
    return loud, quiet


def band_energy(path: Path, at: float) -> float:
    """Share of the spectrum above 15 kHz, measured on 4 s of real samples."""
    cmd = [ffmpeg(), "-v", "error", "-ss", f"{at:.2f}", "-t", "4", "-i", str(path),
           "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    if len(raw) < 48000:
        return -1.0
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / 48000)
    total = spec.sum()
    if total <= 0:
        return -1.0
    return float(spec[freqs > 15000].sum() / total)


def audio_sha(path: Path) -> str:
    """SHA of the decoded mono audio: a re-encode of the same take still matches."""
    cmd = [ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-ac", "1",
           "-ar", "8000", "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return hashlib.sha256(raw).hexdigest()[:16]


def review(path: Path, frames: int = 6) -> dict:
    info = probe(path)
    dur = info["duration"] or 1.0
    row = {"file": str(path.relative_to(ROOT)), "name": path.name, **info}
    # --- eyes
    shots, hashes, sharp = [], [], []
    for i in range(frames):
        at = dur * (i + 0.5) / frames
        img = grab(path, at)
        if img is None:
            continue
        shots.append(img)
        hashes.append(ahash(img))
        sharp.append(sharpness(img))
    row["sharp"] = round(float(np.median(sharp)), 1) if sharp else 0.0
    row["ahash"] = hashes
    if len(shots) >= 2:
        a = grab(path, dur * 0.5)
        b = grab(path, dur * 0.5 + 0.4)
        row["frozen"] = bool(a is not None and b is not None
                             and np.abs(a.astype(np.float32)
                                        - b.astype(np.float32)).mean() < FROZEN_DIFF)
    else:
        row["frozen"] = True
    row["bars"] = black_bars(path, dur * 0.5)
    # A scale step rounds the sample aspect to something like 10240:10239, which
    # is 1 part in 10240 — not the 2.7x squash the aspect bug produced. Only a
    # ratio that is really off counts.
    try:
        a, _, b = (info["sar"] or "1:1").partition(":")
        sar = float(a) / float(b) if float(b or 0) else 1.0
    except (ValueError, ZeroDivisionError):
        sar = 1.0
    row["sar_ok"] = 0.97 <= sar <= 1.03
    row["is_4k"] = min(info["w"], info["h"]) >= MIN_SIDE
    # --- ears
    if info["acodec"]:
        loud, quiet = audio_pass(path)
        row.update({f"lufs_{k}": v for k, v in loud.items()})
        row["silence"] = round(quiet, 1)
        row["band"] = round(band_energy(path, dur * 0.4), 5)
        row["asha"] = audio_sha(path)
    # --- the contact sheet a person actually looks at
    if shots:
        OUT.mkdir(parents=True, exist_ok=True)
        cols, rows_n = 3, 2
        w = max(s.shape[1] for s in shots)
        h = max(s.shape[0] for s in shots)
        sheet = Image.new("RGB", (cols * w, rows_n * h), (16, 16, 16))
        for i, s in enumerate(shots[:6]):
            sheet.paste(Image.fromarray(s), ((i % cols) * w, (i // cols) * h))
        p = OUT / f"{path.stem}.png"
        sheet.save(p, optimize=True)
        row["sheet"] = str(p.relative_to(ROOT))
    return row


def verdicts(r: dict) -> list[str]:
    bad = []
    if not r["is_4k"]:
        bad.append(f"picture {r['w']}x{r['h']} is below 4K")
    if r["sharp"] < SHARP_MIN:
        bad.append(f"soft picture (sharpness {r['sharp']} < {SHARP_MIN})")
    if r.get("frozen"):
        bad.append("picture frozen")
    if not r.get("sar_ok", True):
        bad.append(f"pixel aspect {r['sar']} squashes the picture")
    if r.get("lufs_input_i") is not None:
        lufs, tp = r.get("lufs_input_i", -99), r.get("lufs_input_tp", 99)
        if not -16.0 <= lufs <= -12.0:
            bad.append(f"loudness {lufs} LUFS outside -16..-12")
        if tp > -1.0:
            bad.append(f"true peak {tp} dBTP clips")
        if r.get("band", 1) >= 0 and r["band"] < BAND_MIN:
            bad.append(f"audio is lowpassed ({r['band']:.4f} above 15 kHz)")
        if r.get("silence", 0) > 3.0:
            bad.append(f"{r['silence']}s of silence")
    return bad


def duplicates(rows: list[dict]) -> list[tuple[str, str, str]]:
    """Same content under a different name, by audio SHA and by picture hash."""
    dup = []
    by_audio: dict[str, str] = {}
    for r in rows:
        k = r.get("asha")
        if not k:
            continue
        if k in by_audio:
            dup.append(("audio", by_audio[k], r["file"]))
        else:
            by_audio[k] = r["file"]
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            ha, hb = a.get("ahash") or [], b.get("ahash") or []
            if not ha or not hb:
                continue
            # One shared frame is not a repeat: two MVs that open on the same
            # cover card share exactly that card. A repeat means most of the
            # picture is the same, so at least two thirds of the frames must
            # match something in the other file.
            same = sum(1 for x in ha
                       if min(bin(x ^ y).count("1") for y in hb) <= HASH_DUP)
            if same >= max(2, int(len(ha) * 2 / 3)):
                dup.append(("picture", a["file"], b["file"]))
    return dup


def _one(job: tuple[Path, int]) -> dict:
    """One file, in a worker process (a closure cannot be pickled)."""
    path, frames = job
    try:
        r = review(path, frames)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the sweep
        return {"file": str(path.relative_to(ROOT)), "name": path.name,
                "error": str(exc)[:200]}
    r["fails"] = verdicts(r)
    return r


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--all", action="store_true", help="every video in library/")
    ap.add_argument("--dir", default="", help="one library sub-directory")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--frames", type=int, default=6)
    ap.add_argument("--jobs", type=int, default=1,
                    help="parallel workers; each ffmpeg call is independent")
    ap.add_argument("--json", default=str(ROOT / "music938-1/work/sensory.json"))
    ap.add_argument("--markdown", default="")
    a = ap.parse_args(argv)

    if a.dir:
        files = sorted((LIB / a.dir).glob("*.mp4"))
    else:
        files = sorted(p for p in LIB.rglob("*.mp4"))
    if a.limit:
        files = files[:a.limit]
    if not files:
        print("no video found")
        return 1

    def one(p: Path) -> dict:
        return _one((p, a.frames))

    rows, fails = [], 0
    if a.jobs > 1:
        from concurrent.futures import ProcessPoolExecutor  # noqa: PLC0415

        with ProcessPoolExecutor(max_workers=a.jobs) as pool:
            jobs = [(p, a.frames) for p in files]
            for i, r in enumerate(pool.map(_one, jobs), 1):
                fails += bool(r.get("fails")) or bool(r.get("error"))
                rows.append(r)
                print(f"[{i}/{len(files)}] {r['name'][:52]:52} "
                      f"{r.get('w', 0)}x{r.get('h', 0)} "
                      f"{'; '.join(r.get('fails') or []) or 'ok'}", flush=True)
    else:
        for i, p in enumerate(files, 1):
            r = one(p)
            fails += bool(r.get("fails")) or bool(r.get("error"))
            rows.append(r)
            bad = r.get("fails") or []
            print(f"[{i}/{len(files)}] {'FAIL' if bad else 'ok':4} {p.name[:52]:52} "
                  f"{r.get('w', 0)}x{r.get('h', 0)} sharp {r.get('sharp', 0):6.1f} "
                  f"{r.get('lufs_input_i', float('nan')):6.1f} LUFS "
                  f"band {r.get('band', -1):.4f}"
                  + (f"  <- {bad[0]}" if bad else ""), flush=True)

    dup = duplicates(rows)
    Path(a.json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.json).write_text(json.dumps({"items": rows, "duplicates": dup},
                                       ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8")
    print(f"\n{len(rows)} item(s), {fails} below the floor, {len(dup)} duplicate pair(s)")
    for kind, x, y in dup[:20]:
        print(f"  repeat ({kind}): {x} == {y}")
    if a.markdown:
        write_markdown(Path(a.markdown), rows, dup)
    return 1 if fails or dup else 0


def write_markdown(path: Path, rows: list[dict], dup: list) -> None:
    lines = ["# Sensory review — eyes and ears, every item", "",
             "| file | picture | 4K | sharp | frozen | LUFS | TP | band | verdict |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        v = "; ".join(r.get("fails") or []) or "pass"
        lines.append(
            f"| {r['name']} | {r.get('w', 0)}x{r.get('h', 0)} | "
            f"{'yes' if r.get('is_4k') else 'NO'} | {r.get('sharp', 0)} | "
            f"{'YES' if r.get('frozen') else 'no'} | "
            f"{r.get('lufs_input_i', '')} | {r.get('lufs_input_tp', '')} | "
            f"{r.get('band', '')} | {v} |")
    if dup:
        lines += ["", "## Repeats (content, not filename)", ""]
        lines += [f"- **{k}**: `{x}` == `{y}`" for k, x, y in dup]
    lines += ["", "Contact sheets: `music938-1/work/sensory/*.png` — one per item, "
                  "6 frames. That is the part a person looks at."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
