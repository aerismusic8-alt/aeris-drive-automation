#!/usr/bin/env python3
"""Push music938-1's gitignored media to a GitHub Release as durable storage.

The songs, karaoke mixes, Shorts, covers and thumbnails are hundreds of MB and
stay out of git on purpose, so a recycled pod starts with an empty `library/`.
The release assets are what a fresh pod pulls from, which is what lets the daily
release automation keep the channel active without the original build host.

A file whose name is already an asset is skipped, so re-running a batch is cheap
and an interrupted upload resumes. The GitHub token is read from `AX_GH_TOKEN`
or a file, never hard-coded.

    python3 scripts/publish_media.py --dry-run
    python3 scripts/publish_media.py                 # upload what is missing
    python3 scripts/publish_media.py --release media-938
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "library"
REPO = "aerismusic8-alt/aeris-drive-automation"
API = "https://api.github.com"

# Every gitignored media directory that a fresh pod needs to release a song.
# Order matters only for the progress printout.
SOURCES = [
    ("songs", "*.mp3"),
    ("songs", "*.wav"),
    ("karaoke", "*.mp4"),
    ("musicvideo", "*.mp4"),
    ("shorts", "*.mp4"),
    # The synced lyric reels (ops/lyric_reel.py). Pattern `lyric-*` so this row
    # never sweeps the frame jpgs make_short leaves in the same directory.
    ("vertical", "lyric-*.mp4"),
    ("affiliate", "*.mp4"),
    ("surreal", "*.mp4"),
    ("concert", "*.mp4"),
    ("moods", "*.mp4"),
    # The clip lane's product (`ops/clip_lane.py` -> `library/bank`). It was
    # missing here, so a rendered bank clip never reached the release at all and
    # `ax-bank-publish` had no input on a fresh pod — the rail's two halves
    # disagreed about where a clip lives. The pattern is `bank-*`, not `*.mp4`,
    # so this row can never sweep up a Short or a karaoke mix if the directory
    # is ever misused.
    ("bank", "bank-*.mp4"),
    # The pre-rendered real-instrument beds (K approved the six, 2026-11-09).
    # A runner cannot build sfizz + the gigabyte banks, so it must NOT re-synthesise
    # them through the rejected General-MIDI fallback; it pulls these instead and
    # only tiles them. They are ~30 MB each, so they ride the media release like
    # every other gitignored asset.
    ("ambient", "sampler1-*.wav"),
    # The Lyria clip metadata. It holds `lyrics_timing.value.markers` — the times
    # the model actually sang each section — which is the only source of real
    # per-line timing. Without it `make_karaoke` falls back to an estimated sweep
    # that drifts off the sung line, and six tests go red on a fresh pod because
    # the file simply is not there. It is small JSON, so it rides along cheaply.
    ("songs", "clipmeta-*.json"),
    ("covers", "*.jpg"),
    ("thumbs", "*.png"),
    ("thumbs", "*.jpg"),
    # The AI image bank. These are NOT regenerable on demand — 8 credits each,
    # and the free credits expire — so they must survive a fresh pod or every
    # clip pays for the same pictures again.
    ("scenes", "*/*.png"),
]


def token() -> str:
    tok = os.environ.get("AX_GH_TOKEN")
    if not tok:
        f = Path(os.environ.get("AX_GH_TOKEN_FILE", "/workspace/ax-tools/ar-identity/gh-token"))
        if f.exists():
            tok = f.read_text().strip()
    if not tok:
        raise SystemExit("no AX_GH_TOKEN (and no token file). Set the secret or pass --token-file.")
    return tok


def api(path: str, tok: str, method="GET", data=None, raw=None, ctype="application/json"):
    url = path if path.startswith("http") else API + path
    body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": f"token {tok}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "ax-media-publish",
        "Content-Type": ctype,
    })
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else {})
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode()[:300]}


def release_id(tag: str, tok: str) -> int:
    st, rel = api(f"/repos/{REPO}/releases/tags/{tag}", tok)
    if st != 200:
        st, rel = api(f"/repos/{REPO}/releases", tok, "POST", {
            "tag_name": tag,
            "name": "ห้องเพลงของเรา — media (song/karaoke/cover masters)",
            "body": "Durable media store for music938-1. Gitignored build output "
                    "lives here so a fresh pod can pull it.",
            "draft": False, "prerelease": False,
        })
        if st not in (200, 201):
            raise SystemExit(f"cannot create release {tag}: {st} {rel}")
    return rel["id"]


def existing_assets(rid: int, tok: str) -> dict[str, int]:
    out: dict[str, int] = {}
    page = 1
    while True:
        st, assets = api(f"/repos/{REPO}/releases/{rid}/assets?per_page=100&page={page}", tok)
        if st != 200 or not assets:
            break
        for a in assets:
            out[a["name"]] = a["size"]
        if len(assets) < 100:
            break
        page += 1
    return out


def wanted(only: set[str] | None = None) -> list[Path]:
    files: list[Path] = []
    for sub, pat in SOURCES:
        if only and sub not in only:
            continue
        files.extend(sorted((LIB / sub).glob(pat)))
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", default="media-938")
    ap.add_argument("--only", help="comma-separated source dirs to upload "
                                   "(e.g. moods) — default is every source")
    ap.add_argument("--token-file", help="file holding the GitHub token")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.token_file:
        os.environ["AX_GH_TOKEN_FILE"] = args.token_file

    only = {s.strip() for s in args.only.split(",")} if args.only else None
    files = wanted(only)
    total = sum(f.stat().st_size for f in files)
    print(f"{len(files)} media files, {total / 1e6:.1f} MB")
    if args.dry_run:
        for f in files:
            print(f"  {f.relative_to(LIB)}  {f.stat().st_size / 1e6:.1f} MB")
        return 0

    tok = token()
    rid = release_id(args.release, tok)
    have = existing_assets(rid, tok)
    print(f"release {args.release} id={rid}, {len(have)} assets already there")

    # name -> asset id, so a re-render can replace the asset in place. GitHub
    # answers 422 `already_exists` on a second upload of the same name, so the
    # old asset has to be deleted first or the fix never reaches a fresh pod.
    ids: dict[str, int] = {}
    page = 1
    while True:
        st, assets = api(f"/repos/{REPO}/releases/{rid}/assets?per_page=100&page={page}", tok)
        if st != 200 or not assets:
            break
        for a in assets:
            ids[a["name"]] = a["id"]
        if len(assets) < 100:
            break
        page += 1

    up = skip = 0
    for f in files:
        size = f.stat().st_size
        if have.get(f.name) == size:
            skip += 1
            continue
        if f.name in ids:
            st, _ = api(f"/repos/{REPO}/releases/assets/{ids[f.name]}", tok, "DELETE")
            if st not in (204, 200):
                print(f"  cannot drop old {f.name}: {st}", file=sys.stderr)
                continue
        st, res = api(
            f"https://uploads.github.com/repos/{REPO}/releases/{rid}/assets?name={f.name}",
            tok, "POST", raw=f.read_bytes(), ctype="application/octet-stream")
        if st in (200, 201):
            up += 1
            print(f"  up {f.name} ({size / 1e6:.1f} MB)")
        else:
            print(f"  FAIL {f.name}: {st} {res}", file=sys.stderr)
    print(f"uploaded {up}, skipped {skip} already present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
