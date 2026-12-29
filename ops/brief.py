#!/usr/bin/env python3
"""The briefing a cold session reads instead of remembering.

Every conversation starts with no history and the injected memory card is capped
at 6 KB, so "the agent forgot" is a property of the setup, not of the model — and
a bigger model is not the answer here (Rule #1: free only). The fix is to stop
asking the model to remember anything: this briefing derives the live state from
the artifacts themselves (the hold marker, git, the release, the vault), so any
model on any pod starts with the truth instead of a recollection.

    python3 ops/brief.py          # one screen
    python3 ops/brief.py --full   # plus the per-lane catalogue table

Anything that cannot be read is printed as `unknown`, never guessed — a blank
row is data, and a guess is how a session decides on stale facts.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUSIC = ROOT / "music938-1"


def run(*cmd: str, cwd: Path = ROOT, timeout: int = 90) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           timeout=timeout)
        return p.returncode == 0, (p.stdout or p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"unknown ({exc.__class__.__name__})"


def git_state() -> list[str]:
    _, branch = run("git", "rev-parse", "--abbrev-ref", "HEAD")
    _, dirty = run("git", "status", "--porcelain")
    _, ahead = run("git", "rev-list", "--count", "origin/HEAD..HEAD")
    out = [f"repo        : {ROOT.name}  branch={branch or 'unknown'}"]
    n = len([ln for ln in dirty.splitlines() if ln.strip()])
    out.append(f"working tree: {n} uncommitted file(s)" if n else
               "working tree: clean")
    if ahead.strip().isdigit():
        out.append(f"unpushed    : {ahead.strip()} commit(s) ahead of origin")
    return out


def hold_state() -> str:
    sys.path.insert(0, str(ROOT / "ops"))
    try:
        import hold_gate
    except Exception as exc:
        return f"unknown ({exc.__class__.__name__})"
    if not hold_gate.active():
        return "lifted — publishing is allowed"
    return f"ACTIVE — {hold_gate.reason()}"


def catalogue(full: bool) -> list[str]:
    ok, out = run(sys.executable, "scripts/genres.py", "--report",
                  cwd=MUSIC, timeout=120)
    if not ok:
        return [f"unknown ({out.splitlines()[0] if out else 'no output'})"]
    lines = out.splitlines()
    keep = [ln for ln in lines if ln.startswith(("masters:", "  TOTAL",
                                                 "off-direction"))]
    if full:
        keep = [ln for ln in lines if ln.strip()]
    else:
        keep += [ln for ln in lines if ln.strip().startswith(("rock", "pop",
                                                              "edm", "hiphop",
                                                              "alternative"))]
    return keep


def vault_state() -> str:
    ok, out = run(sys.executable, "ops/login_vault.py", "status", timeout=60)
    if not ok:
        return f"unknown ({out.splitlines()[0] if out else 'no output'})"
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return "; ".join(lines[:2]) if lines else "nothing saved"


def compass_state() -> str:
    ok, out = run(sys.executable, "ops/compass.py", "--check", timeout=120)
    return out.splitlines()[-1].strip() if ok and out else f"unknown ({out[:60]})"


def board_state() -> str:
    """The watchdog's own age — a green board that stopped writing is not green.

    On 2026-12-03 the committed board was 714 h old and still said `ok: true`,
    because the runner wrote it and never committed it. A cold session that
    trusts the file without its age would repeat that mistake.

    The age is judged against the window its writer actually achieves, read from
    `heartbeat.BOARD_GAP_H` so the two can never drift: GitHub delivers the
    hourly watchdog every ~10 h (measured over 50 runs), so a 4 h verdict called
    a healthy board dark almost always.
    """
    path = ROOT / "data" / "heartbeat.json"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "missing (no board has ever been committed)"
    try:
        at = datetime.fromisoformat(str(d.get("checked_at", "")).replace("Z", "+00:00"))
        age_h = (datetime.now(timezone.utc) - at).total_seconds() / 3600
    except ValueError:
        return "unreadable checked_at"
    alerts = d.get("alerts") or []
    state = "ok" if d.get("ok") else f"{len(alerts)} alert(s)"
    sys.path.insert(0, str(ROOT / "ops"))
    try:
        import heartbeat
        window = float(heartbeat.BOARD_GAP_H)
    except Exception as exc:
        return f"{age_h:.1f}h old, {state} — unknown (cannot read the board window: {exc.__class__.__name__})"
    verdict = "TRUST" if age_h <= window else "DO NOT TRUST — the board is dark"
    return f"{age_h:.1f}h old, {state} — {verdict}"


def budget_state() -> str:
    """Automations and wakes against the platform's 20-sandbox day.

    Local facts only — the automation list comes from the cache
    `ops/automation_budget.py` writes when it does reach the API, so the source
    is printed with the number. A budget read off a missing cache is not a
    budget, and this line must not pretend otherwise.
    """
    try:
        sys.path.insert(0, str(ROOT / "ops"))
        import automation_budget as ab  # noqa: PLC0415  local module
        doc = ab.audit(offline=True)
    except Exception as exc:  # noqa: BLE001  the brief must never die on one line
        return f"unknown ({exc.__class__.__name__}: {exc})"
    verdict = "within limits" if doc["ok"] else "OVER — run ops/automation_budget.py"
    return (f"{doc['sandbox_projected']}/{doc['sandbox_cap']} sandboxes/day, "
            f"{doc['automations_enabled']} automation(s) on, wakes "
            f"{doc['wakes_today']}/{doc['wake_budget']} — {verdict} "
            f"(automations: {doc['automations_source']})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--full", action="store_true",
                    help="print the whole catalogue table")
    a = ap.parse_args(argv)

    print("== brief (derived from artifacts, not memory) ==")
    for line in git_state():
        print(line)
    print(f"publish hold: {hold_state()}")
    print(f"compass     : {compass_state()}")
    print(f"login vault : {vault_state()}")
    print(f"watchdog    : {board_state()}")
    print(f"budget      : {budget_state()}")
    print("catalogue   :")
    for line in catalogue(a.full):
        print(f"  {line}")
    print("\nA live browser session is NOT checked here (it costs a browser "
          "launch);\nrun check_login.py when the next step needs Flow or Gemini.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
