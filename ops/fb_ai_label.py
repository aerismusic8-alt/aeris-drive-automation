#!/usr/bin/env python3
"""Mark the Page's existing videos/Reels as AI-generated.

Meta exposes `is_ai_generated` at Reels publish time, but the same flag can be
written to an existing video node with `POST /{video-id}`.  This is the repair
path for posts made before the publish-time flag existed; it never deletes or
reuploads, so views and comments stay intact.

    python3 ops/fb_ai_label.py --all                 # dry run
    python3 ops/fb_ai_label.py --all --apply         # label every clip
    python3 ops/fb_ai_label.py --ids 123,456 --apply
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import fb_graph  # noqa: E402

EDGES = ("video_reels", "videos")
FIELDS = "id,created_time,permalink_url"
LEDGER = ROOT.parent / "music938-1" / "work" / "fb-ai-label.json"


def edge_ids(edge: str) -> list[str]:
    """Every video id on one Page edge, following Graph pagination."""
    out: list[str] = []
    path = f"{fb_graph.PAGE_ID}/{edge}"
    params = {"fields": FIELDS, "limit": "100"}
    next_url = ""
    while True:
        if next_url:
            data = fb_graph._get(next_url)  # the next URL already carries the token
        else:
            data = fb_graph.get(path, params)
        for row in data.get("data") or []:
            if row.get("id"):
                out.append(row["id"])
        next_url = (data.get("paging") or {}).get("next") or ""
        if not next_url:
            return out


def all_ids() -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for edge in EDGES:
        for vid in edge_ids(edge):
            if vid not in seen:
                seen.add(vid)
                out.append(vid)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="every Reel and video on the Page")
    ap.add_argument("--ids", default="", help="comma-separated video ids")
    ap.add_argument("--apply", action="store_true", help="write; default is dry run")
    ap.add_argument("--sleep", type=float, default=0.5)
    a = ap.parse_args(argv)
    ids = [x.strip() for x in a.ids.split(",") if x.strip()]
    if a.all:
        ids = all_ids()
    if not ids:
        ap.error("pass --all or --ids")

    print(f"clips: {len(ids)}")
    if not a.apply:
        for vid in ids:
            print(f"dry-run {vid}")
        return 0

    t = fb_graph.page_access_token()
    ok = failed = 0
    labeled: list[str] = []
    for vid in ids:
        try:
            r = fb_graph._post(f"{fb_graph.GRAPH}/{vid}",
                               {"is_ai_generated": "true", "access_token": t})
            print(f"ok {vid} {r}")
            labeled.append(vid)
            ok += 1
        except Exception as exc:  # noqa: BLE001 - report per clip, keep going
            print(f"FAIL {vid} {type(exc).__name__}: {str(exc)[:240]}")
            failed += 1
        time.sleep(a.sleep)
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    merged = sorted(set(old.get("labeled") or []) | set(labeled))
    LEDGER.write_text(json.dumps({
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "labeled": merged,
        "last_run_labeled": len(labeled),
        "last_run_failed": failed,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"labeled={ok} failed={failed} ledger={len(merged)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
