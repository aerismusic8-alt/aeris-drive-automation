#!/usr/bin/env python3
"""Fill the 4K picture library a little at a time, from free sources only.

K (2026-11-20): generate images with free AI, keep piling them into the library,
and keep the content varied so it can carry the stories the channel will make.

Two free feeds, both key-less:

* **Wikimedia Commons** — real photographs, and its originals are 4K or larger,
  which is the only source that reliably clears the 4K floor. Licence-checked.
* **genart** — our own procedural renderer (`ops/genart.py`), natively 4096 px,
  reproducible from (algorithm, palette, seed). It is abstract, so it is filed
  under the `abstract` theme where a story can use it as texture or a backdrop.

Dreamina is deliberately *not* a feed here: its free tier is 2K, and 2K fails the
4K floor. `ops/art_bank.py` still banks those at their own size for cover work.

Everything lands under `media_home.pictures()` in `<theme>/` with one `index.json`
that records theme, licence, credit and use count. `story_reel.py` picks from
that index least-used-first, so the library is spent evenly and a clip costs
nothing after generation.

    python3 ops/picture_library.py fill --theme horror --want 40
    python3 ops/picture_library.py fill --all --want 40     # every theme
    python3 ops/picture_library.py stats
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))

MIN_W = 3840            # the 4K floor; a smaller source is refused, not upscaled
TARGET_W = 3840
# A fill pass that fetches nothing is a stall, not an empty shelf (see
# `from_commons`); it is retried this many times before the day is given up.
STALL_RETRIES = 3

# Story themes the channel makes. Each is a set of English Commons queries —
# Commons returns nothing for Thai — chosen to be visually distinct so clips do
# not all look like the same street at night.
THEMES: dict[str, list[str]] = {
    "horror": ["dark corridor night", "abandoned house fog", "old wooden door dark",
               "candle in dark room", "misty forest night", "empty street lamp night",
               "rain window night", "old staircase dark",
               "graveyard stones fog", "broken window dusk", "shadow wall lamp",
               "fog road headlights", "empty hospital corridor", "doll on shelf dark",
               "cemetery cross sunset", "storm sky lightning"],
    "lesson": ["quiet road sunrise", "old man hands coffee", "rain on window",
               "lone tree field", "mountain path fog", "still lake reflection dawn",
               "village morning mist", "bicycle country road",
               "empty chair by window", "cup of tea table light", "open notebook pen light",
               "walking shoes dirt path", "wooden pier lake morning", "kite sky field",
               "old bicycle wall", "curtain light shadow", "empty swing playground",
               "footprints sand beach", "paper boat water", "hands holding photograph"],
    "humour": ["street market bangkok", "thai food stall night", "songthaew street",
               "tuk tuk traffic", "night market lanterns", "cats alley street",
               "motorbike street rain", "food vendor smoke"],
    "city": ["bangkok skyline night", "neon street rain", "skytrain station",
             "rooftop city dusk", "traffic light trail", "alley neon sign",
             "bangkok street food night", "chao phraya river bridge", "condominium towers dusk",
             "motorcycle traffic bangkok", "empty parking garage", "wet asphalt reflection",
             "city bus stop night", "apartment window lights night", "crosswalk rain umbrella",
             "old shophouse street", "street lamp fog", "highway overpass night",
             "market alley evening", "phone booth night street"],
    "nature": ["waterfall jungle", "rice terrace green", "tropical beach sunset",
               "mountain clouds", "river mangrove", "rain forest leaves",
               "rain drops leaf macro", "misty valley morning", "sunset over sea rocks",
               "bamboo forest path", "field of tall grass wind", "cloudy sky over lake",
               "tropical rain forest stream", "coconut palm silhouette dusk", "wildflower meadow",
               "fog over hills", "river bank stones", "moon over water",
               "banana leaves rain", "sunbeam through trees"],
    "temple": ["thai temple golden", "buddha statue temple", "stupa wat sunrise",
               "monk alms morning", "temple lantern night", "ancient ruin stone",
               "thai temple roof detail", "incense smoke temple", "marble temple courtyard",
               "buddha face stone", "temple bell tower", "candle offering temple",
               "thai mural wall", "pagoda silhouette sunset", "temple gate guardian",
               "lotus pond temple", "old brick stupa", "prayer flags wind"],
    "abstract": [],  # served by genart, not Commons
}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def library() -> Path:
    import media_home  # noqa: PLC0415

    return media_home.pictures()


def load_index(lib: Path) -> dict:
    p = lib / "index.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {"images": []}


def save_index(lib: Path, doc: dict) -> None:
    """Write via a temp file + rename: a reader must never see half an index.

    A fill and an MV build run at the same time (the rail and the agent), and a
    non-atomic write left the build reading a partial catalogue — measured
    2026-11-22: 78 available city stills, the MV saw 15 and held every shot 15 s.
    """
    tmp = lib / "index.json.tmp"
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(lib / "index.json")


def have_theme(doc: dict, theme: str) -> int:
    return sum(1 for r in doc["images"] if r.get("theme") == theme)


def fresh_content(path: Path, spent: set[str], taken: set[str]) -> str | None:
    """This file's SHA-1 if no MV has used it and it is not already taken here.

    A file name proves nothing (K: "จะเปลี่ยนชื่อมาลอกก็ไม่ได้"), so the picture
    library judges a new download by its bytes against the MV picture ledger.
    """
    import no_repeat  # noqa: PLC0415

    digest = no_repeat.sha(path, "sha1")
    if digest in spent or digest in taken:
        return None
    return digest


def from_commons(theme: str, want: int, lib: Path, log=print,
                 known_titles: set[str] | None = None,
                 spent: set[str] | None = None) -> list[dict]:
    """Download `want` 4K photographs for `theme` that no MV has used yet.

    Commons answers the same query with the same well-known files, and the MV
    no-repeat gate refuses any picture an earlier MV stamped. Measured
    2026-12-15: 5 of 8 fresh downloads were already spent, so a `--want 10`
    fill added 0 usable pictures and the MV rail died on "only 6 unused
    picture(s) left". A fill therefore checks content against the ledger and
    keeps walking pages until it has `want` pictures that are genuinely new.
    """
    import stills_rail as sr  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    dest_dir = lib / theme
    dest_dir.mkdir(parents=True, exist_ok=True)
    queries = THEMES.get(theme, [])
    if not queries:
        return []

    known = {t.strip().lower() for t in (known_titles or set()) if t}
    spent = set(spent or ())
    rows, taken, rejected = [], set(), 0
    nums = [int(m.group(1)) for f in dest_dir.glob("s*")
            if (m := re.match(r"s(\d+)", f.stem))]
    start = (max(nums) + 1) if nums else 0
    budget = max(want * 3, want + 8)     # a dead query set must not download forever
    attempts = 0
    stalls = 0
    while len(rows) < want and attempts < budget:
        random.shuffle(queries)
        progressed = False
        for q in queries:
            if len(rows) >= want or attempts >= budget:
                break
            # Commons only, not `search_multi`: Openverse's "large" tier answers
            # with 1024-1280 px files, which the 4K floor then rejects, so
            # interleaving it just wastes a download per slot.
            items = sr.search(q, limit=8, min_width=MIN_W,
                              offset=random.choice([0, 24, 48, 72, 96, 120, 144]))
            items = [it for it in items
                     if (it.get("title") or "").strip().lower() not in known]
            if not items:
                continue
            batch = items[:want - len(rows)]
            got = sr.download(batch, str(dest_dir), log=lambda *_: None, start=start)
            start += len(batch)      # numbering is identity; never reuse a slot
            attempts += len(batch)
            progressed = progressed or bool(got)
            for it in got:
                p = Path(it["path"])
                try:
                    with Image.open(p) as im:
                        w, h = im.size
                except Exception:  # noqa: BLE001 - one bad file must not stop the fill
                    p.unlink(missing_ok=True)
                    rejected += 1
                    continue
                if max(w, h) < MIN_W:
                    p.unlink(missing_ok=True)   # keep the library honestly 4K
                    rejected += 1
                    continue
                digest = fresh_content(p, spent, taken)
                if digest is None:
                    p.unlink(missing_ok=True)   # an MV already used these bytes
                    rejected += 1
                    continue
                taken.add(digest)
                known.add((it.get("title") or "").strip().lower())
                rows.append({
                    "id": f"{theme}-{len(rows):04d}", "theme": theme,
                    "file": f"{theme}/{p.name}", "w": w, "h": h,
                    "title": it.get("title"), "licence": it.get("licence"),
                    "credit": it.get("credit"), "origin": "Wikimedia Commons",
                    "source": it.get("source"), "uses": 0, "at": _now(),
                    "sha1": digest,
                })
            log(f"  [{theme}] {len(rows)}/{want} new from Commons")
        if not progressed:
            # Nothing was fetched on a whole pass. That is a stall on the network
            # or on Commons' upload host (429s and timeouts arrive in bursts),
            # not an empty shelf: on 2026-12-23 the first MV of the run got 0/32
            # for this theme and the next MV filled 32/32 a minute later. Waiting
            # and trying again is what keeps one bad minute from abandoning a
            # 4K render — the 4K floor and the no-repeat gate are untouched.
            stalls += 1
            if stalls > STALL_RETRIES:
                break
            log(f"  [{theme}] nothing fetched on this pass — "
                f"retry {stalls}/{STALL_RETRIES}")
            time.sleep(20.0 * stalls)
    if rejected:
        log(f"  [{theme}] {rejected} download(s) dropped: already used by an MV, "
            f"duplicate bytes, or below {MIN_W}px")
    if len(rows) < want:
        log(f"  [{theme}] Commons could only supply {len(rows)}/{want} unused "
            f"picture(s) — try another theme or another day")
    return rows


def from_genart(theme: str, want: int, lib: Path, log=print) -> list[dict]:
    """Render `want` 4K abstract works. Free, offline, reproducible."""
    import genart  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    dest_dir = lib / theme
    dest_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    algos = sorted(genart.ALGOS)
    palettes = sorted(genart.PALETTES)
    start = len(list(dest_dir.glob("*.png")))
    for i in range(want):
        algo = algos[(start + i) % len(algos)]
        pal = palettes[(start + i * 3) % len(palettes)]
        seed = 1000 + start + i
        try:
            p = genart.make(algo, "print", pal, seed, "", out_dir=dest_dir,
                            svg=False, log=lambda *_: None)
        except SystemExit:
            continue
        try:
            with Image.open(p) as im:
                w, h = im.size
        except Exception:  # noqa: BLE001
            continue
        rows.append({
            "id": f"{theme}-{i:04d}", "theme": theme, "file": f"{theme}/{p.name}",
            "w": w, "h": h, "title": f"{algo} {pal} {seed}",
            "licence": "own work (generated)", "credit": "AX genart",
            "origin": "genart", "source": "ops/genart.py", "uses": 0, "at": _now(),
        })
        log(f"  [{theme}] {len(rows)}/{want} from genart")
    return rows


def cmd_fill(a) -> int:
    lib = library()
    doc = load_index(lib)
    themes = list(THEMES) if a.all else [a.theme]
    known = {r.get("title") or "" for r in doc["images"]}
    try:
        import no_repeat  # noqa: PLC0415

        # Every picture an MV already stamped is off the shelf for good.
        spent = no_repeat.spent("")
    except Exception:  # noqa: BLE001 - no ledger means no history to avoid
        spent = set()
    added = 0
    for theme in themes:
        short = max(0, a.want - have_theme(doc, theme)) if a.topup else a.want
        if short <= 0:
            print(f"{theme}: already at {have_theme(doc, theme)} (>= {a.want})")
            continue
        print(f"{theme}: filling {short}")
        rows = (from_genart(theme, short, lib)
                if theme == "abstract"
                else from_commons(theme, short, lib, known_titles=known, spent=spent))
        doc["images"].extend(rows)
        known.update(r.get("title") or "" for r in rows)
        added += len(rows)
        save_index(lib, doc)
    print(f"fill: +{added} new still(s) -> {lib} (total {len(doc['images'])})")
    return 0


def reindex(lib: Path, log=print) -> dict:
    """Rebuild the index from the files on disk, one row per file.

    The index can lie: a fill that reused `s000.jpg` appended a row for a picture
    that was never written, so 133 city rows named 14 files and an MV asking for
    78 stills got 15. Disk is the truth; a row that cannot be opened is not a
    picture. Metadata (licence, credit, uses) is carried over from the old row
    when the file name still matches.
    """
    from PIL import Image  # noqa: PLC0415

    idx = lib / "index.json"
    old_rows = {}
    if idx.exists():
        try:
            for r in json.loads(idx.read_text(encoding="utf-8")).get("images", []):
                old_rows.setdefault(r.get("file"), r)
        except (OSError, ValueError):
            pass
    rows, dropped = [], 0
    for f in sorted(lib.rglob("*")):
        if f.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            continue
        rel = f.relative_to(lib).as_posix()
        try:
            with Image.open(f) as im:
                w, h = im.size
        except Exception:  # noqa: BLE001 - an unreadable file is not a picture
            dropped += 1
            continue
        theme = rel.split("/")[0] if "/" in rel else "abstract"
        prev = old_rows.get(rel) or {}
        rows.append({
            "id": prev.get("id") or f"{theme}-{len(rows):04d}",
            "theme": theme, "file": rel, "w": w, "h": h,
            "title": prev.get("title") or f.stem,
            "licence": prev.get("licence"), "credit": prev.get("credit"),
            "origin": prev.get("origin") or "local",
            "uses": prev.get("uses") or 0,
        })
    save_index(lib, {"images": rows})
    log(f"reindex: {len(rows)} picture(s) on disk, {dropped} unreadable dropped")
    return {"images": rows}


def cmd_stats(a) -> int:
    lib = library()
    doc = load_index(lib)
    by: dict[str, int] = {}
    for r in doc["images"]:
        by[r.get("theme") or "?"] = by.get(r.get("theme") or "?", 0) + 1
    print(f"library: {lib}")
    print(f"total  : {len(doc['images'])}")
    for t in sorted(by):
        print(f"  {t:10s} {by[t]}")
    sub4k = [r for r in doc["images"] if max(r.get("w") or 0, r.get("h") or 0) < MIN_W]
    print(f"below 4K: {len(sub4k)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fill", help="add 4K stills to the library")
    f.add_argument("--theme", default="horror", choices=sorted(THEMES))
    f.add_argument("--all", action="store_true", help="every theme")
    f.add_argument("--want", type=int, default=20)
    f.add_argument("--topup", action="store_true",
                   help="only fill up to --want instead of adding --want more")
    f.set_defaults(func=cmd_fill)
    s = sub.add_parser("stats", help="counts per theme")
    s.set_defaults(func=cmd_stats)
    r = sub.add_parser("reindex", help="rebuild the index from the files on disk")
    r.set_defaults(func=lambda a: (reindex(library()), 0)[1])
    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    raise SystemExit(main())
