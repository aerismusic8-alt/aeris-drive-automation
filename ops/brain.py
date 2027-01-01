#!/usr/bin/env python3
"""The wake: pick exactly one thing to do, then start a conversation that does it.

A cron that runs a script is a reflex, not a brain — it repeats what it was told.
This is the other half: read what the system found out about itself, choose the
single most useful gap, and hand a fresh conversation an order it can finish in
one sitting.

Three fixed wakes a day (08:00, 14:00, 21:00 ICT) plus one on a rail failure.
The reasoning is in `.agents/skills/ax-brain/SKILL.md`; the short version is that
a wake costs a cold start and buys at most one closed gap, so the cadence is set
by how long one gap takes, not by how often a timer can fire.

Usage:
  python3 ops/brain.py --order          # decide and write work/brain-order.json
  python3 ops/brain.py --wake           # decide and start the conversation
  python3 ops/brain.py --log            # what have the wakes done?
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELF_DEV = ROOT / "music938-1" / "work" / "self-dev.json"
ORDER = ROOT / "music938-1" / "work" / "brain-order.json"
LOG = ROOT / "music938-1" / "work" / "brain-log.jsonl"
WATCH_STATE = ROOT / "music938-1" / "work" / "watchdog-state.json"
LEASE = ROOT / "music938-1" / "work" / "brain-lease.json"
LEASE_TTL_MIN = 90
# Every wake starts a sandbox, and the platform allows 20 sandboxes a day across
# everything — automations, wakes and K's own conversations. The hourly watch had
# no daily ceiling, so a bad day could ask for 24 conversations and the last ones
# came back `SKIPPED — daily_sandbox_limit`, which reads like a bug and is not.
# 8 is the ceiling for the whole day on both paths; `ops/automation_budget.py`
# proves that ceiling plus the enabled automations still fits under 20.
WAKE_BUDGET = 8
# an unresolved finding escalates once, then waits: a silence that lasts six
# hours must not start six conversations
COOLDOWN = {0: 6.0, 1: 12.0, 2: 24.0}
API = "https://app.all-hands.dev/api/v1/app-conversations"
START_TASKS = "https://app.all-hands.dev/api/v1/app-conversations/start-tasks"
REPO = "aerismusic8-alt/aeris-drive-automation"

# open first: someone said this is not done. verified next: the check passed once
# and must not silently rot. abandoned gaps are only worth a wake if new evidence
# arrived, which the caller cannot know, so they are skipped.
RANK = {"open": 0, "reopened": 1, "verified": 2}

# A verified gap is only worth another wake when there is something new to say:
# evidence stamped after the fix, or a proof old enough to be worth re-checking.
# Ranking verified gaps by their lifetime `seen` count instead pinned the
# loudest-ever gap at the front forever — `board-dark` was ordered 66 of 205
# wakes, including once *after* it had been verified, so no other gap got a turn.
RECHECK_DAYS = 14.0

ACCEPTANCE = {
    "board:": "re-run the board command that produced the evidence line and show "
              "the count changed, or say plainly that it cannot change and why",
    # A refusal is cured by a *passing artifact*, not by a render. The clip in
    # the store may already be the re-render that fixed it (2027-01-01:
    # short-song-h3-29-takorn-kong-fa measured PASS 16/16 straight from
    # media-938), and re-rendering it costs a content slot for no new evidence.
    # The rule count is not named on purpose: it moves when a profile gains a
    # check, and a criterion that says "must print PASS 15/15" then never passes.
    "refused:": "measure before you render — a clip already in the media store is "
                "evidence: `pull_media.fetch('<name>.mp4')`, then "
                "`python3 ops/clip_standard.py <file>`; when every rule passes the "
                "recheck is done. Render again only if the store's copy is the one "
                "the gate refused; then the gate must print PASS on every rule",
    "cron-never:": "trigger the workflow once by hand and show the run URL, then "
                   "check the schedule block is on the default branch",
    "never-ran:": "run the rail once and paste the command, the exit code and the "
                  "artifact it wrote",
    "repair-pending": "re-run the repair and show the release no longer lists it",
    # The release rail's red is almost always the catalogue, not the rail: since
    # 2026-12-29 it exits 5 when `release.plan()` offers nothing, and nothing on a
    # runner can refill that (ax-music-produce passes --no-flow, so its beds are
    # refused by provenance). Measured three times in two days (2026-12-29T02:52,
    # 2026-12-30T01:16 and 15:57): every one was a dry catalogue and the cure was
    # one sung master. Naming it here is what stops the next wake re-deriving it.
    "rails:failed:.github/workflows/ax-music-release.yml":
        "run the planner — python3 music938-1/scripts/release.py --next --count 1 "
        "prints `plan: 0 pending` when the catalogue is dry; if it is, produce a "
        "sung master (flow_song.py <slug> on the logged-in desktop, then "
        "remaster_songs.py --only <slug>, publish_media.py --only songs) and show "
        "the plan is non-empty — do not debug the planner",
    # The compilation rail's red was ffmpeg, not YouTube: the ten-new-songs album
    # held `cover-<first song>.jpg` under all ten tracks, and songs 86-99 reached
    # the store through `--only songs` without their covers (2026-12-31, run
    # 53011251217). Read the ffmpeg error line before touching the uploader: the
    # run had uploaded nothing yet.
    "rails:failed:.github/workflows/ax-music-compilation.yml":
        "read the step's ffmpeg error first — `Error opening input file …/covers/"
        "cover-<slug>.jpg` means the media store is missing that cover, not that "
        "the render or the uploader is broken; regenerate it with "
        "`python3 music938-1/scripts/covers.py --only <slug>` and publish it with "
        "`publish_media.py --only covers`, then show `pull_media.fetch('cover-"
        "<slug>.jpg')` returns a path",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def acceptance_for(gap_id: str) -> str:
    for prefix, test in ACCEPTANCE.items():
        if gap_id.startswith(prefix):
            return test
    return ("re-run whatever produced the evidence and show the new output; a gap "
            "does not close on an opinion")


def _has_fresh_evidence(gap: dict) -> bool:
    """Evidence stamped after the fix was verified is news; older is the same news."""
    verified_at = str(gap.get("verified_at") or "")
    if not verified_at:
        return True
    return str(gap.get("last_seen") or "") > verified_at


def _recheck_due(gap: dict, at: datetime | None = None) -> bool:
    """A proof older than RECHECK_DAYS is worth looking at again, whatever it says."""
    verified_at = gap.get("verified_at")
    if not verified_at:
        return True
    then = datetime.fromisoformat(verified_at)
    return ((at or datetime.now(timezone.utc)) - then).total_seconds() / 86400 >= RECHECK_DAYS


def candidates(doc: dict, at: datetime | None = None) -> list[dict]:
    out = []
    for gap in doc.get("gaps", {}).values():
        # A malformed/partial ledger entry must not crash the whole wake. The
        # live ledger can carry a note-shaped dict with no id; skip it rather
        # than letting `candidates()` raise on a field every caller assumes.
        if not isinstance(gap, dict) or not gap.get("id"):
            continue
        status = gap.get("status", "")
        if status not in RANK:
            continue
        if status == "verified" and not (_has_fresh_evidence(gap)
                                         or _recheck_due(gap, at)):
            continue
        out.append(gap)

    def rank_key(g: dict) -> tuple:
        if g["status"] == "verified":
            # oldest proof first, so a recheck that passes moves the gap to the
            # back of the queue instead of leaving it in front for good
            return (RANK["verified"], 0, g.get("verified_at", ""), g.get("last_seen", ""))
        return (RANK[g["status"]], -int(g.get("seen", 1)), "", g.get("last_seen", ""))

    out.sort(key=rank_key)
    return out


def order_for(gap: dict) -> dict:
    return {
        "wake": now(),
        "gap": gap["id"],
        "status": gap.get("status"),
        "evidence": gap.get("evidence", ""),
        "seen": gap.get("seen", 1),
        "attempts": len(gap.get("attempts", [])),
        "acceptance": acceptance_for(gap["id"]),
        "rules": [
            "free only — no paid API, no credits",
            "read ops/HOLD.md and ops/PUBLISH-HOLD first; if a hold is active, do "
            "not publish, render or enable anything",
            "never ask K for a Google login; recover the session from the vault",
            "one gap per wake; if it cannot be finished, write down why in "
            "self_dev so the next wake does not re-derive it",
            "measure before claiming done; a gap closes on a command's output",
        ],
    }


def prompt_for(order: dict) -> str:
    rules = "\n".join(f"- {r}" for r in order["rules"])
    return f"""You are AR, waking on a schedule in aeris-drive-automation (K's account).

First: read .openhands/CHARTER.md, then run `python3 ops/brief.py`, then read
`.agents/skills/ax-account/SKILL.md`. The system's own record says this gap is
the most useful thing to do right now:

  gap:        {order['gap']}
  status:     {order['status']} (seen {order['seen']}x, {order['attempts']} attempts)
  evidence:   {order['evidence']}

Acceptance — this is how the gap closes, not a summary:
  {order['acceptance']}

Rules:
{rules}

Work in this order: understand the gap from the artifact that produced it (never
from memory), make the smallest change that addresses it, run the test or command
that proves it, then record the result in music938-1/work/self-dev.json (status
verified/cleared with the command output as evidence) and append a short entry to
today's .openhands/memory/YYYY-MM-DD.md. Commit and push.

If the gap is genuinely not closable in this session, set its status to
"abandoned" with a `reason` that names what would have to change, and say so
plainly. A wake that reports honestly and closes nothing is better than one that
closes a gap on a guess.
"""


def write_order(order: dict, event: str = "ordered") -> None:
    try:
        alert = json.loads(ORDER.read_text()).get("auth_alert")
    except BaseException:
        alert = None
    if alert and "auth_alert" not in order:
        order["auth_alert"] = alert
    ORDER.write_text(json.dumps(order, ensure_ascii=False, indent=1) + "\n")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": order["wake"], "event": event,
                             "gap": order["gap"]}, ensure_ascii=False) + "\n")


def write_idle() -> None:
    """Record a wake that found nothing, in the order file as well as the log.

    `brain-order.json` is the artifact a cold session reads first, so leaving the
    previous gap in it hands the next reader work the ledger no longer ranks: on
    2027-01-01 it still named `refused:facebook-page-short-song-h3-29-takorn-
    kong-fa` after that gap had been cleared by measurement.
    """
    write_order({"wake": now(), "gap": "", "status": "idle",
                 "evidence": "no open or verified gap was due for a wake"},
                event="idle")


def _escalate_auth(detail: str) -> None:
    """The platform rejected the key: file one issue, not three red runs a day.

    An API key cannot be minted from inside a pod — that needs a signed-in
    session on app.all-hands.dev — so a wake that dies on 401 is a rail that can
    never go green. K (2026-12-05): "Remote ไปทำแทน K". The durable record is a
    GitHub issue that names the one action only the account owner can take, and
    the run stays quiet instead of repeating the same red three times a day.
    """
    token = os.environ.get("AX_GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    title = "AX wake blocked: the OpenHands API key is rejected"
    body = (
        "`ops/brain.py --wake` cannot start a session. The platform answered "
        "`401 NoCredentialsError`, and the same key fails from the pod, so it is "
        "expired rather than misconfigured.\n\n"
        f"```\n{detail.strip()}\n```\n\n"
        "**The one fix, and only the account owner can do it**: sign in at "
        "https://app.all-hands.dev/settings/api-keys, create a new API key, and "
        "replace the repository secret `OPENHANDS_API_KEY` (Settings → Secrets "
        "and variables → Actions). The wake loop resumes on the next tick with "
        "no other change.\n\n"
        "_Filed automatically by `ops/brain.py`; it will not open a second copy "
        "while this one is open._")
    if not token:
        print("::warning::OpenHands API key rejected and no GITHUB_TOKEN to file it")
        return
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    # The issue *list* lags a few seconds behind a create, which filed the same
    # alert twice within one test. The marker is written by this function and
    # committed by the workflow, and the single-issue GET is strongly consistent.
    try:
        known = json.loads(ORDER.read_text()).get("auth_alert", {}).get("number")
    except BaseException:
        known = None
    if known:
        try:
            one = urllib.request.Request(
                f"https://api.github.com/repos/{REPO}/issues/{known}", headers=headers)
            with urllib.request.urlopen(one, timeout=30) as resp:
                if json.loads(resp.read() or b"{}").get("state") == "open":
                    print(f"::warning::{title} (issue #{known} already open)")
                    return
        except BaseException:
            pass
    payload = json.dumps({"title": title, "body": body, "labels": ["ax-wake"]}).encode()
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/issues",
                                 data=payload, method="POST",
                                 headers={**headers, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            made = json.loads(resp.read() or b"{}")
        try:
            order = json.loads(ORDER.read_text())
        except BaseException:
            order = {}
        order["auth_alert"] = {"number": made.get("number"),
                               "url": made.get("html_url"), "at": now()}
        ORDER.write_text(json.dumps(order, ensure_ascii=False, indent=1) + "\n")
        print(f"::warning::{title} — filed {made.get('html_url')}")
    except urllib.error.HTTPError as exc:
        # The label may not exist; the issue still has to land.
        if exc.code == 422:
            payload = json.dumps({"title": title, "body": body}).encode()
            req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/issues",
                                         data=payload, method="POST",
                                         headers={**headers, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                made = json.loads(resp.read() or b"{}")
            print(f"::warning::{title} — filed {made.get('html_url')}")
        else:
            print(f"::warning::{title} — could not file: HTTP {exc.code}")


def recorded_auth_alert() -> int | None:
    """The open 401 issue number this brain filed, or None. Reads ORDER only."""
    try:
        alert = json.loads(ORDER.read_text(encoding="utf-8")).get("auth_alert") or {}
    except BaseException:
        return None
    number = alert.get("number")
    return number if isinstance(number, int) else None


def _forget_auth_alert() -> None:
    try:
        order = json.loads(ORDER.read_text(encoding="utf-8"))
    except BaseException:
        return
    if order.pop("auth_alert", None) is not None:
        ORDER.write_text(json.dumps(order, ensure_ascii=False, indent=1) + "\n")


def _clear_auth_alert() -> None:
    """A wake that started proves the key works: close the stale 401 issue.

    `_escalate_auth` files one issue on a 401 and nothing ever closed it, so a
    recovered key left a red issue open forever (issue #80, 2026-12-05). Mirror
    the PC1-health pattern: on a successful start, close the alert this brain
    filed and drop the marker. Never raises — a cleanup failure must not fail a
    wake that already succeeded.
    """
    number = recorded_auth_alert()
    if number is None:
        return
    token = os.environ.get("AX_GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        return
    headers = {"Authorization": f"Bearer {token}",
               "Accept": "application/vnd.github+json",
               "Content-Type": "application/json"}
    base = f"https://api.github.com/repos/{REPO}/issues/{number}"
    try:
        with urllib.request.urlopen(
                urllib.request.Request(base, headers=headers), timeout=30) as resp:
            if json.loads(resp.read() or b"{}").get("state") != "open":
                _forget_auth_alert()
                return
        note = json.dumps({"body": "Resolved: a wake started a session, so the key "
                                   "is valid again. Closing automatically."}).encode()
        urllib.request.urlopen(urllib.request.Request(
            f"{base}/comments", data=note, method="POST", headers=headers), timeout=30)
        urllib.request.urlopen(urllib.request.Request(
            base, data=json.dumps({"state": "closed"}).encode(), method="PATCH",
            headers=headers), timeout=30)
        _forget_auth_alert()
        print(f"auth alert #{number} cleared — the key is valid again")
    except BaseException as exc:
        print(f"::warning::could not clear auth alert #{number}: {exc}")


def start(order: dict, prompt: str | None = None) -> dict:
    key = os.environ.get("OPENHANDS_CLOUD_API_KEY") or os.environ.get("OPENHANDS_API_KEY")
    if not key:
        raise SystemExit("no OPENHANDS_API_KEY in the environment")
    body = json.dumps({
        "initial_message": {"content": [{"type": "text",
                                         "text": prompt or prompt_for(order)}]},
        "selected_repository": REPO,
        "selected_branch": "main",
        "title": f"AR wake: {order['gap']}"[:80],
    }).encode()
    req = urllib.request.Request(API, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            started = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:400].decode("utf-8", "replace")
        if exc.code in (401, 403):
            _escalate_auth(f"HTTP {exc.code} {detail}")
            with LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": now(), "event": "auth-expired",
                                     "gap": order.get("gap")}, ensure_ascii=False) + "\n")
            raise SystemExit(0)
        raise SystemExit(f"start failed: HTTP {exc.code} {detail}")
    # POST answers with a start task, not a conversation. Poll it until it is
    # READY and record the real app_conversation_id — passing a start-task id to
    # the conversation endpoints returns [null], which reads like a failed wake.
    if not started.get("app_conversation_id") and started.get("id"):
        for _ in range(40):
            time.sleep(5)
            poll = urllib.request.Request(
                f"{START_TASKS}?ids={started['id']}",
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
            try:
                with urllib.request.urlopen(poll, timeout=60) as resp:
                    body = json.loads(resp.read() or b"[]")
            except urllib.error.HTTPError:
                continue
            items = body if isinstance(body, list) else body.get("items", [])
            if items and items[0]:
                started.update(items[0])
                if started.get("app_conversation_id") or started.get("status") == "READY":
                    break

    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": now(), "event": "started", "gap": order["gap"],
                             "start_task": started.get("id"),
                             "conversation": started.get("app_conversation_id")},
                            ensure_ascii=False) + "\n")
    _clear_auth_alert()
    return started


def lease_live() -> dict | None:
    """A wake that is still running holds the brain; a second one must wait.

    Two dispatches at 12:13 on 2026-12-03 both ordered the same gap and one lost
    its push — three sessions answering the same question with different fixes is
    what that looks like from outside. The lease makes "one gap, one owner" a
    rule instead of a hope. It expires on its own so a crashed wake cannot lock
    the brain out.
    """
    if not LEASE.exists():
        return None
    try:
        held = json.loads(LEASE.read_text(encoding="utf-8"))
    except ValueError:
        return None
    age_min = (datetime.now(timezone.utc)
               - datetime.fromisoformat(held["at"])).total_seconds() / 60
    return held if age_min < LEASE_TTL_MIN else None


def take_lease(gap: str, conversation: str | None) -> None:
    LEASE.write_text(json.dumps({"at": now(), "gap": gap, "conversation": conversation,
                                 "ttl_min": LEASE_TTL_MIN}, ensure_ascii=False) + "\n")


def watch_order(findings: list[dict]) -> dict:
    lines = "\n".join(f"- [{('HIGH','MED','LOW')[min(f['severity'], 2)]}] {f['what']}"
                       f"\n  {f['detail']}" for f in findings)
    top = findings[0]
    return {
        "wake": now(), "gap": top["key"], "status": "watch",
        "evidence": top["what"], "seen": 1, "attempts": 0,
        "findings": findings,
        "acceptance": "the finding disappears from `python3 ops/watchdog.py` on the "
                      "next run — fixed at the cause, not silenced",
        "rules": [
            "free only — no paid API, no credits",
            "read ops/HOLD.md and ops/PUBLISH-HOLD first; if a hold is active, do "
            "not publish, render or enable anything",
            "never ask K for a Google login; recover the session from the vault",
            "fix the cause; never disable, rename or weaken the check that found it",
            "one finding per wake — take the highest severity and leave the rest "
            "for the next one",
        ],
    }


def watch_prompt(order: dict) -> str:
    findings = "\n".join(f"- [{('HIGH','MED','LOW')[min(f['severity'], 2)]}] "
                          f"{f['what']}\n  {f['detail']}" for f in order["findings"])
    rules = "\n".join(f"- {r}" for r in order["rules"])
    return f"""You are AR, woken by the hourly watchdog in aeris-drive-automation.

The watchdog found this:
{findings}

Fix the highest-severity one. Acceptance: it stops appearing in
`python3 ops/watchdog.py` because the cause is gone — not because the check was
weakened, disabled or renamed.

Start by reading .openhands/CHARTER.md, running `python3 ops/brief.py`, and
reading `.agents/skills/ax-account/SKILL.md`. Then find out *why* from the
artifact (the run log, the workflow file, the ledger) — never from memory.

Rules:
{rules}

When done: record what you found and did in music938-1/work/self-dev.json and in
today's .openhands/memory/YYYY-MM-DD.md, commit and push. If the cause is outside
our control (for example GitHub not firing a schedule), say so plainly and write
down what would have to change — that is a complete answer, not a failure.
"""


def last_wake_age_hours() -> float:
    if not LOG.exists():
        return 1e9
    newest = None
    for line in LOG.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("event") == "started":
            newest = row["at"]
    if not newest:
        return 1e9
    then = datetime.fromisoformat(newest)
    return (datetime.now(timezone.utc) - then).total_seconds() / 3600


def wakes_today(log: Path | None = None) -> int:
    """Sandboxes this brain already started today (UTC), from its own log."""
    p = Path(log) if log else LOG
    if not p.exists():
        return 0
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    n = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("event") == "started" and str(row.get("at", ""))[:10] == day:
            n += 1
    return n


def budget_spent(budget: int, log: Path | None = None) -> bool:
    """True when today's wakes have reached `budget` — refuse, do not ask again."""
    spent = wakes_today(log)
    if spent >= budget:
        print(f"skipped: {spent} wake(s) already today (budget {budget}) — every wake "
              "is a sandbox and the platform allows 20 a day across automations, "
              "wakes and K's conversations; the next wake gets the rest")
        return True
    return False


def show_log() -> int:
    if not LOG.exists():
        print("no wakes yet")
        return 0
    rows = [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines() if x.strip()]
    started = [r for r in rows if r.get("event") == "started"]
    ordered = [r for r in rows if r.get("event") == "ordered"]
    idle = [r for r in rows if r.get("event") == "idle"]
    print(f"{len(started)} wake(s), {len(ordered)} order(s), {len(idle)} idle")
    for r in rows[-10:]:
        print(f"  {r['at']}  {r['event']:<8} {r.get('gap', '')[:56]}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--order", action="store_true", help="write the order only")
    ap.add_argument("--wake", action="store_true", help="write the order and start it")
    ap.add_argument("--log", action="store_true", help="show past wakes")
    ap.add_argument("--watch", action="store_true",
                    help="hourly watch: check, and wake only for something wrong")
    ap.add_argument("--gap", help="force a gap id instead of choosing")
    ap.add_argument("--dry-run", action="store_true", help="decide but do not start")
    ap.add_argument("--min-gap-hours", type=float, default=4.0,
                    help="refuse to wake if the last wake was this recent")
    ap.add_argument("--max-per-day", type=int, default=WAKE_BUDGET,
                    help="refuse to wake past this many wakes today (a sandbox each)")
    a = ap.parse_args()
    if a.log:
        return show_log()

    if a.watch:
        import watchdog  # noqa: PLC0415  local module

        doc = watchdog.check()
        if doc["green"]:
            print(f"{doc['at']}  green — nothing dead, nothing silent")
            return 0
        state = json.loads(WATCH_STATE.read_text(encoding="utf-8")) if WATCH_STATE.exists() else {}
        fresh = [f for f in doc["findings"]
                 if last_wake_age_hours() >= COOLDOWN.get(f["severity"], 12.0)
                 or f["key"] not in state]
        for f in doc["findings"]:
            print(f"{('HIGH','MED','LOW')[min(f['severity'], 2)]:<5} {f['what']}")
        if not fresh:
            print("all findings are inside their cooldown — not waking again")
            return 0
        order = watch_order(fresh)
        order["prompt_kind"] = "watch"
        write_order(order)
        if a.dry_run:
            print("dry run — not starting a conversation")
            return 0
        if budget_spent(a.max_per_day):
            return 0
        started = start(order, watch_prompt(order))
        take_lease(order["gap"], started.get("app_conversation_id") or started.get("id"))
        state.update({f["key"]: now() for f in fresh})
        WATCH_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n")
        print(f"started:    {started.get('app_conversation_id') or started.get('id')}")
        return 0

    if not SELF_DEV.exists():
        raise SystemExit(f"no {SELF_DEV} — nothing to wake for")
    doc = json.loads(SELF_DEV.read_text(encoding="utf-8"))
    if a.gap:
        gap = doc.get("gaps", {}).get(a.gap)
        if not gap:
            raise SystemExit(f"no gap {a.gap}")
    else:
        picks = candidates(doc)
        if not picks:
            print("no open or verified gaps — the brain has nothing to do")
            # Record the decision in both artifacts, or "the brain ran and found
            # nothing" is indistinguishable from "the brain never ran" and the
            # order file keeps naming a gap the ledger no longer ranks.
            write_idle()
            return 0
        gap = picks[0]

    order = order_for(gap)
    write_order(order)
    print(f"gap:        {order['gap']}")
    print(f"status:     {order['status']}  seen {order['seen']}x  "
          f"attempts {order['attempts']}")
    print(f"evidence:   {order['evidence'][:110]}")
    print(f"acceptance: {order['acceptance'][:110]}")
    if a.wake:
        held = lease_live()
        if held:
            print(f"skipped: {held['gap'][:60]} is held by {held.get('conversation')} "
                  f"since {held['at']} — one owner at a time")
            return 0
        age = last_wake_age_hours()
        if age < a.min_gap_hours:
            print(f"skipped: last wake {age:.1f}h ago (min {a.min_gap_hours:.0f}h) — "
                  "a wake that fires before the last one finished is thrash")
            return 0
        if budget_spent(a.max_per_day):
            return 0
        started = start(order)
        take_lease(order["gap"], started.get("app_conversation_id") or started.get("id"))
        print(f"started:    {started.get('app_conversation_id') or started.get('id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
