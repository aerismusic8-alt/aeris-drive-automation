# Where the limits are, and how to work without hitting them

K, 2026-12-29: "ต้องการหาวิธีที่ใช้งานแบบไม่ติดลิมิต".

The answer is not a bigger plan — it is **which machine runs the work**. This
account already has two planes with no per-run limit at all. The only limit that
bites is the one on the plane we happen to use for agentic work, and that plane
can be replaced.

Everything below was measured on 2026-12-29 by `ops/automation_budget.py`, the
GitHub API, and `ops/pc1_agent/ctl.py`. Re-read it, do not trust this file's
numbers a week later.

## The four planes

| Plane | What runs there | Cost | Limit |
| --- | --- | --- | --- |
| **GitHub Actions, `ubuntu-latest`** | 36 workflow files, 29 of them on a cron: release, MV, clip, crosspost, dashboard, watchdog, memory guard, paper traders | **free, unlimited minutes** — the repository is public | none per run; a cron tick can arrive hours late |
| **GitHub Actions, `self-hosted` (PC1)** | 9 files: Roblox build/publish/survey, bank sync, heal, app token | free (own machine) | one runner, so jobs queue behind each other |
| **OpenHands Cloud automations / conversations** | 13 automations (1 enabled) + every `ops/brain.py` wake | free tier | **20 sandboxes a day**, then `SKIPPED — daily_sandbox_limit` |
| **Agent Canvas on PC1 (local)** | agent conversations and automations on K's own machine | free (own machine) | none from the platform; the machine must be on |

Measured consumption today: **9 of 20** cloud sandboxes (1 automation run + the
8-wake ceiling), **50 of 10,000** YouTube units. So nothing is at its limit right
now — the cap was never the reason work stopped.

## Limits no architecture removes

Say these out loud instead of promising "no limit":

- **YouTube Data API: 10,000 units a day**, shared by the whole Cloud project, not
  per channel. `ops/yt_quota.py` is the ledger; every upload path reserves first.
- **Per-channel daily upload caps** (YouTube answers `uploadLimitExceeded`, HTTP
  400). A normal outcome, not a failure — the ledger records successes only.
- **GitHub REST: 5,000 requests an hour** per token.
- **The platform's 20 sandboxes a day** — that one *is* avoidable, by not doing the
  work on that plane.

## The strategy that does not hit a limit

1. **Deterministic work goes to an Actions cron.** Rendering, releasing,
   crossposting, watching, measuring: no LLM, no sandbox, free and unlimited on a
   public repo: 29 rails are on a cron there today.
2. **Agentic work keeps one cloud slot.** One automation (the 07:00 Bangkok
   cycle) plus the brain's wake ceiling of 8 leaves 11 sandboxes a day of headroom
   for K's own conversations and retries. `ops/automation_budget.py` exits
   non-zero if the schedule stops fitting.
3. **Unlimited agentic work, if it is wanted, runs locally.** Agent Canvas on PC1
   starts conversations on a local agent-server, so the 20-a-day cap does not
   apply at all. The trade is that the machine must be on and it becomes a second
   control plane. It is blocked today by a Windows policy, not by us — see below.
4. **Windows-only work uses PC1's runner**, proven alive on 2026-12-29T02:35Z: a
   dispatched `ax-pc1-heal` was picked up by runner `PC1-AERIS` within seconds.
   `ax-music-produce` is *not* a PC1 rail — it runs on `ubuntu-latest` — and the
   only PC1 rail on a cron is `ax-pc1-bank-sync`, which is disabled, so PC1 has had
   no scheduled job since 2026-12-18. This is *not* the `pc1_agent` git-branch
   worker, which has been dead since that same day; the runner and the worker are
   two different channels and only the worker needs K at an elevated prompt.

## What is switched off (free capacity, not a limit)

Eight scheduled rails are `disabled_manually`, and every one of them would run on
the free plane:

| Rail | What it does |
| --- | --- |
| `ax-music-trivia` | the เกร็ดความรู้ lane — renders and uploads one fact a day |
| `ax-music-concert-render` | concert-style render |
| `ax-music-reactive` | audio-reactive clip render |
| `ax-music-surreal-render` | surreal render |
| `ax-music-admin` | FB page watch + draft |
| `ax-roblox-live-state` | hourly maturity-label sample (read-only, commits each hour) |
| `ax-token-heartbeat` | pure token check, pages K only when a token lapses |
| `ax-pc1-bank-sync` | bank → `D:` sync on PC1 |

Turning one on costs nothing and consumes no limited resource. What it does
consume is *publishing*: the four render lanes post, so they are K's decision, not
a default. `ax-token-heartbeat` is a pure check and was re-enabled on 2026-12-29
as the first proof that the free plane has room.

## The local plane, and its one blocker

`npx @openhands/agent-canvas` on PC1 dies at the agent-server:

```
[agent-server] Failed to spawn: agent-server
[agent-server] cause: An Application Control policy has blocked this file. (os error 4551)
```

`openhands-agent-server` is pure Python; `uvx` writes its console script as an
unsigned `.exe` in the uv cache, and Windows Application Control refuses it. The
automation service (18001) and the UI (3001, 8000) still start, so the page loads
and every `/api` call fails against a dead 18000.

Three ways out, cheapest first:

```powershell
# 1. Which policy fired, and on which file
Get-WinEvent -LogName 'Microsoft-Windows-CodeIntegrity/Operational' -MaxEvents 50 |
  Where-Object { $_.Id -in 3076, 3077 } | Format-List TimeCreated, Id, Message

# 2. Smart App Control state (0 off, 1 enforced, 2 evaluation)
Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -Name VerifiedAndReputablePolicyState
```

- Smart App Control on → turn it off (one-way; needs a reset to re-enable).
- WDAC/AppLocker policy (managed device) → IT allow rule for the uv cache path.
- Either way, **WSL2 is the robust route**: install Ubuntu, install node, run the
  canvas inside WSL, open `http://localhost:8000` from Windows. The Windows code
  integrity policy does not apply to Linux binaries.

## Check it

```bash
python3 ops/automation_budget.py           # sandboxes, quota, unbounded jobs
python3 ops/automation_budget.py --json    # the same, machine-readable
python3 ops/pc1_agent/ctl.py health        # is the PC1 worker alive?
```
