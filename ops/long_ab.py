#!/usr/bin/env python3
"""One measured title+poster change on the five mixes that get the most views.

The channel's 32 volumes all carry the *same* poster ("รวมเพลงไทย · ป็อป แดนซ์
ร็อก") and a title that leads with an emoji, so a browse impression cannot tell
Vol.10 from Vol.7 and never says how long the mix is. This tool changes five of
them at once, keeps the old title in the plan file, and reports the before/after
rate after two weeks — the change is judged on views per day, not on opinion.

    python3 ops/long_ab.py --plan            # choose 5, record the baseline
    python3 ops/long_ab.py --apply           # set title + poster (needs ch3)
    python3 ops/long_ab.py --report          # 14 days later: rate delta
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import monetize_watch as mw  # noqa: E402

PLAN = ROOT / "work" / "long-ab-plan.json"
THUMBS = ROOT / "work" / "volume-thumbs"
DAYS = 14

# Search-intent shapes: what a Thai listener types when they want background
# music. `{vol}` keeps the series honest; the tail names a place to listen.
VARIANTS = {
    "work": "เพลงเพราะๆ ฟังสบาย 1 ชั่วโมง | เปิดตอนทำงาน ขับรถ นอนหลับ | Vol.{vol}",
    "chill": "รวมเพลงเพราะๆ ฟังยาว 1 ชั่วโมง | เพลงไทยชิลๆ เปิดคลอทั้งวัน | Vol.{vol}",
    "read": "เพลงเพราะๆ ฟังสบาย 1 ชั่วโมง | เปิดตอนทำงาน อ่านหนังสือ | Vol.{vol}",
    "sleep": "เพลงเพราะๆ ฟังสบาย 1 ชั่วโมง | เปิดก่อนนอน ผ่อนคลาย | Vol.{vol}",
    "cafe": "เพลงเพราะๆ ฟังสบาย 1 ชั่วโมง | เปิดในร้านกาแฟ ทำงาน | Vol.{vol}",
}


def _snippet(token: str, vid: str) -> dict:
    q = urllib.parse.urlencode({"part": "snippet,statistics", "id": vid})
    d = mw._get("https://www.googleapis.com/youtube/v3/videos?" + q, token)
    return d["items"][0]


def plan(ch: str, count: int) -> dict:
    token = mw._token(__import__("os").environ[{"ch3": "YT_CH3_REFRESH_TOKEN"}[ch]])
    vols = [json.loads(p.read_text()) | {"vol": int(p.stem.rsplit("-", 1)[-1])}
            for p in sorted((ROOT / "music938-1" / "work").glob("compilation-state-volume-*.json"))]
    rows = []
    for v in vols:
        if not v.get("video_id"):
            continue
        s = _snippet(token, v["video_id"])
        views = int(s["statistics"].get("viewCount", 0))
        pub = datetime.fromisoformat(s["snippet"]["publishedAt"].replace("Z", "+00:00"))
        age = max(1.0, (datetime.now(timezone.utc) - pub).total_seconds() / 86400)
        rows.append({"vol": v["vol"], "video": v["video_id"], "title": s["snippet"]["title"],
                     "views": views, "age_days": round(age, 1), "views_per_day": round(views / age, 2),
                     "thumb": str(THUMBS / f"volume-{v['vol']:03d}.jpg")})
    rows.sort(key=lambda r: r["views"], reverse=True)
    chosen = rows[:count]
    order = ["work", "chill", "read", "sleep", "cafe"]
    for i, r in enumerate(chosen):
        r["new_title"] = VARIANTS[order[i % len(order)]].format(vol=r["vol"])
        r["has_thumb"] = Path(r["thumb"]).exists()
    return {"chosen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "days": DAYS, "channel": ch, "rows": chosen}


def apply_plan(ch: str, doc: dict) -> None:
    import os
    token = mw._token(os.environ[{"ch3": "YT_CH3_REFRESH_TOKEN"}[ch]])
    for r in doc["rows"]:
        cur = _snippet(token, r["video"])
        snippet = dict(cur["snippet"])
        snippet["title"] = r["new_title"][:100]
        body = json.dumps({"id": r["video"], "snippet": snippet}).encode()
        req = urllib.request.Request(
            "https://www.googleapis.com/youtube/v3/videos?part=snippet", data=body,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            method="PUT")
        urllib.request.urlopen(req)
        print(f"title  Vol.{r['vol']} -> {snippet['title']}")
        if r.get("has_thumb"):
            req = urllib.request.Request(
                f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={r['video']}",
                data=Path(r["thumb"]).read_bytes(),
                headers={"Authorization": "Bearer " + token, "Content-Type": "image/jpeg"},
                method="POST")
            urllib.request.urlopen(req)
            print(f"poster Vol.{r['vol']} -> {Path(r['thumb']).name}")
        r["changed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")


def report(doc: dict) -> None:
    import os
    token = mw._token(os.environ[{"ch3": "YT_CH3_REFRESH_TOKEN"}[doc["channel"]]])
    for r in doc["rows"]:
        s = _snippet(token, r["video"])
        views = int(s["statistics"].get("viewCount", 0))
        pub = datetime.fromisoformat(s["snippet"]["publishedAt"].replace("Z", "+00:00"))
        age = max(1.0, (datetime.now(timezone.utc) - pub).total_seconds() / 86400)
        print(f"Vol.{r['vol']:>3}  {r['views']:>5} -> {views:>5} views  "
              f"({r['views_per_day']:.2f} -> {views / age:.2f}/day)")
    print("verdict needs the whole 14-day window; a 2-day gain may be the change, "
          "or a mix that happened to get suggested.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--ch", default="ch3")
    ap.add_argument("--count", type=int, default=5)
    a = ap.parse_args(argv)
    if a.plan:
        doc = plan(a.ch, a.count)
        PLAN.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        for r in doc["rows"]:
            print(f"Vol.{r['vol']:>3}  {r['views']:>5} views ({r['views_per_day']}/day)  thumb={r['has_thumb']}")
            print(f"   old: {r['title']}")
            print(f"   new: {r['new_title']}")
        return 0
    doc = json.loads(PLAN.read_text())
    if a.apply:
        apply_plan(a.ch, doc)
        PLAN.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    if a.report:
        report(doc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
