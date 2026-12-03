#!/usr/bin/env python3
"""Sing-check: is the voice in tune, and is it in the key the song claims?

The voice is where a song is won or lost, and it is the one thing a loudness
meter cannot see. This tracks the sung pitch frame by frame (YIN autocorrelation
on the 80-1200 Hz band, where a voice lives), then answers four questions:

  in tune?    share of voiced time within +-25 cents of a semitone, +-50, beyond
  in key?     the pitch-class histogram against Krumhansl profiles, and the share
              of voiced time that lands on a scale degree of that key
  drifting?   the median signed offset — a whole vocal that sits 30 cents sharp
              is a transposition problem, not a performance problem
  holding?    how long a note stays within +-30 cents, and how much it wobbles

Output: <out>/pitch.png — a piano roll with the detected scale as lines and each
voiced frame coloured green (in tune), amber (close), red (out) — plus a JSON
report. Look at the picture; the numbers say where.

Usage:
  python3 ops/sing_check.py clip.mp4 --out /tmp/sing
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
N, HOP = 2048, 256
FMIN, FMAX = 80.0, 1200.0
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def decode(path: str, sr: int = SR) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "f32le",
         "-ac", "1", "-ar", str(sr), "-"],
        capture_output=True, stdin=subprocess.DEVNULL, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def voice_band(x: np.ndarray, sr: int = SR) -> np.ndarray:
    """Keep 80-1200 Hz. The bass and the cymbals are louder and would win the
    autocorrelation outright, so the band is not optional."""
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(x.size, 1 / sr)
    keep = (f >= 70) & (f <= 1400)
    spec[~keep] = 0
    return np.fft.irfft(spec, n=x.size).astype(np.float32)


def f0_track(x: np.ndarray, sr: int = SR):
    """YIN, properly: the cumulative-mean-normalised *difference* function.

    An autocorrelation peak alone picks the loudest periodic thing in the band,
    which in a mix is often a synth or the room. YIN's d(tau) is the squared
    difference between the frame and itself shifted by tau, normalised by its own
    running mean; that is what rejects a broadband signal. Getting this wrong
    shows up as a flat pitch-class histogram — every note equally likely — which
    is noise, not singing.
    """
    frames = 1 + max(0, (x.size - N) // HOP)
    if frames < 2:
        return np.zeros(2), np.zeros(2), np.zeros(2, bool)
    idx = np.arange(N)[None, :] + HOP * np.arange(frames)[:, None]
    win = x[idx] * np.hanning(N).astype(np.float32)

    r0 = (win ** 2).sum(axis=1)                       # energy per frame
    cs = np.cumsum(win ** 2, axis=1)
    e0 = cs[:, N - 1][:, None] - np.concatenate(
        [np.zeros((frames, 1), np.float32), cs[:, :N - 1]], axis=1)   # sum_{j< N-tau}
    e1 = r0[:, None] - np.concatenate(
        [np.zeros((frames, 1), np.float32), cs[:, :N - 1]], axis=1)   # sum_{j>=tau}
    spec = np.fft.rfft(win, n=2 * N, axis=1)
    ac = np.fft.irfft(spec * np.conj(spec), n=2 * N, axis=1)[:, :N]
    d = np.maximum(0.0, e0 + e1 - 2 * ac)             # YIN difference function

    cum = np.cumsum(d[:, 1:], axis=1)
    cum[cum <= 0] = 1e-9
    cmnd = d[:, 1:] * np.arange(1, N)[None, :] / cum

    lo, hi = int(sr / FMAX), min(N - 2, int(sr / FMIN))
    seg = cmnd[:, lo:hi]
    lag = lo + np.argmin(seg, axis=1)
    best = cmnd[np.arange(frames), lag]

    f0 = np.zeros(frames, dtype=np.float32)
    for i in range(frames):
        L = lag[i]
        a, b, c = cmnd[i, L - 1], cmnd[i, L], cmnd[i, L + 1]
        den = a - 2 * b + c
        shift = 0.5 * (a - c) / den if abs(den) > 1e-12 else 0.0
        # cmnd column j is tau = j+1, so the period is (L + 1 + shift). Dropping
        # that +1 reads every note a few samples fast: a pure 440 Hz sine came
        # out at +35 cents, and the error grew with pitch.
        f0[i] = sr / (L + 1 + shift)

    loud = r0 > max(1e-6, 0.05 * float(np.percentile(r0, 90)))
    ok = (best < 0.25) & loud & (f0 >= FMIN) & (f0 <= FMAX)
    t = (np.arange(frames) * HOP + N / 2) / sr
    return f0, t, ok


def smooth(f0: np.ndarray, ok: np.ndarray, k: int = 5) -> np.ndarray:
    """Median over the voiced neighbours only: a single octave jump otherwise
    drags the median and the whole note reads as out of tune."""
    out = f0.copy()
    half = k // 2
    for i in range(f0.size):
        if not ok[i]:
            continue
        near = f0[max(0, i - half):i + half + 1][ok[max(0, i - half):i + half + 1]]
        if near.size:
            out[i] = float(np.median(near))
    return out


def semis(f0: np.ndarray) -> np.ndarray:
    """MIDI note number as a float: 69 = A440, one unit = one semitone."""
    return 12 * np.log2(np.maximum(f0, 1e-6) / 440.0) + 69.0


def key_of(pcs: np.ndarray) -> tuple[str, int]:
    best, name = -1e9, "?"
    for r in range(12):
        for prof, tag in ((MAJOR, "major"), (MINOR, "minor")):
            c = float(np.corrcoef(pcs, np.roll(prof, r))[0, 1])
            if c > best:
                best, name = c, f"{NOTES[r]} {tag}"
    return name, NOTES.index(name.split()[0])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--out", default="/tmp/sing")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

    x = decode(a.clip)
    if x.size < SR:
        print("clip shorter than 1 s")
        return 1
    f0, t, ok = f0_track(voice_band(x))
    if ok.sum() < 10:
        print("no voiced frames found — is there a voice in this clip?")
        return 1
    f0s = smooth(f0, ok)
    m = semis(f0s)

    # one semitone is 100 cents, so the deviation is (m - nearest) * 100
    dev = (m - np.round(m)) * 100
    midi = np.round(m)
    voiced = ok
    absdev = np.abs(dev[voiced])

    # key: weight each pitch class by how long it is actually sung
    pcs = np.zeros(12)
    for m in midi[voiced]:
        pcs[int(m) % 12] += 1
    pcs = pcs / max(1.0, pcs.sum())
    key, tonic = key_of(pcs)
    scale = {0, 2, 4, 5, 7, 9, 11} if "major" in key else {0, 2, 3, 5, 7, 8, 10}
    on_scale = np.array([(int(m) - tonic) % 12 in scale for m in midi])
    off_share = float(1 - on_scale[voiced].mean())

    # note holds: consecutive voiced frames inside 30 cents of one semitone
    holds, run, last = [], 0, None
    for i in range(voiced.size):
        same = bool(voiced[i] and abs(dev[i]) <= 30)
        if same and (last is None or midi[i] == last):
            run += 1
        else:
            if run > 3:
                holds.append(run * HOP / SR)
            run = 1 if same else 0
        last = midi[i] if same else None
    if run > 3:
        holds.append(run * HOP / SR)

    report = {
        "clip": str(a.clip), "seconds": round(x.size / SR, 1),
        "voiced_seconds": round(float(voiced.sum() * HOP / SR), 1),
        "voiced_pct": round(float(voiced.mean() * 100), 1),
        "in_tune_25c_pct": round(float((absdev <= 25).mean() * 100), 1),
        "close_50c_pct": round(float((absdev <= 50).mean() * 100), 1),
        "off_50c_pct": round(float((absdev > 50).mean() * 100), 1),
        "median_offset_cents": round(float(np.median(dev[voiced])), 1),
        "key": key, "off_scale_pct": round(off_share * 100, 1),
        "note_holds": {"count": len(holds),
                       "median_s": round(float(np.median(holds)), 2) if holds else 0.0},
        "pitch_classes": {NOTES[i]: round(float(pcs[i] * 100), 1) for i in range(12)},
    }

    # piano roll: y = midi note, x = time, colour = distance from the semitone
    lo_m, hi_m = int(np.floor(midi[voiced].min())) - 1, int(np.ceil(midi[voiced].max())) + 1
    W, H = 1400, 520
    img = Image.new("RGB", (W, H + 22), (14, 14, 18))
    d = ImageDraw.Draw(img)
    span = max(1e-6, t[-1] - t[0])
    def px(ti): return int((ti - t[0]) / span * (W - 1))
    def py(m): return int(H - 8 - (m - lo_m) / max(1, hi_m - lo_m) * (H - 16))
    for m in range(lo_m, hi_m + 1):
        y = py(m)
        inkey = (m - tonic) % 12 in scale
        d.line([(0, y), (W, y)], fill=(30, 44, 34) if inkey else (26, 26, 30))
        if inkey:
            d.text((3, y - 5), NOTES[m % 12], fill=(70, 110, 80))
    for i in range(voiced.size):
        if not voiced[i]:
            continue
        e = abs(dev[i])
        col = (60, 210, 110) if e <= 25 else (235, 190, 70) if e <= 50 else (230, 70, 70)
        d.ellipse([px(t[i]) - 1, py(midi[i]) - 2, px(t[i]) + 1, py(midi[i]) + 2], fill=col)
    d.text((6, 5), f"{key}  in-tune {report['in_tune_25c_pct']}%  "
                   f"off-scale {report['off_scale_pct']}%  "
                   f"offset {report['median_offset_cents']}c", fill=(225, 225, 225))
    img.save(out / "pitch.png")
    (out / "sing.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=float) + "\n")

    print(f"{report['seconds']}s  voiced {report['voiced_pct']}%  key {key}")
    print(f"  in tune +-25c {report['in_tune_25c_pct']}%   close {report['close_50c_pct']}%"
          f"   off >50c {report['off_50c_pct']}%   offset {report['median_offset_cents']}c")
    print(f"  off-scale {report['off_scale_pct']}%   holds {report['note_holds']['count']}"
          f" (median {report['note_holds']['median_s']}s)")
    print("  classes: " + " ".join(f"{k}{v:.0f}" for k, v in report["pitch_classes"].items()))
    print(f"  -> {out/'pitch.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
