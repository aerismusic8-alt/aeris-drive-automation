#!/usr/bin/env python3
"""Run all three senses over a folder of clips and print one table.

Looking at one clip is a judgement; looking at thirty is an audit. This is the
audit: for every clip in a directory it reports what the eye sees (cuts, sharpness,
blurred share), what the ear sees (band balance, air), and what the voice does
(key, intonation), then flags the clips that fail a rule we now know matters.

Usage:
  python3 ops/clip_senses.py /path/to/clips            # table
  python3 ops/clip_senses.py /path/to/clips --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import hear_clip  # noqa: E402
import sing_check  # noqa: E402
import watch_clip  # noqa: E402

VIDEO = {".mp4", ".mov", ".mkv", ".webm"}

# Thresholds come from the measurements in .agents/skills/ax-clip-senses/SKILL.md.
MIN_SHARP_MED = 2.0     # photos with bokeh are soft by design; uniform mush is below 2
MAX_DULL = 0.60         # share of soft pixels; above this the frame is mush
MAX_OFF_50C = 10.0      # % of sung time more than half a semitone out
MIN_AIR = 1.5           # % of energy above 5 kHz


def one(path: Path) -> dict:
    row = {"clip": path.name}
    try:
        dur = watch_clip.probe_seconds(str(path))
        cut_ts = watch_clip.cuts(str(path))
        changed = watch_clip.changes(str(path))
        frames = [watch_clip.grab(str(path), t) for t in
                  ([0.0] if dur < 2 else [dur * f for f in (0.1, 0.5, 0.9)])]
        frames = [f for f in frames if f is not None]
        stats = [watch_clip.stats(f) for f in frames]
        row.update({
            "seconds": round(dur, 1),
            "cuts": len(cut_ts),
            "changes": changed,
            "sharp_med": round(float(np.median([s["sharp_med"] for s in stats])), 1)
            if stats else 0.0,
            "dull": round(float(np.median([s["dull_share"] for s in stats])), 2)
            if stats else 1.0,
        })
    except Exception as exc:                       # noqa: BLE001
        row["video_error"] = f"{type(exc).__name__}: {exc}"[:80]

    try:
        mono = hear_clip.decode(str(path), 1)[:, 0]
        spec = hear_clip.stft_db(mono)
        freqs = np.fft.rfftfreq(1024, 1 / hear_clip.SR)
        bands = dict(hear_clip.band_balance(spec, freqs))
        row["air"] = bands.get("air 5-11k", 0.0)
        row["lowmid_share"] = round(bands.get("low-mid 250-800", 0.0)
                                    + bands.get("mid 800-2k", 0.0), 1)
    except Exception as exc:                       # noqa: BLE001
        row["audio_error"] = f"{type(exc).__name__}: {exc}"[:80]

    try:
        x = sing_check.decode(str(path))
        f0, _t, ok = sing_check.f0_track(sing_check.voice_band(x))
        if ok.sum() >= 10:
            m = sing_check.semis(sing_check.smooth(f0, ok))
            dev = (m - np.round(m)) * 100
            pcs = np.zeros(12)
            for note in np.round(m)[ok]:
                pcs[int(note) % 12] += 1
            pcs /= max(1.0, pcs.sum())
            key, tonic = sing_check.key_of(pcs)
            scale = {0, 2, 4, 5, 7, 9, 11} if "major" in key else {0, 2, 3, 5, 7, 8, 10}
            off_scale = float(np.mean([(int(n) - tonic) % 12 not in scale
                                       for n in np.round(m)[ok]])) * 100
            row.update({
                "key": key,
                "in25": round(float((np.abs(dev[ok]) <= 25).mean() * 100), 1),
                "off50": round(float((np.abs(dev[ok]) > 50).mean() * 100), 1),
                "off_scale": round(off_scale, 1),
            })
        else:
            row["key"] = "no voice"
    except Exception as exc:                       # noqa: BLE001
        row["sing_error"] = f"{type(exc).__name__}: {exc}"[:80]
    return row


def flags(r: dict) -> str:
    out = []
    if max(r.get("cuts", 0), r.get("changes", 0)) < 3 and r.get("seconds", 0) > 20:
        out.append("ONE-SHOT")
    if r.get("sharp_med", 99) < MIN_SHARP_MED:
        out.append("SOFT")
    if r.get("dull", 0) > MAX_DULL:
        out.append("BLURFILL")
    if r.get("off50", 0) > MAX_OFF_50C:
        out.append("OFFKEY")
    if r.get("air", 99) < MIN_AIR:
        out.append("DARK")
    return ",".join(out) or "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--json", metavar="PATH")
    a = ap.parse_args()
    files = sorted(p for p in Path(a.folder).rglob("*") if p.suffix.lower() in VIDEO)
    if not files:
        print(f"no clips under {a.folder}")
        return 1

    rows = [one(p) for p in files]
    print(f"{'clip':<44}{'s':>5}{'cut':>4}{'sharp':>6}{'dull':>6}"
          f"{'air%':>6}{'key':>10}{'in25':>6}{'off50':>6}{'scale':>6}  flags")
    for r in rows:
        print(f"{r['clip'][:43]:<44}{r.get('seconds', 0):>5.0f}{r.get('cuts', 0):>4}"
              f"{r.get('sharp_med', 0):>6.1f}{r.get('dull', 0):>6.2f}"
              f"{r.get('air', 0):>6.1f}{str(r.get('key', '-'))[:9]:>10}"
              f"{r.get('in25', 0):>6.0f}{r.get('off50', 0):>6.0f}"
              f"{r.get('off_scale', 0):>6.0f}  {flags(r)}")

    bad = [r for r in rows if flags(r) != "ok"]
    print(f"\n{len(rows)} clips, {len(bad)} with a flag")
    if a.json:
        Path(a.json).write_text(json.dumps(
            {"clips": rows, "flagged": [r["clip"] for r in bad]},
            ensure_ascii=False, indent=1) + "\n")
        print(f"-> {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
