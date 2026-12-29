#!/usr/bin/env python3
"""Agent side of the PC1 channel: put a command in the branch, wait for the result.

    python3 ops/pc1_agent/ctl.py run "Get-ChildItem D:\\music1 | Select -First 5"
    python3 ops/pc1_agent/ctl.py status
    python3 ops/pc1_agent/ctl.py file "D:\\music1\\a.mp3" --save /tmp/a.mp3

The worker on PC1 polls the branch every 10s, so a job typically comes back in
well under a minute. The branch is `ax-pc1` to keep main's history clean.

Token: AX_GH_TOKEN unless --token is given.
"""

from __future__ import annotations

import argparse
import base64
import calendar
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

API = "https://api.github.com"
REPO = os.environ.get("AX_PC1_REPO", "aerismusic8-alt/aeris-drive-automation")
BRANCH = os.environ.get("AX_PC1_BRANCH", "ax-pc1")


class Repo:
    def __init__(self, token: str) -> None:
        self.token = token

    def _req(self, url: str, method: str = "GET", payload: dict | None = None,
             raw: bool = False):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "ax-pc1-ctl",
            "Content-Type": "application/json",
        })
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
        if raw:
            return body
        return json.loads(body) if body else {}

    def get(self, path: str) -> tuple[dict | None, str | None]:
        url = f"{API}/repos/{REPO}/contents/{path}?ref={BRANCH}"
        try:
            data = self._req(url)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None, None
            raise
        return json.loads(base64.b64decode(data["content"])), data["sha"]

    def put(self, path: str, payload: dict, sha: str | None, message: str) -> None:
        """Write a file, retrying the conflict the worker itself creates.

        The worker rewrites `job.json` while the agent is PUTting it, so a single
        attempt dies with 409 (and 500 under load) and the job is silently never
        queued. Each retry re-reads the sha and sends a fresh commit.
        """
        for attempt in range(6):
            try:
                self._put_once(path, payload, sha, message)
                return
            except urllib.error.HTTPError as exc:
                if exc.code not in (409, 500) or attempt == 5:
                    raise
                time.sleep(1.0 + attempt)
                current, sha = self.get(path)
                sha = sha if current is not None else None

    def _put_once(self, path: str, payload: dict, sha: str | None, message: str) -> None:
        body = {"message": message,
                "content": base64.b64encode(json.dumps(payload, indent=2).encode()).decode(),
                "branch": BRANCH}
        if sha:
            body["sha"] = sha
        self._req(f"{API}/repos/{REPO}/contents/{path}", "PUT", body)


def cmd_run(repo: Repo, cmd: str, timeout: float, poll: float) -> int:
    job_id = uuid.uuid4().hex[:12]
    _, sha = repo.get("job.json")
    repo.put("job.json", {"id": job_id, "cmd": cmd, "state": "pending",
                          "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
             sha, f"pc1 job {job_id}")
    print(f"queued {job_id}", flush=True)

    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(poll)
        result, _ = repo.get("result.json")
        if result and result.get("id") == job_id:
            print(f"worker: {result.get('worker')} rc={result.get('rc')} "
                  f"({result.get('seconds')}s)")
            if result.get("out"):
                print(result["out"].rstrip())
            if result.get("err"):
                print("--- stderr ---", file=sys.stderr)
                print(result["err"].rstrip(), file=sys.stderr)
            return 0 if result.get("rc") == 0 else 1
    print(f"TIMEOUT after {timeout}s - is the worker running on PC1?", file=sys.stderr)
    return 2


def cmd_status(repo: Repo) -> int:
    job, _ = repo.get("job.json")
    result, _ = repo.get("result.json")
    print(json.dumps({"job": job, "result": result}, indent=2))
    return 0


def cmd_health(repo: Repo) -> int:
    """Is the worker alive? Read from the heartbeat it writes to the branch.

    Stale means the loop is gone (machine asleep, worker died, watchdog never
    installed) or its token stopped working — the two states that used to look
    the same from here: a job queued and nothing happening.
    """
    hb, _ = repo.get("heartbeat.json")
    if not hb:
        print("no heartbeat — the worker has never run, or cannot write")
        return 1
    at = hb.get("at", "?")
    try:
        age = time.time() - calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        age = float("inf")
    print(json.dumps(hb, indent=2, ensure_ascii=False))
    if age > 1500:
        print(f"STALE {int(age / 60)} min — the worker is not running")
        print("recovery, in an ELEVATED PowerShell on PC1 (the GitHub runner is not "
              "elevated, so it cannot do this itself — measured 2026-12-18, run "
              "50282514854: `schtasks` answered Access is denied):")
        print("  schtasks /Run /TN AX-PC1-Worker-SYS")
        print("  schtasks /Run /TN AX-PC1-Watchdog")
        print("if the tasks are gone, reinstall them first:")
        print("  powershell -NoProfile -ExecutionPolicy Bypass "
              "-File C:\\AX-Runtime\\pc1-agent\\install-system-tasks.ps1")
        return 1
    print(f"alive {int(age)}s ago")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", default=os.environ.get("AX_GH_TOKEN", ""))
    sub = ap.add_subparsers(dest="verb", required=True)
    run = sub.add_parser("run")
    run.add_argument("cmd")
    run.add_argument("--timeout", type=float, default=180)
    run.add_argument("--poll", type=float, default=5)
    sub.add_parser("status")
    sub.add_parser("health")
    args = ap.parse_args()
    if not args.token:
        print("no token: set AX_GH_TOKEN", file=sys.stderr)
        return 3
    repo = Repo(args.token)
    if args.verb == "run":
        return cmd_run(repo, args.cmd, args.timeout, args.poll)
    return cmd_health(repo) if args.verb == "health" else cmd_status(repo)


if __name__ == "__main__":
    sys.exit(main())
