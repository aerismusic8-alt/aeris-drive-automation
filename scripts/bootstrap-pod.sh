#!/usr/bin/env bash
# One command to make a fresh pod able to run AR's work.
#
# The pod is disposable: a recycle wipes $HOME, /tmp and every pip package, so a
# rail that was green dies with `ModuleNotFoundError`. This restores everything
# from requirements.txt into /workspace (which survives a recycle), installs the
# system tools, and runs the readiness check. Idempotent — run it after every
# recycle, or first thing in a new session.
#
#   scripts/bootstrap-pod.sh            # restore, then report readiness
#   scripts/bootstrap-pod.sh --check    # report only, install nothing
set -u

REPO=$(cd "$(dirname "$0")/.." && pwd)
PYLIBS=/workspace/ax-tools/pylibs
BIN=/workspace/ax-tools/bin
PW_BROWSERS=/workspace/ax-tools/pw-browsers
CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

# --- python deps, installed UNDER /workspace so a recycle keeps them ---
if [ "$CHECK_ONLY" = 0 ]; then
  mkdir -p "$PYLIBS"
  if [ -f "$REPO/requirements.txt" ]; then
    echo "[bootstrap] python deps -> $PYLIBS"
    python3 -m pip install -q --target="$PYLIBS" -r "$REPO/requirements.txt" 2>&1 | tail -3
  else
    echo "[bootstrap][warn] requirements.txt missing; falling back to the known set"
    python3 -m pip install -q --target="$PYLIBS" \
      g4f ddgs trafilatura numpy pillow pythainlp mido edge-tts imageio-ffmpeg \
      fonttools playwright websocket-client cryptography PyNaCl fastmcp \
      web3 eth-account pytest 2>&1 | tail -3
  fi
  # A .pth in site-packages makes every `python3` find the durable libs with no
  # PYTHONPATH export, so an unattended rail cannot miss them.
  # site-packages is root-owned on this image (the first attempt at this pod
  # failed with Permission denied), so the pointer falls back to user-site,
  # which Python does read (ENABLE_USER_SITE=True) but which lives in $HOME and
  # is therefore rewritten per pod. Judge the result by importing, not by the
  # file existing: a .pth in a directory Python never reads looks identical.
  PTH=""
  for SITE in $(python3 -c 'import site; print(" ".join(site.getsitepackages()))') \
              "$(python3 -m site --user-site)"; do
    mkdir -p "$SITE" 2>/dev/null || continue
    [ -w "$SITE" ] || continue
    if echo "$PYLIBS" > "$SITE/ax-pylibs.pth" 2>/dev/null; then
      PTH="$SITE/ax-pylibs.pth"; break
    fi
  done
  if env -u PYTHONPATH python3 -c "import numpy" 2>/dev/null; then
    echo "[bootstrap] pth -> ${PTH:-already importable without one}"
  else
    echo "[bootstrap][warn] durable libs are not importable without PYTHONPATH"
    echo "[bootstrap][warn] fix: export PYTHONPATH=$PYLIBS"
  fi

  # The `playwright` package is not the browser. `browser.connect()` launches its
  # own headless Chromium when no desktop is up, and without the binary it dies at
  # the first step — which is why 2026-12-29 needed a hand-installed chromium
  # before Flow could be driven. The binaries live on /workspace so a recycle does
  # not re-download ~130 MB, and the install is a no-op once they are there.
  export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$PW_BROWSERS}"
  if python3 -c "import playwright" 2>/dev/null; then
    mkdir -p "$PLAYWRIGHT_BROWSERS_PATH"
    echo "[bootstrap] chromium -> $PLAYWRIGHT_BROWSERS_PATH"
    python3 -m playwright install chromium 2>&1 | tail -2 \
      || echo "[bootstrap][warn] chromium install failed; only the desktop route will work"
  else
    echo "[bootstrap][warn] playwright package missing; skipped the chromium install"
  fi
fi

# --- system tools (apt; a recycle keeps /usr, so usually a no-op) ---
if [ "$CHECK_ONLY" = 0 ]; then
  missing=""
  for c in ffmpeg fluidsynth xvfb x11vnc websockify; do
    command -v "$c" >/dev/null 2>&1 || missing="$missing $c"
  done
  # Thai fonts are a *silent* failure: the SVG renderer substitutes a font with no
  # Thai glyphs and every label becomes tofu. ax_readiness.py checks tlwg dirs.
  if ! ls /usr/share/fonts/*/tlwg/*.ttf >/dev/null 2>&1 \
     && ! ls /usr/share/fonts/*/tlwg/*.otf >/dev/null 2>&1; then
    missing="$missing thai-fonts"
  fi
  if [ -n "$missing" ]; then
    echo "[bootstrap] apt install:$missing"
    sudo apt-get update -qq && sudo apt-get install -y -qq \
      ffmpeg fluidsynth fluid-soundfont-gm musescore-general-soundfont \
      fonts-thai-tlwg-ttf fonts-thai-tlwg-otf \
      xvfb openbox x11vnc websockify 2>&1 | tail -2
  fi
  # apt lives in /usr, which a pod recycle wipes; /workspace survives. Keep a
  # runnable ffprobe there so a test run after a recycle does not die before
  # bootstrap can reinstall. The wrapper carries the matching shared libraries.
  if command -v ffprobe >/dev/null 2>&1; then
    mkdir -p "$BIN" /workspace/ax-tools/lib/ffprobe
    ldd "$(command -v ffprobe)" | awk '/=> \// {print $3} /^\// {print $1}' \
      | sort -u | while IFS= read -r lib; do
        [ -n "$lib" ] && cp -L "$lib" /workspace/ax-tools/lib/ffprobe/
      done
    cp -L "$(command -v ffprobe)" "$BIN/ffprobe.bin"
    printf '%s\n' '#!/bin/sh' \
      'LD_LIBRARY_PATH=/workspace/ax-tools/lib/ffprobe${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}' \
      'export LD_LIBRARY_PATH' \
      'exec /workspace/ax-tools/bin/ffprobe.bin "$@"' > "$BIN/ffprobe"
    chmod +x "$BIN/ffprobe"
  fi
  # Only ffprobe/fluidsynth were persisted, so a recycle left ffprobe working but
  # ffmpeg missing and the produce render died at the first conversion (measured
  # 2026-12-23). Persist the apt ffmpeg with its libraries like ffprobe above — NOT
  # the imageio-ffmpeg static build: its loudnorm (v9) overshoots the -1.0 dBTP floor
  # (a master came out -0.7 dBTP), while apt's 7.1.6 holds it. Only fall back to the
  # static build when no apt ffmpeg exists at all.
  if [ ! -x "$BIN/ffmpeg" ]; then
    if command -v ffmpeg >/dev/null 2>&1; then
      mkdir -p "$BIN" /workspace/ax-tools/lib/ffmpeg
      ldd "$(command -v ffmpeg)" | awk '/=> \// {print $3} /^\// {print $1}' \
        | sort -u | while IFS= read -r lib; do
          [ -n "$lib" ] && cp -L "$lib" /workspace/ax-tools/lib/ffmpeg/
        done
      cp -L "$(command -v ffmpeg)" "$BIN/ffmpeg.bin"
      printf '%s\n' '#!/bin/sh' \
        'LD_LIBRARY_PATH=/workspace/ax-tools/lib/ffmpeg${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}' \
        'export LD_LIBRARY_PATH' \
        'exec /workspace/ax-tools/bin/ffmpeg.bin "$@"' > "$BIN/ffmpeg"
      chmod +x "$BIN/ffmpeg"
    else
      static_ff=$(ls /workspace/ax-tools/pylibs/imageio_ffmpeg/binaries/ffmpeg-* 2>/dev/null | head -1)
      [ -n "$static_ff" ] && ln -sf "$static_ff" "$BIN/ffmpeg"
    fi
  fi
  if command -v fluidsynth >/dev/null 2>&1; then
    mkdir -p "$BIN" /workspace/ax-tools/lib/fluidsynth
    ldd "$(command -v fluidsynth)" | awk '/=> \// {print $3} /^\// {print $1}' \
      | sort -u | while IFS= read -r lib; do
        [ -n "$lib" ] && cp -L "$lib" /workspace/ax-tools/lib/fluidsynth/
      done
    cp -L "$(command -v fluidsynth)" "$BIN/fluidsynth.bin"
    printf '%s\n' '#!/bin/sh' \
      'LD_LIBRARY_PATH=/workspace/ax-tools/lib/fluidsynth${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}' \
      'export LD_LIBRARY_PATH' \
      'exec /workspace/ax-tools/bin/fluidsynth.bin "$@"' > "$BIN/fluidsynth"
    chmod +x "$BIN/fluidsynth"
  fi
  if [ -d /usr/share/sounds/sf3 ] || [ -d /usr/share/sounds/sf2 ]; then
    mkdir -p /workspace/ax-tools/soundfonts
    cp -L /usr/share/sounds/sf3/* /workspace/ax-tools/soundfonts/ 2>/dev/null || true
    cp -L /usr/share/sounds/sf2/* /workspace/ax-tools/soundfonts/ 2>/dev/null || true
  fi
  if [ -d /usr/share/fonts/truetype/tlwg ]; then
    mkdir -p /workspace/ax-tools/fonts/tlwg/truetype \
      /workspace/ax-tools/fonts/tlwg/opentype
    cp -L /usr/share/fonts/truetype/tlwg/* \
      /workspace/ax-tools/fonts/tlwg/truetype/ 2>/dev/null || true
    cp -L /usr/share/fonts/opentype/tlwg/* \
      /workspace/ax-tools/fonts/tlwg/opentype/ 2>/dev/null || true
  fi
fi

# --- readiness: prove it, do not claim it ---
echo
echo "[bootstrap] readiness:"
cd "$REPO"
python3 ops/ax_readiness.py 2>&1 | tail -30 || true
echo
DESKTOP="$REPO/.agents/skills/ax-cloud-desktop/scripts/bootstrap.py"
if [ -f "$DESKTOP" ]; then
  if [ "$CHECK_ONLY" = 1 ]; then
    echo "[bootstrap] cloud desktop status:"
    python3 "$DESKTOP" --status || true
  else
    echo "[bootstrap] cloud desktop (Xvfb/Chromium/CDP + saved login):"
    python3 "$DESKTOP" || true
  fi
fi
if env -u PYTHONPATH python3 -c "import numpy" 2>/dev/null; then
  echo "[bootstrap] python libs: importable without PYTHONPATH"
else
  echo "[bootstrap] python libs: NOT importable without PYTHONPATH ($PYLIBS)"
fi
echo
echo "[bootstrap] done."
