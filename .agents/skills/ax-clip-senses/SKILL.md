---
name: ax-clip-senses
description: Look at and listen to a clip instead of trusting a gate. Use when judging whether a rendered clip is actually good — a music video, Short, MV, karaoke or film — when a gate passes something that still looks or sounds wrong, before shipping anything to a channel, or when K asks "is this good?". Provides ops/watch_clip.py (frames on a contact sheet, cuts, sharpness, blur share) and ops/hear_clip.py (spectrogram, loudness curve, six-band balance, vocal band, stereo width, tempo, key), plus what each number means and the thresholds measured on our own clips.
---

# Clip senses — eyes and ears for a gate that cannot see

`ops/clip_standard.py` measures a file. It cannot tell that a frame is a blurred
duplicate, that a caption is unreadable on a phone, or that a mix has no top end.
Those are the failures that make a passing clip worthless, and they are exactly
the ones a person notices in two seconds.

This skill is how to notice them too.

## Look

```bash
python3 ops/watch_clip.py clip.mp4 --frames 8 --out /tmp/watch
# then open /tmp/watch/sheet.png with the file viewer
```

The sheet is one frame per detected cut plus an even spread, with the timestamp
under each. Read it left to right and ask the questions a viewer asks:

- **Is this one picture held for the whole clip?** `0 cuts` in the header means
  yes, and a music clip that never cuts is a slide, not a video.
- **Is the whole frame used?** A 16:9 still pasted into a 9:16 frame leaves a
  blurred fill below it — the `dull%` column says how much of the frame that is.
- **Can the text be read at phone size?** If the caption is smaller than the
  frame's width divided by 15, it is decoration, not a caption.
- **Is anything cut off at an edge?** Look, do not measure.

Measured on 2026-12-03, two clips of ours:

| clip | sharp_med | dull% | what it looked like |
| --- | --- | --- | --- |
| `short-song-h1-01` (passes 15/15) | **1.6** | **77%** | one still, blurred duplicate under it, giant blurred title |
| `song-29` (cover-art video) | 13.0 | 24% | a sharp illustration, as intended |

`sharp_med` is the median Laplacian per block; below ~4 the frame is mostly out
of focus. `dull%` is the share of blocks far below the frame's own p90 — the
blurred-fill detector.

## Listen

```bash
python3 ops/hear_clip.py clip.mp4 --out /tmp/hear
# then open /tmp/hear/spectrogram.png and /tmp/hear/loudness.png
```

I do not receive audio. The spectrogram is the substitute: time on the x axis,
frequency on the y axis (low at the bottom), brightness is level in dBFS. What to
look for:

- **A dark top band** = no air (nothing above 5 kHz). Cymbals, breath and
  sibilance live there; a mix without them sounds like it is behind a curtain.
- **A bright, dense middle** = mid-heavy and boxy.
- **Vertical stripes** are the beat. If the stripes stop moving in the second
  half, the arrangement stopped.
- **The loudness curve** should breathe: a flat line is a loop, not a song.

The numbers that go with it, and the band split they are read against:

| measure | what it means | our clip 2026-12-03 |
| --- | --- | --- |
| `bands_pct` | energy share per band | low-mid 43% + mid 34% = 77% in 250-2000 Hz |
| `presence 2-5k` | vocal bite, consonant clarity | 3.4% (a modern mix is 8-15%) |
| `air 5-11k` | openness | **0.5%** — effectively none |
| `stereo_correlation` | 1.0 = mono, 0.0 = very wide | 0.77 |
| `crest_db` | peak vs average; <8 is squashed | 15.5 |
| `vocal_band_pct` | share of energy where a voice sits | 80% |
| `tempo_bpm`, `key` | what the arrangement is doing | 68 bpm, F major |

## The workflow

1. Gate first (`ops/clip_standard.py`) — it is cheap and catches the mechanical.
2. Then look and listen. A gate pass is permission to be judged, not a verdict.
3. Write what you saw into the ledger, with the measurement:
   `python3 ops/self_dev.py --record <gap> --change "..." --metric before=… after=… --verify "<cmd>"`
4. If the defect is systematic, fix the renderer and pin it with a test — not
   just this clip.

## What this cannot do

- I cannot hear. Two clips with identical spectrograms can sound different to a
  person; timbre, tuning and vocal performance are not visible this way.
- I cannot judge a lyric. The words are text; read them.
- Frames are 300 px wide on the sheet. Fine detail — a stray hair, a watermark,
  a slightly wrong face — needs a full-size grab of that timestamp:
  `ffmpeg -nostdin -y -ss <t> -i clip.mp4 -frames:v 1 full.png`.

## Traps that cost real time

- **ffmpeg blocks on stdin** when it is not a terminal. Always `-nostdin` and
  `stdin=subprocess.DEVNULL`, or the call hangs forever with no error.
- **`-y` is required** when writing over an existing file; with stdin closed
  ffmpeg answers "no" to the overwrite prompt and writes nothing.
- **Do not auto-scale a spectrogram** to its own min/max: every clip becomes the
  same saturated sheet. Normalise by n/2 and use a fixed -80..0 dBFS window.
- **A fixed-height contact sheet crops 9:16 frames** to their top third and hides
  the caption band, which is where the defect is.
