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
