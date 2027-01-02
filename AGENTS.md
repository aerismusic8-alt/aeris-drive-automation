# AGENTS.md

Repository-specific notes for agents working in this repo.

## The cycle is enforced, not remembered (2026-12-29)

K's standing standard: $0 always, every cycle moves a measurable number, no
destructive change without a snapshot, and never retry a failing method more than
twice before changing approach. It is kept by `ops/aegis.py` rather than by good
intentions:

```bash
python3 ops/aegis.py show     # the one line a cold session should read first
python3 ops/aegis.py sync     # refresh ops/aegis/state.json from the artifacts
python3 ops/aegis.py check    # exit 1 when a floor is breached
python3 ops/aegis.py lesson "..." / log "..."
```

- `ops/aegis/state.json` is **generated**, never hand-edited: mission, version,
  KPI baselines, quota trackers, and the breaches measured on this commit. The
  previous version is kept as `state.v_prev.json`, so a revert has a snapshot.
- `ops/aegis/lessons_learned.md` and `ops/aegis/changelog.md` are append-only and
  hold what today cost (the four stacked PC1 faults and their cures).
- Floors live in `FLOORS` in `ops/aegis.py` and are pinned by
  `music938-1/tests/run.py::test_operating_standard`: a floor may tighten, never
  loosen, and an unknown measurement (`None`, e.g. no token) is **not** a breach.
- North Star: verified published assets per day, then views and revenue. The
  enabling KPI is PC1 alive — a stale worker heartbeat is a breach, not a
  background detail.

## Account playbook (read first)

`.agents/skills/ax-account/` is the consolidated playbook for the whole account
(this repo plus `ai-content-lab`, `autonomous-zero-baht`, `autonomous-zero-baht-1`).
It holds the identity/authority model, Rule #1 (free only), the project map, the
shared conventions, and the environment/delivery reality. Load it when a task
mentions AKATH, AX, K, PC1, Roblox, a Thai story video, music938, karaoke, a Drive
upload, or "free only". Install it for every conversation with
`.agents/skills/ax-account/scripts/install-agent-skills.sh`.

Then read `.openhands/CHARTER.md`: K's standing mandate (2026-10-31) that AR
administers **all** of K's work in K's place — decide, execute, verify, record, no
per-step approval. It also carries the perpetual loop and the live priority queue,
so it is the first place to look for "what should I do next".

Then run `python3 ops/brief.py`. It prints the live state — publish hold, compass
result, the catalogue counted from the release, the last saved login — derived
from artifacts rather than memory, because a cold session has no memory and the
injected card is capped at 6 KB. Report numbers from a command that read the
artifact, never from recollection; `ops/brief.py` is that command.

## Every task runs a Gemini cycle, and the decision is on disk (K, 2027-01-02)

> "ต่อไปให้ ge ช่วยวางแผน แก้ไข และพัฒนา ให้ทุกงานด้วยนะ"

Gemini Enterprise is asked before the work, and the answer is answered for:
`ops/ge_cycle.py` writes `work/ge/<date>-<slug>.md` (brief, Gemini's answer, AR's
decision) and appends metadata to `ops/analysis/ge-cycles.jsonl`.

```bash
python3 ops/ge_cycle.py --slug <slug> --task-type system --task-file work/task.md
python3 ops/ge_cycle.py --slug <slug> --decide "what I did and skipped" --verdict narrowed
python3 ops/ge_cycle.py --slug <slug> --show
```

`--verdict` is `followed | narrowed | overrode | failed | pending`. A month of
`overrode` means the prompts, not Gemini, are the problem — that count is the
reason the verdict is recorded at all. Gemini stays an **input**, not a gate: QC
(`clip_standard`, `genre_gate`, `thumb_standard`) still decides what ships, and a
preflight that fails is a recorded `failed` cycle, not a reason to skip work.

K then widened it: "เอาทุกงานเลย" — every task, no size threshold. So the default
way to run a step is the wrapper, not a bare command:

```bash
python3 ops/ge_run.py --slug <task> -- python3 ops/channel_kpi.py
python3 ops/ge_run.py --slug <task> --reuse-minutes 20 -- make test
```

It asks Gemini once per *task* (a burst of commands reuses the fresh cycle), runs
the command, and appends the exit code, the tail of the output and the verdict —
`followed` on rc 0, `failed` otherwise, so a red step never reads as advice
taken. A preflight outage is recorded as `failed` and the command still runs.

`music938-1/tests/run.py` pins both halves: `test_ge_cycle_records_a_decision`
(a cycle goes through the preflight and lands in the file and the ledger) and
`test_ge_run_wraps_a_command_in_a_cycle` (a fresh cycle is reused, and the exit
code reaches the record).

## AR's team (file-based sub-agents)

`.agents/agents/` holds the curated sub-agents — five, each bound to a tool that
exists on disk and to a standing rule, so none is a persona without hands. The
loader scans that directory at conversation start (README.md is skipped).

| Agent | Job | Drives |
| --- | --- | --- |
| `ax-evidence` | the 4 surfaces, fresh/stale/unknown, no bad-data verdicts | `aeris938-2/scripts/evidence.py`, `ops/studio_read.py` |
| `ax-experiment` | one recorded non-duplicate test per constraint, respects HOLD | `experiment_loop.py`, `goal_watch.py` |
| `ax-session` | keeps/recoveries the free browser session without asking K | `check_login.py`, `ops/login_vault.py` |
| `ax-delivery` | gets an artifact to a reachable destination and proves it | `gh-api.py`, `use-app-token.sh` |
| `ax-hygiene` | keeps the guards green (memory cap, tests, wiring, risk) | `memory_guard.py`, `memory_search.py` |

Every member is bound by: free only; the HOLD (no upload/render/enable); never ask K
for a Google login; never decide on stale data. **Before every task, run the
Gemini Enterprise preflight** and record its analysis; Gemini is an input, not a
gate (K, 2026-12-16). Use the task-type route so the model fits the job:

```bash
python3 ops/gemini_preflight.py --task-type system --task "..." --out work/preflight.md
```

Routes live in `ops/gemini_models.py` (trading → 3.1 Pro, shopee → 4 Neon,
social → 3.8 Flash, system → 3.1 Pro, creative → 3.5 Flash, routine → 3.8 Flash).
The matrix behind them is `docs/model-matrix/2026-12-16/REPORT.md`. Every run
appends metadata only to `ops/analysis/preflight-ledger.jsonl`; never store the
prompt, answer, or credentials there. AR still decides, writes the reason down,
and answers for it. A scheduled rail does not call Gemini at runtime; it uses the
preflight recorded when the lane was built, so a dead desktop never turns a rail
red.
`music938-1/tests/run.py::test_ax_team_is_well_formed` pins the format (name ==
filename, >=2 `<example>` tags, tools present) and that each member's tools exist,
so a broken file fails the suite instead of silently doing nothing.

## Layout

| Path | Purpose |
| --- | --- |
| `AKATH_CORE/` | Task registry (`CANONICAL_TASK_REGISTRY.json`) and the Roblox goal scripts. |
| `AX_MASTER_BRAIN/`, `AX_PC_CONTROL/` | Windows automation scripts driven by GitHub Actions (Roblox publish). |
| `roblox/` | AX Arena game (Luau). Pure logic in `src/shared`, Roblox glue in `src/server` + `src/client`. |
| `scripts/` | Tooling: Luau install/test, GitHub App token minting. |
| `tools/` | Vendored binaries. Gitignored — fetch with `scripts/install-luau.sh`. |
| `docs/` | Project documentation. |

## Environment

- Linux sandbox, x86_64. `node` and `npm` are available; there is no Roblox
  Studio here, so game logic must stay testable under the plain Luau CLI.
- `unzip` is **not** installed. Extract archives with
  `python3 -c "import zipfile; zipfile.ZipFile(p).extractall(d)"`.
- The sandbox shell mangles `<<'EOF'` heredocs (tab completion fires inside
  them). Prefer the file editor tool, or `printf '%s\n' 'line'` for scripts.

## Luau

`src/shared` must not call Roblox APIs. That constraint is what makes the test
suite possible; keep it intact when adding features.

Standalone Luau 0.743 limitations, verified in this environment:

- **No `as` casts.** `x as T` fails to parse. Use `x :: T` instead, which both
  `luau` and `luau-analyze` accept.
- **No bitwise operators.** `&`, `|`, `~`, `<<`, `>>` are all parse errors in
  the CLI. Use the `bit32` library (`bit32.bxor`, `bit32.lshift`, ...), which
  works in both the CLI and Roblox.

Run the tests:

```bash
scripts/test-roblox.sh                     # uses luau from PATH, else tools/luau
./tools/luau/luau-compile --binary <file>  # syntax check the Roblox glue
```

Note `luau-compile --binary` needs a file path, not stdin.

## GitHub App credentials

Write access comes from a GitHub App, not a personal token. The default
`GITHUB_TOKEN` in this sandbox is read-only (all writes return 403).

- Key and config: `~/.config/aeris/gh-app.pem` + `gh-app.json`
- Mint a token: `node scripts/gh-app-token.mjs` (add `--export` for a shell line)
- Installation tokens expire after ~1 hour. Mint fresh per operation.

Push with an app token:

```bash
TOKEN=$(node scripts/gh-app-token.mjs 2>/dev/null)
git push "https://x-access-token:${TOKEN}@github.com/aerismusic8-alt/aeris-drive-automation.git" <branch>
```

`create_pr` and similar tools use the read-only token and will 403. Create PRs
via the REST API with an app token instead.

**A fresh pod has no App key.** `~/.config/aeris/` was on the ephemeral overlay,
so the recipe above only works while that directory survives.

**2026-12-17, measured:** the KV key `axsecrets:gh-workflow-token` is **dead** — its
record still says `scopes=repo,workflow` but the token answers `401 Bad credentials`.
What actually pushes from a clean pod is the session OAuth token **`$AX_GH_TOKEN`**
(`gho_…`, scopes `gist, read:org, repo`, `push: true`); verified `6019fda..14234e0`.

```bash
GIT_TERMINAL_PROMPT=0 git push \
  "https://x-access-token:${AX_GH_TOKEN}@github.com/aerismusic8-alt/aeris-drive-automation.git" main
```

`$AX_GH_TOKEN` has **no `workflow` scope**, so a push that touches
`.github/workflows/` is still rejected — change the script, not the workflow.
`/workspace/ax-tools/ar-identity/gh-workflow-token` (the classic `repo, workflow`
token below) did not exist on 2026-12-17 either.

The `git -c http.extraheader="AUTHORIZATION: bearer <tok>"` form fails with
"invalid credentials" even though the same token answers the REST API with 200.
Verified 2026-11-13: `6592a7e..1eb9cc1 main -> main`.

**Workflow files need a `workflow` scope the App token does not have.** A push
that touches `.github/workflows/` is rejected with `refusing to allow an OAuth
App to create or update workflow ... without 'workflow' scope`. Use the classic
token at `/workspace/ax-tools/ar-identity/gh-workflow-token` (scopes
`repo, workflow`) for those pushes; everything else uses the App token.

```bash
WFT=$(cat /workspace/ax-tools/ar-identity/gh-workflow-token)
git push "https://x-access-token:${WFT}@github.com/OWNER/REPO.git" main:main
```

`scripts/push-via-pc1.sh` is the older route and needs PC1's Tailscale endpoint
up; when it is down the push hangs on the MCP call.

Two helpers exist so this is not hand-rolled each time:

```bash
./scripts/use-app-token.sh            # point the remote at a fresh token
./scripts/use-app-token.sh push origin <branch>
python3 scripts/gh-api.py PATCH /repos/OWNER/REPO/pulls/46 --body-file body.json
```

`scripts/gh-api.py` mints its own token per run, so it is safe to call after
the previous token has expired. Leave the remote without a token between
sessions: `git remote set-url origin https://github.com/OWNER/REPO.git`.

## The Roblox game

`roblox/` holds AX Arena. Two standing goals are recorded in
`AKATH_CORE/CANONICAL_TASK_REGISTRY.json` and must not be closed as ordinary
tasks: a game anyone can enter and play, and real revenue from it.

**Parked 2026-11-09.** K set the focus to the four aeris938-2 jobs (Facebook,
TikTok, YouTube `@aerismusicth`, Shopee Affiliate); the Roblox goals are `PARKED`,
not closed — `AKATH_CORE/park_roblox_goals.py` sets that state and the registry's
`focus` block names the four jobs. Resume by setting the status back to
`IN_PROGRESS`. A parked goal is inert until it is moved back.

The shape that matters:

- `roblox/src/shared/` is pure Luau with no Roblox globals, so it runs under
  the standalone CLI and is where all the real logic lives.
- `roblox/src/server/` and `roblox/src/client/` are thin glue. The server is
  authoritative; the client renders and sends intent only.
- Every remote goes through `guard()`, which rate limits and validates. Never
  trust a value that came from the client.
- All reward paths share one multiplier chain in the server's
  `coinMultiplier()`. Add new multipliers there, not at the call site.
- Bump `Config.Persistence.SchemaVersion` when the save shape changes and
  extend `SaveSchema.migrate` so older saves keep their progress.

Run the tests before every push:

```bash
cd roblox && ../tools/luau/luau tests/run.luau
```

`music938-1/tests/run.py` is `python3 music938-1/tests/run.py` (a few minutes, no
pytest). It has **no test discovery**: `main()` calls every test by name, so
adding or renaming one means editing that list too. A rename alone fails at the
very end with `NameError: name 'test_x' is not defined` — after the whole run has
looked green.

**A test that is defined but not listed never runs, and nothing says so.** On
2026-12-31 nine tests in the no-repeat family were in exactly that state — the
gate's own spec had not executed since K changed the MV title shape, so
`yt_no_repeat.song_key` kept reading the *intent* as the song name and refused
song 98 as a repeat of song 97. Audit it with:

```bash
python3 - <<'PY'
import re
src = open('music938-1/tests/run.py', encoding='utf-8').read()
defs = set(re.findall(r'^def (test_\w+)\(', src, re.M))
called = set(re.findall(r'^\s{4}(test_\w+)\(\)', src, re.M))
print(sorted(defs - called))
PY
```

Publishing does not need Roblox Studio: `AX_PC_CONTROL/pc1-roblox-build.ps1` builds the
place with Rojo and `pc1-roblox-publish.ps1` uploads it through the Open Cloud API. What
Studio is still needed for is *creating* a new experience. `roblox/PUBLISH-FROM-PHONE.md`
covers what can and cannot be done from a phone.

## Shipping to Roblox

The live place can lag the branch in three different ways, and they all look the
same to a player: "the game is still the old game". Check them in this order.

1. **Was a version published for this commit?** Open the latest
   `AX PC1 Roblox Publish` run and read `HEAD is now at <sha>` plus
   `PUBLISHED_VERSION`. If the SHA is old, the build used a stale ref.
2. **Which ref does the build actually read?** `BUILD_REF` in the log is only the
   ref the *script* was fetched from. `pc1-roblox-build.ps1` hard-codes
   `$BRANCH = 'ax-arena-roblox-game'`, so the code it builds always comes from
   that branch. A run that says `BUILD_REF=main` still publishes the branch.
   `SOURCE_BLOCKS` tells you which tree you got: 39 is the branch's `roblox/`,
   28 is `main`'s.
3. **Can the intended audience join?** Read the **maturity label**, not the
   playability probe. `games.roblox.com/v1/games/multiget-playability-status`
   answers for the *caller*: a logged-out caller gets `GuestProhibited` from
   every experience on Roblox, including Adopt Me, so it says nothing about your
   game. The label is the real gate:

   ```bash
   curl -s -X POST -H 'Content-Type: application/json' \
     -d '{"universeId":10773483379}' \
     https://apis.roblox.com/experience-guidelines-api/experience-guidelines/get-age-recommendation
   ```

   `displayName: "Content May Vary"` means **16+ only**; `Minimal`, `Mild` and
   `Moderate` are eligible for the younger tiers. The label comes from the
   Maturity & Compliance questionnaire, and a *partial* one defaults to the
   strictest — the first page alone yields 16+. Fill in the **whole** form at
   Creator Dashboard -> experience -> **Publish settings -> Content rating**.
   Only the account owner can do this.
   `ContextualPlayabilityUnrated` is a different symptom and also means the
   questionnaire is outstanding.
   `scripts/roblox-live-state.py` reads this for every owned universe on an
   hourly schedule and keeps Adopt Me in the same call as a control.

Rules learned the hard way:

- The publish workflow must **not** carry a `workflow_run` trigger here. GitHub
  only honours `workflow_run` when the workflow carrying it exists on the
  **default branch**, and the publish workflow lives on `ax-arena-roblox-game`.
  The trigger never fired and nothing failed. The test workflow dispatches the
  publish instead, with the tested SHA as the ref.
- The publish workflow must **not** carry a `push` trigger on its own files
  either. It bypasses the tests, and it races the dispatch, so one commit
  produces two publishes.
- A red test run must never reach players, so the dispatch sits after the last
  test step and only runs for a push to `ax-arena-roblox-game`.

## Nothing repeats, and the picture must not stutter (K, 2026-11-21)

> "ภาพ เสียง เนื้อร้องห้ามซ้ำกันเด็ดขาด ทุก mv"
> "จะเปลี่ยนชื่อมาลอกก็ไม่ได้ ห้ามเด็ดขาด"
> "ตอนเลื่อนฉากอย่าให้ส่งผลกับคลื่น"

Three standing rules, each held by code rather than by care:

**1. No repeat — judged by content, never by name.** `ops/no_repeat.py`:
audio by SHA-256 of the master, lyrics by 4-character shingles (≥ 90% overlap =
the same lyric), pictures by content SHA-1 against every MV in
`music938-1/work/picture-ledger.json`. `make_music_video.build()` refuses to
render on a repeat, and refuses to start with fewer than 8 unused pictures —
recycling one is not an option, filling the library is
(`ops/picture_library.py fill --theme <t> --want N`). A rename defeats nothing:
the checks read the bytes. When the mood's shelf runs dry the picker falls back
to the other themes rather than repeating a picture.

**The song a title names is not its first part.** `ops/yt_no_repeat.py` refuses an
upload the channel already has, and it keys off the *song*. `song_title` is
`<song> — <intent>` but `mv_title` is `<intent> | <song>` (K, 2026-12-29, emotion
first), so reading the text before the first `|` made every song of one mood the
same song and refused the second one. `song_key` now splits the title, drops the
intent and tagline phrases (read from `release.TITLE_INTENT` / `TAGLINE`, never
copied) and keys the first part left. A new title shape means checking that rule,
and `test_two_songs_of_one_mood_are_two_songs` pins it.

**A `skipped` ledger row is a claim, and the board trusts it (2027-01-01).** The
board counts a publish as unconfirmed only when a row has neither `skipped` nor
`retired_at`, so an empty id with a marker reads as resolved. On 2026-12-31 the
song_key bug above made `yt_publish` answer `ALREADY_PUBLISHED` for song 98 as a
repeat of song 97, and `release.py` recorded that refusal as a plain
`already-on-channel` — the song was never uploaded, `plan()` treated it as done,
and the board said 0. Measured on 2027-01-01 against the 139 live ch3 uploads: 24
of the 25 skip claims were true, song 98 was not on the channel at all.

```bash
python3 ops/ledger_skip_audit.py --ch ch3 --strict   # exit 1 on a false skip
```

Run it after anything that writes skip rows, and read a skip's `skip_reason`
(the field `release.py` now stores) before believing it. An empty channel read is
not a finding either: `YT_CH3_REFRESH_TOKEN` is injected only when its name
appears in the command, and a missing token looks exactly like "nothing is live".

**2. One colour per MV.** `ops/eq_overlay.py` carries eight palettes; the rail
assigns one per song through `work/palette-ledger.json` and walks the whole set
before it comes back round, so two MVs in a row never share one. The palette is
fixed for the life of that MV — a re-render keeps its colour.

**3. Continuity floor.** Measured on a 420-frame 4K sample:
- **No duplicate frames.** A zoom step under one output pixel rounded to the same
  pixel twice and the picture froze for 1–2 frames (3 duplicates measured). Zoom
  moves now render 1.5× oversized and scale down (lanczos), and every shot is cut
  with `-frames:v`, not `-t`.
- **The equalizer cannot be moved by a camera move.** It is its own RGBA overlay
  at a constant y, drawn from the song at the video's own frame rate; its frame
  count must equal the video's (420 == 420). Verified across a hard cut.
- **No bar may jump.** `MAX_STEP = 0.14` caps the per-frame change, and
  attack/release makes a bar fall like a meter. Measured after the fix: largest
  step 0.16, zero frozen bar pairs, level mean 0.40 / peak 0.77.

`music938-1/tests/run.py` pins all three: `test_no_repeat_gate` (both disguises),
`test_mv_palettes_never_repeat`, `test_eq_overlay_is_drawn_from_the_song`,
`test_mv_shots_cannot_freeze`. Changing a constant means changing what those
tests prove, so a regression fails the suite instead of shipping.

## The product is a MUSIC VIDEO (K, 2026-11-20)

> "วีดีโอผ่านใช้ได้ แต่เราทำเพลงนะไม่ใช่คลิปบรรยาย แก้ไขคำสั่ง k ด้วย ทำเป็น mv"

The first delivered batch passed QC and was still the wrong product. This is a
**music** channel: the video is the **song**, and the picture serves it. A Thai
voice-over narrating a story over stills is not our format, no matter how clean
the render.

- **The video rail is `music938-1/scripts/make_music_video.py`.** The song is the
  mix — there is no narration track. Many shots, each with a real camera move,
  cut on the song's own BPM (a whole number of beats per shot, 2.8–5.5 s), a
  title card and a follow card, an audio-reactive VJ bar, and `loudnorm` at the
  mux so every MV meets the floor.

### The picture must not move too fast (K, 2026-11-20)

> "ภาพเลื่อนเร็วเกิน" / "ภาพเลื่อแทค"

The cut used to land every two beats, and a 120 bpm song changed shot every
1.6 s — 140 shots in 222 s, 37.7 cuts a minute. Each shot also slid 45% of the
frame, so the picture moved 28% of the screen width every second. Measured on
the shipped MV-12: motion median 14.8, p99 81.9.

Two numbers set the pace, and both are pinned by tests:

- `shot_seconds()` picks a whole number of beats that lasts at least
  `SHOT_MIN` (2.8 s) and at most `SHOT_MAX` (5.5 s). 68 bpm → four beats
  (3.53 s), 120 bpm → six (3.0 s). No tempo exceeds **22 cuts/min**.
- `OVERSIZE` (1.20) is both the pan source's margin and the distance a pan
  travels in one shot, so it sets the slide speed. 1.45 over a 1.6 s shot was a
  whip pan; 1.20 over 3 s is **6.7%/s**. `ZOOM_RATE` 0.10 (max 1.18) replaces the
  0.16–0.34 lunge.

The re-rendered MV-12 measures motion median **9.5** (from 14.8) and p99 **56.9**
(from 81.9) at **18.1 cuts/min**, and still passes every clip-floor check. When
changing pacing, re-render and re-measure — do not trust the constants alone.

### One song, one take (K, 2026-11-20)

> "เพลงเก่าลบออกให้หมด ใช้เพลงใหม่ล่าสุด"

The auto-producer appends a template suffix when it wants more songs (อีกครั้ง /
ในฝัน / ยามเช้า / ยามค่ำ), so one song became up to five files with different
lyrics but the same structure. They are not versions of one master — the audio
differs, so a SHA comparison does not catch them. `ops/song_prune.py` groups a
*family* (the slug minus its leading number and trailing `-vNN`) and keeps only
the **newest take**, the highest number.

```bash
python3 ops/song_prune.py            # dry run: print the plan
python3 ops/song_prune.py --apply --release
```

- `--release` is not optional in practice. `pull_media.py` restores **every**
  asset on `media-938`, so pruning only the local file means a fresh pod pulls
  the deleted takes straight back.
- It also drops queued clips for a deleted song from `crosspost-queue.json`.
  The crosspost *state* (what already went out) is history and is left alone.
- Anything that pins a slug by name has to move to the kept take:
  `work/release-priority.json` named `48-luai-mai-yut-v48` and now names `-v49`.
  A stale pin makes `release.py` look for a file that no longer exists.
- `review-pending.html` links release assets directly, so rebuild it after a
  prune (`ops/review_gallery.py`) or the gallery shows dead links.
- Masters are recoverable from the release before the prune, and the lyric text
  is tracked in git, so this is not a one-way door — but the audio is not
  recoverable after `--release`, so read the dry run first.

Applied 2026-11-20: 47 files → 32 songs, 15 superseded takes and 145 release
assets deleted (175 MB local).

- **Scenes come from the 4K picture library first.** `ops/picture_library.py`
  fills a themed shelf (horror/lesson/humour/city/nature/temple/abstract) from
  Wikimedia Commons at ≥3840 px plus `ops/genart.py` originals at 4096 px. The
  song's `# MOOD:` picks the theme. The free AI image route (Pollinations) is a
  gap-filler only: it answers at 1024×576, which softens the moment the camera
  moves, so it is never mixed in beside a 3840 px still.

- **A camera move must not squash the picture.** The library is landscape 4K and
  the frame is 9:16, so every move carries
  `scale=...:force_original_aspect_ratio=increase` before its `crop`. Without it
  a 1.5 source is squeezed to 0.56 — a 2.7× horizontal squash that flattens
  every face. Verified by rendering a circle through all eight moves and
  measuring it: correct moves give ratio 1.000, the bug gave 0.34. The test
  `test_mv_keeps_picture_proportions` pins the whole move table.
- **The genre gate and the clip floor both run in `build()`.** An MV is a
  publish, so a parked genre is refused before any render and a below-floor
  render is deleted rather than left on disk looking shippable. A passing MV is
  shelved with `media_home.finished()`.

### The Gemini review is not part of the video system (K, 2026-11-20)

> "ตอนนี้ตัดการตรวจสอบของ gemini ออกจากระบบสร้างวีดีโอใหม่เลย"

The review was a fail-closed gate on every render and every upload route: a
verdict hash-bound to the exact file, or nothing shipped. It is **optional** now.
`ops/gemini_gate.py` and `ops/gemini_review.py` remain as tools you may run by
hand; no pipeline path calls them, and `test_no_gemini_gate_in_the_video_system`
fails if one is wired back in.

Do not confuse this with QC. **QC is still mandatory** and still blocks:

- `ops/clip_standard.py` — the technical floor (codec, −16…−12 LUFS, ≤ −1.0 dBTP,
  no dead silence, not frozen, no black bars), measured on the file itself.
- `ops/genre_gate.py` — fun-only genres; a parked genre never publishes.
- `ops/thumb_standard.py` — the thumbnail floor.

A thumbnail is a **chosen** frame, never a timestamp. `bank_publish.make_thumb`
used a fixed 1.5 s, which on a clip that opens with a title card over a dark
night still measured 0.08 % edges against the floor's 0.20 %: YouTube refused the
poster and the rail went red (run 49674872684, 2026-12-15) while the clip itself
held 6–15 % frames. It now samples the body (0.08–0.88, title and follow cards
skipped) and keeps the frame the floor likes best. Any new poster maker does the
same: sample, score with `thumb_standard`, and let the floor pick.

The distinction that matters: those measure the artifact and run anywhere. The
Gemini review needed a signed-in desktop, so on a runner its absence was
permanent — a rail that can never go green is not a gate. Its rubric was also
written for a 9:16 Short (captions, hook timing), which is the wrong test for an
MV.

`ops/story_reel.py` remains as a tool (and its 4K stills, instrumental-bed and
crossfade fixes are real), but it is no longer a format to produce. The trivia
lane (`ops/trivia_reel.py`) is a separate factual format K named explicitly and
is unaffected.

## `media-938` is full, and a poster travels by commit (2026-12-29)

Two facts that decide whether a release can ship at all:

- **The media release is at GitHub's ceiling.** `media-938` holds **1000** assets
  and a new upload answers `422 file_count limited to 1000 assets per release`.
  Replacing an existing name still works (`publish_media` deletes then re-adds),
  so a corrected file can ship. A **new** song, Short or MV goes to the next
  release in the chain instead: `music938-1/scripts/media_store.py` spills
  `media-938` -> `-b` -> `-c`, `publish_media.py` writes to the first tag with
  room, and `pull_media.py` + `release.py` read the whole chain (first tag wins).
- **Thumbnails are tracked in git** (`music938-1/library/thumbs/*.jpg`, 57 files).
  A new Short's poster therefore reaches the runner by **committing** it, not by
  uploading it. On 2026-12-29 two Shorts went red because their thumbs were still
  uncommitted at dispatch and `release.py` fell back to `cover-<slug>.jpg`.
  Two different files were involved: the **release copy** failed the aspect rule
  (the refusal named only "16:9 or 9:16"), and the **local 1376x768 copy** failed
  the flood-fill cap at 69.31% bright against 45. Also worth knowing: 1376x768
  sits *inside* the 2% aspect tolerance (ratio 1.7917), so the shape was not what
  refused it there — always read the rule name in the message, not the shape.

`covers.settle_poster()` is the cure for both: it fits the poster to an exact
16:9 (1920x1080) and steps the brightness down until
`ops/thumb_standard.py` passes, returning False when the artwork cannot pass so
the caller uses the drawn cover. `flow_song._cover`, `covers.write_cover` and
`make_song` all go through it, and `release.py` measures the fallback poster
*before* the batch spends anything, naming the file that fixes it.

So the order is: render the Short, **commit its thumb**, push, then dispatch. A
poster is settled and measured at the writer — never at the channel, and never by
loosening the floor.

**A master and its cover travel together (2026-12-31).** The compilation rail went
red in ffmpeg (run 53011251217): the ten-new-songs album was due, and
`compile_album.render()` held `cover-86-…jpg` under all ten tracks — but songs
86–99 had reached the store through `publish_media.py --only songs`, the
documented cure for a dry catalogue, so their covers stayed on the pod. The album
lane was the only consumer that noticed.

- `publish_media.py --only songs` now adds the covers named after the songs it is
  sending. `--only covers` still adds no master.
- `compile_album.cover_for()` prefers the first song's cover, falls through the
  album's own songs, then draws the deterministic poster every song gets. The
  still is one background image, so a missing cover costs a picture, not the run.
- `--only` skips the cover filter `available_songs()` applies; that filter is why
  themed albums never hit this. Pinned by
  `test_album_still_survives_a_missing_cover` and
  `test_a_song_upload_carries_its_cover` (both registered in `main()`).
- The 14 missing covers were regenerated with `covers.write_cover` (deterministic
  from the lyric header, each passing `thumb_standard` 12/12) and published to
  `media-938-b`; `pull_media.fetch` restores them through the chain, verified.


**The art lane moved its pixels out (2026-12-29).** `ops/genart.py shard` used to
upload its shard tars to that same `media-938` release, so at the ceiling the art
rail died with the identical 422 (run 52535455702) and could never record a work
again. Art now writes its own release family — `art-938`, then `art-938-b`,
`art-938-c` — chosen by `pick_release()`, which creates the next member when the
last is full; a member that fills *during* an upload is stepped over, and each
`shards[]` row records the `release` that holds it. The song lane is closed the
same way by `media_store.py` (see above): `publish_media.py` spills a new name
into `media-938-b`, and both readers walk the chain.

## The daily release rail goes red when the catalogue is dry (2026-12-22)

`AX Music Daily Release (Actions fallback)` uploads the day's batch to ch3 and
exits **5** with `release produced 0 uploads` when `release.py --next` plans
nothing. That red is correct — `release.py` refuses an `offline bed` on purpose, so
the `synth-bed` output of `ax-music-produce` can never feed it. A **sung** master
comes only from Flow Music, so the cure is to produce a song, not to debug the rail:

```bash
scripts/bootstrap-pod.sh                                   # deps under /workspace
python3 .agents/skills/ax-cloud-desktop/scripts/bootstrap.py
OPENHANDS_API_KEY=… python3 ops/login_vault.py restore      # name the secret or it 401s
python3 music938-1/scripts/flow_song.py <slug>              # ~2 min, real vocal
python3 ops/remaster_songs.py --only <slug>                 # raw Flow MP3 comes back +0.9 dBTP
python3 music938-1/scripts/publish_media.py --only songs
gh workflow dispatch ax-music-mv.yml slug=<slug> height=3840   # gives the planner a video
```

`python3 -c "import sys;sys.path.insert(0,'music938-1/scripts');import release;print(len(release.plan(0,ch='ch3')))"`
is the one-command answer to "is the catalogue dry?". Two things cost time:

- The MV workflow checks the **remote** tree, so the lyric has to be committed and
  pushed before the dispatch or it fails in two minutes with `is not a song`.
- A GitHub `schedule` tick can arrive **hours late** (the 20:05 UTC tick fired at
  02:02 the next morning on 2026-12-22). Read the newest run's `event` and
  `conclusion` before concluding the rail is broken — a red run may already have a
  successor queued that nobody triggered.

**Read the day counter before you debug the planner** (2026-12-27). `daily_release.py`
returns 5 when a batch uploads nothing *and* the day counter is not full, so a red at
the second or third tick usually means **one song is owed**, not that `release.py` is
wrong. Run 52128559680 planned 0 at 14:05Z with `music938-1/work/release-daily.json`
at `1/2` (song 92 had shipped at 08:10Z): K's cadence is two new songs a day, and
production had supplied one. The counter is what separates "day done" (returns 0,
`2/2 songs already released today`) from "catalogue dry" (returns 5) — check it first,
then produce.

```bash
python3 -c "import json;print(json.load(open('music938-1/work/release-daily.json')))"
```

**A dry catalogue is the rail's normal red, and only a wake can cure it** (2026-12-30).
Three reds in two days — 2026-12-29T02:52, 2026-12-30T01:16 and 2026-12-30T15:57 — were
all the same exit 5 with `plan: 0 pending` and `6 item(s) are already on ch3`; none was
a planner bug. Reproduced locally in seconds:

```bash
python3 music938-1/scripts/release.py --next --count 1   # prints "plan: 0 pending"
```

Nothing on a runner can refill that. `ax-music-produce.yml` passes `--no-flow` by
design, so its output is labelled `synth-bed` and refused by provenance; a *sung*
master needs the logged-in desktop, which lives in the sandbox. So the red is an
agent task: `flow_song.py <slug>` (~4 min, first try), `remaster_songs.py --only
<slug>`, `publish_media.py --only songs`, and the song must also have an MV
(`ax-music-mv.yml`) or a karaoke mp4, because `release.plan` only offers a song that
has a video to upload. `yt_post_rail` deliberately leaves a video that is on
`media-938` to the release rail, so the MV render is safe to dispatch — it feeds the
release rather than racing it. `brain.ACCEPTANCE` now names this cure on the release
rail's gap, pinned by `test_a_dry_catalogue_wake_names_the_cure`.

### A dead Google session is revivable — do not call it a K-only blocker (2026-12-27)

Two wakes in a row treated a dry catalogue as "wait for K to sign in". It is not:
the vault holds `axsecrets:google-password`, and `ops/session_guard.py` revives
Google **and** Flow Music headlessly with it. Measured 2026-12-27 on a pod whose
snapshot had been saved signed-out: `session_guard.py --check` said
`.flowmusic.app DEAD`, `--no-push` printed `flow music revived`, and
`check_login.py` then answered `RESULT=SIGNED_IN account=aerismusic8@gmail.com`
with Flow's `sb-sb-auth-token` present. The vaulted save that followed holds that
live session.

So the order is: `session_guard.py --check` → `session_guard.py --no-push` →
`check_login.py`. Only then, if identity still says signed out, is it K's turn.
`session_guard`'s `_revive_google()` crashes with a `TimeoutError` on
`input[type=email]` once Google is already signed in — harmless, and it runs
*after* the Flow revive, so a traceback there does not mean the revive failed.

The Flow UI changes under us, and the three changes below each cost a real song:

- **Google's consent bar blocks every click.** A fresh Chrome profile has no
  consent cookie, so `button[aria-label="Send message"]` is reported as
  "subtree intercepts pointer events". Its own `OK, got it` button does not always
  clear it; `flow_song.py::_drop_consent_bar` removes the node.
- **The song card menu no longer offers `Open in editor`** (2026-12-27: Remix /
  Download / New side chat / Trim). The editor route is tried first and now falls
  back to asking the Producer chat to extend, which renders the same
  `Extended <from> to <to>` take. The editor's Send is also disabled until the
  extend carries an instruction.
- **The composer is the Producer chat, and it needs the same extend loop as the
  form** (2026-12-31). `_wait_composer` answers `chat` on the 2026-12 redesign, so
  the form branch — and the retry loop that was written for it — never ran. A chat
  create lands ~153–190 s and one extend ~194 s, both under `MIN_SECONDS` (210),
  so every take was deleted as `TOO_SHORT` and no song could be produced at all.
  The loop is no longer gated on `has_lyrics`; the chat path asks `_chat_extend`
  for another step. Pinned by
  `music938-1/tests/run.py::test_flow_chat_take_is_extended`. A composer change
  must cost a fallback, never the whole production lane.

## Clip quality — one floor, every format (K, 2026-11-17)

> "อันนี้เป็นแค่มาตรฐานเริ่มต้นสามารถทำได้ ห้ามมาตรฐานต่ำกว่านี้เด็ดขาดในช่องของเรา"

K supplied a trivia clip as a **sample** of the quality wanted; the goal is a
standard for **all** our work. It is a **floor, not a target** — nothing below it
may ship on any channel — and it is enforced by code, not a doc.

`ops/clip_standard.py` measures a finished clip. It defines a **universal floor**
(h264, aac 48k stereo, **−16…−12 LUFS**, ≤ −1.0 dBTP, ≥ 1 s) plus **one profile per
format we render** (trivia 1280×720/24, vertical 1080×1920/30, film 1920×1080/30,
horizontal 1920×1080/25, motion 832×480/16). Style rules apply only where the
format calls for them: *no hard cut* is trivia (a film cuts by design), *not
frozen* is trivia + vertical (a karaoke lyric sheet is nearly still). A profile may
**tighten** the floor; raising a number is welcome, lowering one is what K forbade.

```bash
python3 ops/clip_standard.py <clip.mp4>     # auto-detects the profile
```

Enforced at both ends:

- `ops/trivia_reel.py` runs the gate after every render and, on a fail, **deletes
  the MP4 and exits non-zero**.
- `ops/yt_publish.py` is the one YouTube upload chokepoint for all 4 channels; it
  measures every clip and **blocks** a below-floor one. The Facebook and TikTok
  posters (`ops/fb_graph.py`, `ops/tiktok_api.py`) and the browser composers
  (`crosspost.post_tiktok` / `post_facebook`) call `assert_ok` before any network
  call. The rule is **every channel, every route**, with **no override** (K
  2026-11-17: "คลิปวีดีโอที่ต่ำกว่าเกณฑ์มาตรฐาน ห้ามอัพขึ้นเด็ดขาด").
- `music938-1/tests/run.py::test_clip_standard_is_a_floor` pins the floor and
  builds deliberately bad clips to prove the gate rejects them.

The first library-wide run found a real defect: **24 of 28 song masters clipped**
(up to +1.6 dBTP) and ranged −11.9…−24.0 LUFS. The lanes mux those masters raw, so
every Short/MV/film/karaoke inherited it. It is not a bug in `make_song.py` (its
two-pass loudnorm is correct) — the masters are stale. `ops/remaster_songs.py`
(free) brings each into the band and is idempotent. Masters are pulled from the
`media-938` release, so refresh that release for the fix to reach a fresh pod.

`docs/clip-standard.md` is the full standard; `docs/trivia-clip-standard.md` is
the measured reference the trivia profile came from.

### The trivia lane (เกร็ดความรู้) and its publish half

K's 2026-11-17 ask had three parts: build the lane, make the reference quality the
standard, then **upload it**. `ops/trivia_reel.py` is the first two — it renders a
Thai-narrated landscape clip (edge-tts + Wikimedia Commons footage + ffmpeg, all
free) and enforces the clip floor. `ops/trivia_publish.py` is the third: it renders,
builds the title/description/thumbnail, and uploads to `ch3` **through**
`yt_publish.py`, so both the clip and thumbnail floors are enforced before any
network call.

- Facts live as one Markdown file each under `scripts_trivia/*.md`
  (`# TITLE:`, `# THEME:`, then the cards). Adding a fact is adding a file.
- `--next` picks the first fact not yet in `music938-1/work/trivia-state.json`
  (the ledger), so a re-run or a retry never double-posts one. The ledger is
  committed by the rail.
- `.github/workflows/ax-music-trivia.yml` runs `--next --now` once a day. A
  YouTube per-channel daily new-video cap surfaces as `uploadLimitExceeded`
  (HTTP 400) — a normal, non-fatal outcome; the ledger records only successes, so
  the same fact lands on the next tick.
- `music938-1/tests/run.py::test_trivia_publish` pins the publishing contract.

## Language

The player-facing text is Thai. `roblox/src/shared/Text.luau` is the only place
a Thai string lives; every screen, sign and notification reads from it.

- **Ids stay English.** `Fields`, `Zones`, `Enemies`, `Farm` and the client
  intents key off `id`, and a save stores the zone by id. Renaming an id to
  translate it would break saves, travel and the tests. Translate the display
  text only, through `Text.placeName` / `Text.cropName` / `Text.enemyName` /
  `Text.tagline`.
- **An unknown key returns the key**, not an empty string. A missing line then
  shows as `Cavern` in a screenshot instead of a blank button.
- **Monsters arrive as display names**, not ids, because the server sends
  `Enemies.scale().name`. `Text.enemyName` maps those English names. Loot is
  the exception: `Enemies.scale()` also carries `id`, and drop tables are keyed
  by that id (see below).
- **Thai needs more vertical room than Latin.** A tone mark sits above the
  baseline and a vowel below it, so a label row sized for `Coins: 0` clips
  `เงิน`. Row heights in `Hud.luau` are set for Thai, not for the English the
  layout was first drawn with.
- **`roblox/tests/run.luau` guards this.** The "Thai text" suite asserts every
  field, crop and monster has a translation, that the format lines keep their
  `%d` placeholders, and that each line actually contains a Thai codepoint
  (U+0E00-U+0E7F). Add a key to the checked list when you add a string.

## No advisors (K, 2026-11-27)

K ordered every outside advisor out of the system: "พวก chat gpt หรือระบบ advisor
อื่นที่ทำงานในระบบเราตอนนี้ ยกเลิกออกไปให้หมด". Twenty files were deleted —
`ops/consult.py`, `consult10`, `consult-log.jsonl`, `gemini_ask/api/gate/review/
calibrate`, `chatgpt_ask`, `duck_ask`, `pollinations_ask`, `ask_agents`,
`run_panel.py`, `forge_song.py`, the four `tools/af_*` modules and the roster, and
`.agents/agents/ax-advisor.md`. `test_no_advisor_is_left_in_the_system` fails if
any comes back or is imported again; `docs/system-audit-2026-11-28.md` is the
inventory.

What replaced each one:

- **Lyrics**: AR writes the words. `music938-1/scripts/ai_lyrics.py` keeps the
  brief, the parser and the lint; `load_ar()` reads a file and lints it. The
  produce rail reads `lyrics/inbox/<slug-word>.txt` and stops with `no-lyric`
  when it is missing — it never asks a model to fill the gap.
- **Admin rail**: the consult gate is gone. It reads, drafts and alerts; it never
  sends.
- **Experiments**: an exhausted diagnosis names the `LIBRARY` entry AR must
  write, because a diagnosis with no method stays exhausted forever.

Generative tools stay because they produce sound and pictures, not opinions:
Flow Music, Pollinations HTTP and `gemini_image` for cover art and stills.

## Workflows

`runs-on: self-hosted` is a **Windows** machine (PC1, `DESKTOP-RGK6JKB`), so
`shell: powershell` is the correct default there. `ubuntu-latest` also works
for pure Linux jobs — the Luau test workflow uses it.

Do not commit binaries; `tools/` is gitignored on purpose.

### Every automation stays inside its limit

**Which machine runs a rail decides its limit.** A public repository's
`ubuntu-latest` minutes are free and unlimited, and PC1's own runner costs
nothing per run; only OpenHands Cloud is capped (20 sandboxes a day). So the
answer to "can we do more?" is a plane question, not a budget one:
`python3 ops/automation_budget.py` prints the split (`planes:` line) and
`docs/limits.md` maps every limit, including the ones no architecture removes
(the shared 10,000-unit YouTube pool, per-channel upload caps, 5,000 GitHub API
requests an hour). Keep deterministic work on a cron and agentic work on the
cloud plane; do not buy capacity.

Three different hard limits are spent by the automations, and only the YouTube
one used to be measured. `ops/automation_budget.py` is the reader that adds them
up and exits non-zero when the schedule no longer fits:

```bash
python3 ops/automation_budget.py           # the whole picture, exit 1 when over
python3 ops/automation_budget.py --json    # machine-readable
python3 ops/automation_budget.py --offline # cached automations + local logs
```

- **20 sandboxes a day** (platform). Every OpenHands automation run *and* every
  `ops/brain.py` wake starts one; past 20 the platform answers
  `SKIPPED — daily_sandbox_limit`, which looks like a bug and is not.
  `ops/brain.py` therefore refuses past `WAKE_BUDGET` (8) wakes a day on **both**
  paths — the hourly watch had no daily ceiling at all before 2026-12-28.
- **10,000 units a day** for the YouTube Data API, shared by the whole Cloud
  project; `ops/yt_quota.py` is the ledger and every upload path reserves first.
- **360 minutes per job** is GitHub's default when a workflow omits
  `timeout-minutes`. On PC1 that holds the only self-hosted runner for six hours,
  so every rail behind it queues. `--fix` writes the bound into each job header
  and is idempotent, but **the push needs the `workflow` scope** — `$AX_GH_TOKEN`
  has `gist, read:org, repo` only, so a `.github/workflows/` push is rejected.
  Run `--fix`, then push with PC1's classic token (or K's).

`ops/brief.py` prints the sandbox line every session, so a session sees the budget
before it decides to add another rail. `test_automation_budget` pins the cron
arithmetic, the refusal, and the fact that the brain and the reader agree on the
wake ceiling.

### PC1: the runner is not elevated, and Windows blocks unsigned launchers

Two facts measured 2026-12-29 that decide what a PC1 job can and cannot do.

**A self-hosted job cannot repair the worker.** `ax-pc1-heal.yml` runs
`schtasks /Run` on `AX-PC1-Worker-SYS`, and every one of those calls answered
`ERROR: Access is denied` (run 50282514854, 2026-12-18T11:07Z — the job still
reported success, because the steps are `continue-on-error: true`). The runner
`PC1-AERIS` runs as a user; the tasks are system tasks. So the heal rail can
*report* a dead worker but never revive one: reviving needs K at an **elevated**
prompt. `ops/pc1_agent/ctl.py health` now prints the exact commands instead of
only `STALE`, because the issue body quotes that output and the hint it used to
carry named a task (`AX-PC1-Agent`) that does not exist — the real ones are
`AX-PC1-Worker-SYS` and `AX-PC1-Watchdog`.

**Agent Canvas cannot run natively on PC1 while Application Control is on.**
`npx @openhands/agent-canvas` installs `openhands-agent-server` with `uvx` and
then spawns the `agent-server` console script, which uv writes as an unsigned
`.exe` in its cache; Windows blocks it:

```
[agent-server] Failed to spawn: agent-server
[agent-server] cause: An Application Control policy has blocked this file. (os error 4551)
```

The automation service starts (18001) and the static UI and ingress come up
(3001, 8000), so the page loads and every `/api` call fails against the dead
18000 — it reads as a broken canvas, not as a policy block. The package is pure
Python (`openhands_agent_server-1.73.1-py3-none-any.whl`, console script
`agent-server = openhands.agent_server.__main__:main`), so the block is on the
launcher, not on our code. Read the policy that fired:

```powershell
Get-WinEvent -LogName 'Microsoft-Windows-CodeIntegrity/Operational' -MaxEvents 50 |
  Where-Object { $_.Id -in 3076, 3077 } | Format-List TimeCreated, Id, Message
```

`3077` names the blocked file and the policy. Fixes, in order: Smart App Control
off (one-way), an IT allow rule for the uv cache path, or run the canvas under
**WSL2**, where the Windows policy does not apply. Our rails are unaffected —
they run PowerShell and the toolcache python, not uv shims.

## PC1 has two channels, and the second one is SYSTEM (2026-12-29)

The worker (`run-worker.ps1` -> `worker.py`, branch `ax-pc1`) runs as
`NETWORK SERVICE`: it can read, download and write files and nothing else. It
cannot end a SYSTEM task, kill a process it does not own, or reboot. That is why
the 2026-12-18 hang needed a person at the keyboard, and why PC1 sat dead for ten
days (issue #81).

The second channel closes that gap. Task `AX-PC1-Admin` (SYSTEM, highest, every
two minutes) runs `ops/pc1_agent/admin-once.ps1`, which speaks the worker's own
protocol on its own branch:

```bash
# queue one job (it runs within two minutes, as SYSTEM)
#   branch ax-pc1-admin: job.json {"id": "...", "state": "pending", "cmd": "..."}
# read the answer
#   branch ax-pc1-admin: result.json {"id", "rc", "out", "err", "seconds"}
```

- One job per tick and **no lock**: the scheduler serialises the runs, so a hung
  job blocks only its own tick, never the channel.
- `config-admin.json` is derived from `config.json` on first run (same token,
  branch `ax-pc1-admin`), so no new credential is placed on the machine.
- `ensure_tasks()` requires `AX-PC1-Admin` as well as the worker task, so a
  reboot restores both channels with nobody present. `admin-once.ps1` also
  refreshes `worker.py` every tick, refusing a download that does not parse.
- `ops/pc1_agent/rescue.ps1` is the one-shot boot repair (runner first, then
  tasks, then start, then evidence). Every `schtasks` call in it is bounded and
  writes to a file, so the script itself cannot hang.
- `ops/pc1_agent/install-admin-task.ps1` is the single elevated action, for a
  machine where the task does not exist yet.

### Looking at the screen (and why it must not stay in the repo)

A SYSTEM task lives in session 0 and **cannot see the console session**: windows
come back empty, `MainWindowTitle` is blank and `tasklist /v` prints `N/A`
(measured). `ops/pc1_agent/session1.ps1` borrows the console session's token
(`WTSQueryUserToken`, SYSTEM holds SeTcbPrivilege) and starts a script there;
`ops/pc1_agent/windows-capture.ps1` then lists the titled windows and photographs
the virtual screen. Name `powershell.exe` **in full** as both `lpApplicationName`
and the first command-line token, or the call fails with "The system cannot find
the path specified".

**This repository is public**, and the channel's `job.json` / `result.json` are
readable by anyone. So:

- a screenshot goes to a **throwaway branch** (`ax-shot-<id>`), is read, and the
  branch is deleted in the same cycle — never to `main`, never to
  `ax-pc1-admin` (its history keeps the blob; on 2026-12-29 the branch had to be
  recreated to drop one).
- never put a credential in a job command or in what it prints: the output is
  committed. The token stays in `C:\AX-Runtime\pc1-agent\config.json`.
- treat any capture as if K's screen were on the internet, because for a minute
  it is.

### Every API download from PC1 must authenticate

An unauthenticated `contents` call allows **60 requests an hour per IP**, and
`AX-PC1-Admin` runs every two minutes — 30 an hour by itself. The self-update
therefore stopped silently after two hours, which looked exactly like "the file
did not update" (2026-12-29). `admin-once.ps1` and `run-worker.ps1` send the
token from `config.json`; a new script that reads from the API must do the same.

Three taps that cost real time on 2026-12-29:

- **A job must never match its own process.** The admin worker runs as
  `worker.py --config config-admin.json --once`, so a filter like
  `CommandLine -like '*worker.py*'` selects the job *itself*: it killed its own
  process, wrote no result, and the pending job re-ran every two minutes
  (`RC=-1` in admin.log). Exclude `--once`, or target the task with
  `schtasks /End` instead of by process name.
- **`raw.githubusercontent.com` caches for about five minutes.** A file pushed a
  minute ago can still download as the old one, and the failure looks like a
  broken script. For a fresh file use
  `https://api.github.com/repos/OWNER/REPO/contents/<path>?ref=main` with
  `Accept: application/vnd.github.raw` (iwr needs `-Headers`).
- **`Do` is a reserved word.** `function Do(...)` does not parse — the whole file
  fails before running one line. Also: `schtasks` can hang for minutes, so bound
  it (`cmd.exe /c ... > file`, then `WaitForExit(ms)`, never a pipe).

The Task Scheduler service itself wedged that day: `schtasks /Create` hung even
elevated and `Restart-Service Schedule` answered "Cannot open Schedule service".
Only a reboot cleared it. The watchdog cannot see this because it reads liveness
from the lock the hung process still holds — so watch the heartbeat timestamp,
not `watchdog.log`.

## The cloud desktop (login-only web apps)

Some tools here have no API and are behind a Google login the agent must never type:
**Flow Music** (`flowmusic.app`, real music beds) and **Gemini web**
(`gemini.google.com`, episode images). The route is a desktop the agent can drive and
the operator can sign into once. Read
`.agents/skills/ax-cloud-desktop/SKILL.md` before touching either.

```bash
python3 .agents/skills/ax-cloud-desktop/scripts/bootstrap.py    # bring it up (idempotent)
python3 .agents/skills/ax-cloud-desktop/scripts/check_login.py  # is it signed in?
```

Three facts that cost real time and will bite again:

- **`$HOME` is not persistent.** `/home/openhands` is on the container overlay; only
  `/workspace` survives a pod recycle. State (the chrome profile, hence the Google
  login) lives in `/workspace/ax-tools/aeris938-state/`. A profile under `$HOME` loses
  the login on every recycle and the operator has to sign in again.
- **A *new sandbox* still loses the login.** `/workspace` survives a recycle, but a
  replaced sandbox gets a fresh, empty volume, so the profile is gone. That is what
  forced K to sign in more than once. The fix is `ops/login_vault.py`: after K signs
  in, `save` snapshots the session cookies to the durable KV store; on a fresh pod,
  `restore` puts them back before the browser is used. Sign in once, not per pod.
- **Chrome needs `--remote-allow-origins=*`** or every CDP websocket is refused with
  403 and Playwright cannot attach, even though the browser is running.
- **`vnc.html` returns 200 even when the VNC backend is dead** — it is a static page.
  Run `bootstrap.py --status`, not a curl, to know whether the desktop is up.
- **The X screen does not repaint on this sandbox**, so noVNC shows a frozen picture
  even with every process up (`scrot` of `:99` is byte-identical across seconds). The
  view to use is the **live view**, which serves the browser *tab* from CDP on 12001:
  `https://work-2-<work-host>/`. `bootstrap.py` starts it (`start_liveview`) together
  with the phone pages (`start_phone_login`, proxied through it).

The operator signs in via the live view —
`https://work-2-<work-host>/` (the `work-2-...` host from the session's work_hosts,
never `hostname`). noVNC
(`https://work-1-<work-host>/vnc.html?autoconnect=1&resize=remote`) still exists as a
fallback but shows the frozen X screen. Sending a `flowmusic.app/session/<id>`
link does not help: that is an in-app route, not a credential, and without the cookie it
redirects to the landing page.

A real track is registered in `library/music/` (`source: flowmusic-web`), and
`make_story.py` prefers a library track over the synth bed. `compose.py` loops a short
track with `-stream_loop -1`, so a 3-minute song fills a 5-minute episode.

### Never ask K for a Google login again

K's rule (2026-11-13): recover the session from the vault; asking K is the failure.
A fresh context plus vault cookies **and** stored storage restores the account with no
password (verified — the device-trust token lives in localStorage, so a cookie-only
restore still makes Google ask).

- On a fresh pod `bootstrap.py` already calls `restore_login()`; do not gate it on K.
- If a surface reads signed out, run `ops/login_vault.py restore` and re-check.
- **A `restore` must never overwrite a live surface.** Doing that on 2026-11-13 turned
  a working Studio login into the password prompt, which cost K a re-login. `restore`
  now keeps any live surface and replaces only the dead ones (`--force` overrides).
- Judge sign-in by positive evidence (the account email / YouTube avatar), never by
  cookie presence or by a word like "บัญชี" that both states show.

### AR's own identity (mailbox + browser profile)

AR (the agent) has its own identity, kept **outside** the public repo at
`/workspace/ax-tools/ar-identity/`: `creds.json` (the mail.tm mailbox, mode 600),
`browser-profile/` (the cookies that keep AR signed in), `accounts.json` (which
services AR has accounts on). Tools: `ops/ar_identity.py` (mailbox), `ops/ar_accounts.py`
(register), `ops/ar_browser.py` (profile).

- **K's rule:** a newly-registered mailbox is for throwaway signups only. Flow Music
  and Gemini stay on **K's account `aerismusic8@gmail.com`**; `check_login.py` returns
  `WRONG_ACCOUNT` (exit 3) on any other.
- **It does not survive a replaced sandbox on its own.** `/workspace` survives a
  *recycle* but a replaced sandbox gets a fresh, empty volume — and the vault excludes
  credential-shaped files, so on 2026-11-13 the mailbox, profile and register were
  gone. The mailbox password is now mirrored to the vault (`aridentity:creds`) and
  `ar_identity.py ensure` restores from it before creating a new address. **Run
  `ensure` first on a fresh pod.** The browser profile is still local; re-sign-in on
  the services AR uses is not automatic.

### The farm loop

`Farm.luau` and `Axe.luau` are the "farm" half of the game. Farming is not a
side activity: harvesting charges the axe, and the axe is what clears a wave.
Keep that link intact when adding content.

- The server owns every crop timer. `Farm.plant` and `Farm.harvest` take `now`
  as an argument, so the loop is testable without a clock and a client cannot
  speed growth up.
- Harvesting early returns `NOT_READY` and leaves the crop planted. A mistap
  must never destroy progress.
- The FARM button is a single tap on purpose. It harvests a ripe plot if one
  exists, otherwise plants in the first free plot. Mobile players should not
  have to aim at a plot.

### Enemy damage and death

Two bugs came from a real play session and are now guarded by source checks in
`scripts/check-hud-wiring.py` (WIRING 10):

- An enemy attacks only inside `Config.Wave.EnemyMeleeRange` and only after
  `Config.Wave.SpawnGraceSeconds`. Without both gates every enemy on the map
  damaged the player from any distance and a new player died in seconds.
- `humanoid.BreakJointsOnDeath = false` must be set before the `Died`
  connection. Roblox breaks the joints by default, which sends the head
  rolling; that reads as far more violent than this game wants.
- The `Died` handler calls `applySpawnStats` before `LoadCharacter`, because
  `Combat.damageCombatant` clears `combatant.alive` and only the spawn path
  sets it back. Without it a player can never fight again after dying.

Adding a module under `roblox/src/` means bumping the `SOURCE_BLOCKS` floor in
`AX_PC_CONTROL/pc1-roblox-build.ps1` and adding a marker, or the build
verifier will not prove the new code is inside the published place.

## Fields, travel and the HUD cadence

The game is now a town plus five monster fields, so the rules that used to be
implicit in "one arena" are written down here.

### Fields

- `Fields.luau` is the single source of truth for place ids, unlock levels,
  positions and arrival points. `Fields.list()` is the five fields;
  `Fields.getDef("Town")` is nil on purpose, because town is not a field.
- `Fields.spawnPoint(fieldId, index, count)` places monsters and never lands
  them on the arrival platform. Spawning on the platform dropped a wave on the
  player the moment they travelled in.
- `Fields.canEnter(id, level, ownedPass)` is the only gate. The server calls it
  in the `TravelZone` handler, and the client shows the same lock state from
  `Fields.snapshot`, so a button never promises a trip the server will refuse.

### Waves are per field

- `WaveDirector` keeps its own wave state, and the server keeps one director
  per field (`directorFor`). Two players farming two different maps do not
  share a wave.
- Only fields with somebody standing in them are advanced, so an empty map
  costs nothing. That is what makes five maps affordable.
- Travelling into a field calls `skipIntermission`, so the first wave starts on
  arrival instead of leaving the player alone for twelve seconds.
- A player in town sees `phase = "TOWN"` rather than another player's wave.

### Broadcast cadence (mobile)

The HUD snapshots used to be sent from the top level of the `Heartbeat`
connection, which is once per frame. On a phone that is a flood of events for a
bar that moves a few times a second, and it was the single biggest source of
client work. Now:

- `WaveState` snapshots go out at `Config.Tick.BroadcastInterval` (10 Hz), not
  the 30 Hz simulation rate.
- `FarmState` goes out at `Config.Tick.FarmBroadcastInterval` (1 Hz), because
  crops ripen over minutes.
- Both gates live *inside* the Heartbeat connection and remember when they last
  ran. Moving a gate outside the loop silently restores the flood, so WIRING 7d
  in `scripts/check-hud-wiring.py` checks the gate's position in the source and
  the cadence values in `Config.luau`.
- `roblox/tests/run.luau` asserts the cadence is slower than the tick rate.
  A frame-rate snapshot is the bug, so the two clocks must differ.

### Loot is keyed by archetype id, never by display name

`Items.DROPS` is keyed by archetype id, but a monster's display name is not its
id: `Enemies.def("RockGolem", "Rock Golem", ...)`. Passing the display name into
`Items.rollDrops` misses the table and silently falls back to the generic
potions, so a rare monster becomes a recoloured common one and nobody notices.

- `Enemies.scale()` returns `id` alongside `name`; `World.spawnEnemy` stores it
  as `enemy.archetype`, and the kill path rolls `enemy.archetype or enemy.name`.
- Key every drop lookup off `id` in tests too. `roblox/tests/run.luau` has a
  "multi-word monster keeps its own drop table" test that pins the difference.

`Skills.hotbar` had the same shape of bug from the other direction: it iterated
the `ORDER` id list but read definition fields (`def.id`, `def.kind`) off the
strings, so it always returned an empty hotbar. Resolve an id to its definition
before reading any field. When a lookup can silently return "nothing", assert
the result is non-empty in a test, not just that it is well-formed.

### Pushing when the sandbox token is read-only

The sandbox `GITHUB_TOKEN` cannot write: every push returns 403. Do not spend time
looking for an App key under `~/.config/aeris/` — that directory was on the ephemeral
overlay and is gone in a fresh pod, and `ax_vault.py` excludes `.pem` by design.

PC1 holds a classic PAT that **can** write, so hand the commits to PC1:

```bash
./scripts/push-via-pc1.sh          # bundle -> PC1 -> git push -> prints the remote SHA
```

It unshallows first, because a bundle of a shallow clone cannot be cloned ("Failed to
traverse parents of commit ..."). It also needs the pod reachable over HTTP, which the
port-12001 server in `/tmp/serve` provides.

Verified 2026-10-28: pushed 16 commits, `0001ef8d..90da7a80 main -> main`.

## Persistent memory hygiene

`.openhands/memory/MEMORY.md` is injected into every session prompt, so it is an
**operating card capped at 6 KB** — not a transcript. On 2026-11-10 it had grown
to 128 KB against that budget, and because the prompt truncates *from the top*,
the operating method and Rule #1 (free only) were being dropped from context.

The scheme (three tiers, each with a job):

| File | Role | Bound |
| --- | --- | --- |
| `MEMORY.md` | rules + pointers, injected every session | **hard cap 6 KB** |
| `MEMORY-ARCHIVE.md` | every memory ever written, reachable by grep | unbounded |
| `YYYY-MM-DD.md` | session working notes, never injected | unbounded |

Rules:

- New durable learning goes to **today's daily log first**. Promote a line to
  `MEMORY.md` only if it would change a future decision.
- To shrink the index, **move** superseded lines into the archive and leave a
  pointer — never delete. `MEMORY-ARCHIVE.md` already holds the full pre-2026-11-10
  index as a snapshot.
- **Find anything** in any tier: `python3 ops/memory_search.py "<query>"` greps the
  card, the archive and every daily log at once, grouped by section with line
  numbers (so the next step is a plain `sed -n 'A,Bp' <file>`). `--titles` lists
  every section. Use it instead of re-deriving what was already learned.
- `python3 ops/memory_guard.py` reports the sizes and **exits 1 over cap**;
  `--check` is the quiet form. `music938-1/tests/run.py::test_memory_guard` pins
  it, and `.github/workflows/ax-memory-guard.yml` turns a push that inflates the
  index red. The guard is a pure reader, so it can never block the posting or
  revenue rails.
- Do **not** raise `CAP_BYTES` to make a red run pass — fold lines into the archive.

### More than one agent runs against this repo

K's loop runs several AR sessions against the same branch at once. On 2026-11-12 two
sessions were handed the same "the memory keeps growing" problem within minutes and
produced two overlapping fixes; one merged first and the second rebased into a
conflict. Before starting a non-trivial change, `git fetch` and check whether a
parallel commit already did it — `git --no-pager log --oneline -5 FETCH_HEAD`. If it
did, reconcile into **one** design (adopt what is better and fold in only what is
missing) rather than merging two mechanisms that do the same job.
