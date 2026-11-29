# MEMORY — index
**Capped 6 KB** (`ops/memory_guard.py`): rules/pointers only, detail in
`MEMORY-ARCHIVE.md` + daily logs. **Read `.openhands/CHARTER.md` first.**

## 🔴 กฎถาวรข้อที่ 1 (K): ฟรีเท่านั้น — free only
100% free: no paid API, subscription or credits. Free routes only — login-only web
apps (K's Chromium), open APIs, self-hosted tooling. **AR never types a password.**
**AUDIO FIRST**; delete the duplicate/worthless, never archive it; K reviews a
channel's first work; never rename a channel without K's approval.

## 🧭 THE COMPASS — the one direction for NEW work
`ops/compass.py` is the single answer to *which lane may produce what, at which
standard, into which folder*. **Read it before touching a clip lane; add a row
before adding a rail.** Row shape in archive; it **fails closed**.
- **`compass.songs(lane)` is the only way a lane lists songs**;
  `is_publishable(slug)` is the single form; `--check` must stay clean.
- **A bed is not a song: the compass filters BOTH**; argv slugs call
  `require_publishable`; list and single-slug must agree.
- **The product is a SONG clip, not a narrated one** (`narration` only for
  `trivia`; `story` = **tool**). Old posted clips untouched.
- **`mv` has a rail** (`ax-music-mv`: 4K → media-938; publish in
  `release.py`); `film` none.

## Genre = FUN ONLY — **five main lanes** (K 2026-11-21)
**Active: pop / rock / rap / hiphop / alternative** (`main_genres`). Everything
else PARKED = ห้ามอัพ. **ทุกเพลงต้องมีท่อนฮุกติดหู. `lyrics-original/` — never
publish.** `genres.publishable()` fails closed at **every** publish path;
`--list-songs` stdout stays pure (a log line piped to `shuf` killed the lane).

## Roles and method (K 2026-10-31)
**K = final authority. AR = me**: I administer K's work — decide, execute,
report; no per-step approval. **PCSEV**. **NO ADVISORS** (K 11-27, 20 files
deleted; AR decides;
lyrics = AR's `lyrics/inbox/`; pinned by test). **Time to K = Thai (UTC+7) 24h**.
**A diagnosis with no method = "exhausted" forever**.

## What this project is (K's goal)
"เราไม่ได้เป็นคนสร้างช่อง เราสร้าง ai openhands" — the deliverable is **the agent**.
Scope = **4 surfaces** (FB, TikTok, YT `@aerismusicth`, Shopee); Roblox **PARKED**;
brand only in `branding.py`. **Revenue gate = ch3**: 1,000 subs AND 4,000
watch-hours/12 mo; clips end with `release.FOLLOW_ASK` + `FOLLOW_PROMISE`.

## Sound + clip quality (K)
**sfizz** not GM; `AX_REQUIRE_REAL_INSTRUMENTS=1` → fallback **raises**.
**One FLOOR, every format: "ห้ามอัพขึ้นเด็ดขาด"** — `ops/clip_standard.py`
(+`thumb_standard.py`) gates **every** upload, no override. **Bank clip =
`ops/clip_lane.py --song <STEM> --query ... --seconds 58`** → `library/bank/`.
**A blank picture can still have ink** (`picture_std_min` 3.0/4.0). QC is
mechanical only — **Gemini review is OUT** (pinned by test). **A gate nothing
can pass is broken.**

## Accounts (K 2026-11-14): AR's OWN mail, never K's
Flow Music/Gemini run on K's `aerismusic8`; K taps a QR, then `login_vault.py
save` **at once**. **Audit the live surface**; **a report counts artifacts, not
inputs**.


## Environment + platform risks
- **Fresh pod: `scripts/bootstrap-pod.sh`**; MV links durable
  (`ops/mv_page.py --all`).
- **FB = Graph API only**. **Vault = truth**; a secret injects only if the
  command *names* it.
- **Writes:** `GITHUB_TOKEN` is 403; push via KV `axsecrets:gh-workflow-token`
  (workflow files need its `workflow` scope). Reads work with `$AX_GH_TOKEN`.
- **A `work/*` ledger must be un-ignored (`!…`) or a rail re-posts each tick.**
- **A green run is not a finished job**; rc 4 + `UPLOAD_LIMIT_EXCEEDED` = daily
  cap = **retry**, not failure.
- **Never decide on missing/stale data**; **`videos.list` ≤50 ids**.
- **Bound every rail:** `timeout-minutes` + `cancel-in-progress: true`;
  `OPENHANDS_RISK_REGISTER.json` + `ops/risk_audit.py --strict`.
- **`ops/HOLD.md` decides whether rails run**; K's posting stop (2026-11-20)
  = `ops/PUBLISH-HOLD` → `hold_gate.active()`.
- **Judge a harvest by its manifest**; a hold = rails `disabled_manually`.
  **TikTok token LIVE** (`TT_PROFILE=sandbox`, `@aeris.music4`). An unaudited app
  is refused at `init` (403 `unaudited_client_can_only_post_to_private_accounts`)
  although the privacy list offers PUBLIC; `post_video` then returns None.
- **Recycles wipe apt + site-packages**: re-run `scripts/bootstrap-pod.sh`;
  deps live in `/workspace/ax-tools/pylibs` (needs `PYTHONPATH`).
- **A local `import` shadows the global**: `clip_lane.render` had
  `import tempfile`, so no clip could render (fixed 11-29).

## Art + NEW work
`shot_director.py` cuts **on the music**; **pick an un-clipped song**; the
**release** is the catalogue.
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
`TT_POLICY_EMAIL` absent = never publish. Weekly audit unasked; report a pod
recycling >3×/day. **K 11-29: cut work that earns nothing** (karaoke checks,
hourly Roblox ledger).

## Recovery
`ops/ax_vault.py`; a lost `work/*.json`
is in the event log.
