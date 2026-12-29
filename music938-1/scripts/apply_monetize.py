#!/usr/bin/env python3
"""Append the monetization block to every live upload that lacks it.

`release.py` adds the Shopee/social footer to *new* uploads, but the 20 videos
that went up before the affiliate link existed have no footer, so the link
reaches nobody. This walks the uploads playlist and patches each description.

Idempotent: a description that already carries the affiliate link is skipped, so
a second run changes nothing. Writes only with --apply; the current values are
saved to work/monetize-backup.json (merged, never overwritten) so it is
reversible.

Usage:
  python3 scripts/apply_monetize.py            # dry run, print the diff
  python3 scripts/apply_monetize.py --apply    # write
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent / "ops"))
sys.path.insert(0, str(ROOT / "scripts"))

import monetize  # noqa: E402
import metadata_guard  # noqa: E402
import yt_auth  # noqa: E402

CHANNEL = "ch3"
CHANNEL_ID = "UCm44BjAn03ruOF-WaA3ZRww"
BACKUP = ROOT / "work" / "monetize-backup.json"
MAX_DESC = 4900


def upload_ids(token: str) -> list[str]:
    st, ch = yt_auth._request(
        f"https://www.googleapis.com/youtube/v3/channels?part=contentDetails&id={CHANNEL_ID}",
        headers={"Authorization": f"Bearer {token}"})
    if st != 200:
        yt_auth.raise_for("channels", st, ch)
    items = ch.get("items") or []
    if not items:
        raise yt_auth.ApiError("channels", st, {"error": {
            "message": f"channel {CHANNEL_ID} returned no items"}})
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], None
    while True:
        url = ("https://www.googleapis.com/youtube/v3/playlistItems"
               f"?part=snippet&playlistId={uploads}&maxResults=50")
        if page:
            url += f"&pageToken={page}"
        st, pl = yt_auth._request(url, headers={"Authorization": f"Bearer {token}"})
        if st != 200:
            yt_auth.raise_for("playlistItems", st, pl)
        ids += [i["snippet"]["resourceId"]["videoId"] for i in pl.get("items", [])]
        page = pl.get("nextPageToken")
        if not page:
            return ids


def playlist_ids(token: str) -> list[str]:
    """Only the channel's own playlists are editable; Liked/Uploads are not."""
    ids, page = [], None
    while True:
        url = ("https://www.googleapis.com/youtube/v3/playlists?part=id"
               f"&channelId={CHANNEL_ID}&maxResults=50")
        if page:
            url += f"&pageToken={page}"
        _, r = yt_auth._request(url, headers={"Authorization": f"Bearer {token}"})
        ids += [it["id"] for it in r["items"]]
        page = r.get("nextPageToken")
        if not page:
            return ids


def patch_playlists(token: str, link: str, block: str, apply: bool) -> int:
    """The three channel playlists are a discovery surface with no footer."""
    ids = playlist_ids(token)
    _, r = yt_auth._request(
        "https://www.googleapis.com/youtube/v3/playlists?part=snippet&id=" + ",".join(ids),
        headers={"Authorization": f"Bearer {token}"})
    changed = 0
    for it in r["items"]:
        sn = it["snippet"]
        desc = sn.get("description", "")
        new = monetize.refresh_description(desc, "youtube")
        if new == desc:
            # The playlist already carries our CTA but not the full footer block.
            # Append it only when the affiliate link is absent, or every run
            # appends another copy of the footer (the "6 to update" loop).
            if link and link in desc:
                continue
            new = (desc.rstrip() + "\n" + block)[:4900]
        if new == desc or (link and link in desc and new == desc):
            continue
        print(f"  + playlist {it['id']}  {sn['title'][:48]}")
        changed += 1
        if not apply:
            continue
        sn["description"] = new[:4900]
        code, resp = yt_auth._request(
            "https://www.googleapis.com/youtube/v3/playlists?part=snippet",
            data=json.dumps({"id": it["id"], "snippet": sn}, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8"},
            method="PUT")
        if code != 200:
            print(f"    FAILED {code}: {str(resp)[:160]}")
    return changed


def _arg_int(name: str, default: int = 0) -> int:
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            try:
                return int(sys.argv[i + 1])
            except ValueError:
                pass
    return default


def _view_count(item: dict) -> int:
    try:
        return int((item.get("statistics") or {}).get("viewCount", 0))
    except (TypeError, ValueError):
        return 0


def _kind(item: dict) -> str:
    """The metadata_guard kind: compilation, song or short.

    Only a clear `รวมเพลง` title is called a compilation. Misclassifying a song
    as one would make the guard demand `00:00` chapters and block a valid upload;
    the other direction merely skips the chapter check, so err toward song/short.
    """
    title = item["snippet"]["title"]
    if _is_longform(item):
        return "compilation" if "รวมเพลง" in title else "song"
    return "short"


def _is_longform(item: dict) -> bool:
    """True for a song or a compilation, False for a Short.

    ISO-8601 duration: a Short is under a minute (`PT58S`), a song is `PT3M12S`
    and a compilation is `PT57M`. Anything with an `M` or an `H` is long-form.
    """
    dur = (item.get("contentDetails") or {}).get("duration", "")
    body = dur.split("T", 1)[1] if "T" in dur else ""
    return "M" in body or "H" in body


def _lyric_for_title(title: str) -> str:
    """The lyric block for a live video, matched by its Thai title.

    An upload's title is `<TITLE> — <tagline>…`, so match on the song title
    prefix and take the longest match: "รักที่มากกว่า" and "รักที่" are different
    songs, and the shorter one would otherwise shadow the longer. Returns "" when
    no lyric file matches, so a compilation or an outside upload is left alone.
    """
    import release
    best, block = "", ""
    for slug in release.all_slugs():
        t = release.parse_lyrics(slug).get("TITLE", "")
        if t and title.startswith(t) and len(t) > len(best):
            best = t
            block = release.lyric_block(slug)
    return block if best else ""


_URL_RE = re.compile(r"https?://[^\s)>\]]+")
_TAG_RE = re.compile(r"#[^\s#]+")
RETIRED_HANDLE = "@aerismusicth"
LIVE_HANDLE = "@ourroommusic"


def _repair_description(desc: str) -> str:
    """Clean a legacy description in place so it clears the metadata floor.

    The pre-2026-12 uploads carry the old scaffold twice: a dead @aerismusicth
    subscribe, the same Shopee and Facebook URLs repeated, and two hashtag lines
    (10-15 tags). Appending the current footer cannot fix that — it leaves the
    dead handle and the duplicates — so `--repair` rebuilds the scaffolding
    deterministically:

    - re-point the retired handle at the live channel (keeps the subscribe ask),
    - drop exact duplicate lines and repeated URLs (keep the first),
    - cap hashtags to the floor's maximum (keep the first N, in order),
    - drop a section header left with nothing under it, and dangling "👉".

    It only removes repetition and dead links; the body (chapters, lyric, hook)
    is never rewritten, so a live video cannot lose its content.
    """
    desc = desc.replace(RETIRED_HANDLE, LIVE_HANDLE)
    lines = desc.splitlines()

    seen: set[str] = set()
    deduped: list[str] = []
    for ln in lines:
        key = ln.strip()
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        deduped.append(ln)

    seen_urls: set[str] = set()

    def _one_url(m: re.Match) -> str:
        u = m.group(0)
        if u in seen_urls:
            return ""
        seen_urls.add(u)
        return u

    deduped = [_URL_RE.sub(_one_url, ln) for ln in deduped]

    tag_cap = metadata_guard.HASHTAG_RANGE[1]
    seen_tags: set[str] = set()

    def _cap_tag(m: re.Match) -> str:
        t = m.group(0)
        if t in seen_tags or len(seen_tags) >= tag_cap:
            return ""
        seen_tags.add(t)
        return t

    deduped = [_TAG_RE.sub(_cap_tag, ln).rstrip() for ln in deduped]

    out: list[str] = []
    for i, ln in enumerate(deduped):
        if ln.strip().endswith(":") and (i + 1 >= len(deduped) or not deduped[i + 1].strip()):
            continue
        out.append(ln)

    txt = "\n".join(out)
    txt = re.sub(r"Facebook:\s*·\s*", "", txt)
    txt = re.sub(r"(?m)👉\s*$", "", txt)
    txt = re.sub(r"[ \t]+\n", "\n", txt)
    return re.sub(r"\n{3,}", "\n\n", txt).strip()


def _gate(title: str, desc: str, kind: str, repair: bool) -> list[str]:
    """The floor to enforce. A repair rewrites only the description, so it is
    judged on the description; the normal path judges the whole snippet."""
    if repair:
        return metadata_guard.description_problems(desc, kind)
    return metadata_guard.problems(title, desc, kind)


def main() -> int:
    apply = "--apply" in sys.argv
    repair = "--repair" in sys.argv
    # Cap how many videos this run rewrites. A write costs ~50 quota units, so
    # on a day the release already spent the 10,000 the backfill must stop rather
    # than turn every remaining PUT into a 403. `--limit` bounds the work,
    # `--write-budget` bounds the writes (0 = no explicit bound).
    limit = _arg_int("--limit", 0)
    write_budget = _arg_int("--write-budget", 5)
    token = yt_auth.access_token(CHANNEL)
    ids = upload_ids(token)
    print(f"{len(ids)} uploads on the channel")

    backup: dict = {}
    if BACKUP.exists():
        backup = json.loads(BACKUP.read_text(encoding="utf-8"))

    link = monetize.link("youtube")
    block = monetize.block("song")
    if not block.strip():
        raise SystemExit("no monetization links configured — nothing to add")

    changed = skipped = writes = blocked = 0
    # Gather every upload before touching any: `--top` ranks by views across the
    # whole channel, which an inline per-page loop cannot do (it would only see
    # one page of 50 at a time).
    items: list[dict] = []
    for i in range(0, len(ids), 50):
        _, v = yt_auth._request(
            "https://www.googleapis.com/youtube/v3/videos?part=snippet,contentDetails,statistics&id="
            + ",".join(ids[i:i + 50]),
            headers={"Authorization": f"Bearer {token}"})
        items += v.get("items", [])

    top = _arg_int("--top", 0)
    if top:
        items.sort(key=_view_count, reverse=True)
        items = items[:top]
        print(f"top {top} by views:")
        for it in items:
            print(f"  {_view_count(it):>7}  {it['id']}  {it['snippet']['title'][:50]}")

    for it in items:
        if limit and changed >= limit:
            break
        sn = it["snippet"]
        desc = sn.get("description", "")
        # Long-form uploads get the paid offer; Shorts do not (their
        # description is barely read and a pitch there reads as spam).
        longform = _is_longform(it)
        if repair:
            # A legacy description is cleaned in place; the footer is only
            # appended when the affiliate link is genuinely absent.
            new = _repair_description(desc)
            if link and link not in new:
                new = (new.rstrip() + "\n" + block)[:MAX_DESC]
        else:
            # `refresh` re-points an old homepage link at the current product
            # link and lifts the CTA above the fold; `link in desc` alone would
            # skip those videos even though they carry the wrong link.
            new = monetize.refresh_description(desc, "youtube", with_offer=longform)
            if link in desc and new == desc:
                skipped += 1
                continue
            if new == desc:
                new = (desc.rstrip() + "\n" + block)[:MAX_DESC]
            if longform and new == desc:
                new = (desc.rstrip() + monetize.commission_block())[:MAX_DESC]
            # The lyric is the searchable body a song upload lacks (search was
            # 0% of views, 2026-11-13). Add it once, only to long-form songs, and
            # only when the title matches a lyric file — a compilation is left
            # alone. The `📝 เนื้อเพลง` marker makes the check idempotent.
            if longform and "📝 เนื้อเพลง" not in new:
                ly = _lyric_for_title(sn["title"])
                if ly:
                    new = (new.rstrip() + f"\n\n📝 เนื้อเพลง\n\n{ly}")[:MAX_DESC]
        if new == desc:
            skipped += 1
            continue
        # K (2026-12-29): nothing ships below the metadata floor. Guard the new
        # description before any write; a video that cannot pass is left as-is
        # and reported, never pushed with a broken description.
        kind = _kind(it)
        bad = _gate(sn["title"][:100], new[:MAX_DESC], kind, repair)
        if bad:
            print(f"  x {it['id']}  guard refused: {'; '.join(bad)}")
            blocked += 1
            continue
        print(f"  + {it['id']}  {sn['title'][:48]}")
        changed += 1
        if not apply:
            continue
        if write_budget and writes >= write_budget:
            print("    (write budget reached — re-run for the rest)")
            continue
        backup.setdefault(it["id"], {"description": desc})
        sn["description"] = new
        code, resp = yt_auth._request(
            "https://www.googleapis.com/youtube/v3/videos?part=snippet",
            data=json.dumps({"id": it["id"], "snippet": sn},
                            ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8"},
            method="PUT")
        if code != 200:
            print(f"    FAILED {code}: {str(resp)[:160]}")
            if code == 403:
                print("    quota exhausted — stopping")
                break
        else:
            writes += 1

    if apply:
        BACKUP.parent.mkdir(parents=True, exist_ok=True)
        BACKUP.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"backup -> {BACKUP} ({len(backup)} entries)")
    print(f"{changed} to update, {skipped} already carry the link"
          + (f", {blocked} refused by metadata_guard" if blocked else "")
          + ("" if apply else "  (dry run — pass --apply)"))

    # `--top` is a video-only slice; leaving the playlists alone keeps a ranked
    # run from touching a surface it did not rank.
    if top:
        return 0

    print("playlists:")
    pl = patch_playlists(token, link, block, apply)
    print(f"{pl} playlist(s) to update")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
