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

import media_store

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


def _create_release(tag: str, tok: str) -> int:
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


def release_id(tag: str, tok: str) -> int:
    """Resolve the release to write into, spilling when a tag is at its cap.

    GitHub allows 1000 assets per release and `media-938` reached it on
    2026-12-29, so a new file had nowhere to go. The writer now walks the chain
    (`media-938`, `-b`, `-c`, ...) and takes the first tag with room.
    """
    for t in media_store.chain(tag):
        st, rel = api(f"/repos/{REPO}/releases/tags/{t}", tok)
        if st != 200:
            return _create_release(t, tok)
        if len(existing_assets(rel["id"], tok)) < media_store.LIMIT:
            return rel["id"]
    if tag not in media_store.CHAIN:
        return _create_release(tag, tok)
    return _create_release(media_store.spill(media_store.chain(tag)), tok)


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
    # A master uploaded without its cover leaves a fresh pod unable to paint the
    # song. `--only songs` is the documented cure for a dry catalogue, and it
    # shipped songs 86-99 while their covers stayed behind, so the album rail
    # fed ffmpeg a cover path that did not exist and went red (2026-12-31). The
    # cover a song needs travels with it.
    if only and "songs" in only and "covers" not in only:
        slugs = {p.stem[len("song-"):] for p in (LIB / "songs").glob("song-*.mp3")}
        files.extend(p for p in sorted((LIB / "covers").glob("cover-*.jpg"))
                     if p.stem[len("cover-"):] in slugs)
    return files


def plan_upload(existing: tuple[int, int, int] | None, size: int) -> str:
    """What to do with a file whose name may already be on the release chain.

    `existing` is (asset id, size, release id). The skip must be keyed on the
    **bytes**, not on the name: keying it on the name made the delete-and-replace
    path unreachable, so a corrected master uploaded nothing and a fresh pod kept
    the old one (measured 2027-01-01 on song 100).
    """
    if existing and existing[1] == size:
        return "skip"
    return "replace" if existing else "new"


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

    # name -> (asset id, size, release id), so a corrected file can replace the
    # asset in place. GitHub answers 422 `already_exists` on a second upload of
    # the same name, so the old asset has to be deleted first or the fix never
    # reaches a fresh pod. The whole chain, not just the target release: a name
    # that already lives in `media-938` must be replaced there, not copied into
    # the spill (57 posters were duplicated on 2026-12-29 before this check).
    where: dict[str, tuple[int, int, int]] = {}
    for tag in media_store.discover([r["tag_name"] for r in
                                     (api(f"/repos/{REPO}/releases?per_page=100", tok)[1] or [])]):
        st, rel = api(f"/repos/{REPO}/releases/tags/{tag}", tok)
        if st != 200:
            continue
        page = 1
        while True:
            st, assets = api(f"/repos/{REPO}/releases/{rel['id']}/assets?per_page=100&page={page}", tok)
            if st != 200 or not assets:
                break
            for a in assets:
                where.setdefault(a["name"], (a["id"], a["size"], rel["id"]))
            if len(assets) < 100:
                break
            page += 1

    up = skip = 0
    for f in files:
        size = f.stat().st_size
        old = where.get(f.name)
        action = plan_upload(old, size)
        if action == "skip":
            skip += 1
            continue
        target = rid
        if action == "replace":
            st, _ = api(f"/repos/{REPO}/releases/assets/{old[0]}", tok, "DELETE")
            if st not in (204, 200):
                print(f"  cannot drop old {f.name}: {st}", file=sys.stderr)
                continue
            target = old[2]
        st, res = api(
            f"https://uploads.github.com/repos/{REPO}/releases/{target}/assets?name={f.name}",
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
