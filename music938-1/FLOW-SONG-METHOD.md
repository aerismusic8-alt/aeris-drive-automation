# AR's song method — Google Flow Music only

K, 2026-12-21: **"ไม่ต้องใช้ Suno เพราะเราใช้ Google Flow"**. Every new song
follows this path. No paid API, no Suno, no TTS substitute: a song is a real
singing model or it is not shipped.

## 1. Write the lyric file

Put the file in `lyrics/<number>-<slug>.txt` with this header:

```text
# TITLE: สะพานแห่งความไว้ใจ
# SUBTITLE: เพลงที่ 84 · อะคูสติกป็อป
# GENRE: pop
# MOOD: calm
# ARRANGEMENT: pop-acoustic-bridge
# TEMPO: 80
# KEY: C
# VOICE: female
```

Rules that keep the model singable:

- **30+ sung lines** — `flow_song.py` rejects a shorter file because the take
  falls below the 3.5-minute floor.
- **Hook = 4 short lines**, repeated in every chorus, plus a post-chorus and
  outro. The hook is the identity; do not rewrite it between choruses.
- **8 syllables per line** where possible; one line = one breath; Thai only.
  A Latin word makes Flow bend the Thai line around it.
- Section tags in written order: `[intro]`, `[verse]`, `[pre-chorus]`,
  `[chorus]`, `[post-chorus]`, `[bridge]`, `[outro]`.
- Pin a unique `# ARRANGEMENT:` id. Run `python3 scripts/arrangement.py --check`;
  two songs may never share an arrangement.

The reference example is `lyrics/84-saphan-haeng-khwam-wai-jai.txt`.

## 2. Render through Flow Music

```bash
cd music938-1
python3 scripts/flow_song.py 84-saphan-haeng-khwam-wai-jai
```

`flow_song.py` builds the style prompt from `# MOOD` + `# ARRANGEMENT` +
pentatonic scale, sends the lyrics to the signed-in Flow Music tab, waits for
the real audio, and files the master in `library/songs/`.

**Login:** Flow Music is login-only. K signs in as `aerismusic8@gmail.com`
through the cloud desktop; the agent never types a password. If the account
shows `Signed out`, the job is blocked — do not replace it with Piper/TTS or a
different paid service.

## 3. Gate before reporting

```bash
python3 scripts/arrangement.py --check
PYTHONPATH=/workspace/ax-tools/pylibs python3 tests/run.py
```

Report the actual artifact (file, duration, loudness), not the prompt. A green
test run without a song file is not a finished song.

## 4. Page / prompt for a new song

`work/showcase/saphan.html` is the reference page: short Flow style prompt,
full structure/performance notes, negative prompt, and copyable lyrics. Keep
the page Flow-specific; do not add Suno instructions.
