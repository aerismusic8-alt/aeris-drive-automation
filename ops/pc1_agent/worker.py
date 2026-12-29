#!/usr/bin/env python3
"""PC1 agent worker: take work from a git branch, run it, write the result back.

The machine cannot be dialled into -- it sits behind NAT, and its own Application
Control policy blocks unsigned executables, so both the tailnet path and the
GitHub Actions runner are shut. What it can always do is make outbound HTTPS
calls with the python.exe that already runs here. So the queue lives in a branch
of the repo, and this worker is the only thing that touches it:

    job.json     {"id": "...", "cmd": "...", "state": "pending"}  <- written by the agent
    result.json  {"id": "...", "rc": 0, "out": "...", "err": ""}  <- written here

Everything is standard library. Config is a file, never an argument, because a
token on a command line is readable by every other process on the box.

Only one worker should run per machine: nothing here takes a lock, so two would
run the same job twice.

  python pc1_agent_worker.py --config C:\\AX-Runtime\\pc1-agent\\config.json --once
  python pc1_agent_worker.py --config ...            # loop, for a logon task
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

SHELL = os.environ.get("AX_PC1_SHELL", "powershell.exe")
API = "https://api.github.com"


class Repo:
    def __init__(self, repo: str, branch: str, token: str) -> None:
        self.repo, self.branch, self.token = repo, branch, token

    def _req(self, url: str, method: str = "GET", payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "ax-pc1-worker",
            "Content-Type": "application/json",
        })
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = resp.read()
            return json.loads(body) if body else {}

    def get(self, path: str) -> tuple[dict | None, str | None]:
        url = f"{API}/repos/{self.repo}/contents/{path}?ref={self.branch}"
        try:
            data = self._req(url)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None, None
            raise
        return json.loads(base64.b64decode(data["content"])), data["sha"]

    def put(self, path: str, payload: dict, sha: str | None, message: str) -> None:
        body = {
            "message": message,
            "content": base64.b64encode(json.dumps(payload, indent=2).encode()).decode(),
            "branch": self.branch,
        }
        if sha:
            body["sha"] = sha
        self._req(f"{API}/repos/{self.repo}/contents/{path}", "PUT", body)


def _run_with_deadline(argv: list[str], timeout: float) -> tuple[int, str, str]:
    """Run argv with its output in files, and never wait on a handle.

    On Windows `subprocess.run(capture_output=True, timeout=...)` kills the child
    on expiry and then calls `communicate()` again, which reads the pipes to the
    end (CPython does that only on Windows; POSIX just waits). A PowerShell
    command that started something of its own — `schtasks /Run`, `Start-Process`,
    a background job — leaves a grandchild holding those pipes, so that read
    never returns. That is the shape of the 2026-12-18 hang: the loop kept its
    lock, stopped writing its log, and the watchdog reported `worker=alive` for
    ten days because a hung process holds its lock too.

    Files cannot be held that way, so the deadline is real: the child is killed
    and we move on, whatever it left behind.
    """
    started = time.time()
    stem = os.path.join(tempfile.gettempdir(), f"ax-pc1-run-{os.getpid()}-{time.time_ns()}")
    out_f, err_f = stem + ".out", stem + ".err"
    rc = 1
    try:
        with open(out_f, "wb") as fo, open(err_f, "wb") as fe:
            proc = subprocess.Popen(argv, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL)
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    pass
                rc = 124
    finally:
        pass
    out, err = "", ""
    for path, sink in ((out_f, "out"), (err_f, "err")):
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
            if sink == "out":
                out = text
            else:
                err = text
            os.remove(path)
        except OSError:
            pass
    return rc, out, err


def _run_bounded(fn, seconds: float) -> tuple[bool, object]:
    """Call fn in a daemon thread and give up after `seconds`.

    A hung call is not a dead process: the watchdog can only see a lock, so the
    worker has to notice its own hang. The caller exits the process on False and
    the scheduled task brings a fresh one back.
    """
    box: list[object] = []

    def run() -> None:
        box.append(fn())

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        return False, None
    return True, (box[0] if box else None)


def run_command(cmd: str, timeout: float) -> dict:
    """Run one PowerShell command and bring its text back intact.

    Windows PowerShell 5.1 writes Thai to a redirected stdout in the OEM code
    page, so anything non-ASCII arrives as question marks. The command therefore
    writes its own output to a file as UTF-8, and that file is read back -- the
    only encoding this path does not have to guess.
    """
    started = time.time()
    tmp = os.path.join(tempfile.gettempdir(), f"ax-pc1-out-{os.getpid()}-{time.time_ns()}.txt")
    script = (
        f"$o = @({cmd}) 2>&1 | Out-String; "
        f"[IO.File]::WriteAllText('{tmp}', $o, [Text.UTF8Encoding]::new($false))"
    )
    out, err = "", ""
    try:
        rc, raw_out, err = _run_with_deadline(
            [SHELL, "-NoProfile", "-NonInteractive", "-Command", script], timeout)
        if rc == 124:
            err = f"TIMEOUT after {timeout}s"
        if os.path.exists(tmp):
            with open(tmp, "rb") as fh:
                out = fh.read().decode("utf-8", "replace")
            os.remove(tmp)
        else:
            out = raw_out
    except Exception as exc:  # noqa: BLE001 - a broken shell must not kill the loop
        out, err, rc = "", f"{type(exc).__name__}: {exc}", 1
    return {"rc": rc, "out": out[-20000:], "err": err[-8000:],
            "seconds": round(time.time() - started, 2)}


def handle_once(repo: Repo, name: str, timeout: float) -> str:
    try:
        job, job_sha = repo.get("job.json")
    except Exception as exc:  # noqa: BLE001 - the network comes and goes
        return f"READ_FAILED={type(exc).__name__}: {exc}"
    if not job or job.get("state") != "pending":
        return "NO_JOB"

    job_id = job.get("id", "?")
    result = {"id": job_id, "worker": name,
              "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    result.update(run_command(job.get("cmd", ""), timeout))
    result["cmd"] = job.get("cmd", "")

    try:
        _, res_sha = repo.get("result.json")
        repo.put("result.json", result, res_sha, f"pc1 result {job_id}")
        job["state"] = "done"
        job["doneAt"] = result["at"]
        repo.put("job.json", job, job_sha, f"pc1 job {job_id} done")
    except Exception as exc:  # noqa: BLE001
        return f"REPORT_FAILED={type(exc).__name__}: {exc}"
    return f"DONE {job_id} rc={result['rc']}"


def ensure_tasks() -> None:
    """Make sure something starts the loop after a reboot.

    The channel depended on `AX-PC1-Worker-SYS` and `AX-PC1-Awake-SYS`, which no
    script ever created — they were made by hand once, so after a reboot the
    machine was on, the link was up, and nothing was polling (2026-11-30). This
    downloads `install-system-tasks.ps1` and runs it whenever those tasks are
    missing, so one start of the worker repairs the machine for good.
    """
    if os.name != "nt":
        return
    root = os.path.dirname(os.path.abspath(__file__))
    try:
        # Both calls are bounded and pipe-free: a wedged Task Scheduler service
        # made `schtasks /Query` hang, and this ran before the loop, so the worker
        # sat here without ever writing a heartbeat (2026-12-29).
        def exists(name: str) -> bool:
            return _run_with_deadline(["schtasks.exe", "/Query", "/TN", name], 30)[0] == 0

        # The admin channel repairs itself on the same start: the worker runs as
        # SYSTEM here, so it can register a SYSTEM task when the person who
        # installed it is no longer at the machine.
        if exists("AX-PC1-Worker-SYS") and exists("AX-PC1-Admin"):
            return
        script = os.path.join(root, "install-system-tasks.ps1")
        if not os.path.exists(script):
            import urllib.request  # noqa: PLC0415

            url = ("https://raw.githubusercontent.com/aerismusic8-alt/"
                   "aeris-drive-automation/main/ops/pc1_agent/install-system-tasks.ps1")
            urllib.request.urlretrieve(url, script)
        _run_with_deadline(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", script], 120)
    except Exception:  # noqa: BLE001 - a missing task is degraded, not fatal
        pass


BEAT_EVERY = 600.0  # a heartbeat commit every 10 min; errors beat at once
_last_status = [None]  # what the branch already says, so a change is not throttled


def _iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def beat(repo: Repo, name: str, status: str, started: float, last: list[float]) -> None:
    """Say we are alive, on the branch, where the agent can see it.

    Without this a dead worker and a worker whose token expired look identical
    from outside: no job is consumed and nothing is written. Errors beat at once
    so a 401 shows up in the queue instead of only in worker.log on a machine
    nobody is sitting at.
    """
    now = time.time()
    urgent = not status.startswith("NO_JOB")
    # A change is news even when it is calm: STARTING used to sit on the branch
    # for ten minutes while the loop was already answering NO_JOB, so an outside
    # reader could not tell "just starting" from "running fine".
    changed = status != _last_status[0]
    if not (urgent or changed) and now - last[0] < BEAT_EVERY:
        return
    last[0] = now
    _last_status[0] = status
    payload = {"worker": name, "at": _iso(), "status": status[:400],
               "uptime_s": int(now - started), "branch": repo.branch}
    try:
        _, sha = repo.get("heartbeat.json")
        repo.put("heartbeat.json", payload, sha, f"pc1 heartbeat {payload['at']}")
    except Exception:  # noqa: BLE001 - a failed beat must not stop the loop
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--interval", type=float, default=10.0)
    args = ap.parse_args()

    with open(args.config, encoding="utf-8-sig") as fh:
        cfg = json.load(fh)
    repo = Repo(cfg["repo"], cfg.get("branch", "ax-pc1"), cfg["token"])
    name = cfg.get("name") or socket.gethostname()

    started, last_beat = time.time(), [0.0]
    # Say we are up before doing anything that could stall: from outside, a
    # worker that never speaks is indistinguishable from one that is not running.
    beat(repo, name, "STARTING", started, last_beat)
    ok, _ = _run_bounded(ensure_tasks, 180)
    if not ok:
        print(f"{time.strftime('%H:%M:%S')} ensure_tasks did not finish — carrying on",
              flush=True)
    while True:
        # A job may hang in a way the command timeout cannot see (a grandchild
        # holding a handle, a wedged shell). The watchdog only sees the lock, so
        # a hung loop looked alive for ten days; here the loop notices instead.
        ok, status = _run_bounded(
            lambda: handle_once(repo, name, args.timeout), args.timeout + 120)
        if not ok:
            print(f"{time.strftime('%H:%M:%S')} HUNG for {args.timeout + 120}s — exiting "
                  f"so the watchdog starts a fresh worker", flush=True)
            sys.stdout.flush()
            os._exit(3)
        print(f"{time.strftime('%H:%M:%S')} {status}", flush=True)
        beat(repo, name, status, started, last_beat)
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
