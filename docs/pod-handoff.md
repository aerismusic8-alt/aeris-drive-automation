# Pod handoff — what survives a move, and what a new pod must do

Written 2026-12-05 before moving pods. Everything below was measured in the pod
that wrote it, not recalled.

## Already durable (a new pod gets it for free)

| Thing | Where | State |
| --- | --- | --- |
| Code + tests | `main` @ `0012250` | pushed |
| The 92 masters, repaired | release `media-938`, `songs/` | 59 assets replaced |
| Picture library, clips | release `media-938` | unchanged |
| Session/profile state | `ops/login_vault.py` | vault unreachable from this pod (401) |
| Channel tokens | account secrets | **not in this account** (`YT_CH*` 4/4 authenticated elsewhere) |

`music938-1/scripts/pull_media.py` restores every media asset, so the fixed
masters come back automatically. Nothing in `music938-1/work/` is needed to
continue — the ledgers rebuild from the release.

## What a new pod must run, in order

```bash
git clone https://github.com/aerismusic8-alt/aeris-drive-automation
cd aeris-drive-automation
scripts/bootstrap-pod.sh          # apt: ffmpeg fluidsynth soundfonts thai fonts; pip deps
python3 ops/brief.py              # live state, read from artifacts
music938-1/scripts/pull_media.py  # masters + clips + pictures
```

`bootstrap-pod.sh` is what turns a bare pod into one that can build: without it
`ffmpeg` is missing (only the pip `static_ffmpeg` wheel is present) and there is
no `fluidsynth`/`FluidR3_GM.sf2`.

## Measured readiness after bootstrap (this pod)

```
[PASS] tools          14/14 scripts
[PASS] python deps    missing=none
[PASS] system deps    ffmpeg=/usr/bin/ffmpeg thai_fonts=116
[PASS] publish path   uploader reachable
[FAIL] channel tokens secrets=NONE authenticated=4/4
verdict: 83% ready — can BUILD an episode: YES, can POST to YouTube: NO
```

The only failing item is account-scoped credentials, which a pod move does not
change.

## The one open quality item, with its real cause

**34 masters still carry a 15 kHz encoder cliff.** Re-encoding cannot restore
them, and local synthesis is not the answer either:

- `music938-1/scripts/make_song.py` is **retired** — it refuses to run without
  `--retired-engine` and its output is the Piper TTS-reshaped-to-melody that K
  rejected ("งานเพลงแบบนี้คือล้มเหลวมากๆ").
- The live rail is `music938-1/scripts/build_songs.py` → **Flow Music**, a
  login-only web app on K's account, rate-limited (`429`, no `Retry-After`), and
  driven through the cloud desktop (`.agents/skills/ax-cloud-desktop/`).

So the fix needs a pod where the Flow Music session is restored from the vault,
and it costs a long browser batch. Before spending that, measure one Flow Music
download with `ops/listen.py measure` — if the service itself serves 16 kHz, the
cliff is inherent to the source and the "defect" is a delivery-format choice, not
something a re-render cures.

## What was fixed here, so a new pod does not redo it

- `ops/listen.py` — BS.1770 loudness, 4x true peak, flat-top clipping, encoder
  cliff, mono correlation, PEAQ-style proxy, BS.1116 A/B/X page.
- `ops/fix_masters.py` — mid/side narrow + two-pass loudnorm; 59 masters
  rewritten, 0 failures, originals in `work/masters-before/` (pod-local).
- `audio.mono_correlation()` + the guard in `make_song.py` (harmless there now
  that the script is retired; the same guard belongs in `build_songs.py` when the
  Flow Music rail is next touched).
