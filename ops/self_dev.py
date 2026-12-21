#!/usr/bin/env python3
"""AR's own development ledger: what is wrong, what was tried, did it hold.

K (2026-12-03): "คิดและทำเพื่อพัฒนาสมองตัวเอง". Uptime alone multiplies whatever
the loop already does — the missing half is a memory of *attempts*: a gap, the
change made against it, and the measurement that says the change worked. Without
that record AR re-derives the same fix every session, and a fix that quietly
regressed looks exactly like one that held.

Four verbs, each safe to re-run:

    python3 ops/self_dev.py --scan     # fold the evidence into the ledger
    python3 ops/self_dev.py --next     # the one gap to work on, with its action
    python3 ops/self_dev.py --status   # open / verified / reopened, and the rate
    python3 ops/self_dev.py --record <gap-id> --change "..." --metric before=1 after=0 \\
        --verify "python3 ops/heartbeat.py"

The rules the code enforces, because a ledger that accepts anything is a diary:

- A gap is only closed with a `--verify` command that exits 0 **and** an
  `after=` metric. "I fixed it" is not evidence; the command is re-run here.
- A verified gap that the next scan finds again flips to `reopened` with its
  `reopened` counter bumped — that is the signal that the fix did not hold, and
  it is louder than a new gap.
- Scanning never re-lists a known gap as new. It bumps `seen` and `last_seen`,
  so the ledger answers "how long has this been open", not "is it new".

Everything is offline and deterministic: the evidence is read from committed
files, no network, no token, no model.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "music938-1" / "work"
LEDGER = WORK / "self-dev.json"
BOARD = ROOT / "data" / "heartbeat.json"
CROSSPOST_STATE = WORK / "crosspost-state.json"

STATUSES = ("open", "verified", "reopened", "abandoned")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:70] or "gap"


def load() -> dict:
    try:
        d = json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("version", 1)
    d.setdefault("gaps", {})
    d.setdefault("closed", [])
    # The ledger is keyed by gap id, so the id is always the dict key. A row
    # written by hand can omit it; `status()`/`next` read `g['id']` and a
    # missing one crashed the whole brain wake (KeyError: 'id', run 50849479567,
    # 2026-12-21). Normalise from the key so every consumer is safe and the
    # ledger heals on the next save.
    for gap_id, gap in d["gaps"].items():
        if isinstance(gap, dict):
            gap.setdefault("id", gap_id)
    return d


def save(d: dict) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n",
                      encoding="utf-8")


# --- evidence ---------------------------------------------------------------

def _board_alerts() -> list[tuple[str, str, str]]:
    """(gap id, evidence, evidence_at) for every alert the watchdog raised."""
    try:
        board = json.loads(BOARD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [("board-missing", "data/heartbeat.json is missing or unreadable", "")]
    at = str(board.get("checked_at") or "")
    out = []
    for alert in board.get("alerts") or []:
        if alert.startswith("heartbeat: the board itself was dark"):
            out.append(("board-dark", alert, at))
        elif "cron has never fired" in alert:
            out.append((f"cron-never:{slug(alert.split(':')[0])}", alert, at))
        elif alert.endswith(": never ran"):
            out.append((f"never-ran:{slug(alert.split(':')[0])}", alert, at))
        elif ": stale (" in alert:
            out.append((f"stale:{slug(alert.split(':')[0])}", alert, at))
        elif "latest run failed" in alert:
            out.append((f"red:{slug(alert.split(':')[0])}", alert, at))
        elif "waiting on a thumbnail/playlist repair" in alert:
            out.append(("repair-pending", alert, at))
        else:
            out.append((f"board:{slug(alert)}", alert, at))
    return out


def _refused() -> list[tuple[str, str, str]]:
    """Clips a gate refused. Each is a content fix, so each is its own gap."""
    try:
        state = json.loads(CROSSPOST_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for item_id, rec in (state.get("refused") or {}).items():
        reason = (rec or {}).get("reason", "")[:120]
        out.append((f"refused:{slug(item_id)}", f"{item_id}: {reason}",
                    str((rec or {}).get("at", ""))))
    return out


def scan_evidence() -> list[tuple[str, str, str]]:
    return _board_alerts() + _refused()


# Every id `scan_evidence()` can produce. A gap outside this set was recorded by
# hand (`--record`), carries a method and an unblock condition, and the scan
# never observes it — so its absence from one scan is not evidence that the
# condition is gone. Auto-clearing those made the ledger forget a blocker on the
# very next tick: the two gaps recorded by the 2026-12-18 wake were wiped 40
# minutes later, and the 2026-12-19 wake had to re-derive the exhausted
# catalogue from zero.
SCAN_PREFIXES = ("board", "board-", "cron-never:", "never-ran:", "stale:", "red:",
                 "repair-pending", "refused:")


def from_scan(gap_id: str) -> bool:
    return any(gap_id == p or gap_id.startswith(p) for p in SCAN_PREFIXES)


# --- ledger -----------------------------------------------------------------

def scan(d: dict) -> tuple[int, int]:
    """Fold the current evidence into the ledger. Returns (new, reopened)."""
    stamp = now_iso()
    found = scan_evidence()
    new = reopened = 0
    for gap_id, evidence, evidence_at in found:
        g = d["gaps"].get(gap_id)
        if g is None:
            d["gaps"][gap_id] = {
                "id": gap_id,
                "status": "open",
                "evidence": evidence,
                "first_seen": stamp,
                "last_seen": stamp,
                "seen": 1,
                "reopened": 0,
                "attempts": [],
            }
            new += 1
            continue
        if g.get("status") == "abandoned":
            # A parked lane or a paused surface will show this evidence forever;
            # reopening it every hour would bury the gaps that can be worked.
            continue
        if g.get("verified_at") and evidence_at and evidence_at <= g["verified_at"]:
            # The evidence predates the fix, so it cannot be proof the fix failed.
            continue
        g["last_seen"] = stamp
        g["seen"] = int(g.get("seen", 0)) + 1
        g["evidence"] = evidence
        if g.get("status") == "verified":
            # The gap is back after being declared fixed: the fix did not hold.
            g["status"] = "reopened"
            g["reopened"] = int(g.get("reopened", 0)) + 1
            g["reopened_at"] = stamp
            reopened += 1
    # A gap the evidence no longer names has cleared on its own; record that
    # rather than leaving it open forever. Only a gap the scan itself can name:
    # a hand-recorded one has no evidence feed here, so its absence proves
    # nothing and clearing it erases a blocker the next wake must re-derive.
    live = {gid for gid, _, _ in found}
    for gid, g in d["gaps"].items():
        if gid not in live and from_scan(gid) and g.get("status") in ("open", "reopened"):
            g["status"] = "cleared"
            g["cleared_at"] = stamp
    return new, reopened


def rank(d: dict) -> list[dict]:
    """Open gaps, worst first: reopened (a fix that failed) beats everything."""
    order = {"reopened": 0, "open": 1}
    rows = [g for g in d["gaps"].values() if g.get("status") in order]
    rows.sort(key=lambda g: (order[g["status"]], -int(g.get("reopened", 0)),
                             -int(g.get("seen", 0))))
    return rows


def record(d: dict, gap_id: str, change: str, metric: str,
           verify: str) -> int:
    """Close a gap with proof: the verify command must pass and `after=` exist."""
    if gap_id not in d["gaps"]:
        d["gaps"][gap_id] = {
            "id": gap_id, "status": "open", "evidence": "(recorded by hand)",
            "first_seen": now_iso(), "last_seen": now_iso(), "seen": 1,
            "reopened": 0, "attempts": [],
        }
    if "after=" not in metric or "before=" not in metric:
        print("record: --metric needs both before= and after=", file=sys.stderr)
        return 2
    if not verify.strip():
        print("record: --verify is required — an unverified fix is a claim",
              file=sys.stderr)
        return 2
    proc = subprocess.run(verify, shell=True, cwd=ROOT, capture_output=True,
                          text=True, timeout=900)
    ok = proc.returncode == 0
    attempt = {
        "at": now_iso(), "change": change, "metric": metric,
        "verify": verify, "verify_rc": proc.returncode,
        "verify_tail": (proc.stdout or proc.stderr or "").strip().splitlines()[-1:],
    }
    g = d["gaps"][gap_id]
    g.setdefault("attempts", []).append(attempt)
    if not ok:
        print(f"record: {gap_id} NOT closed — verify exited {proc.returncode}")
        save(d)
        return 1
    g["status"] = "verified"
    g["verified_at"] = attempt["at"]
    g["metric"] = metric
    g["change"] = change
    d["closed"].append({"id": gap_id, "at": attempt["at"], "metric": metric,
                        "change": change})
    print(f"record: {gap_id} verified — {metric}")
    save(d)
    return 0


def _append_memory(gap_id: str, change: str, metric: str) -> None:
    """One line into today's daily log, so the knowledge outlives the ledger."""
    day = ROOT / ".openhands" / "memory" / f"{now_iso()[:10]}.md"
    try:
        with open(day, "a", encoding="utf-8") as f:
            f.write(f"\n- self-dev `{gap_id}` → {change} ({metric})\n")
    except OSError:
        pass


def abandon(d: dict, gap_id: str, reason: str) -> int:
    """Mark a gap as deliberately not worked: a parked lane, a paused surface.

    Without this a parked lane sits "open" forever and the ledger stops meaning
    anything — the Roblox cron gap was open for a month after K parked the goal.
    """
    g = d["gaps"].setdefault(gap_id, {"id": gap_id, "evidence": "(abandoned by hand)",
                                      "first_seen": now_iso(), "seen": 0,
                                      "reopened": 0, "attempts": []})
    g["status"] = "abandoned"
    g["abandoned_at"] = now_iso()
    g["reason"] = reason
    g["last_seen"] = now_iso()
    save(d)
    print(f"abandon: {gap_id} — {reason}")
    return 0


def status(d: dict) -> int:
    gaps = d["gaps"]
    by = {s: [g for g in gaps.values() if g.get("status") == s] for s in STATUSES}
    cleared = sum(1 for g in gaps.values() if g.get("status") == "cleared")
    print(f"== self-dev ({len(gaps)} gaps tracked) ==")
    for s in ("reopened", "open", "verified", "abandoned"):
        print(f"  {s:<10} {len(by[s])}")
    print(f"  cleared    {cleared}")
    week = [c for c in d["closed"]
            if (datetime.now(timezone.utc) - datetime.fromisoformat(c["at"])).days < 7]
    print(f"verified in the last 7 days: {len(week)}")
    for g in rank(d)[:10]:
        print(f"  [{g['status']}] {g['id']}  seen={g.get('seen')} "
              f"reopened={g.get('reopened')}")
        print(f"      {g.get('evidence', '')[:110]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scan", action="store_true", help="fold evidence into the ledger")
    ap.add_argument("--next", action="store_true", help="print the top gap")
    ap.add_argument("--status", action="store_true", help="print the ledger")
    ap.add_argument("--record", metavar="GAP_ID", help="close a gap with proof")
    ap.add_argument("--abandon", metavar="GAP_ID", help="mark a gap as not worked")
    ap.add_argument("--reason", default="", help="why it is abandoned")
    ap.add_argument("--change", default="", help="what was changed")
    ap.add_argument("--metric", default="", help="before=<n> after=<n>")
    ap.add_argument("--verify", default="", help="command that must exit 0")
    a = ap.parse_args(argv)

    d = load()
    if a.scan:
        new, reopened = scan(d)
        save(d)
        print(f"scan: {new} new gap(s), {reopened} reopened")
        status(d)
        return 0
    if a.record:
        rc = record(d, a.record, a.change, a.metric, a.verify)
        if rc == 0:
            _append_memory(a.record, a.change, a.metric)
        return rc
    if a.abandon:
        if not a.reason:
            print("abandon: --reason is required", file=sys.stderr)
            return 2
        return abandon(d, a.abandon, a.reason)
    if a.next:
        rows = rank(d)
        if not rows:
            print("next: nothing open — the right action is to do nothing")
            return 0
        g = rows[0]
        print(f"next: {g['id']}  ({g['status']}, seen {g.get('seen')}x)")
        print(f"  evidence: {g.get('evidence')}")
        return 0
    return status(d)


if __name__ == "__main__":
    sys.exit(main())
