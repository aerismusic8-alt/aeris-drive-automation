#!/usr/bin/env python3
"""One wrapper that makes "ask Gemini first" a step, not a habit.

K (2027-01-02): every task gets Gemini Enterprise as planner, reviewer and
problem-solver. The preflight already talks to the signed-in AiPASS tab and
appends metadata to `ops/analysis/preflight-ledger.jsonl`. What was missing is
the half that makes the analysis answerable: a *record of what AR then did*, and
whether it followed the advice, narrowed it, or overrode it.

A cycle therefore writes one file per task:

    work/ge/<date>-<slug>.md      the task brief, Gemini's answer, AR's decision
    ops/analysis/ge-cycles.jsonl  metadata only: slug, model, answer size, verdict

    python3 ops/ge_cycle.py --slug flow-new-song --task-file work/task.txt
    python3 ops/ge_cycle.py --slug flow-new-song --decide "did X, skipped Y" --verdict narrowed
    python3 ops/ge_cycle.py --slug flow-new-song --show

`--verdict` is one of followed | narrowed | overrode | failed, so a month of
cycles can be counted: if AR overrides Gemini more often than it follows, the
prompts are wrong, and that is worth seeing.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GE = ROOT / "work" / "ge"
LEDGER = ROOT / "ops" / "analysis" / "ge-cycles.jsonl"
PREFLIGHT = ROOT / "ops" / "gemini_preflight.py"
VERDICTS = ("followed", "narrowed", "overrode", "failed", "pending")


def _path(slug: str, day: str | None = None) -> Path:
    day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return GE / f"{day}-{slug}.md"


def _log(row: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def ask(slug: str, task: str, task_type: str, image: list[str]) -> int:
    GE.mkdir(parents=True, exist_ok=True)
    out = _path(slug)
    tmp = Path("/tmp") / f"ge-task-{slug}.md"
    tmp.write_text(task)
    cmd = [sys.executable, str(PREFLIGHT), "--task-type", task_type, "--task-file", str(tmp),
           "--out", str(Path("/tmp") / f"ge-answer-{slug}.md")]
    for img in image:
        cmd += ["--image", img]
    r = subprocess.run(cmd, capture_output=True, text=True)
    answer = ""
    ap = Path("/tmp") / f"ge-answer-{slug}.md"
    if ap.exists():
        answer = ap.read_text()
    if r.returncode != 0 or not answer.strip():
        print(f"preflight failed (rc={r.returncode}): {(r.stderr or r.stdout)[-300:]}")
        _log({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "slug": slug,
              "model": None, "verdict": "failed", "answer_chars": 0})
        out.write_text(f"# {slug}\n\n## Task\n\n{task}\n\n## Gemini\n\nFAILED: "
                       f"{(r.stderr or r.stdout)[-400:]}\n")
        return 1
    out.write_text(
        f"# {slug}\n\n- asked: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
        f"- route: {task_type}\n\n## Task\n\n{task}\n\n## Gemini\n\n{answer.strip()}\n\n"
        "## AR decision\n\n_pending_\n\n## Outcome\n\n_pending_\n")
    _log({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "slug": slug,
          "model": None, "verdict": "pending", "answer_chars": len(answer)})
    try:
        shown = out.relative_to(ROOT)
    except ValueError:
        shown = out
    print(f"answered: {shown} ({len(answer)} chars)")
    return 0


def decide(slug: str, decision: str, verdict: str) -> int:
    p = _path(slug)
    if not p.exists():
        found = sorted(GE.glob(f"*-{slug}.md"))
        if not found:
            print(f"no cycle file for {slug}")
            return 1
        p = found[-1]
    text = p.read_text().replace("_pending_\n\n## Outcome", f"{decision}\n\n## Outcome", 1)
    if verdict != "pending":
        text = text.rstrip() + f"\n\nverdict: **{verdict}**\n"
    p.write_text(text)
    _log({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "slug": slug,
          "model": None, "verdict": verdict, "answer_chars": None, "decision": decision[:200]})
    try:
        shown = p.relative_to(ROOT)
    except ValueError:
        shown = p
    print(f"recorded {verdict}: {shown}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--task")
    ap.add_argument("--task-file")
    ap.add_argument("--task-type", default="system")
    ap.add_argument("--image", action="append", default=[])
    ap.add_argument("--decide")
    ap.add_argument("--verdict", default="pending", choices=VERDICTS)
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args(argv)
    if a.show:
        found = sorted(GE.glob(f"*-{a.slug}.md"))
        if not found:
            print("no cycle yet")
            return 1
        print(found[-1].read_text())
        return 0
    if a.decide:
        return decide(a.slug, a.decide, a.verdict)
    task = a.task or (Path(a.task_file).read_text() if a.task_file else "")
    if not task.strip():
        print("give --task or --task-file")
        return 1
    return ask(a.slug, task, a.task_type, a.image)


if __name__ == "__main__":
    raise SystemExit(main())
