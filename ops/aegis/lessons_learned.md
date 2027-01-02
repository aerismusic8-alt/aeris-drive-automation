# Lessons learned (append-only)

Read this before every preflight. One line per lesson, newest first at the
bottom; `python3 ops/aegis.py lesson "..."` appends.

- 2026-12-29 A worker that can only read and write cannot repair itself: PC1 sat
  dead for ten days because the fix (end a SYSTEM task) needed rights the worker
  never had. Give the agent a channel at the privilege level the repair needs.
- 2026-12-29 A liveness check that reads the lock the hung process holds always
  says "alive". Judge a channel by the timestamp it writes, never by process
  state you cannot see across sessions.
- 2026-12-29 A job must never select its own process: filtering
  `CommandLine -like '*worker.py*'` matched the job runner itself, which killed
  itself, wrote no result, and re-ran every two minutes. Target the task, or
  exclude your own `--once`.
- 2026-12-29 `raw.githubusercontent.com` caches for about five minutes; fetch a
  file pushed a minute ago from `api.github.com/contents?ref=main` with
  `Accept: application/vnd.github.raw` instead.
- 2026-12-29 `schtasks` itself can hang for minutes, and `Do` is a reserved word
  in PowerShell. Bound every external call
  (`cmd.exe /c ... > file` + `WaitForExit(ms)`), never a pipe.
- 2026-12-29 A status that changes must beat at once: `STARTING` sat on the branch
  for ten minutes while the loop was already answering `NO_JOB`, so an outside
  reader could not tell "just starting" from "running fine".
- 2026-12-29 An unknown measurement is not a failure. Reporting `None` as a
  breach makes a token-less CI run red for a reason that has nothing to do with
  the code.
- 2026-12-29T08:59:07Z A public repo is a broadcast channel: any artifact the agent writes there is published. Screenshots go to a throwaway branch and are deleted in the same cycle.
- 2026-12-29T09:45:33Z Never dispatch two ax-music-mv runs concurrently: the workflow's concurrency group cancels the older one silently (measured 2026-12-29 — run 52490807069 cancelled at 09:25:28Z by 52490815642). Dispatch one, wait for 'completed', then the next.
- 2026-12-29T09:45:33Z A workflow reads the REMOTE tree, so push state fixes and confirm GitHub HEAD == local HEAD before dispatching. Run 52490815642 went red with 'genre gate refuses 83: no voice measured' at 09:28 because the ledger fix reached main at 09:26:30Z, 20 minutes after the dispatch that needed it.
- 2026-12-29T10:21:36Z media-938 is at GitHub's hard ceiling of 1000 release assets: a new upload is refused with 422 'file_count limited to 1000 assets per release'. Replacing an existing asset name still works (the tool deletes then re-adds), so a corrected poster can ship, but a NEW file cannot. The two Short thumbnails could not be published for this reason; the rail then fell back to cover-<slug>.jpg.
- 2026-12-29T10:21:36Z A cover at 1376x768 is neither 16:9 nor 9:16, and it also failed 'title is not a flood fill' (69.31% bright, max 45). release.py falls back to that cover when thumb-<kind>-<slug> is absent, and yt_publish refuses the upload — so a song whose poster is only a bad cover can never publish. Fix the poster, never the floor: the Short's own 1080x1920 thumb passes 12/12.
- 2026-12-29T10:21:36Z main moves under a long cycle: the dispatch guard refused three times in 15 minutes because a rail committed while I worked. Pull immediately before dispatch, not once at the start.
- 2026-12-29T10:22:05Z CORRECTION to the 10:21 lesson: music938-1/library/thumbs/*.jpg is tracked in git (55 files before this cycle), so a new Short poster travels by COMMIT, not by release asset. Today's run fell back to the cover only because the two thumbs were uncommitted at dispatch time. The 1000-asset ceiling still blocks new media files (shorts/masters/MVs) — but not posters.
- 2026-12-29T14:07:43Z media-938, the shared release the art shards rode beside the song masters, reached GitHub's 1000-asset ceiling, so every art shard upload answered 422 file_count and the daily art rail could never record a work again (run 52535455702). Cured by giving art its own release family art-938/art-938-b/... with pick_release() walking it and stepping over a member that fills mid-upload. Verified: run 52536881816 green, genart-0039.tar live on art-938, watchdog green.
- 2026-12-29T16:35:58Z CORRECTION: 1376x768 is INSIDE thumb_standard's 2% aspect tolerance (axis ratio 1.7917 vs 1.7778 = 0.0139), so shape alone did not refuse it. The 2026-12-29 red named only '16:9 or 9:16' for the RELEASE copy, while the LOCAL 1376x768 copy failed the flood-fill cap at 69.31% bright. Read the rule name in the refusal, never infer the cause from the dimensions.
- 2026-12-29T16:35:59Z covers.settle_poster is the one place a poster is shaped and measured: exact 16:9 fit, then brightness stepped down until ops/thumb_standard passes, False when it cannot. flow_song._cover, covers.write_cover, make_song and release.py all use it, so a below-floor poster is caught in seconds instead of after a batch has set up.
- 2027-01-01T03:03:12Z A join is not a concat and a skip keyed on the name cannot replace a file: flow_song._join spliced the extend with plain concat (2.06s hole at 137.6s of 280.5s) and publish_media skipped any existing asset name, which made its own delete-and-replace branch unreachable. Both silent; both found by measuring the artifact, not by reading the code.
- 2027-01-02T16:36:08Z The daily release red is a dry catalogue, and the local repro lies unless YT_CLIENT_ID and YT_CLIENT_SECRET are named too: release.py answers 'Could not determine client ID' and falls back to the ledger, which plans 6 items and reads healthy while the runner plans 0. Read the runner log's 'plan: 0 pending' line, then cure it by producing a song (flow_song -> remaster -> publish_media -> ax-music-mv -> ax-music-release), never by touching the planner.
