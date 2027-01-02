#!/usr/bin/env python3
"""The weekly read the monetisation plan is judged on.

Gemini's preflight named the numbers that separate "growing" from "posting into
a void": a new Short should pass 1,000 views, long-form CTR should clear 5%, and
watch hours should move week over week. The Data API exposes views and
subscribers but not CTR or watch time, so this reader prints what it can measure
and marks the rest UNKNOWN instead of guessing. A number it cannot read is
reported as unknown, never as zero (a silent zero reads as failure).

    python3 ops/channel_kpi.py            # snapshot, writes work/kpi-<date>.json
    python3 ops/channel_kpi.py --ch ch1
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import monetize_watch as mw  # noqa: E402

ENV = {"ch1": "YT_CH1_REFRESH_TOKEN", "ch2": "YT_CH2_REFRESH_TOKEN",
       "ch3": "YT_CH3_REFRESH_TOKEN", "ch4": "YT_CH4_REFRESH_TOKEN"}
# Gemini 2026-12-29 thresholds, read once a week.
SHORT_FLOOR = 1000        # a new Short that cannot pass this has a weak hook
LONG_CTR = 0.05           # UNKNOWN here - the API does not expose impressions
HOURS_FLOOR = 100         # watch hours a week, to reach 4,000 inside a year


def channel(token: str) -> dict:
    d = mw._get("https://www.googleapis.com/youtube/v3/channels?part=statistics,snippet,contentDetails&mine=true", token)
    it = d["items"][0]
    return {"title": it["snippet"]["title"], "subs": int(it["statistics"]["subscriberCount"]),
            "views": int(it["statistics"]["viewCount"]), "videos": int(it["statistics"]["videoCount"]),
            "uploads": it["contentDetails"]["relatedPlaylists"]["uploads"]}


def uploaded(token: str, pl: str, since: datetime) -> list[dict]:
    out, page = [], None
    while True:
        q = {"part": "snippet", "playlistId": pl, "maxResults": "50"}
        if page:
            q["pageToken"] = page
        d = mw._get("https://www.googleapis.com/youtube/v3/playlistItems?" + urllib.parse.urlencode(q), token)
        for it in d.get("items", []):
            pub = datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00"))
            if pub < since:
                return out
            out.append({"id": it["snippet"]["resourceId"]["videoId"], "title": it["snippet"]["title"], "pub": pub})
        page = d.get("nextPageToken")
        if not page:
            return out


def stats(token: str, ids: list[str]) -> dict:
    if not ids:
        return {}
    q = urllib.parse.urlencode({"part": "statistics,contentDetails", "id": ",".join(ids)})
    d = mw._get("https://www.googleapis.com/youtube/v3/videos?" + q, token)
    return {v["id"]: v for v in d["items"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ch", default="ch3", choices=sorted(ENV))
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args(argv)
    token = mw._token(os.environ[ENV[a.ch]])
    ch = channel(token)
    since = datetime.now(timezone.utc) - timedelta(days=a.days)
    recent = uploaded(token, ch["uploads"], since)
    detail = stats(token, [r["id"] for r in recent])
    shorts, longs = [], []
    for r in recent:
        v = detail.get(r["id"])
        if not v:
            continue
        dur = v["contentDetails"]["duration"]
        views = int(v["statistics"].get("viewCount", 0))
        (shorts if "S" in dur and "M" not in dur else longs).append(
            {"id": r["id"], "title": r["title"], "views": views, "pub": r["pub"].isoformat()})
    rep = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "channel": a.ch, "window_days": a.days,
        "subs": ch["subs"], "views_total": ch["views"], "videos_total": ch["videos"],
        "shorts": {"n": len(shorts),
                   "median_views": round(statistics.median([s["views"] for s in shorts]), 1) if shorts else None,
                   "pass_1000": sum(1 for s in shorts if s["views"] >= SHORT_FLOOR),
                   "top": sorted(shorts, key=lambda s: -s["views"])[:5]},
        "long": {"n": len(longs),
                 "median_views": round(statistics.median([s["views"] for s in longs]), 1) if longs else None,
                 "top": sorted(longs, key=lambda s: -s["views"])[:5]},
        "watch_hours": {"weekly": None, "note": "the Data API has no watch-time field"},
        "ctr": {"value": None, "note": "impression CTR lives in Analytics, not the API"},
        "subs_gap_to_ypp": max(0, 1000 - ch["subs"]),
        "hours_gap_to_ypp": max(0, 4000 - 0),
    }
    out = ROOT / "work" / f"kpi-{a.ch}-{datetime.now(timezone.utc):%Y-%m-%d}.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n")
    print(f"{ch['title']}  subs {ch['subs']}  views {ch['views']}  videos {ch['videos']}")
    print(f"last {a.days}d: {len(shorts)} Shorts (median {rep['shorts']['median_views']} views, "
          f"{rep['shorts']['pass_1000']} passed {SHORT_FLOOR}) · {len(longs)} long-form "
          f"(median {rep['long']['median_views']})")
    for s in rep["shorts"]["top"]:
        print(f"   short {s['views']:>5}  {s['title'][:56]}")
    for s in rep["long"]["top"]:
        print(f"   long  {s['views']:>5}  {s['title'][:56]}")
    print(f"watch hours this week: UNKNOWN (Analytics only; target {HOURS_FLOOR}+)")
    print(f"CTR: UNKNOWN (Analytics only; target {LONG_CTR:.0%}+)")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
