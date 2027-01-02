#!/usr/bin/env python3
"""How far each channel is from the money, and which videos actually earn it.

Reads the live channel + per-video statistics from the YouTube Data API and
writes `work/monetize-watch-<date>.json`, so a plan is built on measured
numbers instead of a memory of them.

    python3 ops/monetize_watch.py              # all channels
    python3 ops/monetize_watch.py --ch ch3     # one channel
    python3 ops/monetize_watch.py --top 20     # longer leaderboard
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work"
CHANNELS = {
    "ch1": "YT_CH1_REFRESH_TOKEN",
    "ch2": "YT_CH2_REFRESH_TOKEN",
    "ch3": "YT_CH3_REFRESH_TOKEN",
    "ch4": "YT_CH4_REFRESH_TOKEN",
}
# YPP thresholds measured 2026-12-29 (see docs/monetization-plan-2026-12-29.md).
TIER1 = {"subs": 500, "hours": 3000, "shorts_views": 3_000_000}
TIER2 = {"subs": 1000, "hours": 4000, "shorts_views": 10_000_000}
TIER2_2027 = {"subs": 1000, "hours": 8000, "shorts_views": 20_000_000}


def _token(refresh: str) -> str:
    data = urllib.parse.urlencode({
        "client_id": os.environ["YT_CLIENT_ID"],
        "client_secret": os.environ["YT_CLIENT_SECRET"],
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    return json.load(urllib.request.urlopen(req))["access_token"]


def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    return json.load(urllib.request.urlopen(req))


def uploads_playlist(token: str) -> str:
    d = _get("https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true", token)
    return d["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]


def list_uploads(token: str, playlist: str) -> list[dict]:
    out: list[dict] = []
    page = ""
    while True:
        q = urllib.parse.urlencode({"part": "contentDetails", "playlistId": playlist,
                                    "maxResults": 50, "pageToken": page})
        d = _get("https://www.googleapis.com/youtube/v3/playlistItems?" + q, token)
        out += [{"id": i["contentDetails"]["videoId"],
                 "published": i["contentDetails"].get("videoPublishedAt", "")} for i in d.get("items", [])]
        page = d.get("nextPageToken", "")
        if not page:
            return out


def video_stats(token: str, ids: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 50):
        q = urllib.parse.urlencode({"part": "snippet,statistics,contentDetails",
                                    "id": ",".join(ids[i:i + 50])})
        d = _get("https://www.googleapis.com/youtube/v3/videos?" + q, token)
        for v in d.get("items", []):
            out[v["id"]] = {
                "title": v["snippet"]["title"],
                "published": v["snippet"]["publishedAt"],
                "seconds": _iso_seconds(v["contentDetails"].get("duration", "PT0S")),
                "views": int(v["statistics"].get("viewCount", 0)),
                "likes": int(v["statistics"].get("likeCount", 0)),
            }
    return out


def _iso_seconds(dur: str) -> int:
    import re
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", dur or "")
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def report(ch: str, env: str, top: int) -> dict:
    token = _token(os.environ[env])
    d = _get("https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true", token)
    it = d["items"][0]
    subs = int(it["statistics"].get("subscriberCount", 0))
    views = int(it["statistics"].get("viewCount", 0))
    vids = list_uploads(token, uploads_playlist(token))
    stats = video_stats(token, [v["id"] for v in vids])
    rows = sorted(stats.values(), key=lambda r: r["views"], reverse=True)
    short_rows = [r for r in rows if r["seconds"] and r["seconds"] <= 90]
    long_rows = [r for r in rows if r["seconds"] and r["seconds"] > 90]
    est_minutes = sum(r["views"] * min(r["seconds"], 600) * 0.3 for r in long_rows) / 60
    return {
        "ch": ch, "title": it["snippet"]["title"], "subs": subs, "views": views,
        "videos": len(rows), "shorts": len(short_rows), "long": len(long_rows),
        "est_hours_12mo": round(est_minutes / 60, 1),
        "gap_subs_t1": max(0, TIER1["subs"] - subs),
        "gap_subs_t2": max(0, TIER2["subs"] - subs),
        "median_views": sorted(r["views"] for r in rows)[len(rows) // 2] if rows else 0,
        "top": rows[:top], "bottom": rows[-5:],
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ch", choices=list(CHANNELS) + ["all"], default="all")
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args(argv)
    chans = list(CHANNELS) if a.ch == "all" else [a.ch]
    doc = {"channels": {}}
    for ch in chans:
        env = CHANNELS[ch]
        if not os.environ.get(env):
            print(f"{ch}: no {env}")
            continue
        try:
            r = report(ch, env, a.top)
        except Exception as e:  # noqa: BLE001
            print(f"{ch}: ERR {type(e).__name__}: {str(e)[:120]}")
            continue
        doc["channels"][ch] = r
        print(f"\n== {ch} {r['title']}")
        print(f"   subs {r['subs']} (tier1 gap {r['gap_subs_t1']}, tier2 gap {r['gap_subs_t2']})"
              f"  views {r['views']}  videos {r['videos']} (long {r['long']} / shorts {r['shorts']})")
        print(f"   median views {r['median_views']}  est. watch hours (12mo, rough) {r['est_hours_12mo']}")
        print("   top by views:")
        for v in r["top"]:
            print(f"     {v['views']:>7}  {v['seconds']:>5}s  {v['title'][:64]}")
    OUT.mkdir(exist_ok=True)
    path = OUT / f"monetize-watch-{time.strftime('%Y-%m-%d')}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    print(f"\nwrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
