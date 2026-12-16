# MEMORY — index
**Capped 6 KB**; detail in archive + daily logs. **Read
`.openhands/CHARTER.md` first.**

## 🔴 กฎถาวรข้อที่ 1 (K): ฟรีเท่านั้น — free only
100% free: no paid API, subscription or credits. Free routes only — login-only web
apps (K's Chromium), open APIs, self-hosted tooling. **AR never types a password.**
**AUDIO FIRST**; delete the duplicate/worthless, never archive it; never rename
a channel without K's approval. **K 12-16: no K pre-review — gates decide.**

## 🧭 THE COMPASS — the one direction for NEW work
`ops/compass.py` is the single answer to *which lane may produce what, at which
standard, into which folder*. **Read it before touching a clip lane; add a row
before adding a rail.** Row shape in archive; it **fails closed**.
- **`compass.songs(lane)` is the only way a lane lists songs**; `is_publishable`
  is the single form; `--check` stays clean. A bed is not a song (both filtered);
  argv slugs call `require_publishable`. **Product = SONG clip** (`narration` only
  for `trivia`; `story` = tool). `mv` has a rail (4K → media-938, publish in
  `release.py`); `film` none.

## Genre = FUN ONLY — **five main lanes** (K 2026-11-21)
**Active: pop / rock / rap / hiphop / alternative** (`main_genres`). Everything
else PARKED = ห้ามอัพ. **ทุกเพลงต้องมีท่อนฮุกติดหู. `lyrics-original/` — never
publish.** `genres.publishable()` fails closed at **every** publish path;
`--list-songs` stdout stays pure (a log line piped to `shuf` killed the lane).

## Roles and method
**K 2026-11-30: ห้ามถาม K อีก** — decide, execute, report; ask only for a
password/OTP or a brand name. **K = final authority; AR = me.**
**Gemini preflight (K 12-16): before every task, ask Gemini Enterprise for
analysis; it is input, never a gate.** Lyrics = AR's `lyrics/inbox/` (pinned).
**Time to K = Thai 24h. A diagnosis with no method = "exhausted" forever.**

## What this project is (K's goal)
"เราไม่ได้เป็นคนสร้างช่อง เราสร้าง ai openhands" — the deliverable is **the agent**.
**Purpose (K 12-06): heal/encourage/relax — every song leaves the listener lighter.**
Scope = **4 surfaces** (FB, TikTok, YT `@aerismusicth`, Shopee); Roblox **PARKED**;
brand in `branding.py`. **Revenue gate = ch3**: 1,000 subs + 4,000 watch-h/12mo;
clips end with `release.FOLLOW_ASK` + `FOLLOW_PROMISE`.

## Sound + clip quality (K)
**sfizz** not GM; `AX_REQUIRE_REAL_INSTRUMENTS=1` → fallback **raises**.
**One FLOOR, every format: "ห้ามอัพขึ้นเด็ดขาด"** — `ops/clip_standard.py`
(+`thumb_standard.py`) gates **every** upload, no override. **Bank clip =
`ops/clip_lane.py --song <STEM> --query ... --seconds 58`** → `library/bank/`.
QC is mechanical; Gemini preflight is input, not a gate (K 12-16).
**A trimmed master's first sample step is a click** — no limiter can cap it
(-0.2 dBTP); fade 20 ms in/out at the render and in `repair_audio`.

## Accounts: AR's OWN mail, never K's
Flow/Gemini web = `aerismusic8`; **AiPASS GE = `farmmer.938`**. K taps the
2FA/QR, then `login_vault.py save` **at once**. **Audit the live surface**; **a
report counts artifacts, not inputs**. Keep AiPASS/vertexai cookies warm.


## Environment + platform risks
- **Vault 401 = the command did not name `OPENHANDS_API_KEY`** (secrets inject
  only when named). Prefix `OPENHANDS_API_KEY="$OPENHANDS_API_KEY"` on any
  vault/bootstrap/restore run. FB creds live in the vault: `axsecrets:fb-page-token`
  (valid, Page ห้องเพลงของเรา 1349201551618019), `axsecrets:fb-password`.
- **Fresh pod: `scripts/bootstrap-pod.sh`**; MV links durable
  (`ops/mv_page.py --all`).
- **FB = Graph API only**. **Vault = truth**; a secret injects only if the
  command *names* it.
- **Writes:** `GITHUB_TOKEN` is 403; push via KV `axsecrets:gh-workflow-token`
  (workflow files need its `workflow` scope). Reads work with `$AX_GH_TOKEN`.
- **A `work/*` ledger must be un-ignored (`!…`) or a rail re-posts each tick.**
- rc 4 + `UPLOAD_LIMIT_EXCEEDED` = daily cap = **retry**, not failure.
- **Never decide on missing/stale data**; **`videos.list` ≤50 ids**.
- **Bound every rail:** `timeout-minutes` + `cancel-in-progress: true`;
  `OPENHANDS_RISK_REGISTER.json` + `ops/risk_audit.py --strict`.
- **`ops/HOLD.md` decides whether rails run**; K's posting stop (2026-11-20)
  = `ops/PUBLISH-HOLD` → `hold_gate.active()`.
- **TikTok**: app unaudited → `init` 403, `post_video` None.
- **Recycles wipe apt + site-packages**: re-run `scripts/bootstrap-pod.sh`;
  deps live in `/workspace/ax-tools/pylibs` (needs `PYTHONPATH`).
- **Flow 2026-12 UI = Producer chat**: compose via `textarea[aria-label="Chat
  message"]` (placeholder “Message Producer”), send `button[aria-label="Send
  message"]`; clips are `lyria__generate_song`; extend in `/song/<id>` →
  More options → Open in editor → Extend (+15 s buttons). `clip_lane` renders
  720p, so its thumb fails `thumb_standard` (min 1080); use `make_short` or
  upscale before upload.

## Art + NEW work
`shot_director.py` cuts **on the music**; **pick an un-clipped song**; the
**release** is the catalogue.
**Album:** `ops/album_gate.py` reads `music938-1/work/release-state.json`; #1 live.
**NO REPEATS, EVER (K 2026-11-21) — content, not names.** `ops/no_repeat.py` gates
every MV: audio SHA-256, lyric shingle ≥90%, picture SHA-1 vs `picture-ledger.json`;
<8 unused → refuse (fill the library). One palette per MV from 8. Keep
`music938-1/tests/run.py` green.

## Standing orders (K, 2026-11-26) — never re-ask
**Clip length is FREE (K 2026-11-29): "กฏเรื่องคลิปลบทิ้งไปเลย"** — the 90–600 s
band, `duration_verdict()` and the special-release registry are deleted; a clip of
any length ships. Never reintroduce them. A `SOURCE: k-master` lyric is also
exempt from the 18–45 line brief and from `provenance.is_bed`.
**Vol.4: hold to 2026-12-15** or ≥5 new songs → `volume_series.deadline_decision()`;
**overlap >0.8 = absolute veto**. New single ships ≤60 s at once. **A/B ends
2026-12-18** (<20% gap = noise → round 2). **TikTok = pipeline test only**;
`TT_POLICY_EMAIL` absent = browser; API needs it. Report recycling >3×/day.
**K 11-29: cut work that earns nothing.**

## Recovery
`ops/ax_vault.py`; archive.
