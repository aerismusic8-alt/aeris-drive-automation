#!/usr/bin/env python3
"""The hourly check: is anything dead, silent, or quietly wrong?

K's instruction (2026-12-03): wake every hour, to catch the death, the silence
and the things we did not expect. That is a different job from closing a gap —
it is a watch, and a watch must be cheap enough to run 24 times a day. So the
hourly wake runs this, not a conversation: a conversation only starts when there
is something to fix, and never twice for the same thing inside a cooldown.

Findings are severity-ranked and keyed, so an unresolved silence escalates once
and then waits rather than starting a conversation every hour about it.

Usage:
  python3 ops/watchdog.py                # check, print, write work/watchdog.json
  python3 ops/watchdog.py --json         # the findings only
  python3 ops/watchdog.py --quiet        # exit code only: 0 green, 1 findings
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "music938-1" / "work" / "watchdog.json"
SELF_DEV = ROOT / "music938-1" / "work" / "self-dev.json"
SNAPSHOT = ROOT / "music938-1" / "work" / "market-snapshot.json"
HOLD = ROOT / "ops" / "PUBLISH-HOLD"
REPO = "aerismusic8-alt/aeris-drive-automation"
# ch3 (@aerismusicth). The public RSS feed answers "when did this channel last
# publish" with no OAuth and no Data API quota, so the silence check stays live
# even after the shared quota pool is spent (which is what made it read a stale
# snapshot on 2026-12-22 while the channel had posted 12 h earlier).
CH3_CHANNEL_ID = "UCm44BjAn03ruOF-WaA3ZRww"
CH3_RSS = ("https://www.youtube.com/feeds/videos.xml?channel_id="
           + CH3_CHANNEL_ID)
# The channel's own pages answer where the RSS feed does not. Measured
# 2026-12-24 from a GitHub runner (the only place the wake runs): the RSS feed
# returned 503 while the page returned 200, and the Data API returned 403
# quotaExceeded because the fleet spends the shared 10,000-unit pool on most
# Pacific days. So the page route is the one that can be trusted to answer.
CH3_VIDEO_TAB = f"https://www.youtube.com/channel/{CH3_CHANNEL_ID}/videos"
# A Short is not listed on /videos, and ch3 publishes Shorts, so both tabs are
# read. Reading only /videos would hide a fresh Short and turn it into a false
# "nothing published" alarm.
CH3_SHORTS_TAB = f"https://www.youtube.com/channel/{CH3_CHANNEL_ID}/shorts"
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

HIGH, MED, LOW = 0, 1, 2
SILENCE_HOURS = 26
# The dashboard rewrites the snapshot at 08:30/14:30/20:30 UTC, so a reading is
# up to 12 h old by design. Past that, the fallback cannot see a newer publish
# and says so instead of guessing.
STALE_READING_HOURS = 16
# The weekly audit writes one report per ISO week and defers a tick when the
# shared YouTube quota pool is spent. A report older than a week plus a late
# tick means a whole week was missed, which is the failure a green-on-every-tick
# rail hides.
AUDITS = ROOT / "ops" / "audits"
AUDIT_MAX_AGE_DAYS = 12


def now() -> datetime:
    return datetime.now(timezone.utc)


def hours_since(iso: str) -> float:
    try:
        then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return 1e9
    return (now() - then).total_seconds() / 3600


def hours_between(later: str, earlier: str) -> float:
    try:
        a = datetime.fromisoformat(later.replace("Z", "+00:00"))
        b = datetime.fromisoformat(earlier.replace("Z", "+00:00"))
    except ValueError:
        return 1e9
    return (a - b).total_seconds() / 3600


def gh(path: str) -> dict | list | None:
    token = os.environ.get("AX_GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        return None
    req = urllib.request.Request(f"https://api.github.com{path}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read() or b"{}")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None


def _cron_match(field: str, value: int) -> bool:
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, step = part.split("/", 1)
            step = int(step)
        if part == "*":
            lo, hi = 0, 1e9
        elif "-" in part:
            lo, hi = (int(x) for x in part.split("-", 1))
        else:
            lo = hi = int(part)
        if lo <= value <= hi and (value - lo) % step == 0:
            return True
    return False


def expected_gap_hours(crons: list[str]) -> float:
    """The longest quiet stretch a cron schedule allows.

    A weekly audit that has not fired for 30 h is healthy; a daily produce rail
    that has not fired for 28 h is dead. Without this, every weekly job reads as
    a death and the alarm becomes noise nobody reads.
    """
    from datetime import timedelta

    best = 0.0
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for cron in crons:
        parts = cron.split()
        if len(parts) != 5:
            continue
        mi, ho, dom, mon, dow = parts
        last = None
        for m in range(0, 8 * 24 * 60):
            t = start + timedelta(minutes=m)
            if (not _cron_match(mi, t.minute) or not _cron_match(ho, t.hour)
                    or not _cron_match(dom, t.day) or not _cron_match(mon, t.month)
                    or not _cron_match(dow, (t.weekday() + 1) % 7)):
                continue
            if last is not None:
                best = max(best, (t - last).total_seconds() / 3600)
            last = t
    return best or 24.0


def scheduled_workflows() -> dict[str, float]:
    """name -> the longest gap its own cron allows, read from the repo."""
    out: dict[str, float] = {}
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if "schedule:" not in text:
            continue
        crons = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("- cron:"):
                crons.append(line.split(":", 1)[1].strip().strip("'\""))
        if not crons:
            continue
        name = path.stem
        for line in text.splitlines():
            if line.startswith("name:"):
                name = line.split(":", 1)[1].strip()
                break
        out[name] = expected_gap_hours(crons)
    return out


RAILS_READ: dict = {}


def rails_reading() -> dict:
    """What the rail check last read, so a green cannot hide a blind read.

    `check_rails` reports a failed or a silent rail, and reports nothing at all
    when it could not see the run history — the unreadable case is a MED finding
    of its own. A caller that filters findings by one rail's key (`rails:failed:
    <path>`) then gets an empty list from a read that never happened, which is
    how the 2026-12-31 wake found its own gap's recorded verify passing blind on
    the first call of the session. `silence` already carries its provenance in
    the record; this is the same property for the rails.
    """
    return dict(RAILS_READ)


def _rails_runs() -> dict | None:
    """The run history, with what was read recorded in RAILS_READ."""
    runs = gh(f"/repos/{REPO}/actions/runs?per_page=100")
    RAILS_READ.clear()
    rows = (runs or {}).get("workflow_runs") if isinstance(runs, dict) else None
    if not isinstance(rows, list):
        RAILS_READ.update({"read": "unreadable", "runs": 0, "rails": 0})
        return None
    RAILS_READ.update({"read": "ok", "runs": len(rows),
                       "rails": len({r.get("path") or r.get("name") for r in rows})})
    return runs


def check_rails() -> list[dict]:
    """A rail that failed, or one that has gone quiet for longer than its own habit.

    The cron expression is not a usable promise: GitHub fires schedules
    best-effort, and this repo's `0 */4 * * *` produce rail actually ran every
    9-23 h (measured 2026-12-03). So the test is the rail's *observed* cadence —
    quiet for 3x its own median gap — not the number in the YAML. A weekly job
    and an hourly job then fail at their own pace.
    """
    runs = _rails_runs()
    if not isinstance(runs, dict):
        return [{"key": "rails:unreadable", "severity": MED,
                 "what": "the run history could not be read",
                 "detail": "GitHub API did not answer — this is a blind spot, not a green"}]

    out: list[dict] = []
    by_rail: dict[str, list[dict]] = {}
    latest_any: dict[str, dict] = {}
    labels: dict[str, str] = {}
    for r in runs.get("workflow_runs", []):
        # The workflow FILE is the rail's identity, not its display name. An id
        # keyed on the name is prose, and prose can be retyped: the MV rail's
        # 2026-12-30 wake recorded a hand-typed id one character off the one this
        # emits, which minted a twin gap, and both ids then queued their own
        # 14-day recheck.
        rail = r.get("path") or r.get("name", "")
        labels.setdefault(rail, r.get("name") or rail)
        latest_any.setdefault(rail, r)                 # runs arrive newest-first
        if r.get("event") != "schedule":
            continue
        by_rail.setdefault(rail, []).append(r)

    for rail, hist in by_rail.items():
        label = labels.get(rail, rail)
        newest = hist[0]
        if newest.get("conclusion") == "failure":
            # A successful run created after the failed one — a manual re-run is
            # the normal way to recover a rail — proves the code is fixed. Do not
            # hold the red past a green that came after it.
            after = latest_any.get(rail) or {}
            recovered = (after.get("created_at", "") > newest.get("created_at", "")
                         and after.get("conclusion") == "success")
            if not recovered:
                out.append({"key": f"rails:failed:{rail}", "severity": HIGH,
                            "what": f"{label} failed",
                            "detail": f"{newest.get('html_url')} at {newest.get('updated_at')}"})
        age = hours_since(newest.get("created_at", ""))
        if len(hist) >= 3:
            stamps = sorted(hours_since(h.get("created_at", "")) for h in hist[:8])
            gaps = [b - a for a, b in zip(stamps, stamps[1:]) if b > a]
            habit = sorted(gaps)[len(gaps) // 2] if gaps else 24.0
        else:
            habit = 24.0
        limit = max(habit * 3, 6.0)
        if age > limit:
            out.append({"key": f"rails:silent:{rail}", "severity": HIGH,
                        "what": f"{label} has not fired for {age:.0f}h",
                        "detail": f"its recent habit is every {habit:.0f}h — "
                                  f"last run {newest.get('created_at')}"})
    return out


def _secret(name: str) -> str:
    """A YouTube credential, from the environment or the sandbox settings API.

    An automation sandbox does not export secrets to the process, so reading
    `os.environ` alone would make the live read unavailable on every wake.
    """
    value = os.environ.get(name, "")
    if value:
        return value
    try:
        sys.path.insert(0, str(ROOT / "ops"))
        from ax_secrets import get_secret  # noqa: PLC0415
        return get_secret(name) or ""
    except Exception:                                  # noqa: BLE001
        return ""


def _yt_get(path: str, token: str, **params) -> dict:
    url = (f"https://www.googleapis.com/youtube/v3/{path}?"
           + urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"{}")


def _newest_via_data_api() -> tuple[str | None, str]:
    """Newest PUBLIC upload on ch3 via the Data API; (None, reason) on failure.

    The market snapshot is a reading taken at one instant, and the dashboard
    rewrites it only three times a day. Comparing that reading's newest publish
    against `now()` counted the reading's own age as channel silence: on
    2026-12-03 Vol.5 went public at 12:59, the snapshot was taken at 12:52, and
    the hourly check reported "nothing published for 29h" about a channel that
    had published seven minutes after the reading. Reading the channel costs
    three quota units and answers the question the check is actually asking.
    """
    cid = _secret("YT_CLIENT_ID")
    csec = _secret("YT_CLIENT_SECRET")
    refresh = _secret("YT_CH3_REFRESH_TOKEN")
    if not (cid and csec and refresh):
        return None, "no YouTube credentials in this sandbox"
    try:
        body = urllib.parse.urlencode({
            "client_id": cid, "client_secret": csec,
            "refresh_token": refresh, "grant_type": "refresh_token"}).encode()
        with urllib.request.urlopen(
                urllib.request.Request("https://oauth2.googleapis.com/token",
                                       data=body), timeout=30) as resp:
            token = json.loads(resp.read())["access_token"]
        chans = _yt_get("channels", token, part="contentDetails", mine="true")
        items = chans.get("items") or []
        if not items:
            return None, "the token's channel could not be read"
        uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        page = _yt_get("playlistItems", token, part="contentDetails",
                       playlistId=uploads, maxResults=10)
        ids = [i["contentDetails"]["videoId"] for i in page.get("items", [])]
        if not ids:
            return None, "the uploads playlist is empty"
        vids = _yt_get("videos", token, part="snippet,status", id=",".join(ids))
        newest = None
        for v in vids.get("items", []):
            if (v.get("status") or {}).get("privacyStatus") != "public":
                continue
            at = (v.get("snippet") or {}).get("publishedAt")
            if at and (newest is None or at > newest):
                newest = at
        if not newest:
            return None, "no public upload among the newest ten"
        return newest, "live"
    except Exception as exc:                           # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"[:120]


def _fetch(url: str, tries: int = 1) -> bytes:
    """GET a public page, retrying a burst failure.

    YouTube answers 503 / a `LOGIN_REQUIRED` bot check in short bursts on the
    same URL that answered 200 seconds earlier, so one attempt is not a
    measurement. The retries are bounded and spaced; a permanent failure still
    returns the exception rather than a made-up answer.
    """
    last: Exception | None = None
    for attempt in range(tries):
        if attempt:
            time.sleep(1.5 * attempt)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except Exception as exc:                       # noqa: BLE001
            last = exc
    if last is None:
        raise RuntimeError(f"{url}: no attempt was made")
    raise last


def _iso(stamp: str) -> str | None:
    """Normalise an ISO stamp (any offset) to UTC, or None when unparseable."""
    try:
        return datetime.fromisoformat(
            stamp.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(
                timespec="seconds")
    except ValueError:
        return None


def _upload_date(video_id: str) -> tuple[str | None, str]:
    """The absolute upload time of one video, from its public watch page.

    `uploadDate` is exact. When YouTube serves the page with a bot check only
    `dateText` ("Dec 23, 2026") is left, so that is the fallback — pinned to the
    end of its day so a date-only reading can never *overstate* the age, which
    is the direction that would invent a silence alarm.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    for _ in range(3):
        try:
            html = _fetch(url, tries=2).decode("utf-8", "replace")
        except Exception as exc:                       # noqa: BLE001
            return None, f"watch {video_id}: {type(exc).__name__}"
        m = re.search(r'"uploadDate":"([^"]+)"', html)
        if m:
            at = _iso(m.group(1))
            if at:
                return at, "watch"
        m = re.search(r'"dateText":\{"simpleText":"([^"]+)"', html)
        if m:
            try:
                day = datetime.strptime(m.group(1).strip(), "%b %d, %Y")
            except ValueError:
                day = None
            if day:
                return f"{day:%Y-%m-%d}T23:59:59+00:00", "watch-date"
    return None, f"watch {video_id}: no upload date"


def _newest_from_page() -> tuple[str | None, str]:
    """Newest publish on ch3 read from the channel's own pages; (None, reason).

    Needs no OAuth and no Data API quota, and answers on a GitHub runner where
    the RSS feed 503s and the quota pool is spent. The tab lists newest first
    and carries only a video id; the watch page carries the date.
    """
    newest, tried = None, []
    for tab in (CH3_VIDEO_TAB, CH3_SHORTS_TAB):
        name = tab.rsplit("/", 1)[-1]
        try:
            html = _fetch(tab, tries=2).decode("utf-8", "replace")
        except Exception as exc:                       # noqa: BLE001
            tried.append(f"{name}: {type(exc).__name__}")
            continue
        m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
        if not m:
            tried.append(f"{name}: no video id")
            continue
        at, why = _upload_date(m.group(1))
        if at and (newest is None or at > newest):
            newest = at
        elif not at:
            tried.append(why)
    if newest:
        return newest, "page"
    return None, "; ".join(tried) or "the channel pages listed no video"


def _newest_from_rss() -> tuple[str | None, str]:
    """Newest publish on ch3 from the public RSS feed; (None, reason) on failure.

    Costs no quota and needs no OAuth, so it answers even when the shared Data
    API pool is spent — the exact case that left the check reading a 35 h-old
    snapshot while the channel had posted 12 h earlier (2026-12-22). The feed
    answers 503 in bursts, so a failure here is retried before it is believed.
    """
    try:
        xml = _fetch(CH3_RSS, tries=4)
        root = ET.fromstring(xml)
    except Exception as exc:                           # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"[:120]
    ns = {"a": "http://www.w3.org/2005/Atom"}
    pubs = [e.findtext("a:published", default="", namespaces=ns)
            for e in root.findall("a:entry", ns)]
    pubs = [p for p in pubs if p]
    if not pubs:
        return None, "the RSS feed listed no entries"
    return max(pubs), "rss"


def newest_live_upload() -> tuple[str | None, str]:
    """Newest PUBLIC upload on ch3, read live; (None, reason) when unavailable.

    Three routes, free-and-reliable first:

    1. the public RSS feed — no OAuth, no quota, but 503s in bursts;
    2. the channel's own pages — no OAuth, no quota, and answers where the feed
       does not (a GitHub runner);
    3. the Data API — exact, but it needs a token and the shared 10,000-unit
       pool, which the fleet spends on most Pacific days.

    The Data API is deliberately *last*: it is the only route that can spend
    quota another rail needs, and on 2026-12-24 it answered 403 quotaExceeded
    while the two free routes were available. The snapshot is never trusted for
    "how recent" while any live source answers.
    """
    reasons = []
    for label, route in (("rss", _newest_from_rss),
                         ("page", _newest_from_page),
                         ("data API", _newest_via_data_api)):
        at, why = route()
        if at:
            return at, "live" if label == "data API" else f"live ({why})"
        reasons.append(f"{label}: {why}")
    return None, "; ".join(reasons)


def _silence_from_snapshot(why: str) -> list[dict]:
    """Judge silence from the last market reading, measured from its own time.

    A reading taken at `at` says what the channel looked like at `at`; how long
    ago `at` was is the reading's age, not the channel's silence. A publish after
    `at` is invisible, so the silence it can prove is `age - doubt` (doubt being
    how old the reading is); only that is charted against SILENCE_HOURS. A
    possible silence the reading cannot prove is still reported, at MED, with
    its unseen window named — never dropped and never upgraded into a claim.
    """
    if not SNAPSHOT.exists():
        return [{"key": "silence:no-snapshot", "severity": MED,
                 "what": "no market snapshot to judge silence from",
                 "detail": str(SNAPSHOT)}]
    try:
        doc = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [{"key": "silence:bad-snapshot", "severity": MED,
                 "what": "the market snapshot will not parse",
                 "detail": str(SNAPSHOT)}]
    newest = None
    for v in (doc.get("videos") or {}).values():
        at = v.get("published_at") or v.get("published")
        if at and (newest is None or at > newest):
            newest = at
    if not newest:
        return [{"key": "silence:no-videos", "severity": HIGH,
                 "what": "no published video in the snapshot",
                 "detail": "the channel has nothing to be silent about — it has no output"}]
    taken = doc.get("at")
    age = hours_between(taken, newest) if taken else hours_since(newest)
    doubt = hours_since(taken) if taken else 0.0
    stale = bool(taken) and doubt > STALE_READING_HOURS
    out: list[dict] = []
    if stale:
        out.append({"key": "silence:stale-reading", "severity": MED,
                    "what": f"the silence check is reading a {doubt:.0f}h-old snapshot",
                    "detail": f"a publish after {taken} is invisible here; "
                              f"live read unavailable ({why})"})
    if age > SILENCE_HOURS:
        # A reading proves silence at `taken`, never since. It may page at HIGH
        # only when even a publish immediately after the reading would leave the
        # channel over the limit; otherwise the unseen window is named at MED
        # rather than dropped, because a quiet check is the other way to be wrong.
        if age - doubt > SILENCE_HOURS:
            out.append({"key": "silence:no-publish", "severity": HIGH,
                        "what": f"nothing published for at least {age - doubt:.0f}h",
                        "detail": f"newest video {newest} as of {taken or 'now'}, with "
                                  f"{doubt:.0f}h after that reading unseen; "
                                  f"live read unavailable ({why})"})
        elif not stale:
            out.append({"key": "silence:no-publish", "severity": MED,
                        "what": f"the channel looked silent {age:.0f}h at the last "
                                f"reading ({doubt:.0f}h ago) — not proven now",
                        "detail": f"newest video {newest} as of {taken}; a publish after "
                                  f"that reading is invisible, so current silence is "
                                  f"{doubt:.0f}-{age:.0f}h; live read unavailable ({why})"})
    return out


def silence_reading() -> dict:
    """What the silence check actually read, so a green cannot hide a blind check.

    The same "nothing to report" is printed by a live read of a healthy channel
    and by a check that could not see the channel at all — that is exactly how
    the 74 h-old snapshot passed for a reading on 2026-12-24. The route and the
    newest publish are therefore written next to the verdict.
    """
    if HOLD.exists():
        return {"skipped": "publish hold"}
    newest, why = newest_live_upload()
    if newest:
        return {"newest": newest, "source": why,
                "age_hours": round(hours_since(newest), 1)}
    return {"newest": None, "source": why}


def check_silence(reading: dict | None = None) -> list[dict]:
    r = reading if reading is not None else silence_reading()
    if "skipped" in r:
        return []
    newest = r.get("newest")
    if newest:
        age = r.get("age_hours", hours_since(newest))
        if age > SILENCE_HOURS:
            return [{"key": "silence:no-publish", "severity": HIGH,
                     "what": f"nothing published for {age:.0f}h",
                     "detail": f"newest public upload {newest}, "
                               f"read live from ch3 ({r.get('source')})"}]
        return []
    return _silence_from_snapshot(r.get("source", ""))


def check_stale() -> list[dict]:
    out = []
    for path, label, limit in ((SELF_DEV, "self-dev", 72), (SNAPSHOT, "market-snapshot", 72)):
        if not path.exists():
            out.append({"key": f"stale:missing:{label}", "severity": MED,
                        "what": f"{label} is missing", "detail": str(path)})
            continue
        age = (now().timestamp() - path.stat().st_mtime) / 3600
        if age > limit:
            out.append({"key": f"stale:{label}", "severity": MED,
                        "what": f"{label} is {age:.0f}h old",
                        "detail": "a decision made on this is a decision made on stale data"})
    return out


def check_audit_age(audits: Path | None = None) -> list[dict]:
    """Did the weekly channel audit actually produce a report?

    The rail defers when the shared quota pool is spent, because a read-only,
    idempotent audit that retries is not a broken rail. What must not go quiet is
    the outcome: a rail that is green every tick and writes nothing is exactly
    the failure the "did the run exit 0" alarm cannot see. The report's own date
    is used, not the file's mtime — a fresh pod checks every file out at the same
    instant.
    """
    d = audits or AUDITS
    if not d.is_dir():
        return [{"key": "audit:no-dir", "severity": MED,
                 "what": "the audit report directory is missing",
                 "detail": str(d)}]
    newest: tuple[datetime, Path] | None = None
    for p in d.glob("yt-audit-*.md"):
        m = re.search(r"yt-audit-(\d{4}-\d{2}-\d{2})\.md$", p.name)
        if not m:
            continue
        try:
            day = datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if newest is None or day > newest[0]:
            newest = (day, p)
    if newest is None:
        return [{"key": "audit:never", "severity": HIGH,
                 "what": "the weekly channel audit has never written a report",
                 "detail": f"no yt-audit-<date>.md in {d}"}]
    age_days = (now() - newest[0]).total_seconds() / 86400
    if age_days > AUDIT_MAX_AGE_DAYS:
        return [{"key": "audit:stale", "severity": HIGH,
                 "what": f"the weekly channel audit is {age_days:.0f} days behind",
                 "detail": f"newest report {newest[1].name}; the rail may be "
                           f"deferring every tick on a spent quota pool"}]
    return []


def check_stuck() -> list[dict]:
    if not SELF_DEV.exists():
        return []
    try:
        doc = json.loads(SELF_DEV.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for gap in (doc.get("gaps") or {}).values():
        if gap.get("status") != "open":
            continue
        age = hours_since(gap.get("first_seen", ""))
        if age > 48 and int(gap.get("seen", 0)) >= 2:
            out.append({"key": f"stuck:{gap['id'][:60]}", "severity": LOW,
                        "what": f"open for {age:.0f}h: {gap.get('evidence', '')[:70]}",
                        "detail": "nothing is closing it — the next think wake should take it"})
    return out


def _check_failed(fn, exc: Exception) -> dict:
    return {"key": f"check:{fn.__name__}:error", "severity": MED,
            "what": f"{fn.__name__} could not run",
            "detail": f"{type(exc).__name__}: {exc}"[:160]}


def check() -> dict:
    findings: list[dict] = []
    try:
        reading = silence_reading()
    except Exception as exc:                         # noqa: BLE001
        reading = {"newest": None, "source": f"{type(exc).__name__}: {exc}"[:160]}
    for fn in (check_rails, check_audit_age, check_stale, check_stuck):
        try:
            findings.extend(fn())
        except Exception as exc:                     # noqa: BLE001
            findings.append(_check_failed(fn, exc))
    try:
        findings.extend(check_silence(reading))
    except Exception as exc:                         # noqa: BLE001
        findings.append(_check_failed(check_silence, exc))
    findings.sort(key=lambda f: f["severity"])
    doc = {"at": now().isoformat(timespec="seconds"), "findings": findings,
           "green": not findings, "silence": reading, "rails": rails_reading()}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    doc = check()
    if a.json:
        print(json.dumps(doc["findings"], ensure_ascii=False, indent=1))
    elif not a.quiet:
        if doc["green"]:
            r = doc.get("silence") or {}
            how = (f"silence read: newest publish {r['newest']} via {r.get('source')}"
                   if r.get("newest") else
                   f"silence read unavailable: {r.get('source')}")
            rd = doc.get("rails") or {}
            rails_how = (f"rails read: {rd.get('runs')} runs / {rd.get('rails')} rails"
                         if rd.get("read") == "ok" else
                         "rails read unavailable: the run history did not answer")
            print(f"{doc['at']}  green — nothing dead, nothing silent "
                  f"({how}; {rails_how})")
        else:
            for f in doc["findings"]:
                tag = ("HIGH", "MED", "LOW")[min(f["severity"], 2)]
                print(f"{tag:<5} {f['what']}\n      {f['detail']}")
    return 0 if doc["green"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
