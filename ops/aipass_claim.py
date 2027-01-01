#!/usr/bin/env python3
"""Claim the AiPASS 3.0 "Developer Route" API Key the moment it opens.

Read-only until --apply. It ensures a browser (restoring the vaulted session
cookies), checks whether the AiPASS account is signed in, opens the API page,
and — only when a real claim control (not the site login link) is present and
enabled — clicks it. Safe to re-run: with no open control it changes nothing.

    python3 ops/aipass_claim.py              # detect only (dry)
    python3 ops/aipass_claim.py --apply      # click the claim control if present
    python3 ops/aipass_claim.py --json       # machine-readable result

Exit 0 when it claimed or simply reports the current gate (OPEN / NOT_OPEN /
NEEDS_LOGIN); exit 2 when the browser is unusable.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CDP = os.environ.get("AERIS_CDP", "http://127.0.0.1:9222")
PROFILE = Path(os.environ.get("AERIS_STATE_DIR",
                              "/workspace/ax-tools/aeris938-state")) / "profile"
API_PAGE = "https://aipass.go.th/api-key"
APP = "https://de.aipass.net/chat"
LMS = "https://de.aipass.net/actions/lms-redirect?entrypoint=sidebar_menu"
SHOTS = Path("docs")
# A real claim control names the API/entitlement — the login link never does.
CLAIM_WORDS = ("api", "สิทธิ์", "developer route", "เริ่มเรียน", "รับสิทธิ์")
HELP_WORDS = ("วิธี", "คู่มือ", "อ่าน", "รายละเอียด", "เพิ่มเติม", "faq",
              "learn more", "download")
WALL_MARKERS = ("เข้าสู่ระบบหรือสมัครสมาชิก", "การยืนยันตัวตนล้มเหลว")
AIPASS_ACCOUNT = os.environ.get("AIPASS_ACCOUNT", "farmmer.938@gmail.com")


def _launch():
    PROFILE.mkdir(parents=True, exist_ok=True)
    display = os.environ.get("DISPLAY", ":99")
    env = dict(os.environ, DISPLAY=display)
    sock = Path(f"/tmp/.X11-unix/X{display.lstrip(':')}")
    headful = True
    if not sock.exists():
        if shutil.which("Xvfb"):
            subprocess.Popen(["Xvfb", display, "-screen", "0", "1600x900x24"],
                             stdout=open("/tmp/xvfb-claim.log", "ab"),
                             stderr=subprocess.STDOUT)
            for _ in range(15):
                time.sleep(0.4)
                if sock.exists():
                    break
        else:
            headful = False  # Google blocks headless sign-in; detection still works
    args = ["chromium", "--remote-debugging-port=9222",
            "--remote-allow-origins=*", f"--user-data-dir={PROFILE}",
            "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
            "--no-first-run", "--no-default-browser-check",
            "--window-size=1400,900", "about:blank"]
    if not headful:
        args.insert(1, "--headless=new")
    subprocess.Popen(args, env=env, stdout=open("/tmp/chromium-claim.log", "ab"),
                     stderr=subprocess.STDOUT)
    for _ in range(20):
        time.sleep(0.6)
        try:
            urllib.request.urlopen(CDP + "/json/version", timeout=2)
            return True
        except Exception:
            continue
    return False


def _restore():
    if not os.environ.get("OPENHANDS_API_KEY"):
        return "skipped (no OPENHANDS_API_KEY)"
    r = subprocess.run([sys.executable, "ops/login_vault.py", "restore"],
                       capture_output=True, text=True, timeout=300)
    hit = [l.strip() for l in r.stdout.splitlines() if "aipass" in l.lower()]
    return hit[0] if hit else (r.stdout.strip().splitlines() or [""])[-1]


def _vault_pw():
    try:
        import ax_vault
        return ax_vault.kv_get(ax_vault.ensure_anchor(), "axsecrets:google-password")
    except Exception:
        return None


def _sign_in(pg):
    """Revive Google from the vault, then SSO into AiPASS as the passport account.

    Headful only — Google blocks headless logins. Returns True when the LMS
    accepts the session.
    """
    try:
        import session_guard
        session_guard._revive_google()
    except Exception:
        pass
    pw = _vault_pw()
    pg.goto(LMS, wait_until="domcontentloaded", timeout=60000)
    pg.wait_for_timeout(2500)
    for txt in ("ดำเนินการต่อด้วย Google", "Continue with Google"):
        try:
            pg.get_by_text(txt, exact=False).first.click(timeout=6000)
            break
        except Exception:
            continue
    pg.wait_for_timeout(5000)
    try:
        pg.get_by_text(AIPASS_ACCOUNT, exact=False).first.click(timeout=6000)
    except Exception:
        pass
    pg.wait_for_timeout(5000)
    try:
        if pw and pg.locator("input[type=password]").count():
            pg.locator("input[type=password]").first.fill(pw, timeout=6000)
            for lbl in ("ถัดไป", "Next"):
                try:
                    pg.get_by_role("button", name=lbl).first.click(timeout=4000)
                    break
                except Exception:
                    continue
    except Exception:
        pass
    pg.wait_for_timeout(6000)
    for lbl in ("ดำเนินการต่อ", "Continue", "ยอมรับ", "Allow", "อนุญาต"):
        try:
            pg.get_by_role("button", name=lbl).first.click(timeout=2500)
            break
        except Exception:
            continue
    pg.wait_for_timeout(4000)
    return "/sign-in" not in pg.url


def _wall(pg, body):
    return "/sign-in" in pg.url or any(m in body for m in WALL_MARKERS)


def _claim_controls(pg):
    """Visible, enabled controls that are a claim action, not the login link."""
    out = []
    for h in pg.query_selector_all("button, a, [role=button]"):
        try:
            if not h.is_visible() or not h.is_enabled():
                continue
            t = (h.inner_text() or "").strip().replace("\n", " ")
            low = t.lower()
            href = (h.get_attribute("href") or "")
            if not t or len(t) > 60 or "เข้าสู่ระบบ" in t:
                continue
            if any(hw in t for hw in HELP_WORDS):
                continue
            if "/sign-in" in href or href.rstrip("/").endswith("/api-key"):
                continue
            if any(w in low for w in CLAIM_WORDS) and not re.fullmatch(
                    r"[\d\s./ก-ฮ]+", t):
                out.append((t, h))
        except Exception:
            continue
    return out


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="click the claim control")
    ap.add_argument("--revive", action="store_true",
                    help="sign Google+AiPASS back in from the vault if logged out")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args(argv)

    from playwright.sync_api import sync_playwright

    result = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "logged_in": None, "state": "UNKNOWN", "control": None,
              "clicked": False, "lms": None, "shot": None}

    with sync_playwright() as p:
        try:
            b = p.chromium.connect_over_cdp(CDP)
        except Exception:
            if not _launch():
                print(json.dumps(result) if a.json else "NO_BROWSER")
                return 2
            b = p.chromium.connect_over_cdp(CDP)

        restore_txt = _restore()
        result["restore"] = restore_txt
        aipass_ok = "de.aipass.net" in restore_txt and (
            "SIGNED IN" in restore_txt or "already live" in restore_txt)
        ctx = b.contexts[0]
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()

        pg.goto(APP, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_timeout(2500)
        result["logged_in"] = bool(aipass_ok and not _wall(pg, pg.inner_text("body")))
        if not result["logged_in"] and a.revive:
            result["revive"] = _sign_in(pg)
            if result["revive"]:
                pg.goto(APP, wait_until="domcontentloaded", timeout=60000)
                pg.wait_for_timeout(2500)
                result["logged_in"] = not _wall(pg, pg.inner_text("body"))

        pg.goto(API_PAGE, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_timeout(4000)
        cands = _claim_controls(pg)

        if cands:
            text, handle = cands[0]
            result["control"] = text
            if not result["logged_in"]:
                result["state"] = "NEEDS_LOGIN"   # control exists but we must sign in
            else:
                result["state"] = "OPEN"
                if a.apply:
                    try:
                        handle.click(timeout=8000)
                        pg.wait_for_timeout(4000)
                        result["clicked"] = True
                    except Exception as exc:  # noqa: BLE001
                        result["click_error"] = str(exc)[:160]
        elif not result["logged_in"]:
            result["state"] = "NEEDS_LOGIN"
        else:
            result["state"] = "NOT_OPEN"

        SHOTS.mkdir(exist_ok=True)
        shot = SHOTS / f"aipass-claim-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.png"
        try:
            pg.screenshot(path=str(shot), full_page=True)
            result["shot"] = str(shot)
        except Exception:
            pass

        try:
            pg.goto(LMS, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(2500)
            result["lms"] = ("SIGNIN_WALL" if _wall(pg, pg.inner_text("body"))
                             else "OK:" + pg.url)
        except Exception as exc:  # noqa: BLE001
            result["lms"] = "ERR:" + str(exc)[:80]

    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"state={result['state']} logged_in={result['logged_in']} "
              f"control={result['control']!r} clicked={result['clicked']} "
              f"lms={result['lms']}")
        print(f"restore: {result.get('restore')}")
        print(f"shot: {result['shot']}")
    return 0 if result["state"] in ("OPEN", "NOT_OPEN", "NEEDS_LOGIN") else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
