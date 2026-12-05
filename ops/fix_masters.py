#!/usr/bin/env python3
"""Repair a master that a listener would reject, and prove the repair.

K (2026-12-05): "ต่อไปพบข้อบกพร่องก็ให้แก้ไขด้วยตัวเอง" — fix what the audit
finds, don't just report it.

`ops/listen.py` measures; this fixes the two defects it can fix without the
renderer (no SoundFont in this pod, so nothing is re-synthesised):

* **mono cancellation** — a mid/side narrow. The side channel is scaled down
  until the L/R correlation clears the floor. For a mid power Pm and side power
  Ps the correlation is (Pm - Ps) / (Pm + Ps), so hitting a target t means
  scaling the side by sqrt(Pm(1-t) / (Ps(1+t))). The stereo image gets narrower;
  the song stops going thin on a phone speaker, which is the trade K asked for.
* **true peak over -1 dBTP** — a limiter at the EBU ceiling, then a two-pass
  loudnorm back to the master target, so capping the peak does not quietly make
  the song quieter.

Everything is written at 320 kbps, because the old 192k encode lowpasses at
16 kHz and the replacement must not add a second reason to reject the file.
Whatever the source lost above its own cutoff cannot be restored by this tool —
that needs a re-render, and the report says so per file.

    python3 ops/fix_masters.py --dry-run            # what would change
    python3 ops/fix_masters.py --apply              # rewrite the library
    python3 ops/fix_masters.py --apply --only 57-59 # a family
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))
import listen as L  # noqa: E402

SONGS = ROOT / "music938-1" / "library" / "songs"
BACKUP = ROOT / "music938-1" / "work" / "masters-before"
TARGET_LUFS = -14.0
TP_CEIL = -1.5          # leave the EBU margin, so a re-encode cannot cross -1.0
MONO_TARGET = 0.35      # comfortably over the 0.2 floor, still a wide image
MONO_MIN = 0.2


def narrow(stereo: np.ndarray, target: float = MONO_TARGET) -> tuple[np.ndarray, float]:
    """Scale the side channel until the correlation reaches `target`."""
    left, right = stereo[:, 0].astype(np.float64), stereo[:, 1].astype(np.float64)
    mid, side = (left + right) / 2, (left - right) / 2
    pm, ps = float(np.mean(mid ** 2)), float(np.mean(side ** 2))
    if ps <= 1e-12:
        return stereo, 1.0
    want = pm * (1 - target) / (1 + target)
    k = float(np.sqrt(max(want, 1e-12) / ps))
    k = min(k, 1.0)  # never widen, only narrow
    out = np.stack([mid + k * side, mid - k * side], axis=1).astype(np.float32)
    return out, k


def write_wav(path: Path, stereo: np.ndarray, sr: int = L.SR) -> None:
    import wave  # noqa: PLC0415

    x = np.clip(stereo, -1.0, 1.0)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((x * 32767).astype("<i2").tobytes())


def _loudnorm(ff: str, src: Path, dst: Path, extra: str = "") -> None:
    """Two-pass loudnorm: measure, then apply with the measured values."""
    probe = subprocess.run(
        [ff, "-v", "info", "-nostats", "-i", str(src),
         "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", probe, re.S)
    if not m:
        raise SystemExit(f"loudness measurement failed for {src.name}")
    d = json.loads(m.group(0))
    af = (f"loudnorm=I={TARGET_LUFS}:TP={TP_CEIL}:LRA=11:"
          f"measured_I={d['input_i']}:measured_TP={d['input_tp']}:"
          f"measured_LRA={d['input_lra']}:measured_thresh={d['input_thresh']}:"
          f"offset={d['target_offset']}:linear=true")
    subprocess.run([ff, "-v", "error", "-i", str(src), "-af", af + extra,
                    "-ar", "48000", "-c:a", "pcm_s16le", "-y", str(dst)], check=True)


def fix_one(path: Path, apply: bool, normalize: bool = False) -> dict:
    ff, _ = L._bins()
    before = L.measure(path)
    out = {"file": path.name, "before": {k: before[k] for k in
           ("lufs", "true_peak", "mono_corr", "cutoff_khz", "worst")},
           "actions": []}
    needs_mono = before["mono_corr"] < MONO_MIN
    needs_peak = before["true_peak"] > L.TP_MAX
    needs_level = normalize and not (-16.0 <= before["lufs"] <= -12.0)
    if needs_level:
        out["actions"].append(f"level {before['lufs']} LUFS -> {TARGET_LUFS}")
    if not (needs_mono or needs_peak or needs_level):
        out["skipped"] = True
        return out

    x, sr = L.load(path)
    if needs_mono:
        x, k = narrow(x)
        out["actions"].append(f"narrowed side to {k:.2f}x "
                              f"(mono {before['mono_corr']} -> target {MONO_TARGET})")
    with tempfile.TemporaryDirectory() as d:
        raw, final, mp3 = Path(d) / "raw.wav", Path(d) / "final.wav", Path(d) / "out.mp3"
        write_wav(raw, x, sr)
        _loudnorm(ff, raw, final)
        subprocess.run([ff, "-v", "error", "-i", str(final), "-map_metadata", "0",
                        "-c:a", "libmp3lame", "-b:a", "320k", "-y", str(mp3)], check=True)
        after = L.measure(mp3)
        ok = (after["mono_corr"] >= MONO_MIN and after["true_peak"] <= L.TP_MAX
              and -16.0 <= after["lufs"] <= -12.0)
        out["after"] = {k: after[k] for k in
                        ("lufs", "true_peak", "mono_corr", "cutoff_khz", "worst")}
        out["ok"] = ok
        if apply and ok:
            BACKUP.mkdir(parents=True, exist_ok=True)
            backup = BACKUP / path.name
            if not backup.exists():
                backup.write_bytes(path.read_bytes())
            path.write_bytes(mp3.read_bytes())
            out["written"] = True
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default="", help="comma list of numbers or substrings")
    ap.add_argument("--normalize-out-of-band", action="store_true",
                    help="also bring a master outside -16..-12 LUFS back to "
                         "the target, even when it has no other defect")
    ap.add_argument("--json", default=str(ROOT / "music938-1/work/masters-fixed.json"))
    a = ap.parse_args(argv)
    if not a.apply:
        a.dry_run = True

    files = sorted(SONGS.glob("*.mp3"))
    if a.only:
        want = [w.strip() for w in a.only.split(",") if w.strip()]
        files = [f for f in files if any(w in f.name for w in want)]

    rows = []
    for i, f in enumerate(files, 1):
        r = fix_one(f, a.apply, a.normalize_out_of_band)
        rows.append(r)
        if r.get("skipped"):
            print(f"[{i}/{len(files)}] ok      {f.name[:44]}")
            continue
        b, af = r["before"], r["after"]
        mark = "FIXED" if r.get("written") else ("WOULD" if a.dry_run else "FAILED")
        print(f"[{i}/{len(files)}] {mark:6} {f.name[:44]} "
              f"mono {b['mono_corr']:5.2f}->{af['mono_corr']:5.2f} "
              f"tp {b['true_peak']:5.2f}->{af['true_peak']:5.2f} "
              f"lufs {af['lufs']:5.1f}" + ("" if r["ok"] else "  <- STILL BAD"))

    fixed = sum(1 for r in rows if r.get("written"))
    bad = sum(1 for r in rows if r.get("ok") is False)
    Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8")
    print(f"\n{len(rows)} file(s): {fixed} rewritten, {bad} still bad, "
          f"{sum(1 for r in rows if r.get('skipped'))} already fine")
    if a.dry_run:
        print("dry run — nothing written. Add --apply.")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
