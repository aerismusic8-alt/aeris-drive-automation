#!/usr/bin/env python3
"""Run any step through a Gemini cycle, including the small ones.

K (2027-01-02): "เอาทุกงานเลย" — every task gets Gemini first. Asking by hand is
a habit and habits slip, so this wraps the command itself:

    python3 ops/ge_run.py --slug check-ch3 -- python3 ops/channel_kpi.py
    python3 ops/ge_run.py --slug fix-x --task-type routine --reuse-minutes 20 -- make test

What happens, in order:

1. If today's cycle for `--slug` is younger than `--reuse-minutes`, it is reused.
   A cycle is per *task*, not per command: a burst of six commands inside one
   task must not ask Gemini six times and cost six minutes.
2. Otherwise the preflight is asked with the command line and `--context`.
3. The command runs, and its exit code, duration and the tail of its output are
   appended to the cycle file. The verdict is `followed` on rc 0 and `failed`
   otherwise, so a red step can never be recorded as advice taken.

A preflight that cannot answer does not block the command: the cycle is written
as `failed` and the work continues, because Gemini is input, not a gate.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import ge_cycle  # noqa: E402


def fresh(slug: str, minutes: int) -> Path | None:
    p = ge_cycle._path(slug)
    if not p.exists():
        return None
    age = time.time() - p.stat().st_mtime
    return p if age < minutes * 60 else None


def _append(p: Path, block: str) -> None:
    """One "Outcomes" heading, one block per command — not a heading per run."""
    text = p.read_text()
    if "## Outcomes" not in text:
        text = text.replace("## Outcome\n\n_pending_\n", "## Outcomes\n")
        if "## Outcomes" not in text:
            text = text.rstrip() + "\n\n## Outcomes\n"
    p.write_text(text.rstrip() + "\n\n" + block + "\n")


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if "--" not in argv:
        print(__doc__)
        return 2
    cut = argv.index("--")
    own, cmd = argv[:cut], argv[cut + 1:]
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--task-type", default="routine")
    ap.add_argument("--reuse-minutes", type=int, default=15)
    ap.add_argument("--context", help="file with the situation Gemini should know")
    a = ap.parse_args(own)
    if not cmd:
        print("nothing to run after --")
        return 2

    p = fresh(a.slug, a.reuse_minutes)
    if p:
        print(f"cycle reused: {p.name} (< {a.reuse_minutes} min old)")
    else:
        situation = ""
        if a.context:
            situation = Path(a.context).read_text().strip() + "\n\n"
        task = (f"{situation}จะรันคำสั่งนี้: `{' '.join(cmd)}`\n"
                "ช่วยบอกความเสี่ยง จุดที่อาจพัง และลำดับที่ควรทำ ตอบสั้น ๆ เป็นข้อ ๆ")
        rc = ge_cycle.ask(a.slug, task, a.task_type, [])
        p = ge_cycle._path(a.slug)
        if rc != 0 or not p.exists():
            print("preflight unavailable; running the command anyway (cycle=failed)")
            p = ge_cycle._path(a.slug)
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(f"# {a.slug}\n\n## Task\n\n{task}\n\n## Gemini\n\nunavailable\n")

    t0 = datetime.now(timezone.utc)
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
    tail = "\n".join(out.strip().splitlines()[-25:])
    secs = (datetime.now(timezone.utc) - t0).total_seconds()
    verdict = "followed" if r.returncode == 0 else "failed"
    _append(p, "## Outcome\n\n```\n$ " + " ".join(cmd) + f"\n[rc={r.returncode} in {secs:.1f}s]\n"
              + tail + "\n```\n\nverdict: **" + verdict + "**")
    ge_cycle._log({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "slug": a.slug, "model": None, "verdict": verdict,
                   "answer_chars": None, "cmd": " ".join(cmd)[:200], "rc": r.returncode})
    print(tail)
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
