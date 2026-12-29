#!/usr/bin/env python3
"""Does every automation fit inside the limit it spends from?

The account runs three kinds of automation, each drawing on a *different* hard
limit, and until now only one of them was measured:

- **OpenHands automations** (`/api/automation/v1`) each start a sandbox when they
  fire. The platform allows **20 sandboxes a day**; past that every further
  dispatch is `SKIPPED — daily_sandbox_limit`, which looks like a bug and is not
  (measured 2026-11-02, three automations skipped in one evening).
- **`ops/brain.py` wakes** also start a sandbox — one conversation each — and the
  hourly watch path had no daily ceiling at all.
- **YouTube Data API** calls spend one shared pool of **10,000 units/day** for the
  whole Cloud project (`ops/yt_quota.py` is the ledger).

So this prints, for one command, what each automation costs per day and whether
the total still fits. It is a reader: it changes nothing and spends nothing.

    python3 ops/automation_budget.py            # report; exit 1 when over a limit
    python3 ops/automation_budget.py --json     # machine-readable
    python3 ops/automation_budget.py --offline  # no network: cached automations + logs
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "music938-1" / "work"
BRAIN_LOG = WORK / "brain-log.jsonl"
QUOTA_LEDGER = WORK / "yt-quota.json"
CACHE = WORK / "automations.json"
HOST = "https://app.all-hands.dev"

# The platform's daily sandbox ceiling. Documented on 2026-11-02 from
# `status_detail: {kind: daily_sandbox_limit, detail: "Daily sandbox limit of 20
# reached"}`. Every automation run and every brain wake is one sandbox.
SANDBOX_CAP = 20
# What the brain may start itself. The documented cadence is three wakes plus one
# on a rail failure; the watch path can add more, so the budget is a ceiling on
# the whole day, not a target. 8 leaves 12 sandboxes for the enabled automation,
# K's own conversations and retries.
WAKE_BUDGET = 8
YT_POOL = 10_000


def _field(spec: str, lo: int, hi: int) -> set[int]:
    """Expand one cron field (`*`, `*/6`, `1-5`, `8,14,20`, `a-b/n`)."""
    out: set[int] = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, raw = part.split("/", 1)
            step = int(raw)
        if part in ("*", "?"):
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = b = int(part)
        out.update(range(a, b + 1, step))
    return out


def runs_per_day(expr: str, days: int = 28, start: datetime | None = None) -> float:
    """How often a five-field cron fires per day, averaged over `days` days.

    Averaging is what makes a weekly job honest: `0 3 * * 1` is 1/7 of a run a
    day, not one run a day. `dom` and `dow` follow cron's rule — when both are
    restricted the day matches on *either*.
    """
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"not a 5-field cron: {expr!r}")
    minute, hour, dom, month, dow = fields
    minutes = _field(minute, 0, 59)
    hours = _field(hour, 0, 23)
    months = _field(month, 1, 12)
    doms = _field(dom, 1, 31)
    dows = {d % 7 for d in _field(dow, 0, 7)}
    per_day = len(minutes) * len(hours)
    if not per_day:
        return 0.0
    day0 = (start or datetime.now(timezone.utc)).replace(hour=0, minute=0, second=0,
                                                         microsecond=0)
    hits = 0
    for i in range(days):
        d = day0 + timedelta(days=i)
        if d.month not in months:
            continue
        dom_ok = d.day in doms
        dow_ok = (d.isoweekday() % 7) in dows
        if dom != "*" and dow != "*":
            day_ok = dom_ok or dow_ok
        else:
            day_ok = dom_ok and dow_ok
        if day_ok:
            hits += per_day
    return hits / days


def _api(path: str):
    key = os.environ.get("OPENHANDS_API_KEY", "")
    if not key:
        return None, "no OPENHANDS_API_KEY"
    headers = {"X-Session-API-Key": key, "Accept": "application/json",
               "Authorization": f"Bearer {key}"}
    req = urllib.request.Request(HOST + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"null"), None
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError) as exc:
        return None, f"{exc.__class__.__name__}: {exc}"


def automations(offline: bool = False) -> tuple[list[dict], str]:
    """The automation list, and where it came from.

    A stale cache is labelled, never passed off as live: the whole point of this
    tool is to stop a session deciding on a number it did not read.
    """
    if not offline:
        doc, err = _api("/api/automation/v1")
        if doc is not None:
            autos = doc.get("automations", doc) if isinstance(doc, dict) else doc
            rows = [{"name": a.get("name", "?"), "enabled": bool(a.get("enabled")),
                     "cron": (a.get("trigger") or {}).get("schedule", "")}
                    for a in autos]
            try:
                WORK.mkdir(parents=True, exist_ok=True)
                CACHE.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(
                    timespec="seconds"), "automations": rows}, ensure_ascii=False,
                    indent=1), encoding="utf-8")
            except OSError:
                pass
            return rows, "api"
    if CACHE.exists():
        try:
            doc = json.loads(CACHE.read_text(encoding="utf-8"))
            return doc.get("automations", []), f"cache {doc.get('at', '?')}"
        except ValueError:
            pass
    return [], (err or "offline")


def wakes_on(day: str, path: Path | None = None) -> int:
    """Sandboxes the brain started on `day` (UTC), from its own log."""
    p = Path(path) if path else BRAIN_LOG
    if not p.exists():
        return 0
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


def wakes_per_day(days: int = 7, path: Path | None = None) -> dict[str, int]:
    today = datetime.now(timezone.utc)
    out = {}
    for i in range(days):
        d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        out[d] = wakes_on(d, path)
    return out


def quota_state() -> dict:
    try:
        sys.path.insert(0, str(ROOT / "ops"))
        import yt_quota  # noqa: PLC0415  local module
        d = yt_quota.load()
        day = yt_quota.pac_day()
        used = yt_quota.used(d, day)
        return {"day": day, "used": used, "remaining": yt_quota.POOL - used,
                "pool": yt_quota.POOL}
    except Exception as exc:  # noqa: BLE001  the report must not die on a missing ledger
        return {"error": f"{exc.__class__.__name__}: {exc}", "pool": YT_POOL}


def github_state() -> dict:
    tok = os.environ.get("AX_GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not tok:
        return {"error": "no token"}
    req = urllib.request.Request("https://api.github.com/rate_limit",
                                 headers={"Authorization": f"Bearer {tok}",
                                          "User-Agent": "ax-automation-budget"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read())
        core = d["resources"]["core"]
        return {"remaining": core["remaining"], "limit": core["limit"]}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{exc.__class__.__name__}: {exc}"}


def _jobs(text: str) -> list[dict]:
    """Jobs in one workflow file, with the two bounds that matter.

    Indentation-based on purpose: the repo has no YAML dependency it can rely on
    inside a rail, and a job is a two-space key under `jobs:`.
    """
    lines = text.splitlines()
    out: list[dict] = []
    in_jobs = False
    for i, line in enumerate(lines):
        if line.rstrip() == "jobs:":
            in_jobs = True
            continue
        if in_jobs and line and not line.startswith(" "):
            break
        if not in_jobs:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if not m:
            continue
        body = []
        for nxt in lines[i + 1:]:
            if nxt and not nxt.startswith("    "):
                break
            body.append(nxt)
        block = "\n".join(body)
        out.append({
            "job": m.group(1),
            "timeout": bool(re.search(r"^\s{4}timeout-minutes:", block, re.M)),
            "runs_on": (re.search(r"^\s{4}runs-on:\s*(.+)$", block, re.M) or [None, ""])[1].strip()
            if re.search(r"^\s{4}runs-on:", block, re.M) else "",
        })
    return out


def rails(workflow_dir: Path | None = None) -> list[dict]:
    """Every workflow's jobs, and whether each is bounded.

    An unbounded job inherits GitHub's **360-minute** default. That is the limit
    a rail actually hits when a network call hangs, and on the self-hosted
    Windows runner (PC1) it holds the only runner for six hours, so the next
    rails queue behind it. `ops/automation_budget.py --fix` writes the bound;
    the push needs a `workflow`-scoped token this sandbox does not have.
    """
    d = workflow_dir or (ROOT / ".github" / "workflows")
    rows = []
    for p in sorted(Path(d).glob("*.yml")):
        text = p.read_text(encoding="utf-8", errors="ignore")
        crons = re.findall(r"cron:\s*['\"]?([^'\"\n]+)", text)
        jobs = _jobs(text)
        rows.append({
            "file": p.name,
            "scheduled": bool(crons),
            "crons": [c.strip() for c in crons],
            "cancel_in_progress": "cancel-in-progress: true" in text,
            "jobs": jobs,
            "unbounded": [j["job"] for j in jobs if not j["timeout"]],
        })
    return rows


def bound_rails(minutes: int = 30, workflow_dir: Path | None = None) -> list[str]:
    """Add `timeout-minutes` to every job that lacks one. Returns the files changed.

    Writes only; the caller decides whether it can push. Idempotent, and the
    bound goes directly under `runs-on:` so it reads as part of the job header.
    """
    d = Path(workflow_dir or (ROOT / ".github" / "workflows"))
    changed = []
    for row in rails(d):
        if not row["unbounded"]:
            continue
        p = d / row["file"]
        out, in_jobs, pending = [], False, None
        for line in p.read_text(encoding="utf-8").splitlines():
            out.append(line)
            if line.rstrip() == "jobs:":
                in_jobs = True
                continue
            if in_jobs and line and not line.startswith(" "):
                in_jobs = False
            if not in_jobs:
                continue
            m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
            if m:
                pending = m.group(1) if m.group(1) in row["unbounded"] else None
                continue
            if pending and re.match(r"^\s{4}runs-on:", line):
                out.append(f"    timeout-minutes: {minutes}")
                pending = None
        p.write_text("\n".join(out) + "\n", encoding="utf-8")
        changed.append(row["file"])
    return changed


def planes(workflow_dir: Path | None = None) -> dict:
    """Which machine runs each rail, because that is what decides its limit.

    A public repository's `ubuntu-latest` minutes are free and unlimited, the
    self-hosted runner is K's own machine, and only OpenHands Cloud has the
    20-sandbox cap. So "is this rail limited?" is answered by its plane, not by
    its schedule.
    """
    d = workflow_dir or (ROOT / ".github" / "workflows")
    out: dict[str, int] = {}
    scheduled: dict[str, int] = {}
    for p in sorted(Path(d).glob("*.yml")):
        text = p.read_text(encoding="utf-8", errors="ignore")
        # A comment that mentions self-hosted is not a runner; only `runs-on` is.
        where = "pc1" if re.search(r"^\s*runs-on:.*self-hosted", text, re.M) else "actions"
        out[where] = out.get(where, 0) + 1
        if "schedule:" in text:
            scheduled[where] = scheduled.get(where, 0) + 1
    return {"files": out, "scheduled": scheduled,
            "free_unlimited": "actions (public repo) and pc1 (own machine)"}


def audit(offline: bool = False, live: bool = False,
          log_path: Path | None = None) -> dict:
    autos, source = automations(offline)
    rows, bad = [], []
    sched = 0.0
    for a in autos:
        try:
            rpd = runs_per_day(a.get("cron", ""))
        except ValueError as exc:
            rpd = 0.0
            bad.append(f"{a.get('name')}: {exc}")
        rows.append({**a, "runs_per_day": round(rpd, 3),
                     "sandboxes_per_day": round(rpd, 3) if a.get("enabled") else 0.0})
        if a.get("enabled"):
            sched += rpd

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    wakes_today = wakes_on(today, log_path)
    week = wakes_per_day(7, log_path)
    projected = sched + WAKE_BUDGET
    wf = rails()
    unbounded = [{"file": r["file"], "jobs": r["unbounded"]} for r in wf if r["unbounded"]]
    doc = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "automations": rows,
        "automations_source": source,
        "automations_enabled": sum(1 for a in rows if a.get("enabled")),
        "automations_runs_per_day": round(sched, 3),
        "wake_budget": WAKE_BUDGET,
        "wakes_today": wakes_today,
        "wakes_by_day": week,
        "sandbox_cap": SANDBOX_CAP,
        "sandbox_projected": round(projected, 3),
        "sandbox_ok": projected <= SANDBOX_CAP,
        "wake_budget_ok": wakes_today <= WAKE_BUDGET,
        "quota": quota_state(),
        "cron_errors": bad,
        "rails": {"files": len(wf), "scheduled": sum(1 for r in wf if r["scheduled"]),
                  "jobs": sum(len(r["jobs"]) for r in wf),
                  "unbounded_jobs": sum(len(r["unbounded"]) for r in wf),
                  "unbounded": unbounded},
    }
    doc["quota_ok"] = doc["quota"].get("used", 0) <= doc["quota"].get("pool", YT_POOL)
    doc["rails_ok"] = not unbounded
    doc["planes"] = planes()
    if live:
        doc["github"] = github_state()
    doc["ok"] = bool(doc["sandbox_ok"] and doc["quota_ok"] and not bad)
    return doc


def report(doc: dict) -> int:
    print(f"== automation budget ({doc['at']}) ==")
    print(f"openhands automations : {doc['automations_enabled']} enabled "
          f"of {len(doc['automations'])}  (source: {doc['automations_source']})")
    for a in doc["automations"]:
        mark = "on " if a.get("enabled") else "off"
        cost = f"{a['sandboxes_per_day']:>5}/day" if a.get("enabled") else "     —"
        print(f"  [{mark}] {a['name'][:44]:<44} {a.get('cron', ''):<18} {cost}")
    print(f"  scheduled sandboxes/day : {doc['automations_runs_per_day']}")
    print(f"brain wakes              : {doc['wakes_today']} today "
          f"(budget {doc['wake_budget']})  last 7d: "
          f"{', '.join(f'{d[5:]}:{n}' for d, n in sorted(doc['wakes_by_day'].items()))}")
    print(f"sandbox projection       : {doc['sandbox_projected']} / {doc['sandbox_cap']} per day"
          f"  {'OK' if doc['sandbox_ok'] else 'OVER'}")
    q = doc["quota"]
    if "error" in q:
        print(f"youtube quota            : unknown ({q['error']})")
    else:
        print(f"youtube quota            : {q['used']} / {q['pool']} units "
              f"({q['day']} Pacific), {q['remaining']} left")
    if "github" in doc:
        g = doc["github"]
        print(f"github api               : {g.get('remaining', '?')} / {g.get('limit', '?')} left"
              if "error" not in g else f"github api               : unknown ({g['error']})")
    r = doc["rails"]
    pl = doc["planes"]
    print(f"planes                   : {pl['files'].get('actions', 0)} rail(s) on "
          f"GitHub Actions ({pl['scheduled'].get('actions', 0)} scheduled), "
          f"{pl['files'].get('pc1', 0)} on PC1 ({pl['scheduled'].get('pc1', 0)} scheduled)")
    print("                           Actions minutes on a public repo and PC1 cost "
          "nothing per run; only the cloud sandboxes above are capped")
    print(f"actions rails            : {r['files']} workflow(s), {r['scheduled']} on a "
          f"schedule, {r['jobs']} job(s), {r['unbounded_jobs']} with no "
          f"timeout-minutes (GitHub's default is 360 min)")
    for u in r["unbounded"]:
        print(f"  ! unbounded: {u['file']} -> {', '.join(u['jobs'])}")
    if r["unbounded_jobs"]:
        print("    fix: python3 ops/automation_budget.py --fix   (then push with a "
              "`workflow`-scoped token — $AX_GH_TOKEN does not have it)")
    for e in doc["cron_errors"]:
        print(f"  ! {e}")
    print(f"\n{'WITHIN LIMITS' if doc['ok'] else 'OVER A LIMIT'}")
    return 0 if doc["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fix", action="store_true",
                    help="write timeout-minutes into every job that lacks one "
                         "(the push needs a `workflow`-scoped token)")
    ap.add_argument("--timeout", type=int, default=30,
                    help="minutes to write with --fix (default 30)")
    ap.add_argument("--offline", action="store_true",
                    help="do not call the automation API; use the cache and the logs")
    ap.add_argument("--live", action="store_true", help="also read the GitHub rate limit")
    a = ap.parse_args(argv)
    if a.fix:
        changed = bound_rails(a.timeout)
        if not changed:
            print("every job already carries a timeout-minutes")
            return 0
        print(f"wrote timeout-minutes: {a.timeout} into {len(changed)} workflow(s):")
        for f in changed:
            print(f"  {f}")
        print("\nnot pushed: a `.github/workflows/` push needs a token with the "
              "`workflow` scope, and $AX_GH_TOKEN has gist, read:org, repo only. "
              "Push with PC1's classic token (repo, workflow).")
        return 0
    doc = audit(offline=a.offline, live=a.live)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0 if doc["ok"] else 1
    return report(doc)


if __name__ == "__main__":
    raise SystemExit(main())
