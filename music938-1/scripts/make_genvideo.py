#!/usr/bin/env python3
"""Generate a real text-to-video clip with a free Hugging Face Space.

Rule #1: the backend is a public Gradio Space, not a paid API. It needs no key,
no login and no credit card. The model is LTX-Video (distilled), served by
Lightricks on ZeroGPU; a busy Space raises, and the caller sees the failure
instead of a silent paid fallback.

The Space makes short shots (the API allows 0.3-8.5 s). This script asks for
several shots, then stitches them with ffmpeg into one vertical clip. That is
the honest free route: one 2 s generation is not a music video, but four
consistent shots are a usable Short.

    python3 scripts/make_genvideo.py \
        --prompt "Thai singer silhouette in a neon-lit Bangkok alley at night, rain" \
        --shots 4 --out library/genvideo/demo.mp4

    python3 scripts/make_genvideo.py --prompt "..." --shots 4 --audio library/songs/song-54-khae-thoe-yim.mp3

The output is silent unless `--audio` is given. It is not uploaded anywhere;
this rail only produces the asset for review.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "library" / "genvideo"
SPACE = "Lightricks/ltx-video-distilled"
NEGATIVE = ("worst quality, inconsistent motion, blurry, jittery, distorted, "
            "text, watermark, logo, deformed hands")
STYLE = ("cinematic music video, 9:16 vertical, shallow depth of field, "
         "moody colour grading, film grain, smooth camera movement, "
         "no text, no watermark")


def _ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for cand in ("/workspace/ax-tools/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if Path(cand).exists():
            return cand
    raise SystemExit("ffmpeg not found")


def _probe(path: Path) -> float:
    ffprobe = str(Path(_ffmpeg()).with_name("ffprobe"))
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def generate_shot(prompt: str, out: Path, *, width: int, height: int,
                  seconds: float, seed: int) -> None:
    from gradio_client import Client

    client = Client(SPACE, verbose=False, token=os.environ.get("HF_TOKEN") or None)
    result = client.predict(
        prompt=f"{prompt}. {STYLE}",
        negative_prompt=NEGATIVE,
        input_image_filepath=None,
        input_video_filepath=None,
        height_ui=height,
        width_ui=width,
        mode="text-to-video",
        duration_ui=seconds,
        ui_frames_to_use=9,
        seed_ui=seed,
        randomize_seed=False,
        ui_guidance_scale=3.0,
        improve_texture_flag=True,
        api_name="/text_to_video",
    )
    video = result[0] if isinstance(result, (list, tuple)) else result
    if isinstance(video, dict):
        video = video.get("video") or video.get("path")
    if not video or not Path(str(video)).exists():
        raise RuntimeError(f"Space returned no video: {str(result)[:300]}")
    shutil.copy(str(video), out)


def stitch(shots: list[Path], out: Path, *, width: int, height: int,
           audio: Path | None = None) -> None:
    durations = [_probe(p) for p in shots]
    fade = 0.2
    inputs: list[str] = []
    for p in shots:
        inputs += ["-i", str(p)]
    if audio:
        inputs += ["-i", str(audio)]

    # xfade refuses inputs whose dimensions differ, and this rail mixes LTX
    # shots (512x896) with still-derived shots (1080x1920). Normalise every
    # input first, then dissolve; offsets use measured durations because the
    # Space returns 1.9 s for a 2 s request.
    parts: list[str] = []
    for i in range(len(shots)):
        parts.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,fps=30[v{i}n]")
    prev = "v0n"
    elapsed = 0.0
    for i in range(1, len(shots)):
        elapsed += durations[i - 1]
        offset = max(0.0, elapsed - fade * i)
        label = f"v{i}"
        parts.append(
            f"[{prev}][v{i}n]xfade=transition=fade:duration={fade}:"
            f"offset={offset:.3f}[{label}]")
        prev = label
    parts.append(f"[{prev}]format=yuv420p[vout]")
    filter_complex = ";".join(parts)

    cmd = [_ffmpeg(), "-y", "-v", "error", *inputs,
           "-filter_complex", filter_complex, "-map", "[vout]"]
    if audio:
        cmd += ["-map", f"{len(shots)}:a", "-shortest", "-c:a", "aac",
                "-b:a", "192k"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18",
            "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prompt", required=True,
                    help="scene description; style and no-text suffix are added")
    ap.add_argument("--out", help="output mp4 (default library/genvideo/gen-<timestamp>.mp4)")
    ap.add_argument("--shots", type=int, default=4,
                    help="number of 2 s shots to generate (default 4)")
    ap.add_argument("--seconds", type=float, default=2.0,
                    help="seconds per shot, 0.3-8.5 (default 2)")
    ap.add_argument("--width", type=int, default=512,
                    help="generation width (default 512)")
    ap.add_argument("--height", type=int, default=896,
                    help="generation height (default 896)")
    ap.add_argument("--out-width", type=int, default=1080)
    ap.add_argument("--out-height", type=int, default=1920)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--audio", help="optional audio file to mux under the clip")
    ap.add_argument("--keep-shots", help="directory to keep the raw shots")
    args = ap.parse_args()

    if not 0.3 <= args.seconds <= 8.5:
        ap.error("--seconds must be between 0.3 and 8.5")
    if args.shots < 1:
        ap.error("--shots must be at least 1")
    if args.width > 1280 or args.height > 1280:
        ap.error("the Space accepts at most 1280 px per side")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else OUT_DIR / f"gen-{stamp}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    keep = Path(args.keep_shots) if args.keep_shots else None
    if keep:
        keep.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        shots: list[Path] = []
        for i in range(args.shots):
            shot = (keep / f"shot-{i:02d}.mp4") if keep else tmp / f"shot-{i:02d}.mp4"
            print(f"  shot {i + 1}/{args.shots}: generating ...", flush=True)
            try:
                generate_shot(args.prompt, shot, width=args.width, height=args.height,
                              seconds=args.seconds, seed=args.seed + i)
            except Exception as exc:  # noqa: BLE001 - report the free-quota reason
                raise SystemExit(
                    f"shot {i + 1} failed: {exc}\n"
                    "The LTX Space is free but ZeroGPU quota is per IP/day. "
                    "Set HF_TOKEN to a free Hugging Face token for more quota, "
                    "or wait for the quota window to reset.") from exc
            shots.append(shot)
            print(f"    {shot} ({shot.stat().st_size // 1024} KiB)", flush=True)
            time.sleep(1)
        print(f"  stitching {len(shots)} shot(s) -> {out}", flush=True)
        stitch(shots, out, width=args.out_width, height=args.out_height,
               audio=Path(args.audio) if args.audio else None)

    meta = {
        "space": SPACE,
        "prompt": args.prompt,
        "shots": args.shots,
        "seconds_per_shot": args.seconds,
        "generation_size": [args.width, args.height],
        "output_size": [args.out_width, args.out_height],
        "audio": args.audio,
        "duration": round(_probe(out), 2),
        "bytes": out.stat().st_size,
    }
    out.with_suffix(".json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"done: {out} ({meta['duration']}s, {meta['bytes'] // 1024} KiB)")
    print(f"meta: {out.with_suffix('.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
