#!/usr/bin/env python3
"""Reconcile the canonical task registry with the live scope (aeris938-2).

The registry was last written 2026-09-19, so it still describes the September
PC1 control-bridge test programme as the current work. K's scope reduction
(2026-11-02) cut all of that and named exactly four jobs — grow Facebook, grow
TikTok, grow YouTube (@aerismusicth, one channel), Shopee Affiliate revenue —
which live in `aeris938-2/` and were absent from the registry entirely.

This script makes the registry honest again, and only that:

  * adds the four growth surfaces (+ the measurement rail that tracks them) as
    canonical tasks, with the live numbers as evidence,
  * marks the out-of-scope PC1 tasks SUPERSEDED with a reason — they were *cut*
    by K's scope reduction, they did not fail,
  * leaves the four Roblox standing goals untouched,
  * points `current_work` at the live top priority.

It does not invent targets or deadlines: every number below is read from a file
that already exists in the repo, named in the task's evidence.

Idempotent: re-running updates the existing entries instead of duplicating them.

Run: python3 AKATH_CORE/reconcile_growth_scope.py
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = Path(__file__).resolve().parent / "CANONICAL_TASK_REGISTRY.json"
MUSIC = ROOT / "music938-1"
AERIS = ROOT / "aeris938-2"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _history() -> list[dict]:
    rows = []
    try:
        for line in (AERIS / "work" / "history.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return rows


HISTORY = _history()
LATEST_AT = HISTORY[-1].get("at") if HISTORY else None


def _latest(key: str):
    """Latest non-null reading; an unreadable surface stays UNKNOWN, not zero."""
    for row in reversed(HISTORY):
        if row.get(key) is not None:
            return row[key]
    return None


def _posted_counts() -> Counter:
    state = _read_json(MUSIC / "work" / "crosspost-state.json", {})
    return Counter(k.split(":", 1)[0] for k in state.get("posted", {}))


def _pending_counts() -> Counter:
    queue = _read_json(MUSIC / "work" / "crosspost-queue.json", [])
    posted = _read_json(MUSIC / "work" / "crosspost-state.json", {}).get("posted", {})
    return Counter(i.get("platform", "?") for i in queue if i.get("id") not in posted)


POSTED = _posted_counts()
PENDING = _pending_counts()

SCOPE_CUT = (
    "Cut by K's scope reduction 2026-11-02: the work is now exactly four growth "
    "jobs in aeris938-2 (Facebook, TikTok, YouTube @aerismusicth, Shopee "
    "Affiliate). This task is outside that scope; it did not fail. Retained for "
    "the record, superseded rather than deleted."
)

# Stale PC1 programme tasks (PENDING/OVERDUE from 2026-09-17/18) that K's scope
# reduction removed from current work.
SUPERSEDE = [
    "AKATH-PC1-CONTROL-BRIDGE-001",
    "AKATH-AX-PC1-BRIDGE-PROOF-002",
    "AKATH-PC1-LIVE-EXECUTION-GATE-003",
    "AKATH-PC1-CONTROL-BRIDGE-LIVE-004",
    "AKATH-PC1-FIRST-PRODUCTIVE-AI-001",
]

# The four surfaces + the measurement rail. Every value is a live reading from a
# file in the repo (named in `payload.source`), not an estimate.
NEW_TASKS = [
    {
        "task_id": "AKATH-GROWTH-YOUTUBE-001",
        "type": "PRODUCT",
        "title": "Grow the one YouTube channel @aerismusicth",
        "capability": "growth",
        "action": "grow_youtube",
        "status": "IN_PROGRESS",
        "created_at": "2026-11-02T00:00:00.000Z",
        "deadline_at": None,
        "milestones": [
            "Channel brand complete (banner + description); avatar has no API",
            "Steady cadence: daily Shorts for reach + long-form for watch-hours",
            "Reach the YPP gate (1,000 subs + 4,000 public watch-hours)",
        ],
        "completion_criteria": [
            "Subscribers and watch-hours grow week over week",
            "1,000 subscribers and 4,000 public watch-hours reached",
        ],
        "evidence": {
            "channel": "@aerismusicth (ch3)",
            "channelId": "UCm44BjAn03ruOF-WaA3ZRww",
            "subscribers": _latest("yt_subs"),
            "videos": _latest("yt_videos"),
            "views": _latest("yt_views"),
            "watchHours": _latest("yt_hours"),
            "watchHoursAt": _latest("yt_hours_at"),
            "gate": "1,000 subs + 4,000 public watch-hours in 12 months (YPP)",
            "driver": "aeris938-2/scripts/grow.py youtube",
            "releaseRail": ".github/workflows/ax-music-release.yml",
            "measuredAt": LATEST_AT,
            "source": "aeris938-2/work/history.jsonl (latest non-null row)",
            "notes": [
                "One channel only — ch1/ch2/ch4 are explicitly out of scope.",
                "The channel avatar has no API; it is Studio-only.",
                "YPP thresholds rise 2027-02-01 to 8,000 hours or 20M Shorts views.",
                "Watch-hours are older than the subscriber/view reading; keep the "
                "separate watchHoursAt timestamp instead of pretending it is fresh.",
            ],
        },
        "verification": {
            "verified": False,
            "reasons": [
                f"{_latest('yt_subs')} / 1,000 subscribers; "
                f"{_latest('yt_views')} views; reach is still the bottleneck"
            ],
        },
        "completed_at": None,
        "payload": {
            "action": "grow_youtube",
            "capability": "growth",
            "canonical": True,
            "autonomous": True,
            "standing_goal": True,
            "scope": "aeris938-2",
            "repo": "aerismusic8-alt/aeris-drive-automation",
            "target": {"subscribers": 1000, "watchHours": 4000},
            "blocker": None,
            "source": "aeris938-2/work/growth-report.md",
        },
    },
    {
        "task_id": "AKATH-GROWTH-FACEBOOK-001",
        "type": "PRODUCT",
        "title": "Grow the ห้องเพลงของเรา Facebook Page",
        "capability": "growth",
        "action": "grow_facebook",
        "status": "IN_PROGRESS",
        "created_at": "2026-11-02T00:00:00.000Z",
        "deadline_at": None,
        "milestones": [
            "Page profile complete (avatar, cover, bio)",
            "Reels/Shorts posted continuously from the committed queue",
            "First non-owner follower and first readable 28-day views",
        ],
        "completion_criteria": [
            "Page has followers > 0 and 28-day views > 0",
            "Reels post continuously from the queue without a pod",
        ],
        "evidence": {
            "pageId": "61595890900382",
            "followers": _latest("fb_followers"),
            "queue": {
                "posted": POSTED.get("facebook-page", 0),
                "pending": PENDING.get("facebook", 0),
            },
            "views28d": _latest("fb_views_28d"),
            "driver": "aeris938-2/scripts/grow.py facebook",
            "rails": [
                ".github/workflows/ax-music-admin.yml (FB Page watch + draft)",
                ".github/workflows/ax-music-crosspost.yml (FB Reels)",
            ],
            "measuredAt": LATEST_AT,
            "source": "aeris938-2/work/history.jsonl + crosspost queue",
            "notes": [
                "28-day views are only readable inside Business Suite; UNKNOWN here, not guessed.",
                "The Page posts by itself through the crosspost rail; a Meta System User "
                "token would make it API-only (one K action, documented).",
            ],
        },
        "verification": {
            "verified": False,
            "reasons": [
                f"{_latest('fb_followers')} followers and "
                f"{_latest('fb_views_28d')} readable 28-day views; still early"
            ],
        },
        "completed_at": None,
        "payload": {
            "action": "grow_facebook",
            "capability": "growth",
            "canonical": True,
            "autonomous": True,
            "standing_goal": True,
            "scope": "aeris938-2",
            "repo": "aerismusic8-alt/aeris-drive-automation",
            "target": {"followers": 1, "views28d": 1},
            "blocker": "A Meta System User token is the one K action that removes the browser fallback.",
            "source": "aeris938-2/work/growth-report.md",
        },
    },
    {
        "task_id": "AKATH-GROWTH-TIKTOK-001",
        "type": "PRODUCT",
        "title": "Grow the ห้องเพลงของเรา TikTok account",
        "capability": "growth",
        "action": "grow_tiktok",
        "status": "IN_PROGRESS",
        "created_at": "2026-11-02T00:00:00.000Z",
        "deadline_at": None,
        "milestones": [
            "Profile complete (avatar + bio)",
            "Shorts posted continuously from the queue",
            "First follower and first readable 7-day views",
        ],
        "completion_criteria": [
            "Followers > 0 and 7-day views > 0",
            "1,000 followers reached so TikTok Shop Affiliate unlocks",
        ],
        "evidence": {
            "account": "@aeris.music4",
            "followers": _latest("tk_followers"),
            "views7d": _latest("tk_views_7d"),
            "queue": {
                "posted": POSTED.get("tiktok", 0),
                "pending": PENDING.get("tiktok", 0),
            },
            "gate": "1,000 followers + age/identity check (TikTok Shop Affiliate, pays in TH)",
            "driver": "aeris938-2/scripts/grow.py tiktok",
            "rail": ".github/workflows/ax-music-crosspost.yml",
            "measuredAt": LATEST_AT,
            "source": "aeris938-2/work/history.jsonl + crosspost queue",
        },
        "verification": {
            "verified": False,
            "reasons": [
                f"{_latest('tk_followers')} followers despite "
                f"{_latest('tk_views_7d')} 7-day views; views are not converting"
            ],
        },
        "completed_at": None,
        "payload": {
            "action": "grow_tiktok",
            "capability": "growth",
            "canonical": True,
            "autonomous": True,
            "standing_goal": True,
            "scope": "aeris938-2",
            "repo": "aerismusic8-alt/aeris-drive-automation",
            "target": {"followers": 1000},
            "blocker": "TikTok Content Posting API needs a one-time app review for API posting.",
            "source": "aeris938-2/work/growth-report.md",
        },
    },
    {
        "task_id": "AKATH-REVENUE-SHOPEE-001",
        "type": "PRODUCT",
        "title": "Earn the first Shopee Affiliate commission",
        "capability": "revenue",
        "action": "grow_shopee",
        "status": "IN_PROGRESS",
        "created_at": "2026-11-02T00:00:00.000Z",
        "deadline_at": None,
        "milestones": [
            "Affiliate account onboarded and per-surface tracking links minted — DONE",
            "Product-card Shorts rendered + published + queued (the missing producer) — DONE 2026-11-09",
            "Every video description carries the right surface's link",
            "First click, then first order",
        ],
        "completion_criteria": [
            "Orders > 0 and commission > 0",
            "Accumulated commission reaches the $500 goal (THB 16,780)",
        ],
        "evidence": {
            "account": "navintas",
            "clicks": 2,
            "orders": 0,
            "commissionThb": 0.0,
            "targetThb": 16780,
            "links": {
                "youtube": "https://s.shopee.co.th/8pn3G4alfI",
                "tiktok": "https://s.shopee.co.th/60SrsstoP6",
                "facebook": "https://s.shopee.co.th/2qVq75ACtW",
            },
            "driver": "aeris938-2/scripts/grow.py shopee",
            "rail": ".github/workflows/ax-music-dashboard.yml",
            "measuredAt": "2026-11-19T01:57:20Z",
            "stale": True,
            "source": "aeris938-2/work/growth-report.md (cached; live read hit CAPTCHA)",
            "notes": [
                "Shopee is the only surface that pays immediately, with no follower gate.",
                "The 2026-12-16 growth report could not read the live dashboard "
                "(CAPTCHA); these are the last cached values, not a fresh reading.",
                "The 2026-11-09 fix put the CTA + link into the top compilation's "
                "description (the only long-form video whose link is above the fold).",
            ],
        },
        "verification": {
            "verified": False,
            "reasons": [
                "2 clicks, 0 orders, THB 0 commission; the cached dashboard is "
                "stale since 2026-11-19 and the funnel has no traffic yet"
            ],
        },
        "completed_at": None,
        "payload": {
            "action": "grow_shopee",
            "capability": "revenue",
            "canonical": True,
            "autonomous": True,
            "standing_goal": True,
            "scope": "aeris938-2",
            "repo": "aerismusic8-alt/aeris-drive-automation",
            "target": {"commissionThb": 16780, "orders": 1},
            "blocker": None,
            "source": "aeris938-2/work/growth-report.md",
        },
    },
    {
        "task_id": "AKATH-GROWTH-MEASURE-001",
        "type": "OPS",
        "title": "Track the four surfaces daily and name the bottleneck",
        "capability": "ops",
        "action": "growth_measure_daily",
        "status": "IN_PROGRESS",
        "created_at": "2026-11-02T00:00:00.000Z",
        "deadline_at": None,
        "milestones": [
            "A reporter that reads all four surfaces and writes one report",
            "A daily watcher that names the one constraint blocking revenue",
            "A schedule that runs with no sandbox and no K",
        ],
        "completion_criteria": [
            "A reading is recorded every day without manual action",
            "The report distinguishes a real number from an unreadable one (UNKNOWN)",
        ],
        "evidence": {
            "report": "aeris938-2/scripts/report.py -> aeris938-2/work/growth-report.md",
            "watch": "aeris938-2/scripts/goal_watch.py -> aeris938-2/work/goal-watch.md",
            "series": "aeris938-2/work/history.jsonl",
            "rail": ".github/workflows/ax-music-dashboard.yml",
            "schedule": "30 8,14,20 * * * (UTC)",
            "latestBottleneck": "reach",
            "measuredAt": LATEST_AT,
            "source": "aeris938-2/work/growth-report.md",
        },
        "verification": {
            "verified": False,
            "reasons": [
                "The report runs and commits, but Facebook/TikTok/Shopee read only "
                "through the desktop, so a surface is UNKNOWN whenever it is down."
            ],
        },
        "completed_at": None,
        "payload": {
            "action": "growth_measure_daily",
            "capability": "ops",
            "canonical": True,
            "autonomous": True,
            "standing_goal": True,
            "scope": "aeris938-2",
            "repo": "aerismusic8-alt/aeris-drive-automation",
            "blocker": None,
            "source": "aeris938-2/work/growth-report.md",
        },
    },
]

CURRENT_WORK_TASK = "AKATH-GROWTH-YOUTUBE-001"


def main() -> int:
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    tasks = registry["tasks"]
    by_id = {t["task_id"]: t for t in tasks}
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    superseded = 0
    for task_id in SUPERSEDE:
        task = by_id.get(task_id)
        if task is None or task.get("status") in ("SUPERSEDED", "RETIRED"):
            continue
        task["status"] = "SUPERSEDED"
        task["correction"] = SCOPE_CUT
        task["superseded_at"] = now
        superseded += 1

    added = updated = 0
    for new in NEW_TASKS:
        existing = by_id.get(new["task_id"])
        if existing is None:
            tasks.append(new)
            by_id[new["task_id"]] = new
            added += 1
        else:
            existing.update(new)
            updated += 1

    registry["current_work"] = {
        "active": True,
        "task_id": CURRENT_WORK_TASK,
        "updated_at": now,
    }

    REGISTRY.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"reconciled: superseded={superseded} added={added} updated={updated} "
        f"current_work={CURRENT_WORK_TASK}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
