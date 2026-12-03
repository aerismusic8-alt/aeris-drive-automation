#!/usr/bin/env python3
"""Hear a clip: what a pair of ears would notice, written down as numbers + a picture.

I do not receive audio. What I can do is decode the waveform and look at a
spectrogram — the same information an engineer reads off a screen — plus a small
set of measurements that answer the questions ears ask first:

  is it loud enough, and is the loudness even?     rms curve, crest factor
  is it muddy, harsh, thin, or boomy?              six-band balance in %
  is there a voice, and does it sit above the band? vocal-band share over time
  is it wide or collapsed to mono?                 L/R correlation
  does it clip, or drop out?                       peak count, silence gaps
  what is the tempo and key?                       onset autocorrelation, chroma

Output: <out>/spectrogram.png, <out>/loudness.png, <out>/hear.json, and a
printed summary. View the two PNGs; the numbers say where to look.

Usage:
  python3 ops/hear_clip.py clip.mp4 --out /tmp/hear
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SR = 22050
BANDS = [("sub 20-60", 20, 60), ("bass 60-250", 60, 250),
         ("low-mid 250-800", 250, 800), ("mid 800-2k", 800, 2000),
         ("presence 2-5k", 2000, 5000), ("air 5-11k", 5000, 11000)]


def decode(path: str, channels: int = 1, sr: int = SR) -> np.ndarray:
    """float32 samples shaped (frames, channels)."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "f32le",
           "-ac", str(channels), "-ar", str(sr), "-"]
    raw = subprocess.run(cmd, capture_output=True,
                         stdin=subprocess.DEVNULL, check=True).stdout
    a = np.frombuffer(raw, dtype=np.float32)
    return a.reshape(-1, channels) if channels > 1 else a.reshape(-1, 1)


def stft_db(x: np.ndarray, n=1024, hop=256) -> np.ndarray:
    win = np.hanning(n).astype(np.float32)
    frames = 1 + max(0, (len(x) - n) // hop)
    if frames < 2:
        return np.zeros((n // 2 + 1, 2), dtype=np.float32)
    idx = np.arange(n)[None, :] + hop * np.arange(frames)[:, None]
    # Normalise by n/2 so a full-scale sine reads 0 dBFS; without it the values
    # are arbitrary positive dB and every dB window clips to one flat colour.
    mag = np.abs(np.fft.rfft(x[idx] * win, axis=1)).T / (n / 2)
    return (20 * np.log10(mag + 1e-9)).astype(np.float32)


def rms_db(x: np.ndarray, hop=512) -> np.ndarray:
    frames = 1 + max(0, (len(x) - hop) // hop)
    if frames < 2:
        return np.zeros(2, dtype=np.float32)
    idx = np.arange(hop)[None, :] + hop * np.arange(frames)[:, None]
    r = np.sqrt((x[idx] ** 2).mean(axis=1) + 1e-12)
    return (20 * np.log10(r + 1e-9)).astype(np.float32)


def band_balance(spec_db: np.ndarray, freqs: np.ndarray) -> list[tuple[str, float]]:
    power = (10 ** (spec_db / 10)).mean(axis=1)
    total = power.sum() + 1e-12
    out = []
    for name, lo, hi in BANDS:
        m = (freqs >= lo) & (freqs < hi)
        out.append((name, round(float(power[m].sum() / total * 100), 1)))
    return out


def tempo_bpm(x: np.ndarray, sr: int = SR) -> float:
    env = rms_db(x, hop=256)
    onset = np.maximum(0.0, np.diff(env))
    if onset.size < 32 or not onset.any():
        return 0.0
    onset = onset - onset.mean()
    ac = np.correlate(onset, onset, mode="full")[onset.size - 1:]
    fps = sr / 256
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 60)
    if hi >= ac.size:
        return 0.0
    peak = lo + int(np.argmax(ac[lo:hi]))
    return round(60.0 * fps / peak, 1) if peak else 0.0


KRUMHANSL_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09,
                            2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KRUMHANSL_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53,
                            2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def key_estimate(spec_db: np.ndarray, freqs: np.ndarray) -> str:
    power = (10 ** (spec_db / 10)).mean(axis=1)
    m = (freqs >= 55) & (freqs <= 2000)
    chroma = np.zeros(12)
    for f, p in zip(freqs[m], power[m]):
        midi = 69 + 12 * np.log2(f / 440.0)
        chroma[int(round(midi)) % 12] += p
    if chroma.sum() <= 0:
        return "?"
    chroma /= chroma.sum()
    best, name = -1e9, "?"
    for r in range(12):
        for prof, tag in ((KRUMHANSL_MAJOR, "major"), (KRUMHANSL_MINOR, "minor")):
            c = float(np.corrcoef(chroma, np.roll(prof, r))[0, 1])
            if c > best:
                best, name = c, f"{NOTES[r]} {tag}"
    return name


def png(arr: np.ndarray, path: Path, title: str, cmap: str = "grey",
        vmin: float | None = None, vmax: float | None = None) -> None:
    a = np.asarray(arr, dtype=np.float32)
    lo = a.min() if vmin is None else vmin
    hi = a.max() if vmax is None else vmax
    a = np.clip((a - lo) / (hi - lo + 1e-9), 0, 1)
    h, w = a.shape
    img = Image.fromarray((a * 255).astype(np.uint8), mode="L")
    if cmap == "inferno":
        lut = np.stack([np.clip(a * 2.2, 0, 1), np.clip(a * 1.6 - 0.2, 0, 1),
                        np.clip(a * 1.1 - 0.55, 0, 1)], axis=-1)
        img = Image.fromarray((lut * 255).astype(np.uint8), mode="RGB")
    else:
        img = img.convert("RGB")
    if w > 1600:
        img = img.resize((1600, max(1, int(h * 1600 / w))), Image.LANCZOS)
        w, h = img.size
    pad = 22
    canvas = Image.new("RGB", (w, h + pad), "black")
    canvas.paste(img, (0, pad))
    ImageDraw.Draw(canvas).text((6, 5), title, fill=(220, 220, 220))
    canvas.save(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--out", default="/tmp/hear")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

    mono = decode(a.clip, 1)[:, 0]
    if mono.size < SR // 2:
        print("clip shorter than 0.5 s — nothing to hear")
        return 1
    dur = mono.size / SR

    spec = stft_db(mono)
    freqs = np.fft.rfftfreq(1024, 1 / SR)
    rms = rms_db(mono)
    peak = float(np.max(np.abs(mono)))
    clip_events = int(np.sum(np.abs(mono) >= 0.999))

    # silence: runs of frames below -55 dB longer than 0.5 s
    quiet = rms < -55
    gaps, run = [], 0
    for i, q in enumerate(quiet):
        run = run + 1 if q else 0
        if run and (i + 1 == len(quiet) or not quiet[i + 1]) and run * 512 / SR > 0.5:
            gaps.append(round(run * 512 / SR, 2))

    try:
        st = decode(a.clip, 2)[:, :2]
        l, r = st[:, 0], st[:, 1]
        corr = float(np.corrcoef(l, r)[0, 1]) if l.std() > 0 and r.std() > 0 else 1.0
    except subprocess.CalledProcessError:
        corr = 1.0

    voice = (freqs >= 250) & (freqs <= 4000)
    power = (10 ** (spec / 10))
    vocal_share = float(power[voice].sum() / (power.sum() + 1e-12) * 100)

    report = {
        "clip": str(a.clip), "seconds": round(dur, 2),
        "peak_dbfs": round(20 * np.log10(peak + 1e-9), 2),
        "clipped_samples": clip_events,
        "rms_db": {"mean": round(float(rms.mean()), 1),
                   "p10": round(float(np.percentile(rms, 10)), 1),
                   "p90": round(float(np.percentile(rms, 90)), 1)},
        "crest_db": round(20 * np.log10(peak / (np.sqrt((mono ** 2).mean()) + 1e-9)), 1),
        "silence_gaps_s": gaps,
        "stereo_correlation": round(corr, 3),
        "bands_pct": band_balance(spec, freqs),
        "vocal_band_pct": round(vocal_share, 1),
        "tempo_bpm": tempo_bpm(mono),
        "key": key_estimate(spec, freqs),
    }

    # A fixed -90..-20 dB window, not the clip's own min/max: auto-scaling turns
    # every spectrogram into the same saturated orange sheet.
    png(spec[::-1], out / "spectrogram.png",
        f"spectrogram 0-11 kHz (bottom = low)  {dur:.0f}s", "inferno",
        vmin=-80, vmax=0)
    curve = np.tile(np.clip((rms + 60) / 60, 0, 1)[None, :], (80, 1))
    png(curve, out / "loudness.png", f"loudness (black -60 dB, white 0 dB)  {dur:.0f}s")
    (out / "hear.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=float) + "\n")

    print(f"{dur:.1f}s  peak {report['peak_dbfs']} dBFS  crest {report['crest_db']} dB  "
          f"tempo {report['tempo_bpm']} bpm  key {report['key']}")
    print(f"  rms  mean {report['rms_db']['mean']}  p10 {report['rms_db']['p10']}  "
          f"p90 {report['rms_db']['p90']} dB")
    print(f"  stereo corr {corr:.2f}   vocal band {vocal_share:.0f}%   "
          f"clipped samples {clip_events}   gaps {gaps or 'none'}")
    print("  bands: " + "  ".join(f"{n} {p}%" for n, p in report["bands_pct"]))
    print(f"  -> {out/'spectrogram.png'}  {out/'loudness.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
