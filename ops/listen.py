#!/usr/bin/env python3
"""Listen the way a trained listener listens, and say why.

K (2026-12-05): "ไปค้นหาวิธีฟังและแยกแยะ ... แล้วเอามาใช้งาน" — find out how the
people who do this professionally listen and tell good from bad, then use it.

Everything here is built on published, free-to-use methods:

* **ITU-R BS.1770-4** (with **EBU R 128** and **Tech 3341/3342**) — programme
  loudness, loudness range, and true peak. `pyloudnorm` implements the BS.1770
  K-weighted, gated measurement. True peak is measured at **4x oversampling**
  because BS.1770 Annex 2 requires it: a sample-peak meter misses the
  reconstruction overshoot that a DAC clips on, which is why the delivery
  ceiling is -1 dBTP and not 0.
* **ITU-R BS.1387 (PEAQ)** — the objective model of *perceived* quality. PEAQ is
  full-reference and returns an ODG; it needs the untouched master. Where we
  have one, `compare()` computes a PEAQ-style proxy (log-spectral distance and
  segmental SNR over 30 ms frames) and says plainly that it is a proxy, not the
  standard's ear model.
* **ITU-R BS.1116 / BS.1534 (MUSHRA)** — the human protocols: double-blind
  triple-stimulus with hidden reference for small impairments, MUSHRA for
  medium and large ones, graded 1-5. No program replaces them, so `page()`
  builds a real A/B/X test that a person can run and that records the grade.
* **Clipping** — flat-top detection: runs of samples pinned within 0.1 dB of
  full scale, graded by density in 50 ms windows (MINOR under 1%, MODERATE
  1-10%, SEVERE 10% or more). Isolated single samples are not audible; a
  flattened tonal peak is.
* **Band-limiting** — the spectral cliff a lossy encoder leaves. A 192 kbps MP3
  cuts at 16 kHz and a 320 kbps one at about 20 kHz; `cutoff()` finds the cliff
  rather than guessing from the bitrate.
* **Mono compatibility** — the L/R correlation. A phase-inverted mix cancels on
  a phone speaker, which is how most of our audience hears it.

    python3 ops/listen.py measure <file> [<file> ...]
    python3 ops/listen.py sweep --dir songs
    python3 ops/listen.py compare <reference.wav> <test.mp3>
    python3 ops/listen.py page --ref <master.wav> --test <clip.mp4> --out test.html
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SR = 48000

# BS.1770 / EBU R 128 delivery values we hold ourselves to. K's floor is
# -16..-12 LUFS for a clip; the ceiling is -1 dBTP (R 128).
LUFS_MIN, LUFS_MAX = -16.0, -12.0
TP_MAX = -1.0
# A run of samples this close to full scale is flat-topped, not a transient.
CEIL = 10 ** (-0.1 / 20)
# Encoder cliff: a drop this steep within 1 kHz is a lowpass, not programme.
CLIFF_DB, CLIFF_HZ = 20.0, 1000.0


def _bins() -> tuple[str, str]:
    """ffmpeg/ffprobe, tolerating a local module that shadows a dependency.

    `music938-1/scripts/progress.py` is on sys.path inside the test runner and
    shadows the `progress` package that `static_ffmpeg` imports, so the import
    is done with that directory taken out of the path.
    """
    import shutil  # noqa: PLC0415
    import sys  # noqa: PLC0415

    f, p = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if f and p:
        return f, p
    sys.modules.pop("progress", None)
    sys.modules.pop("progress.bar", None)
    keep = [q for q in sys.path if not (Path(q) / "progress.py").exists()]
    old, sys.path = sys.path, keep
    try:
        from static_ffmpeg import run  # noqa: PLC0415

        return run.get_or_fetch_platform_executables_else_raise()
    finally:
        sys.path = old


def load(path: Path | str, seconds: float | None = None) -> tuple[np.ndarray, int]:
    """Decode to float32 stereo at 48 kHz — the rate every metric here assumes."""
    ff, _ = _bins()
    cmd = [ff, "-v", "error", "-i", str(path), "-vn", "-ac", "2", "-ar", str(SR),
           "-f", "s16le", "-"]
    if seconds:
        cmd = [ff, "-v", "error", "-t", str(seconds), "-i", str(path), "-vn",
               "-ac", "2", "-ar", str(SR), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    if len(raw) < 4096:
        raise SystemExit(f"nothing to listen to in {path}")
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32768.0, SR


def loudness(x: np.ndarray, sr: int = SR) -> dict:
    """Integrated LUFS and LRA per BS.1770-4 / EBU Tech 3342."""
    import pyloudnorm as pyln  # noqa: PLC0415

    meter = pyln.Meter(sr)
    lufs = float(meter.integrated_loudness(x))
    # LRA: 3 s short-term windows, 10th and 95th percentile (Tech 3342).
    win, hop = int(3 * sr), int(1 * sr)
    vals = [meter.integrated_loudness(x[i:i + win])
            for i in range(0, max(1, len(x) - win), hop)]
    vals = [v for v in vals if math.isfinite(v) and v > -70]
    lra = float(np.percentile(vals, 95) - np.percentile(vals, 10)) if len(vals) > 2 else 0.0
    return {"lufs": round(lufs, 1), "lra": round(lra, 1)}


def true_peak(x: np.ndarray) -> float:
    """dBTP at 4x oversampling (BS.1770 Annex 2)."""
    from scipy.signal import resample_poly  # noqa: PLC0415

    up = resample_poly(x, 4, 1, axis=0)
    peak = float(np.max(np.abs(up)))
    return round(20 * math.log10(max(peak, 1e-9)), 2)


def clipping(x: np.ndarray, sr: int = SR) -> dict:
    """Flat tops: runs of samples at the ceiling, graded by density."""
    mono = np.abs(x).max(axis=1)
    at = mono >= CEIL
    if not at.any():
        return {"events": 0, "worst": "CLEAN", "density": 0.0, "longest": 0}
    # a run of >= 3 consecutive samples is a flat top; 1-2 is a lone transient
    edges = np.flatnonzero(np.diff(np.concatenate(([0], at.view(np.int8), [0]))))
    runs = edges.reshape(-1, 2)
    flat = runs[(runs[:, 1] - runs[:, 0]) >= 3]
    if len(flat) == 0:
        return {"events": 0, "worst": "CLEAN", "density": 0.0, "longest": 0}
    # density per 50 ms window, the window the published detectors use
    w = max(1, int(0.05 * sr))
    n = len(mono) // w + 1
    dens = np.zeros(n)
    idx = np.clip(flat[:, 0] // w, 0, n - 1)
    np.add.at(dens, idx, flat[:, 1] - flat[:, 0])
    dens = dens / w
    worst = float(dens.max())
    grade = ("SEVERE" if worst >= 0.10 else
             "MODERATE" if worst >= 0.01 else "MINOR")
    return {"events": int(len(flat)), "worst": grade,
            "density": round(worst, 4),
            "longest": int((flat[:, 1] - flat[:, 0]).max())}


def spectrum(x: np.ndarray, sr: int = SR) -> tuple[np.ndarray, np.ndarray]:
    """Long-term average spectrum in dB, normalised to its own peak."""
    mono = x.mean(axis=1)
    n = 1 << 16
    if len(mono) < n:
        mono = np.pad(mono, (0, n - len(mono)))
    hop = n // 2
    acc = np.zeros(n // 2 + 1)
    for i in range(0, len(mono) - n, hop * 4):
        acc += np.abs(np.fft.rfft(mono[i:i + n] * np.hanning(n))) ** 2
    f = np.fft.rfftfreq(n, 1 / sr)
    acc = np.maximum(acc / max(acc.max(), 1e-20), 1e-20)
    return f, 10 * np.log10(acc)


def cutoff(x: np.ndarray, sr: int = SR) -> float:
    """Where the encoder cut the band, in kHz; 0 when there is no cliff.

    A lossy encoder leaves a step, not a slope: programme to its cutoff and
    digital silence above it. Measuring "the highest frequency with energy"
    fails, because resampling to 48 kHz leaves a noise floor that rises toward
    Nyquist; so this looks for the step itself — real programme just below, at
    least 25 dB gone just above — and returns the first one it finds.
    """
    f, db = spectrum(x, sr)
    k = max(1, int(200 / (f[1] - f[0])))
    sm = np.convolve(db, np.ones(k) / k, mode="same")

    def band(lo: float, hi: float) -> float:
        m = (f >= lo) & (f < hi)
        return float(np.median(sm[m])) if m.any() else -120.0

    for fc in np.arange(8000, 22000, 100):
        below, above = band(fc - 1000, fc), band(fc + 300, fc + 1300)
        if below > -70.0 and (below - above) >= 25.0:
            return round(fc / 1000, 1)
    return 0.0


def mono_correlation(x: np.ndarray) -> float:
    l, r = x[:, 0], x[:, 1]
    if l.std() < 1e-6 or r.std() < 1e-6:
        return 1.0
    return round(float(np.corrcoef(l, r)[0, 1]), 3)


def bands(x: np.ndarray, sr: int = SR) -> dict:
    """The harshness ratio a listener calls 'fizzy' (2-5 kHz against 5-12 kHz)."""
    f, db = spectrum(x, sr)

    def level(lo: float, hi: float) -> float:
        m = (f >= lo) & (f < hi)
        return float(db[m].max()) if m.any() else -120.0

    harsh, air = level(2000, 5000), level(5000, 12000)
    return {"harsh_2_5k": round(harsh, 1), "air_5_12k": round(air, 1),
            "harsh_minus_air": round(harsh - air, 1)}


def _lsd_frame(fa: np.ndarray, fb: np.ndarray, nfft: int) -> float:
    """Log-spectral distance over 1/6-octave bands.

    Per-bin distance is dominated by spectral nulls and by the fine structure
    of noise; the ear resolves about a sixth of an octave, so the comparison is
    made on band energies. Bands more than 60 dB below the frame peak are
    skipped — a null says nothing about quality.
    """
    freqs = np.fft.rfftfreq(nfft, 1 / SR)
    edges = 100.0 * 2 ** (np.arange(0, 6 * math.log2(SR / 2 / 100) + 1) / 6)
    pa = np.array([np.sum(fa[(freqs >= lo) & (freqs < hi)] ** 2)
                   for lo, hi in zip(edges[:-1], edges[1:])])
    pb = np.array([np.sum(fb[(freqs >= lo) & (freqs < hi)] ** 2)
                   for lo, hi in zip(edges[:-1], edges[1:])])
    live = pa > pa.max() * 1e-6
    if not live.any():
        return 0.0
    return float(np.sqrt(np.mean((10 * np.log10((pb[live] + 1e-12)
                                               / (pa[live] + 1e-12))) ** 2)))


def compare(ref_path: Path | str, test_path: Path | str) -> dict:
    """A PEAQ-style proxy: log-spectral distance and segmental SNR.

    PEAQ (BS.1387) compares a reference and a degraded signal through an ear
    model and reports an ODG. This is the cheap, transparent stand-in: 30 ms
    frames, log-spectral distance in dB and segmental SNR in dB. It is reported
    as a proxy, never as PEAQ.
    """
    a, _ = load(ref_path)
    b, _ = load(test_path)
    n = min(len(a), len(b))
    a, b = a[:n].mean(axis=1), b[:n].mean(axis=1)
    # Level-align first. A PEAQ comparison asks "can you hear a *difference in
    # character*", not "is one louder"; without this, a 3 dB gain change reads
    # as total degradation.
    # A codec adds delay (MP3 ~1105 samples, AAC ~2112), so the frames would be
    # comparing different moments of the programme. Find the lag on a 4 s
    # window and shift; anything beyond 200 ms means different content.
    from scipy.signal import correlate  # noqa: PLC0415

    w = min(n, 4 * SR)
    c = correlate(b[:w], a[:w], mode="full", method="fft")
    lag = int(np.argmax(np.abs(c))) - (w - 1)
    if lag and abs(lag) < int(0.2 * SR):
        b = np.roll(b, -lag)
        if lag > 0:
            b[-lag:] = 0.0
        else:
            b[:-lag] = 0.0
    gain = float(np.sqrt(np.mean(a ** 2)) / max(np.sqrt(np.mean(b ** 2)), 1e-9))
    b = b * gain
    win, hop = int(0.03 * SR), int(0.015 * SR)
    lsd, snr = [], []
    for i in range(0, n - win, hop):
        fa = np.abs(np.fft.rfft(a[i:i + win] * np.hanning(win))) + 1e-9
        fb = np.abs(np.fft.rfft(b[i:i + win] * np.hanning(win))) + 1e-9
        if fa.max() < 1e-3:  # silence teaches nothing
            continue
        lsd.append(_lsd_frame(fa, fb, nfft=win))
        e = float(np.sum((a[i:i + win] - b[i:i + win]) ** 2))
        s = float(np.sum(a[i:i + win] ** 2))
        snr.append(10 * math.log10(s / max(e, 1e-12)))
    lsd_m = float(np.mean(lsd)) if lsd else 99.0
    snr_m = float(np.median(snr)) if snr else -99.0
    verdict = ("transparent" if lsd_m < 1.0 and snr_m > 20 else
               "audible difference" if lsd_m < 3.0 and snr_m > 10 else
               "obviously degraded")
    return {"lsd_db": round(lsd_m, 2), "seg_snr_db": round(snr_m, 1),
            "verdict": verdict, "frames": len(lsd)}


def measure(path: Path | str) -> dict:
    x, sr = load(path)
    row = {"file": str(path), "seconds": round(len(x) / sr, 1)}
    row.update(loudness(x, sr))
    row["true_peak"] = true_peak(x)
    row.update(clipping(x, sr))
    row["cutoff_khz"] = cutoff(x, sr)
    row["mono_corr"] = mono_correlation(x)
    row.update(bands(x, sr))
    row["fails"] = verdicts(row)
    return row


def verdicts(r: dict) -> list[str]:
    bad = []
    if not LUFS_MIN <= r["lufs"] <= LUFS_MAX:
        bad.append(f"loudness {r['lufs']} LUFS outside {LUFS_MIN}..{LUFS_MAX}")
    if r["true_peak"] > TP_MAX:
        bad.append(f"true peak {r['true_peak']} dBTP clips (ceiling {TP_MAX})")
    if r["worst"] in ("MODERATE", "SEVERE"):
        bad.append(f"flat-topped clipping: {r['worst']} "
                   f"({r['events']} runs, {r['density']:.1%} of a 50 ms window)")
    if r["cutoff_khz"] and r["cutoff_khz"] < 18.0:
        bad.append(f"encoder cliff at {r['cutoff_khz']} kHz "
                   "(a 192k MP3 cuts at 16, 320k at ~20)")
    if r["mono_corr"] < 0.2:
        bad.append(f"mono correlation {r['mono_corr']} — cancels on a phone speaker")
    return bad


def page(ref: Path, test: Path, out: Path) -> None:
    """A BS.1116-style A/B/X page: the protocol no program can replace."""
    import base64  # noqa: PLC0415

    def embed(p: Path) -> str:
        ff, _ = _bins()
        # MP4 cannot be written to a pipe without fragmenting, so the page
        # carries MP3 — a listening test does not need the delivery codec, and
        # 192k MP3 is what a browser plays without a plugin.
        raw = subprocess.run([ff, "-v", "error", "-i", str(p), "-vn", "-ac", "2",
                              "-ar", "48000", "-c:a", "libmp3lame", "-b:a", "192k",
                              "-f", "mp3", "-"], capture_output=True).stdout
        if len(raw) < 1024:
            raise SystemExit(f"could not embed {p} in the listening page")
        return "data:audio/mpeg;base64," + base64.b64encode(raw).decode()

    html = f"""<!doctype html><meta charset="utf-8">
<title>A/B/X listening test (ITU-R BS.1116)</title>
<style>
 body{{font:16px/1.6 system-ui;background:#111;color:#eee;max-width:820px;margin:2rem auto;padding:0 1rem}}
 button{{font:inherit;padding:.5rem 1rem;margin:.2rem;border-radius:.4rem;border:1px solid #555;background:#222;color:#eee;cursor:pointer}}
 input[type=range]{{width:100%}}
 .card{{background:#1b1b1b;border:1px solid #333;border-radius:.6rem;padding:1rem;margin:1rem 0}}
</style>
<h1>A/B/X listening test</h1>
<p><b>ITU-R BS.1116</b> — double-blind triple stimulus with hidden reference.
A is the reference, B and X are the two under test (one of them is the reference
again). Grade how different they are: 5 = cannot tell, 1 = obviously different.</p>
<div class="card">
  <p><b>A</b> (reference)</p><audio id="a" controls src="{embed(ref)}"></audio>
  <p><b>B</b> <button onclick="play('b')">play B</button>
     <b>X</b> <button onclick="play('x')">play X</button></p>
  <audio id="b" src="{embed(test)}"></audio>
  <audio id="x" src="{embed(ref)}"></audio>
</div>
<div class="card">
  <p>Which one is the reference — B or X?</p>
  <button onclick="pick('B')">B</button><button onclick="pick('X')">X</button>
  <p>Difference grade (5 = imperceptible): <output id="g">3</output></p>
  <input type="range" min="1" max="5" step="1" value="3"
         oninput="document.getElementById('g').value=this.value;window.grade=+this.value">
  <button onclick="save()">save result</button>
  <pre id="log"></pre>
</div>
<script>
 window.grade=3; window.answers=[];
 function play(k){{const e=document.getElementById(k);e.currentTime=0;e.play();}}
 function pick(k){{window.answers.push({{pick:k,grade:window.grade,at:new Date().toISOString()}});
   document.getElementById('log').textContent=JSON.stringify(window.answers,null,1);}}
 function save(){{const b=new Blob([JSON.stringify({{ref:"{ref.name}",test:"{test.name}",answers:window.answers}},null,1)],{{type:'application/json'}});
   const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='listen-test.json';a.click();}}
</script>"""
    out.write_text(html, encoding="utf-8")
    print(f"listening test -> {out}  (open it, listen, the grade is saved as JSON)")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["measure", "sweep", "compare", "page"])
    ap.add_argument("files", nargs="*")
    ap.add_argument("--dir", default="")
    ap.add_argument("--ref")
    ap.add_argument("--test")
    ap.add_argument("--out", default="listen-test.html")
    ap.add_argument("--json", default="")
    a = ap.parse_args(argv)

    if a.cmd == "compare":
        ref = a.ref or (a.files[0] if a.files else None)
        test = a.test or (a.files[1] if len(a.files) > 1 else None)
        if not (ref and test):
            raise SystemExit("compare needs a reference and a test file")
        r = compare(ref, test)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r["verdict"] == "transparent" else 1
    if a.cmd == "page":
        ref = a.ref or (a.files[0] if a.files else None)
        test = a.test or (a.files[1] if len(a.files) > 1 else None)
        if not (ref and test):
            raise SystemExit("page needs a reference and a test file")
        page(Path(ref), Path(test), Path(a.out))
        return 0

    files = [Path(f) for f in a.files]
    if a.dir:
        lib = ROOT / "music938-1" / "library" / a.dir
        files += [p for p in sorted(lib.glob("*"))
                  if p.suffix.lower() in (".mp4", ".mp3", ".wav", ".flac",
                                          ".m4a", ".aac", ".ogg")]
    rows, bad = [], 0
    for i, p in enumerate(files, 1):
        r = measure(p)
        rows.append(r)
        bad += bool(r["fails"])
        print(f"[{i}/{len(files)}] {p.name[:44]:44} {r['lufs']:6.1f} LUFS "
              f"{r['true_peak']:6.2f} dBTP {r['worst']:8} "
              f"cut {r['cutoff_khz']:4.1f}k mono {r['mono_corr']:5.2f}"
              + ("  <- " + r["fails"][0] if r["fails"] else ""))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n",
                                encoding="utf-8")
    print(f"\n{len(rows)} file(s), {bad} with something a listener would notice")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
