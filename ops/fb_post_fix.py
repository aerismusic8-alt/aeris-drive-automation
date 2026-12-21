#!/usr/bin/env python3
"""Append missing disclosure lines to existing Facebook posts.

The audit (`fb_post_audit.py`) is read-only.  This is the repair step for the
two gaps it can fix without deleting or re-uploading a post:

* a Shopee affiliate link with no affiliate disclosure;
* an AI clip whose caption never says it was made with AI.

    python3 ops/fb_post_fix.py --affiliate --apply
    python3 ops/fb_post_fix.py --ai --apply --ids 123,456
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))

import fb_graph  # noqa: E402

AUDIT = ROOT / "music938-1" / "work" / "fb-post-audit.json"
AFFILIATE = "🛒 สนับสนุนช่องผ่าน Shopee (ลิงก์พันธมิตร)"
AI_LINE = "🤖 สร้างด้วย AI — เพลง/เสียง/ภาพสร้างโดย AI"


def targets(rows: list[dict], *, affiliate: bool, ai: bool) -> list[dict]:
    out = []
    for r in rows:
        cap = (r.get("caption") or "").rstrip()
        if not cap:
            continue
        if affiliate and r.get("shopee_links") and not r.get("affiliate_disclosure"):
            out.append(r)
        elif ai and not r.get("ai_disclosure") and r.get("caption_category") == "music":
            out.append(r)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--affiliate", action="store_true")
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--ids", default="")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--sleep", type=float, default=1.0)
    a = ap.parse_args(argv)
    if not (a.affiliate or a.ai):
        ap.error("pass --affiliate or --ai")
    rows = json.loads(AUDIT.read_text(encoding="utf-8"))["posts"]
    ids = {x.strip() for x in a.ids.split(",") if x.strip()}
    picks = [r for r in targets(rows, affiliate=a.affiliate, ai=a.ai)
             if not ids or r["id"] in ids]
    print(f"targets: {len(picks)}")
    t = fb_graph.page_access_token() if a.apply else ""
    ok = failed = 0
    for r in picks:
        cap = (r["caption"] or "").rstrip()
        line = AFFILIATE if a.affiliate else AI_LINE
        if line in cap:
            continue
        new = cap + "\n\n" + line
        field = "description" if r["kind"] == "video" else "message"
        if not a.apply:
            print(f"dry-run {r['id']} {r['kind']} append {line!r}")
            continue
        try:
            out = fb_graph._post(f"{fb_graph.GRAPH}/{r['id']}",
                                 {field: new, "access_token": t})
            print(f"ok {r['id']} {out}")
            ok += 1
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {r['id']} {type(exc).__name__}: {str(exc)[:240]}")
            failed += 1
        time.sleep(a.sleep)
    print(f"updated={ok} failed={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
