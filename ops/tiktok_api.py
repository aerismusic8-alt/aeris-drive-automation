#!/usr/bin/env python3
"""Post a Short to TikTok through the official Content Posting API.

The advisor panel (2026-11-07, 6 channels / 4 vendors) ranked the Meta Graph API
first for durability and was *unanimous that TikTok has no fully unattended
route*: the Content Posting API still needs the app to pass TikTok's audit, and
an unaudited client can only publish as `SELF_ONLY` (private). So this module is
the honest best-effort — it removes the browser *cookie* failure, but it cannot
remove TikTok's audit gate, and it says so instead of pretending otherwise.

The browser poster stays the default until both a token is present *and* the
creator account reports a public privacy level, so a token that can only post
privately never silently replaces working public posts with invisible ones.

Token resolution:
  env  TT_CLIENT_KEY / TT_CLIENT_SECRET / TT_REFRESH_TOKEN   (Actions secrets)
  else vault axsecrets:tiktok-*                              (desktop path)

Endpoints (v2):
  refresh  POST https://open.tiktokapis.com/v2/oauth/token/
  query    POST https://open.tiktokapis.com/v2/post/publish/creator_info/query/
  init     POST https://open.tiktokapis.com/v2/post/publish/video/init/
  status   POST https://open.tiktokapis.com/v2/post/publish/status/fetch/
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://open.tiktokapis.com/v2"
OAUTH = f"{API}/oauth/token/"
TIMEOUT = 180
DEFAULT_REDIRECT = (
    "https://aerismusic8-alt.github.io/site-aeris-music/tiktok-callback.html")
CHUNK = 10 * 1024 * 1024  # TikTok requires 5–64 MB chunks; 10 MB is safe.


def _vault() -> object | None:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import ax_vault  # noqa: PLC0415

        return ax_vault
    except Exception:
        return None


def _get(key: str) -> str:
    v = _vault()
    if v is None:
        return ""
    try:
        return (v.kv_get(v.ensure_anchor(), key) or "").strip()
    except BaseException:  # noqa: BLE001 — CI has no vault; ensure_anchor exits
        return ""


def _put(key: str, value: str) -> bool:
    v = _vault()
    if v is None:
        return False
    try:
        v.kv_put(v.ensure_anchor(), key, value)
        return True
    except BaseException:  # noqa: BLE001
        return False


# The sandbox app (not yet reviewed) keeps its credentials in their own
# namespace so an unreviewed token can never be mistaken for the live app's.
PROFILE = (os.environ.get("TT_PROFILE") or "prod").strip().lower() or "prod"


def _vk(name: str) -> str:
    """Vault key for the active app profile."""
    return f"axsecrets:tiktok-{'sandbox-' if PROFILE == 'sandbox' else ''}{name}"


STATE_FILE = Path(os.environ.get("TT_STATE_FILE", "/workspace/ax-tools/ar-identity/"
                                f"tiktok{'-sandbox' if PROFILE == 'sandbox' else ''}.json"))


def _state() -> dict:
    """Tokens captured on this machine, for pods where the vault is unreachable."""
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(**kv: str) -> None:
    d = _state()
    d.update({k: v for k, v in kv.items() if v})
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    STATE_FILE.chmod(0o600)


def _env(name: str, vault_key: str, *state_keys: str) -> str:
    if os.environ.get(name):
        return os.environ[name].strip()
    v = _get(vault_key)
    if v:
        return v
    d = _state()
    for k in state_keys or (vault_key.rsplit(":", 1)[-1].replace("-", "_"),):
        if d.get(k):
            return str(d[k]).strip()
    return ""


def client_key() -> str:
    return _env("TT_CLIENT_KEY", _vk("client-key"), "client_key")


def client_secret() -> str:
    return _env("TT_CLIENT_SECRET", _vk("client-secret"), "client_secret")


def refresh_token() -> str:
    return _env("TT_REFRESH_TOKEN", _vk("refresh-token"), "refresh_token")


def open_id() -> str:
    return _env("TT_OPEN_ID", _vk("open-id"), "open_id")


def access_token() -> str:
    return (os.environ.get("TT_ACCESS_TOKEN") or "").strip() or _get(
        _vk("access-token")) or str(_state().get("access_token") or "")


def available() -> bool:
    return bool(client_key() and client_secret() and refresh_token())


def _vault_reachable() -> bool:
    v = _vault()
    if v is None:
        return False
    try:
        v.ensure_anchor()
        return True
    except BaseException:  # noqa: BLE001 — CI has no vault; ensure_anchor exits
        return False


def can_publish() -> bool:
    """Can *this process* publish to TikTok right now?

    `available()` only says the client credentials exist. A run with no access
    token can still post where the refresh token may be rotated, and CI must not
    rotate it (`_put` cannot write the vault), so `post_video` returns None there
    before it makes any API call. Measured 2026-12-15: every CI run recorded
    TikTok as a failed channel for that reason alone.
    """
    if not available():
        return False
    return bool(access_token()) or _vault_reachable()


def can_publish_public() -> bool:
    """Can this process publish a *public* TikTok, not merely reach the API?

    `can_publish()` answers the credential/rotation question; an unaudited app
    can still only publish `SELF_ONLY`. A bank run must not count that as a
    usable channel, or the clip is marked done while no public post exists.
    """
    if not can_publish():
        return False
    try:
        return public_ok()
    except BaseException:  # noqa: BLE001 — a probe failure is not a publish
        return False


def exchange_code(code: str, redirect_uri: str) -> dict:
    """Trade the authorization code from our redirect page for the first tokens."""
    body = urllib.parse.urlencode({
        "client_key": client_key(),
        "client_secret": client_secret(),
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }).encode()
    req = urllib.request.Request(
        OAUTH, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.loads(r.read().decode() or "{}")
    if d.get("access_token"):
        _save_state(access_token=d["access_token"], refresh_token=d.get("refresh_token", ""),
                    open_id=d.get("open_id", ""))
        _put(_vk("access-token"), d["access_token"])
        if d.get("refresh_token"):
            _put(_vk("refresh-token"), d["refresh_token"])
        if d.get("open_id"):
            _put(_vk("open-id"), d["open_id"])
    return d


def _req(url: str, body: dict | None, token: str = "", *, method: str = "POST") -> dict:
    hdr = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdr["Content-Type"] = "application/json; charset=UTF-8"
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:400]
        raise RuntimeError(f"tiktok {e.code}: {detail}") from e


def refresh() -> str:
    """Rotate the access token from the refresh token; store both back."""
    if not available():
        return ""
    body = urllib.parse.urlencode({
        "client_key": client_key(),
        "client_secret": client_secret(),
        "grant_type": "refresh_token",
        "refresh_token": refresh_token(),
    }).encode()
    req = urllib.request.Request(
        OAUTH, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError:
        return ""
    tok = d.get("access_token", "")
    if tok:
        # The rotation burns the old refresh token, so the local copy must move
        # with the vault: a pod that cannot reach the vault would otherwise keep
        # a spent token on disk.
        _save_state(access_token=tok, refresh_token=d.get("refresh_token", ""))
        _put(_vk("access-token"), tok)
    if d.get("refresh_token"):
        _put(_vk("refresh-token"), d["refresh_token"])
    return tok


def creator_info() -> dict:
    """What privacy levels this account may use (SELF_ONLY means unaudited)."""
    # Same rotation guard as post_video: only the agent may burn the refresh token.
    tok = access_token()
    if not tok and _put("axsecrets:tiktok-probe", "1"):
        tok = refresh()
    if not tok:
        return {"ok": False, "error": "no access token"}
    try:
        d = _req(f"{API}/post/publish/creator_info/query/", {}, tok)
        return {"ok": True, "data": d.get("data", {}), "error": d.get("error", {})}
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}


def _privacy(info: dict) -> str:
    opts = (info.get("data") or {}).get("privacy_level_options") or []
    for want in ("PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR"):
        if want in opts:
            return want
    return opts[0] if opts else "SELF_ONLY"


def public_ok() -> bool:
    """True only when the token may publish a public post.

    `available()` proves the app keys exist; it does not prove the account can
    post publicly. An unaudited client returns `SELF_ONLY`, and the caller must
    fall back to the browser instead of spending a request that cannot publish.
    """
    info = creator_info()
    return bool(info.get("ok")) and _privacy(info) != "SELF_ONLY"


def post_video(video: Path, caption: str, *, allow_private: bool = False) -> str | None:
    """Upload and publish one video. Returns the publish_id, or None.

    Returns None (so the caller falls back to the browser) when the token is
    absent, or when the account can only post `SELF_ONLY` and `allow_private`
    is false — an invisible post is worse than no post.
    """
    if not available():
        return None
    # K's policy: the API path may only publish when the policy contact is
    # configured. The browser path does not carry this guard (K 2026-12-13);
    # this one does, and it fails closed before any upload request is spent.
    if not os.environ.get("TT_POLICY_EMAIL"):
        print("  tiktok: TT_POLICY_EMAIL is unset — refusing API publish")
        return None
    # K's hold: `_req` also serves token refresh and reads, so the gate belongs
    # on the publish entry point rather than the transport.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hold_gate  # noqa: PLC0415

    hold_gate.assert_open("tiktok_api.post_video")
    # Rotating burns the stored refresh token, so only the agent — the one place
    # that can write the new value back to the vault — may do it. CI has no
    # vault, `_put` returns False, so this stays a plain read there and the
    # token is left for the agent to rotate on its own schedule.
    tok = access_token()
    if not tok and _put("axsecrets:tiktok-probe", "1"):
        tok = refresh()
    if not tok:
        return None
    info = creator_info()
    level = _privacy(info)
    if level == "SELF_ONLY" and not allow_private:
        print("  tiktok: account is unaudited (SELF_ONLY only) — keeping the browser route")
        return None

    # K (2026-11-18): a PARKED genre must never be uploaded, on any surface.
    import genre_gate  # noqa: E402  (same directory)
    genre_gate.assert_ok(str(video))
    # K (2026-11-17): nothing below the channel floor may be uploaded anywhere.
    import clip_standard  # noqa: E402  (same directory)
    if clip_standard.needs_audio_repair(str(video)):
        video = Path(clip_standard.repair_audio(str(video)))
    clip_standard.assert_ok(str(video))

    size = video.stat().st_size
    chunks = max(1, (size + CHUNK - 1) // CHUNK)
    try:
        init = _req(f"{API}/post/publish/video/init/", {
            "post_info": {"title": caption[:2200], "privacy_level": level,
                          "disable_comment": False, "disable_duet": False,
                          "disable_stitch": False},
            "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                            "chunk_size": size if chunks == 1 else CHUNK,
                            "total_chunk_count": chunks},
        }, tok)
    except RuntimeError as exc:
        # An unaudited app is refused outright — measured 2026-11-28:
        # `unaudited_client_can_only_post_to_private_accounts`. The privacy
        # options still advertise PUBLIC, so the SELF_ONLY check above cannot
        # see this; the refusal itself is the only honest signal.
        if "unaudited_client_can_only_post_to_private_accounts" in str(exc):
            print("  tiktok: app unaudited — TikTok refuses every post until review passes")
            return None
        raise
    data = init.get("data", {})
    publish_id, upload_url = data.get("publish_id"), data.get("upload_url")
    if not (publish_id and upload_url):
        raise RuntimeError(f"tiktok init returned {init}")

    with open(video, "rb") as fh:
        for i in range(chunks):
            blob = fh.read(size if chunks == 1 else CHUNK)
            start = 0 if chunks == 1 else i * CHUNK
            end = start + len(blob) - 1
            req = urllib.request.Request(
                upload_url, data=blob, method="PUT",
                headers={"Content-Range": f"bytes {start}-{end}/{size}",
                         "Content-Type": "video/mp4"})
            try:
                urllib.request.urlopen(req, timeout=TIMEOUT).read()
            except urllib.error.HTTPError as e:
                raise RuntimeError(f"tiktok upload {e.code}: {e.read().decode()[:200]}") from e
    return publish_id


def status(publish_id: str) -> dict:
    # Rotation guard: a status check must never burn the refresh token in CI.
    tok = access_token()
    if not tok and _put("axsecrets:tiktok-probe", "1"):
        tok = refresh()
    if not tok:
        return {"ok": False, "error": "no access token"}
    try:
        return {"ok": True, "data": _req(
            f"{API}/post/publish/status/fetch/", {"publish_id": publish_id}, tok)}
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        print("configured" if available() else "not configured (no TikTok app tokens)")
        if available():
            print(json.dumps(creator_info(), ensure_ascii=False)[:600])
        return 0
    if cmd == "refresh":
        print("refreshed" if refresh() else "no token to refresh")
        return 0
    if cmd == "exchange":
        code = argv[1] if len(argv) > 1 else ""
        if not code:
            print("usage: exchange <code> [redirect_uri]", file=sys.stderr)
            return 2
        redirect = argv[2] if len(argv) > 2 else DEFAULT_REDIRECT
        d = exchange_code(code, redirect)
        ok = bool(d.get("access_token"))
        print(json.dumps({"ok": ok, "open_id": d.get("open_id", ""),
                          "scope": d.get("scope", ""), "error": d.get("error_description", "")},
                         ensure_ascii=False))
        return 0 if ok else 1
    print(f"unknown command {cmd!r}; use status|refresh|exchange", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
