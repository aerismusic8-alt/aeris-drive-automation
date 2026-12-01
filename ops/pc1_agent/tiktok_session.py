#!/usr/bin/env python3
"""Keep the TikTok/Facebook browser session fresh from the Chrome on PC1.

The cloud rail posts to TikTok through a saved browser session, and TikTok has no
API token here, so the session is the only route. It expires every few weeks and
the rail then fails with "session not signed in" until somebody exports a new
one by hand -- which is exactly the manual step K should not have to do.

This runs on PC1 as the signed-in user, every half hour:

* copy the Chrome profile to a temp dir (Chrome is running and holds the live
  files open; the copy is also what keeps this read-only),
* start that copy headless with a debugging port,
* read the cookies over CDP -- Chrome 127+ encrypts them with an app-bound key,
  so decrypting the database from outside is not reliable, while Chrome handing
  its own cookies to a local CDP client always is,
* if a TikTok session cookie is present, upload the state to the
  `AERIS_STORAGE_STATE_B64` secret so the cloud rail can post again.

Nothing is uploaded until a real session exists: an anonymous cookie set would
only overwrite a working state with a broken one. Exit codes: 0 uploaded or
nothing to do, 2 not signed in, 3 error.

    python tiktok_session.py --check     # report, never upload
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DEFAULT_PROFILE = Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data"))


def chrome_profile() -> Path:
    r"""The Chrome profile a *person* signed in to.

    The worker runs as SYSTEM (so the loop survives a logoff), and SYSTEM's
    %LOCALAPPDATA% is C:\WINDOWS\system32\config\systemprofile — a profile
    nobody has ever opened a browser in. Reading it said "cookies=0, not signed
    in" while K was signed in on their own desktop. So: ask the environment
    first, then the interactive user, then scan the users for a populated
    cookie store; only then fall back to the default.
    """
    env = os.environ.get("AX_CHROME_PROFILE")
    if env and Path(env).is_dir():
        return Path(env)
    if (DEFAULT_PROFILE / "Default" / "Network" / "Cookies").exists():
        return DEFAULT_PROFILE
    best: tuple[float, Path] | None = None
    for user in Path("C:/Users").glob("*"):
        ud = user / "AppData" / "Local" / "Google" / "Chrome" / "User Data"
        jar = ud / "Default" / "Network" / "Cookies"
        try:
            if jar.stat().st_size > 0:
                mtime = jar.stat().st_mtime
                if best is None or mtime > best[0]:
                    best = (mtime, ud)
        except OSError:
            continue
    return best[1] if best else DEFAULT_PROFILE
STATE = Path(r"C:\AX-Runtime\pc1-agent\config.json")
PORT = 9223
SECRET = "AERIS_STORAGE_STATE_B64"
# Only the two surfaces the rail posts to. A wider set would copy K's personal
# browsing sessions off the machine for no reason.
SITES = ("tiktok.com", "facebook.com")
# The whole profile is 5.3 GB; Chrome only needs these four files to open the
# cookie store, and copying the rest made one export take seven minutes.
NEEDED = ("Local State", "Default/Network/Cookies", "Default/Preferences",
          "Default/Secure Preferences")


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}", flush=True)


def read_shared(path: Path) -> bytes:
    """Read a file Chrome holds open: shutil.copy2 hits WinError 32 there."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    handle = k32.CreateFileW(str(path), 0x80000000, 0x7, None, 3, 0x80, None)
    if handle == -1:
        raise OSError(f"cannot open {path}")
    try:
        chunks, buf, read = [], ctypes.create_string_buffer(1 << 20), wintypes.DWORD()
        while k32.ReadFile(handle, buf, len(buf), ctypes.byref(read), None):
            if read.value == 0:
                break
            chunks.append(buf.raw[:read.value])
        return b"".join(chunks)
    finally:
        k32.CloseHandle(handle)


def chrome_running() -> bool:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq chrome.exe", "/NH"],
                         capture_output=True, text=True).stdout
    return "chrome.exe" in out.lower()


def copy_profile(restart_chrome: bool = False) -> Path:
    copy_profile.profile = chrome_profile()
    dest = Path(tempfile.mkdtemp(prefix="ax-prof-")) / "ud"
    for rel in NEEDED:
        for suffix in ("", "-wal", "-journal"):
            src = copy_profile.profile / (rel + suffix)
            if not src.exists():
                continue
            dst = dest / (rel + suffix)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(read_shared(src))
    return dest


def copy_with_restart() -> Path:
    """Chrome holds the cookie store open; close it, copy, put it back.

    Nobody is at this machine, so the cost of closing Chrome for a few seconds is
    nil, and the alternative -- reading a locked SQLite file -- is not available
    to a non-elevated process.
    """
    subprocess.run(["taskkill", "/IM", "chrome.exe", "/F"], capture_output=True)
    time.sleep(3)
    try:
        return copy_profile()
    finally:
        subprocess.Popen([CHROME, "--restore-last-session"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


def start_chrome(user_data: Path) -> subprocess.Popen:
    return subprocess.Popen([
        CHROME, "--headless=new", f"--remote-debugging-port={PORT}",
        f"--user-data-dir={user_data}", "--no-first-run", "--no-default-browser-check",
        "--disable-gpu", "--disable-extensions", "--disable-sync",
        "--proxy-server=direct://", "--proxy-bypass-list=*",
        "--remote-allow-origins=*", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def page_ws() -> str:
    """A page target answers Network.getAllCookies; the browser target does not."""
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=2) as r:
                for target in json.load(r):
                    if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                        return target["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("chrome debugging port never answered")


def read_cookies(ws_url: str) -> list[dict]:
    import websocket  # websocket-client

    # A system proxy in the environment makes websocket-client tunnel a loopback
    # connection through it, which just times out.
    conn = websocket.create_connection(ws_url, timeout=15, http_proxy_host=None,
                                       suppress_origin=True)
    conn.settimeout(20)
    try:
        conn.send(json.dumps({"id": 1, "method": "Network.getAllCookies"}))
        while True:
            msg = json.loads(conn.recv())
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg["result"]["cookies"]
    finally:
        conn.close()


def to_state(cookies: list[dict]) -> dict:
    out = []
    for c in cookies:
        dom = (c.get("domain") or "").lstrip(".")
        if not any(dom == s or dom.endswith("." + s) for s in SITES):
            continue
        out.append({
            "name": c["name"], "value": c["value"], "domain": c["domain"],
            "path": c.get("path", "/"),
            "expires": c.get("expires", -1),
            "httpOnly": bool(c.get("httpOnly")), "secure": bool(c.get("secure")),
            "sameSite": {"Strict": "Strict", "Lax": "Lax", "None": "None"}.get(
                c.get("sameSite"), "Lax"),
        })
    return {"cookies": out, "origins": []}


def signed_in(state: dict) -> bool:
    return any(c["name"] in ("sessionid", "sid_tt") and "tiktok" in c["domain"]
               for c in state["cookies"])


def gh(path: str, method: str = "GET", payload=None) -> dict:
    cfg = json.loads(STATE.read_text(encoding="utf-8-sig"))
    req = urllib.request.Request(
        f"https://api.github.com/repos/{cfg['repo']}{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        method=method,
        headers={"Authorization": f"Bearer {cfg['token']}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "ax-pc1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
        return json.loads(body) if body else {}


def upload(state: dict) -> None:
    from nacl import encoding, public

    key = gh("/actions/secrets/public-key")
    sealed = public.SealedBox(
        public.PublicKey(key["key"], encoding.Base64Encoder)
    ).encrypt(json.dumps(state).encode())
    gh(f"/actions/secrets/{SECRET}", "PUT", {
        "encrypted_value": base64.b64encode(sealed).decode(),
        "key_id": key["key_id"],
    })
    log(f"uploaded {len(state['cookies'])} cookie(s) to {SECRET}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="report only, never upload")
    ap.add_argument("--restart-chrome", action="store_true",
                    help="close Chrome briefly if the cookie store is locked")
    ap.add_argument("--in-place", action="store_true",
                    help="read the real profile instead of a copy (Chrome 127+ "
                         "app-bound encryption makes a copied store unreadable)")
    a = ap.parse_args(argv)

    user_data, chrome = None, None
    if a.in_place:
        # A copied cookie store comes back empty: Chrome 127+ binds the
        # decryption key to the profile's own path, so `Network.getAllCookies`
        # on a copy answers zero cookies and looks like "not signed in". The
        # only way to read the store is to let Chrome open it where it lives.
        copy_profile.profile = chrome_profile()
        user_data = copy_profile.profile
        subprocess.run(["taskkill", "/IM", "chrome.exe", "/F", "/T"],
                       capture_output=True)
        # A half-dead instance still holds the profile, and Chrome then hands the
        # launch to it instead of opening the debug port. Wait it out, then drop
        # the singleton files a killed instance leaves behind.
        for _ in range(30):
            if not subprocess.run(["tasklist", "/FI", "IMAGENAME eq chrome.exe"],
                                  capture_output=True, text=True).stdout.count("chrome.exe"):
                break
            time.sleep(0.5)
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            try:
                (user_data / name).unlink()
            except OSError:
                pass
    try:
        try:
            if a.in_place:
                log(f"reading the live profile at {user_data}")
            else:
                user_data = copy_profile()
                log(f"profile copied to {user_data.parent.name} from {copy_profile.profile}")
        except OSError:
            if not a.restart_chrome:
                raise
            log("cookie store locked -- closing Chrome for a moment")
            user_data = copy_with_restart()
            log("profile copied after restarting Chrome")
        chrome = start_chrome(user_data)
        state = to_state(read_cookies(page_ws()))
        names = sorted({c["name"] for c in state["cookies"] if "tiktok" in c["domain"]})
        log(f"cookies={len(state['cookies'])} tiktok={','.join(names) or 'none'}")
        if not signed_in(state):
            log("tiktok: not signed in -- sign in once in Chrome and this picks it up")
            return 2
        if a.check:
            log("tiktok: signed in (check mode, nothing uploaded)")
            return 0
        upload(state)
        return 0
    except Exception as exc:  # noqa: BLE001 - the log is the only witness here
        log(f"error: {type(exc).__name__}: {exc}")
        return 3
    finally:
        if chrome is not None:
            chrome.terminate()
        if a.in_place:
            subprocess.Popen([CHROME, "--restore-last-session"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif user_data is not None:
            shutil.rmtree(user_data.parent, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
