#!/usr/bin/env python3
"""Keep the ห้องเพลงของเรา channel active: one scheduled batch a day, unattended.

The pod that builds the songs is not the pod that stays up, so this is the
durable half. Two things make it robust on a machine with no git transport:

* The repository is fetched as a **tarball** over HTTPS, not cloned. A sandbox
  with no git transport hangs forever on `git clone`, and the media is not in
  the repo anyway, so the tarball is all the code that is needed.
* The media is gitignored and a fresh pod has an empty `library/`. `release.py`
  reads the `media-938` release to see what exists and downloads each file only
  as it is about to be uploaded, so a run pulls tens of MB, not the whole 500 MB.

The batch is uploaded with `release.py --next --count N --spread H`, so the
uploads land H hours apart and the channel is active around the clock; YouTube's
own `publishAt` does the timing. The updated release ledger is written back
through the GitHub Contents API — the ledger is the only record of what is
already on YouTube, so losing it means re-uploading duplicates.

    python3 scripts/daily_release.py --dry-run
    python3 scripts/daily_release.py --count 6 --spread 4
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = "aerismusic8-alt/aeris-drive-automation"
API = "https://api.github.com"
LEDGER = "music938-1/work/release-state.json"
COUNTER = "music938-1/work/release-daily.json"


def token() -> str:
    tok = os.environ.get("AX_GH_TOKEN")
    if not tok:
        f = Path(os.environ.get("AX_GH_TOKEN_FILE", "/workspace/ax-tools/ar-identity/gh-token"))
        if f.exists():
            tok = f.read_text().strip()
    if not tok:
        raise SystemExit("no AX_GH_TOKEN")
    return tok


def api(path: str, tok: str, method="GET", data=None, raw=None, ctype="application/json"):
    req = urllib.request.Request(
        API + path,
        data=raw if raw is not None else (json.dumps(data).encode() if data is not None else None),
        method=method,
        headers={"Authorization": f"token {tok}", "Accept": "application/vnd.github+json",
                 "User-Agent": "ax-daily-release", "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else {})
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:300]}


def fetch_tree(tok: str, dest: Path) -> None:
    """Download the repo tarball over HTTPS and extract it. No git needed."""
    url = f"{API}/repos/{REPO}/tarball/main"
    req = urllib.request.Request(url, headers={
        "Authorization": f"token {tok}", "User-Agent": "ax-daily-release"})
    with urllib.request.urlopen(req, timeout=180) as r, tempfile.NamedTemporaryFile(
            suffix=".tar.gz", delete=False) as fh:
        fh.write(r.read())
        tmp = fh.name
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tmp) as t:
        try:
            t.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 has no filter argument
            t.extractall(dest)
    os.unlink(tmp)


def row_key(r: dict) -> str:
    return (r.get("video_id")
            or f"{r.get('kind')}:{r.get('slug')}:{r.get('variant', '')}")


def ledger_rows(blob: bytes) -> dict[str, dict]:
    """The ledger's release rows, keyed by `row_key`.

    "What did this run do" has to be read from these rows. It used to be read
    from the *top-level* JSON keys, which are `{'released', 'playlists'}` in
    every snapshot, so the count was 0 even when an upload had just happened and
    the rail failed with "produced 0 uploads" (run 49876681177, 2026-12-16: one
    product card uploaded, one song refused as a repeat, red anyway).
    """
    try:
        state = json.loads(blob.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return {}
    return {row_key(r): r for r in (state.get("released") or []) if isinstance(r, dict)}


def count_new(before: bytes, after: bytes) -> tuple[int, int]:
    """(uploads, skips) this run added to the ledger.

    An upload carries a `video_id`; a row the no-repeat guard refused carries
    `skipped` and no id. Only the first reached the channel, so only the first
    counts toward the daily cap or satisfies the "did anything ship" check.
    """
    was = ledger_rows(before)
    new = [r for k, r in ledger_rows(after).items() if k not in was]
    uploads = sum(1 for r in new if r.get("video_id"))
    return uploads, len(new) - uploads


def merge_ledger_rows(local: dict, remote: dict) -> dict:
    """Union two ledger states by video_id, so no writer's upload is lost.

    Every ledger writer PUTs its whole working copy. A run whose checkout
    predates another writer's upload therefore overwrites it with a stale
    snapshot — this is exactly how the 2026-11-08 songs 06/07/08 vanished from
    `main` minutes after they were recorded (the repair step wrote a checkout
    taken before the release step's own write). Merge the two states instead of
    replacing: the union of rows, with the local copy winning on a shared id and
    the remote copy keeping fields the local one never saw (e.g. `retired_at`).
    """
    merged: dict[str, dict] = {}
    for r in (remote.get("released") or []):
        merged[row_key(r)] = dict(r)
    for r in (local.get("released") or []):
        k = row_key(r)
        row = dict(merged.get(k, {}))
        row.update(r)
        merged[k] = row
    out = dict(remote)
    out.update({k: v for k, v in local.items() if k != "released"})
    out["released"] = list(merged.values())
    playlists = dict(remote.get("playlists") or {})
    playlists.update(local.get("playlists") or {})
    out["playlists"] = playlists
    return out


def write_ledger(tok: str, content: bytes, message: str) -> bool:
    """Create or update the release ledger through the Contents API.

    Merges the local state into the version on `main` first, so a concurrent
    writer's rows are not clobbered (see `merge_ledger_rows`). Retries the whole
    read-merge-write when the PUT loses the sha race, which is the other way two
    runs of the release workflow can overwrite each other.
    """
    for attempt in range(4):
        st, cur = api(f"/repos/{REPO}/contents/{LEDGER}", tok)
        sha = cur.get("sha") if st == 200 else None
        body_content = content
        if sha and cur.get("content"):
            try:
                remote_bytes = base64.b64decode(cur["content"])
                remote = json.loads(remote_bytes)
                merged = merge_ledger_rows(json.loads(content), remote)
                body_content = json.dumps(merged, ensure_ascii=False, indent=1).encode("utf-8")
                # Skip a write that changes nothing, so a repair run that fixed
                # nothing does not add an empty commit on every tick.
                if remote == merged:
                    print(f"{LEDGER} unchanged; no commit")
                    return True
            except Exception as exc:  # noqa: BLE001 - a merge failure must not block the write
                print(f"ledger merge skipped: {exc}", file=sys.stderr)
        body = {"message": message,
                "content": base64.b64encode(body_content).decode(), "branch": "main"}
        if sha:
            body["sha"] = sha
        st, res = api(f"/repos/{REPO}/contents/{LEDGER}", tok, "PUT", body)
        if st in (200, 201):
            print(f"ledger write: {st} {res.get('commit', {}).get('sha', '')}")
            return True
        print(f"ledger write attempt {attempt + 1} failed: {st} "
              f"{res.get('error', '')}", file=sys.stderr)
        if st not in (409, 422):  # only a sha race is worth retrying
            break
        time.sleep(2 * (attempt + 1))
    return False


def read_counter(tok: str) -> dict:
    """The day counter as `main` holds it, or {} when it cannot be read.

    The counter is what tells a tick that finds nothing to upload whether the
    day's batch has already shipped (green) or the catalogue is dry (red). It was
    written into the runner's throwaway checkout and never pushed — `work/*` is
    gitignored and no step committed it — so every tick started at 0. The second
    and third tick of a day whose batch had already gone out therefore reported
    "catalogue may be exhausted" and failed (run 50410928751, 2026-12-18).
    """
    try:
        st, cur = api(f"/repos/{REPO}/contents/{COUNTER}", tok)
        if st != 200 or not cur.get("content"):
            return {}
        return json.loads(base64.b64decode(cur["content"]))
    except Exception:  # noqa: BLE001 - an unreadable counter must not stop a release
        return {}


def write_counter(tok: str, day: dict) -> bool:
    """Persist the day counter to `main`; retries the sha race like the ledger."""
    body_content = json.dumps(day, ensure_ascii=False).encode("utf-8")
    for attempt in range(4):
        st, cur = api(f"/repos/{REPO}/contents/{COUNTER}", tok)
        sha = cur.get("sha") if st == 200 else None
        if sha and cur.get("content"):
            try:
                if json.loads(base64.b64decode(cur["content"])) == day:
                    return True
            except Exception:  # noqa: BLE001 - a bad remote copy is replaced
                pass
        body = {"message": f"release: day counter {day.get('date')} "
                           f"{day.get('released')}",
                "content": base64.b64encode(body_content).decode(), "branch": "main"}
        if sha:
            body["sha"] = sha
        st, res = api(f"/repos/{REPO}/contents/{COUNTER}", tok, "PUT", body)
        if st in (200, 201):
            return True
        print(f"counter write attempt {attempt + 1} failed: {st} "
              f"{res.get('error', '')}", file=sys.stderr)
        if st not in (409, 422):  # only a sha race is worth retrying
            break
        time.sleep(2 * (attempt + 1))
    return False


def day_state(day: dict, remote: dict, today: str, cap: int) -> tuple[dict, int]:
    """Fold `main`'s day counter into the checkout's; (counter for today, slots).

    The checkout is a fresh tarball on every tick, so `day` is normally empty and
    only `remote` can say that the day's batch already shipped. A local count
    that is newer than the remote one wins, so a tick's own upload is not undone
    by a stale copy read a moment later.
    """
    if (remote.get("date") == today
            and int(remote.get("released", 0) or 0) > int(day.get("released", 0) or 0)):
        day = remote
    if day.get("date") != today:
        day = {"date": today, "released": 0}
    return day, cap - int(day.get("released", 0) or 0)


def refresh_site(root: Path, tok: str) -> None:
    """Refresh the GitHub Pages promo page from the newest uploads.

    Best effort: the release already shipped, and a stale landing page is a much
    smaller problem than a failed batch, so a failure here is only reported.

    The page lives in `site-aeris-music`, a *different* repository, so the
    release job's own token is refused there with `Resource not accessible by
    integration`. Attempting that push on every tick only adds a scary 403 to a
    green run, so it is skipped unless a token that can write the site exists:
    `AX_SITE_GH_TOKEN` in the environment, or AR's identity token on disk (the
    path a pod run uses).
    """
    script = root / "ops" / "ar_promo_site.py"
    if not script.exists():
        return
    site_tok = os.environ.get("AX_SITE_GH_TOKEN")
    token_file = Path(os.environ.get(
        "AR_GH_TOKEN_FILE", "/workspace/ax-tools/ar-identity/gh-token"))
    if not site_tok and not token_file.exists():
        print("promo site refresh skipped: no AX_SITE_GH_TOKEN and no "
              f"{token_file} — the release token cannot write site-aeris-music")
        return
    env = dict(os.environ, AX_GH_TOKEN=tok)
    if site_tok:
        env["AX_SITE_GH_TOKEN"] = site_tok
    try:
        rc = subprocess.call([sys.executable, str(script)], env=env, cwd=str(root), timeout=180)
        print(f"promo site refresh rc={rc}")
    except Exception as exc:
        print(f"promo site refresh failed: {exc}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--count", type=int, default=int(os.environ.get("AX_RELEASE_COUNT", 6)))
    ap.add_argument("--spread", type=float, default=float(os.environ.get("AX_RELEASE_SPREAD", 4)))
    ap.add_argument("--ch", default=os.environ.get("AX_RELEASE_CH", "ch3"))
    ap.add_argument("--root", help="an already-extracted repo root; skips the tarball fetch")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    tok = token()
    if args.root:
        work = Path(args.root).resolve()
        root = work if (work / "music938-1").is_dir() else next(work.iterdir())
    else:
        work = Path(tempfile.mkdtemp(prefix="ax-music-"))
        fetch_tree(tok, work)
        root = next(work.iterdir())  # tarball extracts into one top dir
    music = root / "music938-1"
    ledger = music / "work" / "release-state.json"
    before = ledger.read_bytes() if ledger.exists() else b"{}"

    # K (2026-12-01): two new songs a day. The rail ticks three times, so without
    # a day counter the same schedule publishes six. The counter lives on `main`
    # next to the ledger, so a tick that finds the day already full is a clean
    # no-op rather than a burst — and, just as important, so that a tick which
    # finds nothing left to upload is not mistaken for a dry catalogue.
    cap = int(os.environ.get("AX_RELEASE_DAILY_CAP", "2"))
    counter = music / "work" / "release-daily.json"
    today = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        day = json.loads(counter.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        day = {}
    # The checkout can predate a sibling tick's upload; `main` cannot.
    day, left = day_state(day, read_counter(tok), today, cap)
    if left <= 0:
        print(f"{today}: {cap}/{cap} songs already released today — nothing to do")
        return 0
    args.count = min(args.count, left)

    prog = Path(tempfile.mkdtemp(prefix="ax-progress-")) / "progress.txt"
    cmd = [sys.executable, str(music / "scripts" / "release.py"), "--next", "--public",
           "--ch", args.ch, "--count", str(args.count), "--spread", str(args.spread),
           "--progress-file", str(prog)]
    if args.dry_run:
        cmd.append("--dry-run")
    env = dict(os.environ, AX_GH_TOKEN=tok, PYTHONPATH=str(music / "scripts"))
    print("$", " ".join(cmd), flush=True)
    try:
        rc = subprocess.call(cmd, env=env, cwd=music, timeout=1500)
    except subprocess.TimeoutExpired:
        print("release timed out; leaving the ledger untouched", file=sys.stderr)
        return 1
    if prog.exists():
        print("--- progress ---")
        print(prog.read_text(encoding="utf-8").strip())

    added = 0
    skipped = 0
    if not args.dry_run and rc == 0:
        after_bytes = ledger.read_bytes() if ledger.exists() else b"{}"
        added, skipped = count_new(before, after_bytes)
        if added:
            day["released"] = int(day.get("released", 0)) + added
            counter.parent.mkdir(parents=True, exist_ok=True)
            counter.write_text(json.dumps(day, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"daily counter: {day['released']}/{cap} on {today}")
            if not write_counter(tok, day):
                print("the day counter could not be persisted — the next tick "
                      "may report a shipped day as a dry catalogue",
                      file=sys.stderr)

    if args.dry_run:
        return 0

    # Write the ledger for EVERY return code, before deciding what to report.
    # rc 3 means the batch stopped early (the day's upload slots ran out, or the
    # shared pool was too low to start), but whatever DID upload is already in
    # the local ledger and must reach `main`. Dropping it is what made the rail
    # re-upload the same product card on every run: the 2 cards a capped batch
    # had just published were forgotten, so the next run planned them again.
    after = ledger.read_bytes() if ledger.exists() else before
    if after != before:
        if not write_ledger(tok, after, "release: daily batch (automated)"):
            return 1
    if rc == 0 and not added:
        # A green run with zero new uploads is the failure K saw: the channel
        # looked healthy while nothing reached it. The batch can be empty
        # because the catalogue is exhausted, not because the day's slots were
        # spent (that path returns above). Either way this rail must go red so
        # the watchdog asks for a new master.
        print("release produced 0 uploads — catalogue may be exhausted; "
              "produce a new master or inspect the planner", file=sys.stderr)
        if skipped:
            print(f"{skipped} candidate(s) were refused as already on the "
                  f"channel, so the planner is offering songs the channel has; "
                  f"it needs a song it has not shipped", file=sys.stderr)
        return 5
    if rc == 3:
        print("batch stopped early (day's upload slots spent); ledger saved")
        return 0
    if rc == 4:
        # YouTube refused the upload with `uploadLimitExceeded`: the account's
        # own daily cap is below our cadence. That is a real failure the rail
        # must show (red + the watchdog alert), not a "day done" green. The
        # ledger is already written above, so nothing that did upload is lost.
        print("release failed: UPLOAD_LIMIT_EXCEEDED (account cap); "
              "ledger saved", file=sys.stderr)
        return 4
    if rc != 0:
        print(f"release returned {rc}", file=sys.stderr)
        return rc
    refresh_site(root, tok)

    # Upgrade the videos that went live before the per-surface product link
    # existed: they carry the old homepage link at the bottom of the
    # description, so their taps earn nothing. The release has usually spent
    # most of the day's quota, so this is capped and best-effort — it stops on
    # the first 403 and the rest wait for tomorrow. Never fails the run.
    try:
        subprocess.call(
            [sys.executable, str(music / "scripts" / "apply_monetize.py"),
             "--apply", "--limit", "4", "--write-budget", "4"],
            env=env, cwd=music, timeout=300)
    except Exception as exc:  # noqa: BLE001
        print(f"backfill skipped: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
