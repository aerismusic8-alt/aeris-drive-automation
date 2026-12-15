#!/usr/bin/env python3
"""AR's 24/7 green board.

One question, answered on a schedule: *is every rail that should be working
actually working?* GitHub Actions is the only always-on runner in this account,
so the heartbeat lives here and needs no sandbox and no personal token — the
job's own GITHUB_TOKEN can read the run history.

It writes `data/heartbeat.json` (committed, so the answer survives a pod
recycle) and pushes a single ntfy line only when something is wrong, so a quiet
phone means "all green".

Exit code is always 0: a monitor that fails its own job would be the outage it
is meant to report. Problems are reported through the file and ntfy, not the
job status.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone


def _resolve_token() -> str:
    """A token that can read the run history and dispatch a workflow.

    Prefers the environment. When a job did not export GITHUB_TOKEN to this step,
    falls back to the credential `actions/checkout` persists in git config — it
    has the same contents:write scope the job was granted.
    """
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("AX_GH_TOKEN")
    if tok:
        return tok
    try:
        out = subprocess.run(
            ["git", "config", "--get", "http.https://github.com/.extraheader"],
            capture_output=True, text=True, timeout=10).stdout.strip()
        if "basic " in out.lower():
            raw = base64.b64decode(out.split()[-1]).decode()
            return raw.split(":", 1)[1]
    except Exception:
        pass
    return ""


REPO = os.environ.get("GITHUB_REPOSITORY", "aerismusic8-alt/aeris-drive-automation")
TOKEN = _resolve_token()
NTFY = os.environ.get("AX_NTFY_TOPIC", "") or os.environ.get("NTFY_TOPIC", "")
API = "https://api.github.com"

# Rails that must have run recently, and how stale is too stale (hours). A cron
# that has not fired in that window is a dropped schedule, which is exactly the
# failure mode that is invisible from a green dashboard.
#
# The windows are deliberately loose. GitHub delivers a scheduled workflow on a
# public repo best-effort, and in practice an hourly cron here lands every ~6-7
# hours under load (measured 2026-11-03: the hourly watchdog ran at 23:53 and
# 06:48; re-measured 2026-12-14 over 50 runs: median 9.75 h, max 19.64 h, so the
# watchdog's own window is a day). A tight window would just page on the
# throttling. These catch a rail that has genuinely stopped, not one that is
# merely late.
EXPECTED = {
    "AX Rail Watchdog": 24,
    "AX Music Crosspost (FB Reels + TikTok)": 16,
    "AX Roblox Live State": 16,
    "AX Music Daily Release (Actions fallback)": 40,
    "AX Music Daily Dashboard": 40,
}

# Rails whose cron must actually fire (not just manual dispatches). The release
# rail shipped with a schedule that has never produced a scheduled run.
CRON_RAILS = {
    "AX Rail Watchdog",
    "AX Music Crosspost (FB Reels + TikTok)",
    "AX Roblox Live State",
    "AX Music Daily Release (Actions fallback)",
    "AX Music Daily Dashboard",
}

# A rail switched off by hand is silent by design; these four are not allowed to
# be, because nothing else watches the channel, the queue or the board.
MUST_BE_ACTIVE = {
    "AX Rail Watchdog",
    "AX Music Crosspost (FB Reels + TikTok)",
    "AX Music Daily Release (Actions fallback)",
    "AX Music Daily Dashboard",
}

# Workflow file per rail, so the heartbeat can re-dispatch a rail that has gone
# stale. This is the Actions-layer watchdog: ax-watchdog heals the OpenHands
# automations, this heals the GitHub crons.
FILES = {
    "AX Rail Watchdog": "ax-rail-watchdog.yml",
    "AX Music Crosspost (FB Reels + TikTok)": "ax-music-crosspost.yml",
    "AX Roblox Live State": "ax-roblox-live-state.yml",
    "AX Music Daily Release (Actions fallback)": "ax-music-release.yml",
    "AX Music Daily Dashboard": "ax-music-dashboard.yml",
}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={
        "Authorization": f"token {TOKEN}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "ax-heartbeat",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


def _post_ntfy(title: str, body: str) -> bool:
    if not NTFY:
        return False
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY}", data=body.encode(),
        headers={"Title": title, "Tags": "rotating_light", "Priority": "high"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except Exception:
        return False


def _dispatch(workflow_file: str) -> bool:
    """Re-run a stale rail's workflow. Needs actions:write on the job token."""
    req = urllib.request.Request(
        f"{API}/repos/{REPO}/actions/workflows/{workflow_file}/dispatches",
        data=json.dumps({"ref": "main"}).encode(),
        headers={"Authorization": f"token {TOKEN}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "User-Agent": "ax-heartbeat"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status in (201, 204)
    except urllib.error.HTTPError:
        return False


def _ledger_rows() -> list[dict]:
    """The committed release ledger, read from the API so a stale checkout is fine."""
    try:
        blob = _get(f"{API}/repos/{REPO}/contents/music938-1/work/release-state.json")
        data = json.loads(base64.b64decode(blob["content"]).decode("utf-8"))
    except Exception:
        return []
    return data.get("released", []) or []


def _pending_repairs(rows: list[dict] | None = None) -> int:
    """Releases whose thumbnail/playlist can actually be repaired.

    A row with an empty `video_id` cannot be repaired — there is no video to set
    a thumbnail on — and counting it here made a permanent red: on 2026-12-03 the
    board alerted "1 release waiting on a thumbnail repair" every hour for a row
    that no repair script could touch. It is a *ledger* defect, counted apart.
    """
    rows = _ledger_rows() if rows is None else rows
    return sum(1 for r in rows
               if r.get("video_id") and (r.get("thumb_ok") is False
                                         or r.get("playlist_ok") is False))


def _unconfirmed_rows(rows: list[dict] | None = None) -> list[str]:
    """Rows that claim a publish or a replacement but carry no video id.

    The ledger records a re-release as a row with `replaces` and an empty
    `video_id`; 44 of the 92 rows were like that on 2026-12-03. That is not a
    thumbnail repair — no script can act on a row with no video — so it is
    counted and reported apart, or the board shows a red that can never clear.

    Not every empty id is an unconfirmed publish. A row marked `skipped`
    (already on the channel) or `retired_at` is a done/removed marker, and a row
    whose (slug, kind, variant) already has a confirmed row is a duplicate
    attempt. Counting those was how the board stayed red after every real row
    had been audited against the live channel on 2026-12-03.
    """
    rows = _ledger_rows() if rows is None else rows
    confirmed = {(r.get("slug"), r.get("kind"), r.get("variant") or "")
                 for r in rows if r.get("video_id")}
    out = []
    for r in rows:
        if r.get("video_id") or r.get("skipped") or r.get("retired_at"):
            continue
        if (r.get("slug"), r.get("kind"), r.get("variant") or "") in confirmed:
            continue
        out.append(str(r.get("variant") or r.get("slug") or "?"))
    return out


BOARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                      "data", "heartbeat.json")
# The board's writer is the AX Rail Watchdog cron, and GitHub delivers a
# scheduled workflow best-effort: measured over 50 watchdog runs
# (2026-11-30..2026-12-14) the gap between runs is median 9.75 h, mean 10.6 h,
# max 19.64 h — against a nominal hourly cron. So the board's age cannot be
# judged against the cron string. A 2 h window flagged 49 of those 50 gaps,
# which held the board permanently red and reopened `board-dark` 26 times. A
# whole day is the honest line: past 24 h at least two scheduled slots were
# lost, or the runner wrote the board and the commit step dropped it — the
# 2026-12-03 fault, which is the failure this check exists to catch.
BOARD_GAP_H = 24.0


def board_gap_alert(gap_h: float | None) -> str | None:
    """The alert for a board nobody rewrote, or None when its silence is normal."""
    if gap_h is not None and gap_h > BOARD_GAP_H:
        return f"heartbeat: the board itself was dark for {gap_h}h"
    return None


def _previous_checked_at() -> str:
    """When the committed board was last written, or "" when there is none."""
    try:
        with open(BOARD, encoding="utf-8") as f:
            return json.load(f).get("checked_at", "") or ""
    except (OSError, ValueError):
        return ""


def collect() -> dict:
    now = datetime.now(timezone.utc)
    rails: dict[str, dict] = {}
    alerts: list[str] = []

    # Recent runs across all workflows in one page (100 is plenty for 48h here).
    runs = _get(f"{API}/repos/{REPO}/actions/runs?per_page=100").get("workflow_runs", [])
    by_name: dict[str, list[dict]] = {}
    for r in runs:
        by_name.setdefault(r["name"], []).append(r)

    # Workflow creation dates, so a just-shipped rail is not flagged for a cron
    # that has simply not had its first slot yet.
    wf_created: dict[str, str] = {}
    wf_state: dict[str, str] = {}
    try:
        for w in _get(f"{API}/repos/{REPO}/actions/workflows?per_page=100").get("workflows", []):
            wf_created[w["name"]] = w.get("created_at", "")
            wf_state[w["name"]] = w.get("state", "active")
    except Exception:
        pass

    for name, max_age_h in EXPECTED.items():
        items = by_name.get(name, [])
        last = items[0] if items else None
        last_at = last["created_at"] if last else None
        fresh = False
        if last_at:
            age = now - datetime.fromisoformat(last_at.replace("Z", "+00:00"))
            fresh = age <= timedelta(hours=max_age_h)
        # A rail switched off in the Actions UI is a decision, not a fault: on
        # 2026-12-05 the board spent days paging about "AX Roblox Live State:
        # cron has never fired" for a goal K parked, while AX Token Heartbeat sat
        # disabled and silent. Read the state, record it, and alert only when a
        # rail that must be live is off.
        paused = wf_state.get(name) == "disabled_manually"
        rails[name] = {
            "last_at": last_at,
            "last_conclusion": (last or {}).get("conclusion"),
            "fresh": fresh,
            "max_age_h": max_age_h,
            "paused": paused,
        }
        if paused:
            if name in MUST_BE_ACTIVE:
                alerts.append(f"{name}: switched off, but this rail must be live")
            continue
        # A rail can look healthy while its cron never fires at all: the manual
        # runs are green, so nothing is red, yet the schedule is dead. That is
        # how AX Music Daily Release behaved — only workflow_dispatch runs ever
        # appeared. Flag it only once the workflow is older than 48h, so a
        # just-shipped rail waiting for its first slot is not a false alarm.
        if name in CRON_RAILS:
            sched = [r for r in items if r.get("event") == "schedule"]
            newest_sched = sched[0]["created_at"] if sched else None
            rails[name]["last_scheduled_at"] = newest_sched
            created = wf_created.get(name, "")
            old_enough = False
            if created:
                old_enough = (now - datetime.fromisoformat(created.replace("Z", "+00:00"))) > timedelta(hours=48)
            if not newest_sched and old_enough:
                alerts.append(f"{name}: cron has never fired (only manual runs)")

        if last is None:
            alerts.append(f"{name}: never ran")
        elif not fresh:
            alerts.append(f"{name}: stale (last {last_at})")
        # A rail that fails on every run still looks fresh: it ran, it just did
        # nothing. The release rail did exactly that — `release.py` returned a
        # "day done" code on a refused upload, so 2026-11-13 and 2026-11-15 were
        # green while the channel shipped 0 videos. Alert on the LATEST run
        # being red (an old failure a later run fixed is not a page), so a rail
        # that is running-but-broken reaches a person instead of a green board.
        if last and last.get("conclusion") in ("failure", "timed_out"):
            alerts.append(f"{name}: latest run failed ({last_at})")

    # A green run is not the whole answer: on 2026-11-06 the release rail ran
    # "success" while every one of its six uploads went live without a custom
    # thumbnail or a playlist slot, because the shared 10,000-unit pool was spent
    # before the first call. videos.insert has its own bucket, so nothing failed.
    # The repair script records `thumb_ok`/`playlist_ok` on each ledger row; a
    # row still false is a real defect the run history cannot show, so the board
    # reports it and a pending repair cannot sit unnoticed for days.
    # The board is the one thing that says "everything else is awake", so its own
    # silence is the worst failure it can have: on 2026-12-03 the committed file
    # was a month old and still said `ok: true`, because the runner wrote it but
    # never committed it. That is still an alert in its own right — measured
    # against the cadence its writer actually achieves, not its cron string.
    prev = _previous_checked_at()
    gap_h = None
    if prev:
        try:
            gap_h = round((now - datetime.fromisoformat(
                prev.replace("Z", "+00:00"))).total_seconds() / 3600, 2)
        except ValueError:
            gap_h = None
    gap_alert = board_gap_alert(gap_h)
    if gap_alert:
        alerts.append(gap_alert)

    pending = _pending_repairs()
    if pending:
        alerts.append(f"music: {pending} release(s) waiting on a thumbnail/playlist repair")
    unconfirmed = _unconfirmed_rows()
    if unconfirmed:
        alerts.append(f"music: {len(unconfirmed)} ledger row(s) with no video_id "
                      f"— a publish/replacement never confirmed "
                      f"(e.g. {unconfirmed[0]})")
    rails["AX Music Repairs"] = {"pending": pending,
                                 "unconfirmed": len(unconfirmed)}

    # A red run in the last 24h is a softer signal (a retry may have fixed it),
    # so it is recorded but only alerted on when the rail is also the latest run.
    red24 = [
        f"{r['name']} @ {r['created_at']}"
        for r in runs
        if r.get("conclusion") == "failure"
        and datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")) >= now - timedelta(hours=24)
    ]

    return {
        "checked_at": now.isoformat(),
        "board_gap_h": gap_h,
        "rails": rails,
        "red_last_24h": red24,
        "alerts": alerts,
        "ok": not alerts,
    }


def main() -> int:
    heal = os.environ.get("AX_HEARTBEAT_HEAL", "1") != "0"
    try:
        report = collect()
    except Exception as exc:  # network/API hiccup must not crash the board
        report = {"checked_at": datetime.now(timezone.utc).isoformat(),
                  "error": str(exc), "ok": False, "alerts": [f"heartbeat error: {exc}"]}

    # Self-heal the Actions layer: re-dispatch any rail that has gone stale, so a
    # missed cron costs minutes, not a day. Only for rails with a dispatch entry.
    if heal and report.get("rails"):
        healed = []
        for name, info in report["rails"].items():
            if info.get("fresh") or name not in FILES or info.get("paused"):
                continue
            if _dispatch(FILES[name]):
                healed.append(name)
        if healed:
            report["healed"] = healed

    os.makedirs("data", exist_ok=True)
    with open("data/heartbeat.json", "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")

    if report.get("ok"):
        print("ALL GREEN —", ", ".join(f"{k}:{v.get('last_conclusion')}" for k, v in report.get("rails", {}).items()))
    else:
        print("PROBLEMS:")
        for a in report.get("alerts", []):
            print("  -", a)
        if report.get("healed"):
            print("healed:", ", ".join(report["healed"]))
        _post_ntfy("AERIS rails", "\n".join(report.get("alerts", [])[:8]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
