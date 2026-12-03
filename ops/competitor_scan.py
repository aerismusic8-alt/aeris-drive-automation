#!/usr/bin/env python3
"""Who else is doing what we do, and how is it going for them?

Searches YouTube for Thai AI-music channels, keeps the ones that look like a
song channel rather than an artist's own channel, then measures each one the way
we measure ourselves: uploads per week, median views per video, the share of
Short-form, and whether the uploads admit to being AI.

The point is not a list of names. It is the comparison: our channel publishes
62 videos to 3,861 views; a competitor publishing the same kind of thing at the
same rate is either evidence that the format works or evidence that it does not.

Usage:
  python3 ops/competitor_scan.py                 # table
  python3 ops/competitor_scan.py --top 12 --json music938-1/work/competitor-scan.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))

QUERIES = [
    "เพลง AI ไทย",
    "เพลงสร้างจาก AI",
    "เพลงเศร้า AI",
    "AI เพลงอนิเมะ",
    "เพลงไทย AI cover",
    "AI music Thai shorts",
]

# A "- Topic" channel is an auto-generated artist page, and a named artist is not
# a competitor: they have a catalogue and a label behind them.
SKIP = ("- Topic", "VEVO", "Official")

AI_WORDS = ("ai", "เอไอ", "suno", "udio", "สร้างจาก", "แต่ง ai")
AI_TOOLS = ("suno", "udio", "riffusion", "musicgen", "mubert")


def iso8601_seconds(text: str) -> int:
    import re
    m = re.match(r"PT(?:(\d+)M)?(?:(\d+)S)?$", text or "")
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0) if m else 0


def looks_ai(name: str) -> bool:
    low = name.lower()
    return any(w in low for w in AI_WORDS)


def search_channels(tok) -> dict[str, str]:
    import yt_auth  # noqa: PLC0415
    found: dict[str, str] = {}
    for q in QUERIES:
        status, body = yt_auth.api_get(
            "search", tok, part="snippet", q=q, type="channel", maxResults=15,
            regionCode="TH", relevanceLanguage="th")
        if status != 200:
            print(f"::warning::search {q!r} -> {status}", file=sys.stderr)
            continue
        for it in body.get("items", []):
            cid = it["snippet"]["channelId"]
            name = it["snippet"]["title"]
            if cid not in found and not any(s in name for s in SKIP):
                found[cid] = name
        time.sleep(0.2)
    return found


def channel_stats(tok, ids: list[str]) -> dict[str, dict]:
    import yt_auth  # noqa: PLC0415
    out: dict[str, dict] = {}
    for k in range(0, len(ids), 50):
        status, body = yt_auth.api_get(
            "channels", tok, part="snippet,statistics,contentDetails",
            id=",".join(ids[k:k + 50]))
        if status != 200:
            print(f"::warning::channels.list -> {status}", file=sys.stderr)
            continue
        for c in body.get("items", []):
            s = c["statistics"]
            out[c["id"]] = {
                "id": c["id"],
                "name": c["snippet"]["title"],
                "subs": int(s.get("subscriberCount", 0)),
                "videos": int(s.get("videoCount", 0)),
                "views": int(s.get("viewCount", 0)),
                "uploads_playlist": c["contentDetails"]["relatedPlaylists"]["uploads"],
            }
    return out


def recent_videos(tok, playlist: str, want: int = 12) -> list[dict]:
    import yt_auth  # noqa: PLC0415
    status, body = yt_auth.api_get(
        "playlistItems", tok, part="contentDetails", playlistId=playlist,
        maxResults=want)
    if status != 200:
        return []
    ids = [i["contentDetails"]["videoId"] for i in body.get("items", [])]
    if not ids:
        return []
    status, body = yt_auth.api_get(
        "videos", tok, part="snippet,statistics,contentDetails",
        id=",".join(ids[:50]))
    if status != 200:
        return []
    out = []
    for v in body.get("items", []):
        sn, st, cd = v["snippet"], v.get("statistics", {}), v["contentDetails"]
        desc = (sn.get("description") or "").lower()
        out.append({
            "id": v["id"],
            "title": sn.get("title", ""),
            "published": sn.get("publishedAt", ""),
            "seconds": iso8601_seconds(cd.get("duration", "")),
            "views": int(st.get("viewCount", 0)),
            "desc_names_tool": next((t for t in AI_TOOLS if t in desc), ""),
        })
    return out


def summarise(ch: dict, vids: list[dict]) -> dict:
    if not vids:
        return {**ch, "sample": 0}
    dates = sorted(v["published"] for v in vids if v["published"])
    span_days = 1.0
    if len(dates) > 1:
        import datetime as dt
        a = dt.datetime.fromisoformat(dates[0].replace("Z", "+00:00"))
        b = dt.datetime.fromisoformat(dates[-1].replace("Z", "+00:00"))
        span_days = max(1.0, (b - a).total_seconds() / 86400)
    views = [v["views"] for v in vids]
    return {
        **ch,
        "sample": len(vids),
        "per_week": round(len(vids) / span_days * 7, 1),
        "median_views": int(statistics.median(views)),
        "max_views": max(views),
        "shorts_share": round(sum(1 for v in vids if v["seconds"] <= 65) / len(vids), 2),
        "median_seconds": int(statistics.median([v["seconds"] for v in vids])),
        "names_ai_tool": sum(1 for v in vids if v["desc_names_tool"]),
        "samples": [{"title": v["title"][:70], "views": v["views"],
                     "seconds": v["seconds"]} for v in vids[:3]],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top", type=int, default=10, help="channels to sample deeply")
    ap.add_argument("--json", metavar="PATH")
    a = ap.parse_args()

    import yt_auth  # noqa: PLC0415
    tok = yt_auth.access_token("ch3")
    found = search_channels(tok)
    ai = {cid: n for cid, n in found.items() if looks_ai(n)}
    stats = channel_stats(tok, list(ai))
    ranked = sorted(stats.values(), key=lambda c: c["subs"], reverse=True)

    rows = []
    for ch in ranked[:a.top]:
        vids = recent_videos(tok, ch["uploads_playlist"])
        rows.append(summarise(ch, vids))
    rest = [{"id": c["id"], "name": c["name"], "subs": c["subs"],
             "videos": c["videos"], "views": c["views"]} for c in ranked[a.top:]]

    print(f"{'channel':<34}{'subs':>8}{'vids':>6}{'views':>10}"
          f"{'/wk':>6}{'med':>7}{'max':>8}{'short':>7}{'ai':>4}")
    for r in rows:
        print(f"{r['name'][:33]:<34}{r['subs']:>8,}{r['videos']:>6,}{r['views']:>10,}"
              f"{r.get('per_week', 0):>6}{r.get('median_views', 0):>7,}"
              f"{r.get('max_views', 0):>8,}{r.get('shorts_share', 0):>7}"
              f"{r.get('names_ai_tool', 0):>4}")
    print(f"\n{len(found)} channels found, {len(ai)} look AI-music, "
          f"{len(ranked)} with stats, {len(rows)} sampled")

    if a.json:
        Path(a.json).write_text(json.dumps(
            {"generated_by": "ops/competitor_scan.py",
             "sampled": rows, "others": rest}, ensure_ascii=False, indent=1) + "\n")
        print(f"-> {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
