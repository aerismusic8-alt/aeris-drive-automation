#!/usr/bin/env python3
"""Dispatch `ax-music-mv.yml` only for a slug that is provably renderable.

The workflow checks the **remote** tree (`music938-1/lyrics/<slug>.txt` at the
ref it builds), and `cancel-in-progress: true` means a second dispatch kills a
render that is already 20-40 minutes in. Both have already cost real work:

* 2026-12-27, run 52183519296: dispatched for `94` + `95` before lyric 95 was
  pushed. 94 rendered for 43 minutes, then the step refused 95 and exited 1, so
  the push step never ran and mv-94 was thrown away with the runner.
* A manual dispatch during a scheduled render cancels it silently.

So the checks run here first, in a second, and a refusal names the one command
that fixes it.

    python3 ops/mv_dispatch.py --slug 95-ploi-hai-chai-dai-rong
    python3 ops/mv_dispatch.py --slug 95-ploi-hai-chai-dai-rong --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "aerismusic8-alt/aeris-drive-automation"
WORKFLOW = "ax-music-mv.yml"
API = "https://api.github.com"
REF = "origin/main"


def token() -> str:
    for name in ("AX_GH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        v = os.environ.get(name)
        if v:
            return v
    raise SystemExit("no AX_GH_TOKEN / GH_TOKEN / GITHUB_TOKEN")


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True)


def fetch(ref: str = REF) -> None:
    """Refresh the ref the workflow will build from. Best effort: offline is not fatal."""
    git("fetch", "--quiet", "origin", ref.split("/", 1)[-1])


def lyric_on_ref(slug: str, ref: str = REF) -> bool:
    return git("cat-file", "-e", f"{ref}:music938-1/lyrics/{slug}.txt").returncode == 0


def lyric_unpushed(slug: str, ref: str = REF) -> bool:
    """True when the working lyric differs from the ref — a dispatch would miss it."""
    path = f"music938-1/lyrics/{slug}.txt"
    local = ROOT / path
    if not local.exists():
        return False
    shown = git("show", f"{ref}:{path}")
    if shown.returncode != 0:
        return True
    return shown.stdout != local.read_text(encoding="utf-8")


def api(path: str, tok: str, method: str = "GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        API + path, data=data, method=method,
        headers={"Authorization": f"token {tok}", "Accept": "application/vnd.github+json",
                 "User-Agent": "ax-mv-dispatch", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt.strip() else {})
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:300]}


def running_mv(tok: str) -> list[dict]:
    st, d = api(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?status=in_progress&per_page=5", tok)
    if st != 200:
        return []
    return d.get("workflow_runs") or []


def problems(slug: str, *, on_ref: bool, unpushed: bool, has_master: bool,
             publishable: tuple[bool, str], in_flight: bool) -> list[str]:
    """Every reason not to dispatch, in the order that costs the most to discover late."""
    out: list[str] = []
    if not on_ref:
        out.append(f"lyric music938-1/lyrics/{slug}.txt is not on {REF} — the workflow "
                   f"checks the remote tree and would refuse after the earlier slugs rendered")
    if unpushed:
        out.append(f"lyric {slug}.txt differs from {REF} — commit and push it first")
    if not has_master:
        out.append(f"no master song-{slug}.mp3 on disk or on the media-938 release "
                   f"(render/publish it first)")
    ok, why = publishable
    if not ok:
        out.append(f"compass refuses {slug}: {why}")
    if in_flight:
        out.append("an ax-music-mv run is in progress and `cancel-in-progress: true` "
                   "would kill it (wait, or pass --force)")
    return out


def publishable(slug: str) -> tuple[bool, str]:
    """The compass verdict, with the disk-only master reason answered by the release."""
    sys.path.insert(0, str(ROOT / "ops"))
    import compass  # noqa: PLC0415

    ok, why = compass.is_publishable(slug)
    if not ok and why.startswith("no master on disk"):
        return True, "master is on the media-938 release"
    return ok, why


def has_master(slug: str) -> bool:
    sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))
    import release  # noqa: PLC0415

    return release.has_song(slug)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--slug", required=True)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--height", default="3840")
    ap.add_argument("--force", action="store_true", help="dispatch despite a run in progress")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-fetch", action="store_true")
    args = ap.parse_args(argv)

    if not args.no_fetch:
        fetch()
    tok = token()
    bad = problems(
        args.slug,
        on_ref=lyric_on_ref(args.slug),
        unpushed=lyric_unpushed(args.slug),
        has_master=has_master(args.slug),
        publishable=publishable(args.slug),
        in_flight=bool(running_mv(tok)) and not args.force,
    )
    if bad:
        print(f"refusing to dispatch {args.slug}:", file=sys.stderr)
        for b in bad:
            print(f"  - {b}", file=sys.stderr)
        return 1
    print(f"preflight ok: {args.slug} (lyric on {REF}, master present, compass ok)")
    if args.dry_run:
        return 0

    st, d = api(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches", tok, "POST",
                {"ref": "main", "inputs": {"slug": args.slug, "count": str(args.count),
                                           "height": str(args.height)}})
    if st not in (204, 201):
        print(f"dispatch failed: {st} {d}", file=sys.stderr)
        return 1
    st, runs = api(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?per_page=1", tok)
    run = (runs.get("workflow_runs") or [{}])[0] if st == 200 else {}
    print(f"dispatched {WORKFLOW} for {args.slug}"
          + (f" -> run {run['id']} {run.get('html_url', '')}" if run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
