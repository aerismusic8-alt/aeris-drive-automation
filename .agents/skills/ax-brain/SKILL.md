---
name: ax-brain
description: The alarm clock and the decision layer that let AR wake without K speaking — how many wakes a day, what each one is for, and how a wake is proven to have done something.
---

# The brain that wakes

A cron that runs a script is a reflex. It repeats what it was told, and it cannot
notice that what it was told is now wrong — that is how 24 of 28 song masters
shipped clipping without anything turning red.

`ops/brain.py` is the other half: it reads what the system found out about
itself (`music938-1/work/self-dev.json`), picks **one** gap, and hands a fresh
conversation an order with an acceptance test. `.github/workflows/ax-brain-wake.yml`
is the alarm clock.

## How many wakes a day, and why

**Three fixed, plus one on failure. Four is the ceiling.**

| wake | time (ICT) | job |
| --- | --- | --- |
| 1 | 08:00 | read what the overnight rails produced; close or reopen gaps on that evidence |
| 2 | 14:00 | one deep gap — code, render, measurement |
| 3 | 21:00 | verify the day's output with `ops/clip_senses.py`, write the memory card |
| 4 | on rail failure | the moment the brain is actually needed; rare, so it is cheap |

The number is set by **how long one gap takes**, not by how often a timer can
fire. A wake costs a cold start — a new conversation re-reads CHARTER, the brief
and the skill card before it can think — and buys at most one closed gap. A
measured session on 2026-12-03 closed one gap in 30-60 minutes of wall clock.

- Waking every hour is 24 cold starts, competing sandboxes, and half-finished
  work. It also burns quota for no extra output.
- Waking once a day lets a failed rail sit for 24 hours, which is how a channel
  goes a week without posting.
- Three is what fits the work: ~11 gaps at 3 a day is about four days, and the
  memory card and the daily log are still small enough to re-read every wake.

`--min-gap-hours 4` refuses a wake that arrives before the previous one could
have finished. That guard is the difference between a brain and a twitch.

## The hourly watch (K, 2026-12-03)

K asked for a wake every hour, to catch "the death, the silence and the things we
did not expect". That is a different job from closing a gap, so it is a different
wake:

- **`ops/watchdog.py`** runs every hour and is a *script*, not a conversation: a
  rail that failed, a rail that has gone quiet for 3x its own observed cadence,
  nothing published for 26 h, an artifact gone stale, an open gap older than 48 h.
- **`ops/brain.py --watch`** starts a conversation only when there is a finding,
  and each finding escalates once then waits out a cooldown (HIGH 6 h, MED 12 h,
  LOW 24 h). A six-hour silence must not start six conversations.
- The hourly path costs a 40-second job on a green hour.

Two calibration lessons, both found by running it:

- **The cron is not a promise.** GitHub fires schedules best-effort; this repo's
  `0 */4 * * *` produce rail actually ran every 9-23 h. Judging "dead" against the
  YAML flagged 8 healthy rails. The test is the rail's own recent median gap.
- **A weekly job is not a dead job.** Comparing everything against 26 h made every
  weekly audit a false alarm, which is how an alarm becomes wallpaper.

## Commands

```bash
python3 ops/brain.py --order      # decide, write music938-1/work/brain-order.json
python3 ops/brain.py --wake       # decide and start the conversation
python3 ops/brain.py --log        # how many wakes, and what they ordered
python3 ops/brain.py --gap <id>   # force one gap (for testing)
python3 ops/watchdog.py           # the hourly check, on demand
python3 ops/brain.py --watch      # check, and wake only for something wrong
python3 ops/brain.py --watch --dry-run
```

`work/brain-log.jsonl` is the evidence. It records every order and every started
conversation, so "the brain wakes itself" is a claim you can check with
`--log`, not something you have to believe.

## What makes an order good

- **One gap.** A wake that tries three things finishes none and leaves the
  record ambiguous about which one failed.
- **An acceptance test, not a description.** Each gap prefix maps to the command
  that would prove it: `refused:` → re-render and `clip_standard` must print
  PASS 15/15; `cron-never:` → trigger it and show the run URL.
- **Self-contained.** The new conversation has no memory of the one that wrote
  the order. Everything it needs — repo, rules, evidence, test — is in the text.
- **Honest failure is allowed.** If the gap cannot be closed, the wake sets it to
  `abandoned` with a reason naming what would have to change. A wake that reports
  honestly and closes nothing is better than one that closes a gap on a guess.

## Rules every wake inherits

Free only. Read `ops/HOLD.md` and `ops/PUBLISH-HOLD` before touching anything that
publishes, renders or enables. Never ask K for a Google login. Never decide on
stale data — read the artifact, not the memory of it.
