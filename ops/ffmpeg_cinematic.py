#!/usr/bin/env python3
"""Cinematic motion clip from stills/footage with FFmpeg (free fallback).

Use when GE (Gemini Enterprise) video generation is unavailable or its quota is
exhausted. Produces a film-graded Ken Burns / push-in montage: supersampled
zoompan (no jitter), smoothstep easing, golden-hour grade, bloom, vignette,
film grain, crossfades, 60 fps, x264 slow/crf and loudnorm audio.

Example:
  python3 ops/ffmpeg_cinematic.py --images a.jpg b.jpg c.mp4 --out clip.mp4 \
      --music work/bed.m4a --shot 5 --fade 0.75
"""
import argparse, os, subprocess, sys, tempfile

GRADE = ("colortemperature=temperature=4400:mix=0.8,"
         "colorbalance=rs=0.03:bs=-0.05:rh=0.06:gh=0.03:bh=-0.06,"
         "eq=saturation=1.12:gamma=1.03:contrast=1.05")

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".m4v")


def ease_terms(n):
    return f"(pow((on/{n}),2)*(3-2*(on/{n})))"


def build_chain(pre, z, x, y, w, h, ss=2):
    sw, sh = w * ss, h * ss
    return (f"[0:v]{pre}scale={sw}:{sh}:force_original_aspect_ratio=increase,"
            f"crop={sw}:{sh},setsar=1,format=yuv444p,"
            f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={sw}x{sh}:fps={FPS},"
            f"scale={w}:{h}:flags=lanczos,setsar=1,{GRADE},format=gbrp,"
            f"split=2[ba][bb];[ba]gblur=sigma=16[bg];"
            f"[bb][bg]blend=all_mode=screen:all_opacity=0.30,"
            f"format=yuv420p,vignette=angle=PI/4.2,"
            f"scale=in_range=full:out_range=tv,format=yuv420p")


def render_shot(src, out, dur, push, w, h):
    n = int(dur * FPS)
    e = ease_terms(n)
    z = f"min(1.16,1+0.16*{e})" if push else f"max(1.0,1.16-0.16*{e})"
    x = "iw/2-(iw/zoom/2)"
    y = "ih/2-(ih/zoom/2)"
    is_video = src.lower().endswith(VIDEO_EXT)
    pre = "fps=60," if is_video else ""
    fc = build_chain(pre, z, x, y, w, h)
    if is_video:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-t", str(dur), "-i", src]
    else:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-loop", "1", "-framerate", str(FPS), "-t", str(dur), "-i", src]
    cmd += ["-filter_complex", fc, "-map", "0:v", "-r", str(FPS),
            "-c:v", "libx264", "-preset", "slow", "-crf", str(CRF),
            "-pix_fmt", "yuv420p", "-color_range", "tv", "-t", str(dur), out]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        print(p.stderr[-800:]); sys.exit(1)


def main():
    global FPS, CRF
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--music")
    ap.add_argument("--shot", type=float, default=5.0)
    ap.add_argument("--fade", type=float, default=0.75)
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--crf", type=int, default=18)
    a = ap.parse_args()
    FPS, CRF, W, H = a.fps, a.crf, a.width, a.height

    tmp = tempfile.mkdtemp(prefix="cine_")
    clips = []
    for i, src in enumerate(a.images):
        out = os.path.join(tmp, f"shot{i}.mp4")
        render_shot(src, out, a.shot, push=(i % 2 == 0), w=W, h=H)
        clips.append(out)
        print("shot", i, "ok", flush=True)

    n = len(clips)
    total = a.shot * n - a.fade * (n - 1)
    inputs = []
    for c in clips:
        inputs += ["-i", c]
    if a.music:
        inputs += ["-i", a.music]

    if n == 1:
        vchain = "[0:v]"
    else:
        parts, prev = [], "[0:v]"
        for i in range(1, n):
            off = a.shot * i - a.fade * i
            lab = f"[x{i}]"
            parts.append(f"{prev}[{i}:v]xfade=transition=fade:duration={a.fade}:offset={off:.3f}{lab}")
            prev = lab
        vchain = ";".join(parts) + ";" + prev
        vchain = vchain.rstrip(";")

    vfade = (f"{vchain}noise=alls=9:allf=t+u,fade=t=in:st=0:d=0.5,"
             f"fade=t=out:st={total-0.6:.2f}:d=0.6,"
             f"scale=in_range=full:out_range=tv,format=yuv420p[v]")
    if a.music:
        aidx = n
        afilter = (f"[{aidx}:a]atrim=0:{total:.2f},asetpts=N/SR/TB,volume=0.85,"
                   f"loudnorm=I=-14.5:TP=-2.5:LRA=9,alimiter=limit=0.62:level=0,"
                   f"aresample=48000,aformat=channel_layouts=stereo[a]")
    else:
        afilter = (f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                   f"atrim=0:{total:.2f}[a]")

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", vfade + ";" + afilter,
           "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "slow", "-crf", str(CRF), "-tune", "film",
           "-pix_fmt", "yuv420p", "-color_range", "tv", "-r", str(FPS),
           "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.2f}",
           "-movflags", "+faststart", a.out]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        print(p.stderr[-800:]); sys.exit(1)
    print("built", a.out, f"{total:.2f}s")


if __name__ == "__main__":
    main()
