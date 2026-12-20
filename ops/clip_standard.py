#!/usr/bin/env python3
"""The clip quality standard for the whole channel — one gate, every format.

K (2026-11-17): the trivia clip is only a *sample* of the quality wanted; the goal
is a standard for **all** our work — "ห้ามมาตรฐานต่ำกว่านี้เด็ดขาดในช่องของเรา".
So this module defines a **universal technical floor** that every clip must clear,
plus **per-format rules** for the shapes we actually render. A style rule is only
applied where the format calls for it: "no hard cut" is right for the trivia lane,
but a public-domain film cuts by design, and a karaoke lyric sheet is meant to be
almost still.

Universal floor (every format):
    container/codec   h264 video, aac audio, 48 kHz stereo
    frame rate        a real rate (24/25/30/16 per format)
    loudness          -17.0 .. -13.0 LUFS   (raw TTS/voice is ~-22; a finished
                                              master is normalised)
    true peak         <= -0.1 dBTP          (no clipping)
    length            >= 1 s

Per-format profiles (auto-detected from the resolution):

    profile      shape        fps   extra rules
    -----------  -----------  ----  ------------------------------------------
    trivia       1280x720     24    picture must move, no hard cut, caption
    bank         720x1280     30    (the clip lane) 720p from a 4K source bank
    vertical     1080x1920    30    (shorts, MV) picture must move a little
    film         1920x1080    30    cuts allowed, no style check
    horizontal   1920x1080    25    (karaoke, compilation) caption, may be still
    motion       832x480       16    internal asset, format only

Everything is free (Rule #1): ffprobe + ffmpeg only, no key, no account.

CLI:  python3 ops/clip_standard.py <clip.mp4> [--profile trivia] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# --- Universal floor: no format may go below this ---------------------------
FLOOR = {
    "video_codec": "h264",
    "audio_codec": "aac",
    "audio_rate": 48000,
    "audio_channels": 2,
    "pix_fmt": ("yuv420p", "yuvj420p"),
    "min_seconds": 1.0,
    "lufs_min": -16.0,
    # Ceiling raised -12 -> -10 (K, 2026-11-23). Measured on 25 Thai pop hits:
    # -12.4..-6.7 LUFS, median -9.6, so the old ceiling forbade a commercial
    # master outright and our songs sat 4.2 dB under the market. The peak rule
    # below is what keeps that loudness from clipping.
    "lufs_max": -10.0,
    "true_peak_max": -1.0,
    # The picture band (middle 32-68 % of height) must carry real detail. A clip
    # whose art failed is a flat panel with a caption on it: it has motion, text
    # and a tonal range, so every other rule passes. Measured 2026-11-25 on three
    # shipped surreal clips: 0.00 across every frame, while the dimmest real clip
    # on disk (a night-scene Short) read 5.09, so the floor sits at 3.0 — far
    # from every real picture and far above a panel with no picture at all. The
    # same idea as `thumb_standard.FLOOR["picture_std_min"]`, at clip scale.
    "picture_std_min": 3.0,
    # ...and the band must not be one flat tone with a caption drawn on it. The
    # dimmest legitimate clip measured 89 %, a grey panel with a caption 97 %.
    "picture_flat_pct_max": 92.0,
}

# --- Per-format profiles ----------------------------------------------------
# Each profile may tighten any FLOOR value and add style rules. A rule set to
# None is not checked for that format.
PROFILES: dict[str, dict] = {
    "trivia": {
        "label": "trivia (เกร็ดความรู้) — the reference standard",
        "resolutions": [(1280, 720)],
        "fps": (24,),
        "min_seconds": 3.0,
        "lufs_min": -16.5, "lufs_max": -13.5,
        "motion_median_min": 0.15,   # a frozen still frame measures 0.0
        "motion_max": 20.0,          # a hard cut measures ~94
        "text_px_min": 120,          # white Thai + thin dark outline
    },
    "short": {
        "label": "vertical 9:16 Short with burned captions (the hook lane)",
        "resolutions": [(1080, 1920)],
        "fps": (30,),
        "min_seconds": 5.0,
        "motion_median_min": 0.03,
        "motion_max": None,
        # A Short must carry its words on screen: it is watched muted, and a
        # calibration probe with the caption band painted out scored 9/10 from
        # Gemini while every measured rule passed it. K's list names captions and
        # no wasted vertical space, so both are enforced here, on the lane that
        # actually burns them.
        "text_px_min": 60,
        "bar_max_frac": 0.06,
    },
    "bank": {
        "label": "bank clip 9:16 720p — the clip lane's product (K 2026-11-20)",
        "resolutions": [(720, 1280)],
        "fps": (30,),
        "min_seconds": 5.0,
        "motion_median_min": 0.03,   # zoompan on a still is small but nonzero
        "motion_max": None,          # the director cuts between stills by design
        "text_px_min": None,         # a title card and a follow ask, not captions
        "bar_max_frac": 0.06,
    },
    "vertical": {
        "label": "vertical 9:16 (shorts, MV, affiliate, surreal, concert)",
        # 4K is a delivery size, not a different floor: K asked for 4K MVs
        # (2026-11-21) and the same loudness/motion/bar rules apply to it. Listing
        # it here is what lets a 4K render pass the gate it must pass.
        "resolutions": [(1080, 1920), (2160, 3840)],
        "fps": (30,),
        "min_seconds": 5.0,
        "motion_median_min": 0.03,   # zoompan on a still is small but nonzero
        "motion_max": None,          # MVs cut between shots by design
        # No caption rule: an MV shows artwork, not subtitles, and holding it to
        # a text floor would block a finished video. The caption floor lives on
        # the `short` profile, which is the lane that burns text.
        "text_px_min": None,
        "bar_max_frac": 0.06,        # wasted screen is a defect in any 9:16 clip
    },
    "film": {
        "label": "film / long-form landscape (public-domain film MV)",
        "resolutions": [(1920, 1080)],
        "fps": (30,),
        "min_seconds": 20.0,
        "motion_median_min": None,   # a film cuts; style checks do not apply
        "motion_max": None,
        "text_px_min": None,
    },
    "horizontal": {
        "label": "landscape 16:9 (karaoke, compilation)",
        "resolutions": [(1920, 1080)],
        "fps": (25,),
        "min_seconds": 30.0,
        "motion_median_min": None,   # a lyric sheet is almost still on purpose
        "motion_max": None,
        # No text rule: the karaoke lyric is drawn white-on-video and the
        # "bright next to dark" heuristic does not see it (measured 4-15 px on
        # clips whose lyrics are plainly present), so it would be a false block.
        # Lyric presence is guaranteed by the lane and its own tests instead.
        "text_px_min": None,
    },
    "motion": {
        "label": "internal motion asset",
        "resolutions": [(832, 480)],
        "fps": (16,),
        "min_seconds": 1.0,
        "audio_required": False,     # a background loop is silent by design
        "motion_median_min": 0.03,
        "motion_max": None,
        "text_px_min": None,
        # An intermediate is not a clip. Without this, a file under
        # `library/motion/` resolved to this profile and *passed* the gate, so a
        # silent 832x480 fragment could be handed to an uploader and shipped.
        "publishable": False,
    },
}

# Which lane (source dir / script) uses which standard — documentation + tests.
LANE_PROFILE = {
    "trivia": "trivia",
    "short": "short",
    "mv": "vertical", "affiliate": "vertical",
    "surreal": "vertical", "concert": "vertical", "moods": "vertical",
    "film": "film",
    "karaoke": "horizontal", "compilation": "horizontal",
    "motion": "motion",
    "bank": "bank",
}

# The profile a shape falls back to when nothing names its lane. `short` and
# `vertical` share 1080x1920 and 30 fps, so without this the caption rule would
# apply to every anonymous vertical clip — including an MV, which carries no
# text by design. An unnamed 9:16 clip gets the permissive standard; the shorts
# lane opts into the caption floor by its path.
SHAPE_DEFAULT = {(1080, 1920): "vertical", (2160, 3840): "vertical",
                 (720, 1280): "bank"}

ANALYZE_W = 480
ANALYZE_MAX_SECONDS = 120.0


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def ffprobe() -> str:
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    cand = os.path.join(os.path.dirname(ffmpeg()), "ffprobe")
    return cand if os.path.exists(cand) else "ffprobe"


class GateUnavailable(Exception):
    """The gate could not measure the clip — no ffprobe/ffmpeg, no module.

    Distinct from a below-floor verdict on purpose. A refusal is permanent for
    that file (the clip must be re-rendered), but an unavailable gate is a
    transient environment fault: on 2026-11-29 two TikTok clips were recorded as
    "below the standard: readable file (No module named 'imageio_ffmpeg')" and
    "(No such file or directory: 'ffprobe')" and sunk to the back of the queue
    forever, for a reason that had nothing to do with the clip.
    """


def probe(path: str) -> dict:
    out = subprocess.run(
        [ffprobe(), "-v", "error", "-show_streams", "-show_format",
         "-of", "json", path], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {out.stderr[:200]}")
    data = json.loads(out.stdout)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), {})
    num, den = (v.get("avg_frame_rate") or "0/1").split("/")
    fps = (float(num) / float(den)) if float(den) else 0.0
    rnum, rden = (v.get("r_frame_rate") or "0/1").split("/")
    rfps = (float(rnum) / float(rden)) if float(rden) else 0.0
    return {
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": round(fps, 3),
        "r_fps": round(rfps, 3),
        "video_codec": v.get("codec_name") or "",
        "pix_fmt": v.get("pix_fmt") or "",
        "audio_codec": a.get("codec_name") or "",
        "audio_rate": int(a.get("sample_rate") or 0),
        "audio_channels": int(a.get("channels") or 0),
        "seconds": float(data.get("format", {}).get("duration") or 0.0),
    }


def profile_for(path: str, hint: str | None = None) -> str | None:
    """The profile for a clip: an explicit hint, else shape + frame rate.

    1920x1080 is shared by the film lane (30 fps) and the karaoke/compilation
    lane (25 fps), so the frame rate disambiguates them. If nothing matches the
    shape, return the first shape match so the frame-rate rule reports the miss
    instead of the vaguer "unknown format".
    """
    if hint:
        return hint if hint in PROFILES else None
    # A file in library/shorts/ is the hook lane, which burns captions; the same
    # 1080x1920 shape in library/mv/ is artwork with no text. Shape alone cannot
    # tell them apart, so the path decides before the shape does.
    posix = str(path).replace("\\", "/")
    for lane, prof in LANE_PROFILE.items():
        if f"/{lane}/" in posix or posix.startswith(f"{lane}/"):
            try:
                info = probe(path)
            except Exception:
                return prof
            if (info["width"], info["height"]) in PROFILES[prof]["resolutions"]:
                return prof
    try:
        info = probe(path)
    except Exception:
        return None
    shape = (info["width"], info["height"])
    by_shape = [n for n, p in PROFILES.items() if shape in p["resolutions"]]
    if not by_shape:
        return None
    if shape in SHAPE_DEFAULT:
        return SHAPE_DEFAULT[shape]
    for n in by_shape:
        if info["fps"] in PROFILES[n]["fps"]:
            return n
    return by_shape[0]



def _frames(path: str):
    import numpy as np
    info = probe(path)
    w = ANALYZE_W
    h = int(round(ANALYZE_W * info["height"] / info["width"])) if info["width"] else 0
    if h % 2:
        h += 1
    args = [ffmpeg(), "-v", "error", "-i", path,
            "-t", f"{min(info['seconds'], ANALYZE_MAX_SECONDS):.3f}",
            "-vf", f"fps=24,scale={w}:{h},format=gray",
            "-f", "rawvideo", "-"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h
    try:
        while True:
            buf = proc.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w).astype(np.float32)
    finally:
        proc.stdout.close()
        proc.wait()


def motion(path: str):
    """(median, p99, max) consecutive-frame difference. Max ~94 = a hard cut."""
    import numpy as np
    prev, diffs = None, []
    for f in _frames(path):
        if prev is not None:
            diffs.append(float(np.mean(np.abs(f - prev))))
        prev = f
    if not diffs:
        return 0.0, 0.0, 0.0
    return (round(float(np.median(diffs)), 3),
            round(float(np.percentile(diffs, 99)), 3),
            round(float(max(diffs)), 3))


def picture(path: str) -> tuple[float, float]:
    """(median band std, median % of the band within ±6 of its median), 4 fps.

    Two numbers because "no picture" has two shapes: a frame with nothing at all
    (std 0) and a flat fill with a small caption on it (std 14, but 97 % of the
    band is one tone). Real clips measured std 5-71 and 7-31 % flat; the dimmest
    legitimate one (a night-scene Short) was 5.11 / 89 %.
    """
    import numpy as np
    info = probe(path)
    if not info["width"]:
        return 0.0, 100.0
    w = ANALYZE_W
    h = int(round(ANALYZE_W * info["height"] / info["width"]))
    if h % 2:
        h += 1
    args = [ffmpeg(), "-v", "error", "-i", path,
            "-t", f"{min(info['seconds'], ANALYZE_MAX_SECONDS):.3f}",
            "-vf", f"fps=4,scale={w}:{h},format=gray", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h
    stds: list[float] = []
    flats: list[float] = []
    try:
        while True:
            buf = proc.stdout.read(n)
            if len(buf) < n:
                break
            f = np.frombuffer(buf, dtype=np.uint8).reshape(h, w).astype(np.float32)
            band = f[int(h * 0.32):int(h * 0.68)]
            stds.append(float(band.std()))
            flats.append(float((np.abs(band - np.median(band)) <= 6).mean() * 100))
    finally:
        proc.stdout.close()
        proc.wait()
    if not stds:
        return 0.0, 100.0
    return round(float(np.median(stds)), 2), round(float(np.median(flats)), 1)


def text_pixels(path: str) -> int:
    """Median count of bright pixels touching a dark pixel, in the middle band."""
    import numpy as np
    vals = []
    for i, f in enumerate(_frames(path)):
        if i % 12:
            continue
        h = f.shape[0]
        band = f[int(h * 0.15):int(h * 0.85)]
        bright = band > 235
        dark = band < 110
        nb = np.zeros_like(dark)
        nb[1:, :] |= dark[:-1, :]
        nb[:-1, :] |= dark[1:, :]
        nb[:, 1:] |= dark[:, :-1]
        nb[:, :-1] |= dark[:, 1:]
        vals.append(int((bright & nb).sum()))
    if not vals:
        return 0
    vals.sort()
    return vals[len(vals) // 2]


def bar_frac(path: str) -> float:
    """Letterbox size: the black band hugging the frame edge, as a fraction.

    A bar is a black band **anchored to the top or bottom edge** and present in
    **most** frames. Measuring the tallest black run anywhere counted a dark
    scene and the follow-card gradient as bars — the good clip measured 14.3%
    and was wrongly blocked. A real letterbox is 33% at an edge in every frame.
    So: per frame take the run touching the top or the bottom edge, then take the
    median across frames. A transient dark scene drops out; a bar cannot.
    """
    import numpy as np
    vals: list[float] = []
    for i, f in enumerate(_frames(path)):
        if i % 12:
            continue
        h = f.shape[0]
        dark = f.reshape(h, -1).max(axis=1) <= 10
        top = 0
        for d in dark:
            if not d:
                break
            top += 1
        bot = 0
        for d in dark[::-1]:
            if not d:
                break
            bot += 1
        vals.append(max(top, bot) / h)
    if not vals:
        return 0.0
    vals.sort()
    return round(vals[len(vals) // 2], 4)


def silence_max(path: str) -> float:
    """Longest silent stretch in seconds (-inf threshold, 1.0 s minimum).

    A phone clip with a dead gap reads as a broken render, and the audio floor
    cannot see it: integrated loudness and true peak both stay in band while two
    seconds of nothing sit in the middle. This is the check that catches it.
    """
    out = subprocess.run(
        [ffmpeg(), "-hide_banner", "-i", path, "-af",
         "silencedetect=n=-45dB:d=1.0", "-f", "null", "-"],
        capture_output=True, text=True)
    best = 0.0
    for m in re.finditer(r"silence_duration:\s*([0-9.]+)", out.stderr or ""):
        best = max(best, float(m.group(1)))
    return round(best, 3)


def loudness(path: str):
    """(integrated LUFS, true peak dBTP) via ffmpeg's EBU R128 meter."""
    out = subprocess.run(
        [ffmpeg(), "-hide_banner", "-i", path,
         "-af", "loudnorm=print_format=summary", "-f", "null", "-"],
        capture_output=True, text=True)
    lufs = peak = None
    for line in out.stderr.splitlines():
        if "Input Integrated:" in line:
            lufs = float(line.split(":")[1].strip().split()[0])
        elif "Input True Peak:" in line:
            peak = float(line.split(":")[1].strip().split()[0])
    return lufs, peak


def _thresh(p: dict, key: str, default=None):
    """A profile value, else the universal FLOOR value, else `default`."""
    v = p.get(key)
    if v is None:
        v = FLOOR.get(key)
    return default if v is None else v


def check(path: str, profile: str | None = None) -> list[tuple[str, bool, str]]:
    """Return [(name, ok, detail)] for every rule. Never raises on a bad clip."""
    res: list[tuple[str, bool, str]] = []

    def add(name, ok, detail=""):
        res.append((name, bool(ok), detail))

    try:
        info = probe(path)
    except (FileNotFoundError, ModuleNotFoundError) as e:
        if str(getattr(e, "filename", "")) == str(path):
            add("readable file", False, f"clip not found: {path}")
            return res
        raise GateUnavailable(str(e)[:160]) from e
    except Exception as e:
        add("readable file", False, str(e)[:120])
        return res
    add("readable file", True, os.path.basename(path))

    name = profile_for(path, profile)
    if name is None:
        add("known format", False,
            f"no standard for {info['width']}x{info['height']} — "
            f"add a profile in ops/clip_standard.py")
        return res
    p = PROFILES[name]
    add("known format", True, f"{name} ({p['label']})")
    # An intermediate asset can satisfy every numeric rule and still be the wrong
    # thing to publish: `motion` is silent 832x480 by design. The rule is reported
    # so `check()` stays a pure reader, but it fails, so `assert_ok()` and every
    # upload chokepoint that calls it refuse the file.
    if p.get("publishable") is False:
        add("is a publishable format", False,
            f"{name} is an internal intermediate, not a clip — "
            f"render it into a published profile first")

    shape = (info["width"], info["height"])
    want = p["resolutions"][0]
    add(f"shape is {want[0]}x{want[1]}", shape in p["resolutions"],
        f"{info['width']}x{info['height']}")
    add("frame rate", info["fps"] in _thresh(p, "fps"), f"{info['fps']} fps")
    # A variable frame rate means the renderer dropped or duplicated frames. The
    # nominal rate can still read 30 while playback stutters, so compare the
    # average against the real base rate instead of trusting one field.
    if info.get("r_fps"):
        drift = abs(info["fps"] - info["r_fps"]) / max(1e-6, info["r_fps"])
        add("frame rate is constant", drift <= 0.02,
            f"avg {info['fps']} vs real {info['r_fps']} "
            f"({drift:.1%} drift, max 2%)")
    add("video codec", info["video_codec"] == FLOOR["video_codec"],
        info["video_codec"])
    add("pixel format", info["pix_fmt"] in FLOOR["pix_fmt"], info["pix_fmt"])

    audio_required = p.get("audio_required", True)
    if audio_required:
        add("audio aac 48k stereo",
            info["audio_codec"] == FLOOR["audio_codec"]
            and info["audio_rate"] == FLOOR["audio_rate"]
            and info["audio_channels"] == FLOOR["audio_channels"],
            f"{info['audio_codec']} {info['audio_rate']}Hz {info['audio_channels']}ch")
    else:
        add("audio is optional", True, "silent asset")
    add("long enough", info["seconds"] >= _thresh(p, "min_seconds"),
        f"{info['seconds']:.1f}s (min {_thresh(p, 'min_seconds')})")

    if audio_required:
        lo, hi = _thresh(p, "lufs_min"), _thresh(p, "lufs_max")
        lufs, peak = loudness(path)
        add("loudness normalised", lufs is not None and lo <= lufs <= hi,
            f"{lufs} LUFS (want {lo}..{hi})")
        add("no clipping", peak is not None and peak <= FLOOR["true_peak_max"],
            f"{peak} dBTP (max {FLOOR['true_peak_max']})")
        # Integrated loudness and true peak both stay in band across a dead gap,
        # so a silent stretch is invisible to the two rules above. The limit is
        # generous on purpose: a song intro or a held note is not a defect, and
        # the value is per-profile so a lane can tighten it.
        limit = _thresh(p, "silence_max_seconds", 3.0)
        if limit is not None:
            sm = silence_max(path)
            add("no dead silence", sm <= limit,
                f"longest gap {sm}s (max {limit}s)")
        # Measured on every clip and printed in the report; a profile opts into
        # blocking with `band_min` once its masters carry a full band.
        band = bandwidth(path)
        bmin = _thresh(p, "band_min", None)
        if bmin is not None:
            add("audio keeps its high band", band >= bmin,
                f"{band:.4f} above 15 kHz (min {bmin})")
        else:
            add("audio band measured", True,
                f"{band:.4f} of energy above 15 kHz (192k masters sit under 0.001)")

    if (p.get("motion_median_min") is not None or p.get("motion_max") is not None
            or p.get("text_px_min") is not None):
        med, p99, mx = motion(path)
        if p.get("motion_max") is not None:
            add("no hard cut", mx <= p["motion_max"],
                f"max {mx} (limit {p['motion_max']})")
        if p.get("motion_median_min") is not None:
            add("picture is not frozen", med >= p["motion_median_min"],
                f"median {med} (min {p['motion_median_min']})")
        if p.get("text_px_min") is not None:
            tx = text_pixels(path)
            add("caption is present and big", tx >= p["text_px_min"],
                f"{tx} text px (min {p['text_px_min']})")
    if p.get("bar_max_frac") is not None:
        bf = bar_frac(path)
        add("no wasted black bars", bf <= p["bar_max_frac"],
            f"tallest black band {bf:.1%} of height (max {p['bar_max_frac']:.0%})")
    ps = _thresh(p, "picture_std_min")
    if ps is not None:
        std, flat = picture(path)
        add("the picture is really there",
            std >= ps and flat <= FLOOR["picture_flat_pct_max"],
            f"picture band std {std} (min {ps}), {flat}% one tone "
            f"(max {FLOOR['picture_flat_pct_max']}%)")
    return res


def bandwidth(path: str) -> float:
    """Share of the spectrum above 15 kHz, 0..1, or -1 when unreadable.

    The loudness and true-peak rules both pass a track that was encoded at
    192 kbps and lowpassed at 16 kHz, and every MV muxed from such a master
    inherits the ceiling. Measured on our own library (2026-12-05): above 16 kHz
    the spectrum is digital silence (-95 dB against a -57 dB band below it), so a
    "4K" clip carried telephone-bandwidth highs. A lossless or 320k source keeps
    0.5% or more of its energy up there; a 192k one is under 0.001%.

    Reported on every clip; a profile may gate on it with `band_min`.
    """
    import numpy as np  # noqa: PLC0415

    raw = subprocess.run(
        [ffmpeg(), "-v", "error", "-ss", "20", "-t", "4", "-i", path,
         "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "-"],
        capture_output=True).stdout
    if len(raw) < 48000:
        return -1.0
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / 48000)
    total = float(spec.sum())
    if total <= 0:
        return -1.0
    return float(spec[freqs > 15000].sum() / total)


def assert_ok(path: str, profile: str | None = None) -> None:
    """Raise unless every rule passes. Used on the publish path."""
    # Report the *measured* value, not just the rule name: the names are phrased
    # positively ("no clipping", "picture is not frozen"), so a list of failed
    # names read like a list of passes — an operator saw "below the standard:
    # loudness normalised; no clipping" and concluded the clip was fine.
    failed = [(n, d) for n, ok, d in check(path, profile) if not ok]
    if failed:
        raise SystemExit("clip below the standard: "
                         + "; ".join(f"{n} ({d})" if d else n for n, d in failed))


# Loudness a repair normalises to: the middle of the universal band, matching
# the masterer's -14 LUFS target, with the true-peak ceiling the floor demands.
REPAIR_TARGET_LUFS = -14.0
REPAIR_TRUE_PEAK = -1.5
# loudnorm's limiter works on the PCM; the AAC encode after it pushes
# inter-sample peaks back up, and on a long, wide-LRA source (a 72-min volume of
# 21 masters) loudnorm's dynamic mode misses its own target by more. Measured
# 2026-11-30: asked for -1.5 dBTP, wrote -0.7. So the repair measures the file it
# wrote and catches the overshoot with an oversampled limiter instead of trusting
# the filter.
REPAIR_LIMIT_DB = -1.2
REPAIR_ATTEMPTS = 3
REPAIR_PEAK_MARGIN = 0.2


def needs_audio_repair(path: str, profile: str | None = None) -> bool:
    """True when a clip's audio fails the loudness/peak floor (nothing else).

    Only the two audio rules are inspected, and the band is read straight from
    the profile rather than through `check()` — a clip that fails a *style* rule
    (frozen picture, missing caption) is a different problem a re-mux cannot fix,
    so it is left for the gate to refuse. When the file cannot be probed (ffprobe
    missing) this returns False and the gate fails closed, as it already does.
    """
    try:
        probe(path)
    except Exception:
        return False
    p = PROFILES.get(profile_for(path, profile) or "", {})
    if p.get("audio_required") is False:
        return False
    lufs, peak = loudness(path)
    if lufs is None or peak is None:
        return False
    lo, hi = _thresh(p, "lufs_min"), _thresh(p, "lufs_max")
    return not (lo <= lufs <= hi and peak <= FLOOR["true_peak_max"])


def repair_audio(path: str, out: str | None = None) -> str:
    """Re-normalise a clip's audio to the floor, copying the video untouched.

    Why this exists (K, 2026-11-18): a video rendered before a song master was
    re-mastered keeps the old, clipped audio. The floor gate then refuses it and
    the whole release batch goes red — three releases in a row shipped nothing
    (2026-11-16..18) because `song-14` carried +0.4 dBTP from a 2026-11-06
    render. Gemini's advice was to fix this at the source in the pipeline rather
    than re-render by hand: normalise the audio at the chokepoint, so a stale
    clip self-heals instead of blocking. The video stream is stream-copied, so
    this is fast and lossless for the picture.

    Writes to a temp file by default (never into `library/`, which
    `publish_media.py` sweeps to the release, so a repaired copy must not become
    a new asset) unless `out` is given, and returns the path that now clears the
    audio floor.

    A pass can miss even so. On a 75-minute join of 23 masters (Vol.22,
    2026-12-20) the constant-gain + limiter chain exhausted all three attempts
    and handed back a file still above the ceiling — the AAC encode and the
    decimation after the limiter add more inter-sample peak than the margin has
    room for — so the run burned 17 minutes and was refused anyway. The last
    resort is the chain every render lane uses (`loudnorm` then the limiter),
    which measured -2.2 dBTP on that same join, and the quieter of the two files
    is returned. When even that is not enough the caller's gate still refuses;
    this function never claims a file it did not measure.
    """
    import os
    import tempfile
    src = path
    if out is None:
        fd, out = tempfile.mkstemp(suffix=".fixed.mp4")
        os.close(fd)
    dst = out
    prof = PROFILES.get(profile_for(src) or "", {})
    lo, hi = _thresh(prof, "lufs_min"), _thresh(prof, "lufs_max")
    ceiling = FLOOR["true_peak_max"] - REPAIR_PEAK_MARGIN
    lufs, _peak = loudness(src)
    gain = REPAIR_TARGET_LUFS - (lufs if lufs is not None else REPAIR_TARGET_LUFS)
    limit = REPAIR_LIMIT_DB
    try:
        dur = probe(src)["seconds"]
    except Exception:  # noqa: BLE001
        dur = 0.0
    fade_out = f",afade=t=out:st={dur - 0.05:.2f}:d=0.05" if dur > 0.2 else ""
    for _ in range(REPAIR_ATTEMPTS):
        # A constant gain keeps the mix intact, and the limiter is what catches
        # the peaks; loudnorm's dynamic mode instead trades loudness away for
        # peaks (a dense master measured -17.9 LUFS, below the band).
        # A 20 ms fade removes the click a trimmed master starts and ends with;
        # that step is a broadband transient and it alone can hold the true peak
        # above the ceiling no limiter can reach (measured -0.2 dBTP on a file
        # whose audio was otherwise inside the band).
        filt = (f"afade=t=in:st=0:d=0.02,volume={gain:.2f}dB,aresample=192000,"
                # Limit at 4x so the true peak, not the sample peak, is what is
                # capped; `level=disabled` keeps the loudness the gain just set.
                f"alimiter=level=disabled:limit={_db_to_linear(limit):.4f}:"
                f"attack=5:release=50,aresample=48000{fade_out}")
        subprocess.run(
            [ffmpeg(), "-y", "-v", "error", "-i", src,
             "-c:v", "copy", "-af", filt, "-ar", "48000", "-ac", "2",
             "-c:a", "aac", "-b:a", "192k", dst], check=True)
        got_lufs, peak = loudness(dst)
        if peak is None or got_lufs is None:
            return dst
        if peak <= ceiling and lo <= got_lufs <= hi:
            return dst
        if peak > ceiling:
            limit -= (peak - ceiling) + 0.2
        else:
            gain += REPAIR_TARGET_LUFS - got_lufs

    got_lufs, peak = loudness(dst)
    if (peak is not None and got_lufs is not None
            and peak <= ceiling and lo <= got_lufs <= hi):
        return dst
    print(f"REPAIR: gain+limiter did not reach the ceiling (peak {peak} dBTP), "
          f"falling back to the lane chain", file=sys.stderr)
    alt = dst + ".lane.mp4"
    subprocess.run(
        [ffmpeg(), "-y", "-v", "error", "-i", src, "-c:v", "copy", "-af",
         f"afade=t=in:st=0:d=0.02,loudnorm=I={REPAIR_TARGET_LUFS:g}:"
         f"TP={REPAIR_TRUE_PEAK:g}:LRA=11,alimiter=limit=0.7:level=0,"
         f"aresample=48000{fade_out}",
         "-ar", "48000", "-ac", "2", "-c:a", "aac", "-b:a", "192k", alt],
        check=True)
    alt_lufs, alt_peak = loudness(alt)
    if alt_peak is not None and (peak is None or alt_peak < peak):
        os.replace(alt, dst)
        peak = alt_peak
    else:
        os.unlink(alt)
    if peak is None or peak > ceiling:
        print(f"REPAIR: could not bring the audio under the ceiling "
              f"(best {peak} dBTP) — the gate will refuse this clip",
              file=sys.stderr)
    return dst


def _db_to_linear(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _measure_loudnorm(src: str, *, target: float) -> dict:
    """First pass of a two-pass loudnorm: the source's own measurements."""
    out = subprocess.run(
        [ffmpeg(), "-hide_banner", "-i", src,
         "-af", f"loudnorm=I={target}:TP={REPAIR_TRUE_PEAK}:LRA=11:print_format=json",
         "-f", "null", "-"], capture_output=True, text=True)
    blob = out.stderr[out.stderr.rfind("{"):]
    blob = blob[:blob.rfind("}") + 1]
    return json.loads(blob)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--profile", choices=list(PROFILES),
                    help="override auto-detection by resolution")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        rows = check(a.clip, a.profile)
    except GateUnavailable as exc:
        # Exit 3 so a caller can tell "cannot measure" from "measured too low":
        # the first is a retry after installing the tool, the second is a refusal.
        print(f"GATE UNAVAILABLE — {exc}\ninstall ffmpeg/ffprobe, then re-run")
        return 3
    if a.json:
        print(json.dumps([{"rule": n, "ok": ok, "detail": d} for n, ok, d in rows],
                         ensure_ascii=False, indent=2))
    else:
        for n, ok, d in rows:
            print(f"  {'ok  ' if ok else 'FAIL'} {n:30s} {d}")
    bad = [n for n, ok, _ in rows if not ok]
    print(f"\n{'PASS' if not bad else 'FAIL'} — {len(rows)-len(bad)}/{len(rows)} rules")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
