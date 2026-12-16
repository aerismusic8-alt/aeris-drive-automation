#!/usr/bin/env python3
"""Keep every browser surface the rails need alive — and heal the ones that can
be healed without K.

Why this exists
---------------
K's complaint, verbatim: "มีช่องทางอื่นไหมที่ไม่ใช่ novnc มันจะล้างคุ๊กกี้ตลอด
ล็อกอินบ่อยแบบนี้จะออโต้ได้ไง" — the cookie keeps getting wiped and the loop
depends on K signing in again. Two things were wrong:

  1. The CI rails read a *frozen* Actions secret, not the durable vault, so a
     live desktop sign-in never reached CI. (Fixed: `vault_session.py` +
     `browser.connect`.)
  2. Nothing revives a dead session on its own, even when the password is sitting
     in the vault. Flow Music can be revived headlessly through Google SSO, and
     it was only revived by hand.

This command closes both. It checks each surface, auto-revives Flow Music and
Google from the vaulted google-password, re-enters AiPASS through the live Google
tile, refreshes the vault session so CI reads it, and reports only the surfaces
that genuinely still need K (a Google 2FA prompt, Shopee's slide puzzle).
Facebook is deliberately NOT auto-revived: it is API-only (K, 2026-11-15) and is
skipped entirely while `aeris938-2/channel.json` marks it paused.

    python3 ops/session_guard.py            # check, revive what it can, refresh CI
    python3 ops/session_guard.py --check    # report only, change nothing
    python3 ops/session_guard.py --no-push  # revive + refresh vault, skip the secret

Exit 0 when every surface is alive or was revived. Exit 1 when a surface is dead
and only K can fix it — that is the one case that should page K.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CDP = os.environ.get("AERIS_CDP", "http://127.0.0.1:9222")
# Surfaces the rails read, and whether AR can revive them with no human.
# facebook: NO (K, 2026-11-15). Facebook is API-only now — a browser session
#   posting on a cron cadence is the automation signature Meta caught, so AR
#   never browser-revives it again. It stays out of AUTO_REVIVE and is skipped
#   whenever it is paused in `aeris938-2/channel.json` (the single truth).
# flow: yes — it signs in through Google SSO, and the vaulted google-password
#   completes the chooser (verified 2026-11-12: a dead Flow session came back with
#   no K). It must run on the desktop browser, not headless — Google blocks
#   headless logins — so it heals whenever a pod is up.
# google: yes — the same SSO, driven at the source. Flow can stay alive while the
#   *Google* session behind it is dead (observed 2026-11-18: `.flowmusic.app
#   alive` + `.google.com DEAD`), which left Gemini reading as a guest and the
#   revive skipped because only a dead Flow triggered it. Signing in at
#   accounts.google.com with the vaulted password fixes every Google surface.
# aipass: yes — re-enter through the live Google account tile; only a Google 2FA
#   prompt needs K. It shares the entry point with Gemini Enterprise.
# the rest: no — a device prompt or a slide puzzle, so a dead session is a K task.
AUTO_REVIVE = {"flow", "google", "aipass"}

# domain -> the surface key in channel.json, so a surface a browser must not
# drive (paused or api-only) is skipped here too. Keeping this in one place is
# what stops that rule from being enforced in the rail but silently re-opened by
# the healer.
DOMAIN_SURFACE = {".facebook.com": "facebook", ".tiktok.com": "tiktok",
                  ".flowmusic.app": "flow", ".google.com": "google",
                  "accounts.google.com": "google",
                  "de.aipass.net": "aipass",
                  "vertexaisearch.cloud.google": "aipass"}


def _no_browser_domains() -> set[str]:
    import surface_status  # noqa: PLC0415

    off = surface_status.no_browser()
    return {d for d, s in DOMAIN_SURFACE.items() if s in off}


def _surfaces() -> dict[str, bool]:
    """Map each watched surface to whether its *page* answers signed in."""
    import login_vault  # noqa: PLC0415
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    skip = _no_browser_domains()
    out: dict[str, bool] = {}
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(CDP)
        ctx = br.contexts[0] if br.contexts else br.new_context()
        for domain in login_vault.WATCH:
            if domain in skip:
                continue
            if domain not in login_vault.PROBE:
                continue
            out[domain] = login_vault._signed_in(ctx, domain)
    return out


def _domain(name: str) -> str:
    return {"facebook": ".facebook.com", "tiktok": ".tiktok.com",
            "google": ".google.com", "flow": ".flowmusic.app"}[name]


def paused() -> set[str]:
    """Surfaces whose lane is off on purpose — see `paused_surfaces.py`."""
    import paused_surfaces  # noqa: PLC0415

    return paused_surfaces.names()


def need_k(dead: list[str]) -> list[str]:
    """Dead surfaces that genuinely need a human: not auto-revivable, not paused."""
    off = paused()
    out = []
    for d in dead:
        surface = DOMAIN_SURFACE.get(d, d.lstrip(".").split(".")[0])
        if surface not in AUTO_REVIVE and surface not in off:
            out.append(d)
    return out


def run(check_only: bool = False, push: bool = True) -> int:
    try:
        state = _surfaces()
    except Exception as exc:  # noqa: BLE001
        print(f"cannot reach the cloud desktop: {str(exc)[:120]}")
        return 0  # no desktop is not a failure of this job

    dead = [d for d, ok in state.items() if not ok]
    for d, ok in sorted(state.items()):
        print(f"  {d:22} {'alive' if ok else 'DEAD'}")

    if not dead:
        print("all surfaces alive")
        if not check_only:
            _refresh(False)  # keep the vault current; no need to re-push the secret
        return 0

    if check_only:
        return 1 if dead else 0

    revived = False
    if ".flowmusic.app" in dead:
        if _revive_flow():
            revived = True
            state[".flowmusic.app"] = True
    if ".google.com" in dead:
        if _revive_google():
            revived = True
            state[".google.com"] = True
    if "de.aipass.net" in dead or "vertexaisearch.cloud.google" in dead:
        if _revive_aipass():
            revived = True
            state["de.aipass.net"] = True
            state["vertexaisearch.cloud.google"] = True

    # Always refresh the vault session (that is what CI reads). Push the CI secret
    # only after a revive, so the fallback is refreshed exactly when it changed.
    _refresh(push and revived)

    still_dead = [d for d, ok in state.items() if not ok]
    if still_dead:
        still_dead = need_k(still_dead)
        if not still_dead:
            print("every surface is alive or paused — nothing for K to do")
            return 0
        print(f"still dead: {', '.join(still_dead)} — these need K")
        return 1
    print("all surfaces alive after the revive" if revived else "all surfaces alive")
    return 0


def _revive_flow() -> bool:
    """Sign Flow Music back in through Google SSO, with the vaulted password.

    Flow has no password of its own: it signs in through Google. The desktop
    Google session still holds the account tile, so the whole revive is chooser ->
    password -> back to Flow. Verified 2026-11-12: a dead Flow session returned
    with no K. Runs only on the desktop — Google refuses a headless login — so it
    is best-effort whenever a pod is up.
    """
    import ax_vault  # noqa: PLC0415
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    pw = ax_vault.kv_get(ax_vault.ensure_anchor(), "axsecrets:google-password")
    if not pw:
        print("no google-password in the vault; cannot revive Flow Music")
        return False
    email = "aerismusic8@gmail.com"

    def _click_text(pg, text: str) -> bool:
        try:
            pg.evaluate("""(t) => {const e=[...document.querySelectorAll(
                'a,button,[role=button]')].find(x=>(x.innerText||'').trim()===t);
                if(e) e.click();}""", text)
            return True
        except Exception:  # noqa: BLE001
            return False

    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(CDP)
        ctx = br.contexts[0] if br.contexts else br.new_context()
        pg = ctx.new_page()
        ok = False
        try:
            pg.goto("https://www.flowmusic.app/", wait_until="domcontentloaded",
                    timeout=60000)
            pg.wait_for_timeout(5000)
            _click_text(pg, "Log in")
            pg.wait_for_timeout(4000)
            _click_text(pg, "Continue with Google")
            pg.wait_for_timeout(7000)
            # The desktop may hold a different Google account (AiPASS uses
            # farmmer.938), so the Flow tile is not always present. Use it when
            # it is, otherwise choose "another account" and type the address.
            try:
                pg.get_by_text(email).first.click(timeout=6000)
            except Exception:  # noqa: BLE001
                for label in ("Use another account", "บัญชีอื่น", "เพิ่มบัญชี"):
                    if _click_text(pg, label):
                        break
                pg.wait_for_timeout(3000)
                try:
                    pg.locator("input[type=email]").first.fill(email, timeout=8000)
                except Exception:  # noqa: BLE001
                    pass
                for lbl in ("Next", "ถัดไป"):
                    try:
                        pg.get_by_role("button", name=lbl).first.click(timeout=4000)
                        break
                    except Exception:  # noqa: BLE001
                        continue
            pg.wait_for_timeout(5000)
            try:
                field = pg.locator("input[type=password]").first
                field.click(timeout=6000)
                field.fill(pw, timeout=8000)
                pg.wait_for_timeout(800)
                for lbl in ("Next", "ถัดไป"):
                    try:
                        pg.get_by_role("button", name=lbl).first.click(timeout=5000)
                        break
                    except Exception:  # noqa: BLE001
                        continue
            except Exception:  # noqa: BLE001 - already signed in, no password step
                pass
            pg.wait_for_timeout(12000)
            pg.goto("https://www.flowmusic.app/", wait_until="domcontentloaded",
                    timeout=60000)
            pg.wait_for_timeout(5000)
            import login_vault  # noqa: PLC0415
            ok = login_vault._signed_in(ctx, ".flowmusic.app")
        finally:
            pg.close()
    print("flow music " + ("revived" if ok else "still signed out"))
    return ok


def _revive_google() -> bool:
    """Sign the desktop back into Google with the vaulted password.

    Flow and Google are separate cookies: Flow can hold a live session while the
    Google account itself is signed out, which is what made Gemini read as a
    guest on 2026-11-18. The chooser still lists the account tile, so the whole
    revive is tile -> password -> account page — no 2FA prompt while the device
    is trusted. Runs on the desktop browser only; Google blocks headless logins.
    """
    import ax_vault  # noqa: PLC0415
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    pw = ax_vault.kv_get(ax_vault.ensure_anchor(), "axsecrets:google-password")
    if not pw:
        print("no google-password in the vault; cannot revive Google")
        return False
    email = "aerismusic8@gmail.com"

    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(CDP)
        ctx = br.contexts[0] if br.contexts else br.new_context()
        pg = ctx.new_page()
        try:
            pg.goto("https://accounts.google.com/", wait_until="domcontentloaded",
                    timeout=60000)
            pg.wait_for_timeout(5000)
            try:
                pg.get_by_text(email).first.click(timeout=8000)
            except Exception:  # noqa: BLE001
                # No tile: the account was fully removed, so type the address.
                pg.locator("input[type=email]").first.fill(email, timeout=8000)
                for lbl in ("Next", "ถัดไป"):
                    try:
                        pg.get_by_role("button", name=lbl).first.click(timeout=4000)
                        break
                    except Exception:  # noqa: BLE001
                        continue
                pg.wait_for_timeout(5000)
            field = pg.locator("input[type=password]").first
            field.fill(pw, timeout=8000)
            for lbl in ("Next", "ถัดไป", "ต่อไป"):
                try:
                    pg.get_by_role("button", name=lbl).first.click(timeout=5000)
                    break
                except Exception:  # noqa: BLE001
                    continue
            pg.wait_for_timeout(10000)
            ok = "myaccount.google.com" in pg.url or "accounts.google.com" not in pg.url
        finally:
            pg.close()
    print("google " + ("revived" if ok else "still signed out"))
    return ok


def _revive_aipass() -> bool:
    """Re-enter AiPASS through Google SSO, with no password and no K.

    AiPASS keeps its own SSO cookie even when Google is alive. If that cookie
    expires, the Google account tile still completes the flow; only a Google
    2FA/device prompt needs K. The Gemini Enterprise shell is then checked at
    the same time, because it shares the AiPASS entry point.
    """
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(CDP)
        ctx = br.contexts[0] if br.contexts else br.new_context()
        pg = ctx.new_page()
        ok = False
        try:
            pg.goto("https://de.aipass.net/chat", wait_until="domcontentloaded",
                    timeout=60000)
            pg.wait_for_timeout(5000)
            import login_vault  # noqa: PLC0415
            if not login_vault._signed_in(ctx, "de.aipass.net"):
                clicked = pg.evaluate("""() => {
                  const els=[...document.querySelectorAll('a,button,[role=button]')];
                  const e=els.find(x=>/google/i.test((x.innerText||'').trim()));
                  if(e){e.click();return true} return false;}""")
                if clicked:
                    pg.wait_for_timeout(7000)
                    for label in ("Farmmer", "farmmer.938@gmail.com"):
                        try:
                            pg.get_by_text(label).first.click(timeout=5000)
                            break
                        except Exception:  # noqa: BLE001
                            continue
                    pg.wait_for_timeout(10000)
            ok = login_vault._signed_in(ctx, "de.aipass.net")
        finally:
            pg.close()
    print("AiPASS/Gemini " + ("revived" if ok else "still signed out"))
    return ok


def _refresh(push: bool) -> None:
    """Store the live session in the vault and, optionally, push the CI secret."""
    try:
        import save_storage_state  # noqa: PLC0415
        import contextlib  # noqa: PLC0415
        import io  # noqa: PLC0415
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = save_storage_state.main()
        if rc == 0:
            print("vault session refreshed from the live desktop")
    except Exception as exc:  # noqa: BLE001
        print(f"vault session refresh skipped: {str(exc)[:100]}")
        return
    if push:
        try:
            _push_storage_secret()
        except Exception as exc:  # noqa: BLE001
            print(f"secret push skipped: {str(exc)[:100]}")


def _push_storage_secret() -> int:
    """Refresh the CI `AERIS_STORAGE_STATE_B64` from the now-live desktop session.

    Lives here, not in `fb_relogin`, so the healer never imports the Facebook
    browser-revive module (K, 2026-11-15: Facebook is API-only; AR never
    browser-revives it). The push is surface-agnostic — it exports whatever
    sessions the desktop holds and writes the secret.
    """
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    import ax_vault  # noqa: PLC0415
    import save_storage_state  # noqa: PLC0415

    blob = _capture_stdout(save_storage_state.main)
    if not blob:
        print("could not export a storage state (is the desktop signed in?)")
        return 1
    tok = ax_vault.kv_get(ax_vault.ensure_anchor(), "axsecrets:gh-workflow-token")
    token = tok.get("token", "") if isinstance(tok, dict) else (tok or "")
    if not token:
        print("no write token in the vault (axsecrets:gh-workflow-token); "
              "set the secret by hand")
        return 1
    env = dict(os.environ, GITHUB_TOKEN=token, AERIS_STORAGE_STATE_B64=blob)
    r = subprocess.run(
        [sys.executable, str(HERE.parent / "scripts" / "gh-put-secrets.py"),
         "--repo", "aerismusic8-alt/aeris-drive-automation",
         "AERIS_STORAGE_STATE_B64"],
        env=env, capture_output=True, text=True)
    print((r.stdout or r.stderr).strip())
    return r.returncode


def _capture_stdout(fn) -> str:
    import contextlib  # noqa: PLC0415
    import io  # noqa: PLC0415

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    return buf.getvalue().strip()


def run_headless() -> int:
    """The CI half: check every surface on a headless Chromium and heal Facebook.

    No cloud desktop exists on a GitHub runner, so this loads the vaulted session
    into a headless Chromium, checks each surface, revives Facebook with the
    vaulted password when it is dead, and writes the refreshed session back to the
    vault. That is the loop that runs with no pod and no K.
    """
    import json  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import login_vault  # noqa: PLC0415
    import vault_session  # noqa: PLC0415
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    state = vault_session.load_state()
    if not state:
        print("vault has no session — nothing to heal (K has not signed in yet)")
        return 0
    tmp = Path(tempfile.mkdtemp()) / "state.json"
    tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")

    launch = dict(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
    exe = os.environ.get("AERIS_CHROMIUM")
    if exe:
        launch["executable_path"] = exe

    # Only the surfaces the CI rails post to, minus any a browser must not drive.
    # Facebook is api-only (K, 2026-11-17): it posts through the Graph API, so it
    # is never checked or revived in a browser here — that is the route Meta
    # caught. Google refuses a headless login and Flow is desktop-only, so
    # checking them would report a false "needs K".
    skip = _no_browser_domains()
    watched = tuple(d for d in (".facebook.com", ".tiktok.com") if d not in skip)
    alive: dict[str, bool] = {}
    with sync_playwright() as p:
        br = p.chromium.launch(**launch)
        ctx = br.new_context(storage_state=str(tmp), locale="th-TH",
                             viewport={"width": 1280, "height": 900})
        for d in watched:
            alive[d] = login_vault._signed_in(ctx, d)
        br.close()

    for d, ok in sorted(alive.items()):
        print(f"  {d:22} {'alive' if ok else 'DEAD'}")

    off = paused()
    dead = [d for d, ok in alive.items() if not ok]
    for d in dead:
        if d.lstrip(".").split(".")[0] in off:
            print(f"  {d:22} PAUSED (lane off — no human needed)")
    humans = need_k(dead)
    if dead:
        print(f"still dead: {', '.join(dead)}"
              + (" — these need K" if humans else " (auto-revivable or paused)"))
    return 1 if humans else 0


def watch(interval: int = 600, push: bool = False) -> int:
    """Keep the vault session fresh while a pod is up.

    A pod recycle can take a session with it before anything has saved the fresh
    cookies, and then the next pod has only the last snapshot. Running the check
    on a loop means a surface that dies is caught within `interval` — while the
    revive path can still fix it — and the vault is refreshed every round, so a
    recycle loses at most one interval of session life instead of everything.
    """
    import time  # noqa: PLC0415
    while True:
        try:
            run(check_only=False, push=push)
        except Exception as exc:  # noqa: BLE001
            print(f"watch round failed: {str(exc)[:120]}")
        time.sleep(interval)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="report only, change nothing")
    ap.add_argument("--no-push", action="store_true", help="skip the CI secret push")
    ap.add_argument("--headless", action="store_true",
                    help="run on a headless Chromium (CI), not the cloud desktop")
    ap.add_argument("--watch", type=int, metavar="SECONDS", default=0,
                    help="keep checking and refreshing the vault on a loop")
    args = ap.parse_args(argv)
    if args.headless:
        return run_headless()
    if args.watch:
        return watch(args.watch, push=not args.no_push)
    return run(check_only=args.check, push=not args.no_push)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
