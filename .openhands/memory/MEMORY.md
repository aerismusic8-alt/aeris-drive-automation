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
  is the single form; `--check` clean. A bed is not a song. **Product = SONG clip**
  (`narration` only for `trivia`; `story` = tool). `mv` has a rail (4K → media-938);
  `film` none.

## Genre = FUN ONLY — **five main lanes** (K 2026-11-21)
**Active: pop / rock / rap / hiphop / alternative** (`main_genres`). Everything
else PARKED = ห้ามอัพ. **ทุกเพลงต้องมีท่อนฮุกติดหู. `lyrics-original/` — never
publish.** `genres.publishable()` fails closed at **every** publish path;
`--list-songs` stdout stays pure (a log line piped to `shuf` killed the lane).

## Roles and method
**K 2026-11-30: ห้ามถาม K อีก** — decide, execute, report; ask only for a
password/OTP or a brand name. **K = final authority; AR = me.**
**Gemini preflight (K 12-16): every task, routed (`ops/gemini_models.py`); input,
never a gate.** Routes: trading 3.1 Pro, shopee 4 Neon, social 3.8 Flash, system
3.1 Pro, creative 3.5 Flash, routine 3.8 Flash. Ledger `ops/analysis/`.
Lyrics = AR's `lyrics/inbox/` (pinned).
**Time to K = Thai 24h. No method = "exhausted" forever.**

## What this project is (K's goal)
"เราไม่ได้เป็นคนสร้างช่อง เราสร้าง ai openhands" — the deliverable is **the agent**.
**Purpose (K 12-06): heal/encourage/relax — leave the listener lighter.**
Scope = **4 surfaces** (FB, TikTok, YT `@aerismusicth`, Shopee); Roblox **PARKED**;
brand in `branding.py`. **Revenue gate = ch3**: 1,000 subs + 4,000 watch-h/12mo; clips end with
`release.FOLLOW_ASK` + `FOLLOW_PROMISE`.

## Sound + clip quality (K)
**sfizz** not GM; `AX_REQUIRE_REAL_INSTRUMENTS=1` → fallback raises.
**One FLOOR, every format: "ห้ามอัพขึ้นเด็ดขาด"** — `ops/clip_standard.py`
(+`thumb_standard.py`) gates **every** upload, no override. **Bank clip =
`ops/clip_lane.py --song <STEM> --seconds 58`** → `library/bank/` (archive).
QC is mechanical; Gemini preflight is input, not a gate (12-16).
Master trimming + clicks → archive.

## Accounts: AR's OWN mail, never K's
Flow/Gemini web = `aerismusic8`; **AiPASS GE = `farmmer.938`**. K taps the
2FA/QR, then `login_vault.py save` **at once**. **Audit the live surface**; **a
report counts artifacts, not inputs**. Keep AiPASS/vertexai cookies warm.
**A dead Google/Flow session is revivable — never call it K-only** (12-27):
`ops/session_guard.py --check` → `--no-push` → `check_login.py` for identity.


## Environment + platform risks
- **Vault KV auth:** `OPENHANDS_API_KEY` as `X-Session-API-Key` (Bearer 401s);
  `login_vault restore` needs `AX_VAULT_BOOTSTRAP` named. FB creds in vault (archive).
- **Fresh pod: `scripts/bootstrap-pod.sh`**; MV links durable (`ops/mv_page.py`).
- **FB = Graph API only**. **Vault = truth**; a secret injects only if the
  command *names* it.
- **Writes:** `$AX_GH_TOKEN` pushes (scopes `gist, read:org, repo`). KV
  `gh-workflow-token` **dead 401**. No `workflow` scope → a `.github/workflows/`
  push is rejected; fix the script.
- **A `work/*` ledger must be un-ignored (`!…`) or a rail re-posts each tick.**
- rc 4 + `UPLOAD_LIMIT_EXCEEDED` = daily cap = **retry**, not failure.
- **Never decide on missing/stale data**; **`videos.list` ≤50 ids**.
- **Watch-hours = `report.watch_hours()`**: YouTube **Analytics API** (28d, the
  plain `youtube` scope works) — the desktop scrape is only a fallback (12-27).
  That API also gives per-video AVD/AVP, traffic sources, devices.
- **Bound every rail:** `timeout-minutes` + `cancel-in-progress: true`;
  `OPENHANDS_RISK_REGISTER.json` + `ops/risk_audit.py --strict`.
- **`ops/HOLD.md` decides whether rails run**; K's posting stop (2026-11-20)
  = `ops/PUBLISH-HOLD` → `hold_gate.active()`.
- **Recycles wipe apt + site-packages**: re-run `scripts/bootstrap-pod.sh`;
  deps live in `/workspace/ax-tools/pylibs` (needs `PYTHONPATH`).
- TikTok + Flow-2026-12 UI details → archive.

## Art + NEW work
`shot_director.py` cuts **on the music**; **pick an un-clipped song**; the
**release** is the catalogue.
**Album gate:** `ops/album_gate.py` (archive).
**NO REPEATS, EVER (K 2026-11-21) — content, not names.** `ops/no_repeat.py` gates
every MV: audio SHA-256, lyric shingle ≥90%, picture SHA-1 vs `picture-ledger.json`;
<8 unused → refuse (fill the library). One palette per MV from 8. Keep
`music938-1/tests/run.py` green.

## Standing orders (K, 2026-11-26) — never re-ask
**Clip length is FREE (K 2026-11-29): "กฏเรื่องคลิปลบทิ้งไปเลย"** — the 90–600 s
band, `duration_verdict()` and the special-release registry are deleted; a clip of
any length ships. Never reintroduce them. A `SOURCE: k-master` lyric is also
exempt from the 18–45 line brief and from `provenance.is_bed`.
**Volumes:** one numbered long-form; **overlap with the previous >0.8 = veto**,
and the tracklist lives in the *committed* state (12-27; full form → archive).
New single ships ≤60 s at once. **TikTok = pipeline test only**; `TT_POLICY_EMAIL`
absent = browser; API needs it. Report recycling >3×/day.
**K 11-29: cut work that earns nothing.**

## Recovery
`ops/ax_vault.py`; archive.
