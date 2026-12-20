#!/usr/bin/env python3
"""Find (and fix) Shorts that promise a full version the channel does not have.

`release.describe()` gives a Short the line "ฟังเวอร์ชันเต็มได้ในช่อง" (listen to
the full version in the channel). That is only true once the song's long-form is
live: `yt_no_repeat` is song-level (K 2026-12-01), so a Short uploaded *before*
its long-form blocks that long-form forever — the promise then points at nothing.
On 2026-12-20 thirteen masters were live only as such a Short.

The generator is now conditional (`release._long_form_live`), so no new Short
makes the promise. This tool is the evidence producer and the repair for the
Shorts that were already published:

    python3 ops/short_promise_audit.py            # report only (exit 2 if any)
    python3 ops/short_promise_audit.py --repair    # rewrite the false line

`--repair` swaps only the exact promise line for the honest one
(`release.SHORT_NO_FULL_LINE`) and keeps every other byte of the description,
title, tags and category — the same safe full-snippet PUT `live_audit.repair`
uses. The original descriptions are saved to
`music938-1/work/short-promise-backup-<ts>.json` first, so the change is
reversible. Free: a handful of `videos.list`/`videos.update` calls.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "music938-1" / "scripts"))

import yt_auth  # noqa: E402
import yt_no_repeat  # noqa: E402
import release  # noqa: E402

BACKUP = ROOT / "music938-1" / "work"


def _kind(title: str) -> str:
    t = title.lower()
    if "#short" in t:
        return "short"
    if "คาราโอเกะ" in title:
        return "karaoke"
    if "เลือกเพลงฟังได้" in title:
        return "compilation"
    return "song"


def _rows(ch: str) -> list[dict]:
    tok = yt_auth.access_token(ch)
    ids = yt_auth.all_upload_ids(tok)
    st, items = yt_auth.get_videos(tok, ids, part="snippet,status")
    if st != 200:
        raise SystemExit(f"videos.list HTTP {st} for {len(ids)} uploads")
    out = []
    for v in items:
        sn = v["snippet"]
        out.append({"id": v["id"], "title": sn["title"],
                    "desc": sn.get("description", ""),
                    "tags": sn.get("tags", []),
                    "categoryId": sn.get("categoryId", "10"),
                    "lang": sn.get("defaultLanguage", "th"),
                    "key": yt_no_repeat.song_key(sn["title"]),
                    "kind": _kind(sn["title"])})
    return out


def _false_promises(rows: list[dict]) -> list[dict]:
    """Short rows that promise a full version whose song has no long-form live."""
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        by_key.setdefault(r["key"], []).append(r)
    bad = []
    for r in rows:
        if r["kind"] != "short" or release.SHORT_FULL_LINE not in r["desc"]:
            continue
        has_long = any(release._is_long_form_title(s["title"]) for s in by_key[r["key"]])
        if not has_long:
            bad.append(r)
    return bad


def repair(bad: list[dict], ch: str) -> int:
    if not bad:
        return 0
    tok = yt_auth.access_token(ch)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    BACKUP.mkdir(parents=True, exist_ok=True)
    (BACKUP / f"short-promise-backup-{stamp}.json").write_text(
        json.dumps({r["id"]: {"title": r["title"], "description": r["desc"]}
                    for r in bad}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    fixed = 0
    for r in bad:
        new_desc = r["desc"].replace(release.SHORT_FULL_LINE, release.SHORT_NO_FULL_LINE)
        if new_desc == r["desc"]:
            continue
        st, body = yt_auth.api_request(
            "videos", tok,
            {"id": r["id"], "snippet": {
                "title": r["title"], "description": new_desc,
                "tags": r["tags"], "categoryId": r["categoryId"],
                "defaultLanguage": r["lang"]}},
            part="snippet")
        print(f"  repaired {r['id']} '{r['title'][:50]}' -> HTTP {st}"
              + ("" if st == 200 else f" {body}"))
        fixed += st == 200
    return fixed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ch", default="ch3")
    ap.add_argument("--repair", action="store_true")
    a = ap.parse_args()

    rows = _rows(a.ch)
    bad = _false_promises(rows)
    print(f"{a.ch}: {len(rows)} uploads, "
          f"{len([r for r in rows if r['kind'] == 'short'])} Shorts, "
          f"{len(bad)} Short(s) promise a full version the channel does not have")
    for r in bad:
        print(f"  {r['id']} '{r['title'][:60]}'")
    if a.repair and bad:
        n = repair(bad, a.ch)
        print(f"repair: {n}/{len(bad)} descriptions rewritten")
        rows = _rows(a.ch)
        left = _false_promises(rows)
        print(f"after repair: {len(left)} false promise(s) remain")
        return 0 if not left else 1
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
