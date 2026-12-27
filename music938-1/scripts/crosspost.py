#!/usr/bin/env python3
"""Cross-post the pack's vertical Shorts to Facebook Reels and TikTok.

The pack already renders 57 9:16 Shorts (make_short.py) for the YouTube
discovery rail. Those same files are what Reels and TikTok want, so this rail
re-uses them instead of re-rendering. It drives the signed-in cloud desktop:
neither app offers a free posting API for this account, so a real browser is the
only free route (Rule #1 — free only).

Posting is not a render: a wrong caption or a duplicate is visible to the
audience, so this is deliberately conservative.

  * The queue is a file (work/crosspost-queue.json), one item per
    (platform, short). It is built from what is already on disk.
  * `--plan` prints what would post; `--post` actually posts; `--limit N` caps a
    run so a bad first attempt cannot flood a feed.
  * A posted item is recorded in work/crosspost-state.json and never re-posted.
  * If the desktop is not signed in to that platform, the item stays pending and
    is reported — never silently marked done.

Usage:
    python3 scripts/crosspost.py --plan
    python3 scripts/crosspost.py --probe            # is the desktop signed in?
    python3 scripts/crosspost.py --post --platform tiktok --limit 1
    python3 scripts/crosspost.py --status
"""
from __future__ import annotations

import argparse
import calendar
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT.parent / "aeris938-1" / "scripts"))
sys.path.insert(0, str(ROOT.parent / "ops"))  # fb_graph / tiktok_api live here

import browser as B  # noqa: E402
import genres  # noqa: E402  (the genre gate: FUN ONLY)
import monetize  # noqa: E402
import release  # noqa: E402
from branding import NAME as BRAND, HANDLE  # noqa: E402

try:  # the headless API posters; absent only on a very old checkout
    import fb_graph  # noqa: E402
except Exception:  # noqa: BLE001
    fb_graph = None
try:
    import tiktok_api  # noqa: E402
except Exception:  # noqa: BLE001
    tiktok_api = None

WORK = ROOT / "work"
SHORTS = ROOT / "library" / "shorts"
AFF_SHORTS = ROOT / "library" / "affiliate"
SURREAL = ROOT / "library" / "surreal"
CONCERT = ROOT / "library" / "concert"
MOODS = ROOT / "library" / "moods"
COVERS = ROOT / "library" / "covers"
QUEUE = WORK / "crosspost-queue.json"

# How far apart freshly merged items are spread through the backlog. At the
# per-surface cadence (~11-12 posts/day at a 2 h gap) one item every 8 positions
# reaches the first new clip in about a day, so a newly rendered lane is live now
# rather than weeks out; see `merge_queue`. A lane that must *lead* the feed
# (the surreal exhibits) is not left to this — `promote_surreal` moves it to the
# front; see `crosspost.py --promote-surreal`.
NEW_FORMAT_EVERY = 8
STATE = WORK / "crosspost-state.json"

# The upload entry points. Kept here so a UI change is a one-line fix.
#
# Facebook posts through the Page-scoped Reels composer in Meta Business Suite.
# The plain `facebook.com/reels/create/` composer posts as the personal profile,
# which is not the brand surface, so it is deliberately not used.
# The Page id is the public one (61595890900382), the same one profile_setup.py
# and social_stats.py use. It is NOT the Business Suite asset id
# (1349201551618019) that appears in the composer URL: building the Reels list
# from the asset id yields "page not available" and the post URL can never be
# read back. Verified 2026-11-04.
FACEBOOK_PAGE_ID = "61595890900382"
FACEBOOK_ASSET_ID = "1349201551618019"

PLATFORMS = {
    "tiktok": {
        "label": "TikTok",
        "upload": "https://www.tiktok.com/tiktokstudio/upload?from=upload",
        "login_marker": "tiktok.com/login",
        "state_key": "tiktok",
    },
    "facebook": {
        "label": "Facebook Reels (Page)",
        "upload": ("https://business.facebook.com/latest/reels_composer/"
                   f"?ref=biz_web_home_create_reel&asset_id={FACEBOOK_ASSET_ID}"),
        "login_marker": "/login",
        # A distinct state key: the 60 Reels posted before the Page existed went
        # to the personal profile, so they must not count as Page posts.
        "state_key": "facebook-page",
    },
}


# --- captions ---------------------------------------------------------------

# Cross-promotion: the four surfaces are one audience split across apps, so a
# viewer who found us on one is told where the others are. Handles, not links —
# a raw URL in a caption reads as spam and Facebook suppresses it.
YOUTUBE_HANDLE = HANDLE
TIKTOK_HANDLE = "@aeris.music4"


def caption(slug: str, platform: str, hook: int = 0, kind: str = "song") -> str:
    h = release.parse_lyrics(slug)
    title = h.get("TITLE", slug)
    tagline = release.TAGLINE.get(h.get("MOOD", "calm"), release.TAGLINE["calm"])
    # A karaoke clip of a song would otherwise caption exactly like that song's
    # first-hook Short — same title, same tagline, same ask — which reads as a
    # duplicate post and the "captions are all distinct" test catches it. It is a
    # different offer (sing along vs listen), so it gets its own series label and
    # its own ask.
    if kind == "karaoke":
        series = f"{title} | คาราโอเกะร้องตาม"
        ask = "🎤 อยากลองร้องไหม? กดบันทึกไว้ร้องตามได้เลย"
    elif kind == "lyric":
        # A synced lyric reel (ops/lyric_reel.py): one clip per song, the hook
        # with the words on screen at their real sung time. Its own label and ask
        # so it never captions like the plain hook Short of the same song.
        series = f"{title} | เนื้อเพลงขึ้นจอ"
        ask = "🎤 ร้องตามได้ไหม? เนื้อขึ้นตรงจังหวะเลย"
    else:
        # The 2026-11-05 advisor panel (3/3): the numbered "(ท่อน N)" tag made the
        # profile read as "part N of 3" of the same clip. It is replaced by the
        # series label, which is the recurring reason to watch; the chorus still
        # differs between the three files.
        series = f"{title} | {release.hook_title(hook or 1)}"
        # A different prompt per chorus, so the three files of one song are three
        # distinct posts rather than three copies. See release.HOOK_ANGLES.
        ask = release.hook_angle(hook or 1)
    if platform == "facebook":
        # Reels leans on fewer hashtags than TikTok; spend the words on the hook.
        # The caption carries the Page's own Shopee tracking link (Sub_id
        # "facebook") so a Reel's sale is attributed to Facebook. Both surfaces
        # truncate the caption, so the product link and the follow ask sit in the
        # first two lines and the hashtags go last.
        shopee = monetize.link("facebook")
        offer = monetize.offer_line()
        return (f"{series}\n"
                f"🎵 {tagline}\n"
                f"{release.LABEL}\n"
                f"❤️ กดติดตามเพจ · ของน่าซื้อ 👉 {shopee}\n"
                + (f"{offer}\n" if offer else "") +
                f"🎬 ดูใหม่ทุกวัน: YouTube {YOUTUBE_HANDLE} · TikTok {TIKTOK_HANDLE}\n"
                f"💬 {ask}\n"
                f"#เพลงไทย #เพลงใหม่ #ร้องต่อไหม #ห้องเพลงของเรา #ค่ายเพลงAI")
    shopee = monetize.link("tiktok")
    return (f"{series}\n"
            f"🎵 {tagline}\n"
            f"{release.LABEL}\n"
            f"🎧 กดติดตาม · ของน่าซื้อ 👉 {shopee}\n"
            f"🎬 ฟังเต็ม ๆ ได้ที่ YouTube {YOUTUBE_HANDLE} · เพจ FB {BRAND}\n"
            f"💬 {ask}\n"
            f"#fyp #เพลงไทย #เพลงใหม่ #ร้องต่อไหม #TikTokเพลงไทย #ค่ายเพลงAI")


def photo_caption(slug: str, platform: str = "facebook") -> str:
    """Caption for a single-photo post (a song's cover art).

    A photo is the visual identity of the song, not another cut of the clip, so
    it leads with the title and the artwork and asks for the follow rather than
    replaying the Reel's chorus prompt. Distinct from the song's Reel caption on
    purpose, so the two do not read as a duplicate post.
    """
    h = release.parse_lyrics(slug)
    title = h.get("TITLE", slug)
    tagline = release.TAGLINE.get(h.get("MOOD", "calm"), release.TAGLINE["calm"])
    shopee = monetize.link("facebook")
    offer = monetize.offer_line()
    return (f"🎨 {title}\n"
            f"🎵 {tagline}\n"
            f"{release.LABEL}\n"
            f"❤️ กดติดตามเพจ ฟังเพลงใหม่ทุกวัน\n"
            + (f"{offer}\n" if offer else "") +
            f"🎧 ฟังเต็ม ๆ: YouTube {YOUTUBE_HANDLE} · TikTok {TIKTOK_HANDLE}\n"
            f"🛒 ของน่าซื้อ 👉 {shopee}\n"
            f"#เพลงไทย #เพลงใหม่ #ห้องเพลงของเรา #ค่ายเพลงAI")


def text_caption(prompt: dict, platform: str = "facebook") -> str:
    """Caption for a text-only status: the page talking, not selling.

    A Page whose feed is only Reels and covers reads as a catalogue. A plain
    question is the one post that invites a comment, which is what a new page
    needs most (K: "must use ideas to build the page"). No link, no ask — a
    question is answerable, so the reader answers.
    """
    return (f"{prompt['text']}\n"
            f"💬 พิมพ์บอกได้เลย\n"
            f"#ห้องเพลงของเรา #เพลงไทย #เพลงใหม่")


def link_caption(product: dict, platform: str = "facebook") -> str:
    """Caption for a link post: the product card as a clickable link.

    The link post is the one format whose whole job is the click, so it leads
    with the buying points and the URL and carries the mandatory disclosure. At
    most one a day (see `_link_ok`), so the feed does not become an ad wall.
    """
    title = product["title"]
    price = product.get("price", "")
    bullets = " · ".join(product.get("bullets", [])[:3])
    url = monetize.link("facebook")
    stag = "#" + product.get("search", "หูฟังบลูทูธ").replace(" ", "")
    return (f"🛒 {title} {price}".strip() + "\n"
            f"• {bullets}\n"
            f"👉 ดูราคา/สั่งซื้อ: {url}\n"
            f"⚠️ โฆษณา · ได้ค่าคอมมิชชันจากการซื้อผ่านลิงก์นี้\n"
            f"🎵 เพลงจาก {BRAND}\n"
            f"{stag} #หูฟังบลูทูธ #Shopee #ห้องเพลงของเรา")


def refresh_captions() -> int:
    """Rewrite the pending captions in the committed queue, leave posted ones.

    The queue is a committed artifact, so a caption change has to be applied to
    it in place — `--rebuild-queue` would enumerate `library/shorts/`, which is
    gitignored and empty on a fresh pod, and silently drop the backlog. Only
    items not yet posted are touched, so a past post keeps the caption it went
    out with. Returns the number of captions changed.
    """
    if not QUEUE.exists():
        return 0
    queue = json.loads(QUEUE.read_text(encoding="utf-8"))
    posted = load_state().get("posted", {})
    changed = 0
    for item in queue:
        if item["id"] in posted:
            continue
        if item.get("kind") == "affiliate":
            # A product card's caption comes from the affiliate module, not from
            # a lyric header, so it must be rebuilt through that path.
            try:
                import make_affiliate_short as aff
                by_id = {p["id"]: p for p in aff.load_products()}
                product = by_id.get(item["slug"])
                want = aff.caption(product, item["platform"]) if product else item["caption"]
            except ImportError:
                want = item["caption"]
        elif item.get("kind") == "photo":
            want = photo_caption(item["slug"], item["platform"])
        elif item.get("kind") == "surreal":
            try:
                import surreal
                want = surreal.caption(item["slug"], item["platform"])
            except ImportError:
                want = item["caption"]
        elif item.get("kind") == "concert":
            try:
                import concert
                want = concert.caption(item["slug"], item["platform"])
            except ImportError:
                want = item["caption"]
        elif item.get("kind") == "mood":
            try:
                want = mood_caption(item["slug"], item["platform"])
            except Exception:  # noqa: BLE001
                want = item["caption"]
        elif item.get("kind") == "text":
            by_id = {p["id"]: p for p in json.loads(
                (ROOT / "content" / "page-prompts.json").read_text(encoding="utf-8"))} \
                if (ROOT / "content" / "page-prompts.json").exists() else {}
            prompt = by_id.get(item["slug"])
            want = text_caption(prompt) if prompt else item["caption"]
        elif item.get("kind") == "link":
            try:
                import make_affiliate_short as aff
                by_id = {p["id"]: p for p in aff.load_products()}
                product = by_id.get(item["slug"])
                want = link_caption(product) if product else item["caption"]
            except ImportError:
                want = item["caption"]
        else:
            # The committed backlog predates the `kind` field, so infer it from
            # the video path rather than defaulting every item to a song caption.
            kind = item.get("kind") or (
                "karaoke" if "short-karaoke-" in Path(item["video"]).stem else "song")
            want = caption(item["slug"], item["platform"], item.get("hook", 0), kind)
            item["kind"] = kind
        if item.get("caption") != want:
            item["caption"] = want
            changed += 1
    if changed:
        QUEUE.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    return changed


# --- queue ------------------------------------------------------------------

def _slug_of(short: Path) -> str:
    # short-song-h1-01-khon-di-thi-chak-pai -> 01-khon-di-thi-chak-pai
    # short-karaoke-01-khon-di-thi-chak-pai -> 01-khon-di-thi-chak-pai
    stem = short.stem
    for prefix in ("short-song-", "short-karaoke-"):
        if stem.startswith(prefix):
            stem = stem[len(prefix):]
            break
    return re.sub(r"^h\d+-", "", stem)


def _hook_of(stem: str) -> int:
    """short-song-h2-01-... -> 2. The chorus index a Short was cut from.

    A karaoke Short carries no hook index (one per song), so it returns 0 and
    the caption falls back to the karaoke series label.
    """
    m = re.match(r"short-(?:song|karaoke)-h(\d+)-", stem)
    return int(m.group(1)) if m else 0


def _kind_of(short: Path) -> str:
    """`karaoke` for a sing-along clip, `song` otherwise."""
    return "karaoke" if short.stem.startswith("short-karaoke-") else "song"


def _genre_ok(it: dict) -> bool:
    """Is this queue item's song in a publishable genre?

    A non-song format (photo, text, link) has no song and always passes. A song
    item is judged on its own `slug` when the queue carries one, otherwise on
    the file name. Anything unresolvable is treated as *not* publishable: the
    twenty เพื่อชีวิต originals carry no genre header, and assuming them safe is
    how two of them shipped on 2026-11-19.
    """
    kind = it.get("kind") or "song"
    if kind not in ("song", "karaoke", "surreal", "concert", "mood"):
        return True
    # A mood clip is scenery, not a song: it has no lyric file, so asking the
    # genre gate about it can only answer "unknowable". Judge songs as songs.
    if kind == "mood":
        return True
    slug = it.get("slug") or genres.resolve_slug(os.path.basename(it.get("file") or ""))
    return bool(slug) and genres.publishable(slug)[0]


def interleave(primary: list[dict], secondary: list[dict], every: int,
               chunk: int = 1, spread: bool = False) -> list[dict]:
    """Fold `secondary` into `primary` so it is reached in days, not weeks.

    Appending the product cards put them behind every song Short, and at
    `DAILY_CAP` per surface that is an ~11-day wait before the first
    revenue-bearing post — the opposite of the goal. One card pair is inserted
    after every `every` items of `primary`.

    `spread` widens the stride so the secondary covers the *whole* primary
    instead of running out part-way. A fixed `every` assumes the two lists grow
    together, and they do not: with 32 cover photos and a 279-item queue a
    stride of 3 spent every photo in the first 138 slots and left the last 140
    items with none, so the feed's tail read as wall-to-wall Reels. Only formats
    that must be *evenly distributed* (the cover photos) ask for it; a format
    that must land *early* (affiliate cards) keeps the fixed stride on purpose.
    """
    if every < 1:
        raise ValueError("every must be >= 1")
    if spread and secondary:
        every = max(every, len(primary) // len(secondary))
    out, si = [], 0
    for i, item in enumerate(primary):
        out.append(item)
        if (i + 1) % every == 0 and si < len(secondary):
            out.extend(secondary[si:si + chunk])
            si += chunk
    out.extend(secondary[si:])
    return out


def song_items() -> list[dict]:
    """The song-chorus Shorts, one per surface. The supporting layer now.

    These used to be the whole FB/TK rotation. K (2026-11-09) had the old system
    torn down in favour of the absurd exhibit, so they are folded in as the varied
    layer behind it rather than leading the queue.
    """
    items = []
    for short in sorted(SHORTS.glob("short-*.mp4")):
        slug = _slug_of(short)
        # A Short whose song has no lyric file cannot be captioned, and
        # `caption` raises rather than returning a placeholder. One such file
        # took down the whole rail: `short-bank-song-19-...` (a bank clip the
        # release routed into shorts/ on 2026-11-19) made `build_queue` throw
        # FileNotFoundError, so nothing posted on either surface and the suite
        # died mid-run instead of reporting. A file we cannot caption is a file
        # we cannot post, so skip it and keep the rest of the queue.
        if not (release.LYRICS / f"{slug}.txt").exists():
            continue
        rel = str(short.relative_to(ROOT))
        hook = _hook_of(short.stem)
        kind = _kind_of(short)
        for platform, cfg in PLATFORMS.items():
            items.append({
                "id": f"{cfg['state_key']}:{short.stem}",
                "platform": platform,
                "slug": slug,
                "hook": hook,
                "kind": kind,
                "video": rel,
                "caption": caption(slug, platform, hook, kind),
            })
    return items


def lyric_items() -> list[dict]:
    """Synced lyric reels (ops/lyric_reel.py) as queue items, one per surface.

    A lyric reel is one clip per song (hook 0), not the three hook variants a
    Short has, so it never reads as "part N". Its caption carries its own series
    label and ask, so it is a distinct post from the plain hook Short of the same
    song. A song whose lyric file is missing cannot be captioned, so it is skipped
    like an uncaptionable Short.
    """
    items = []
    for reel in sorted((ROOT / "library" / "vertical").glob("lyric-*.mp4")):
        slug = reel.stem[len("lyric-"):]
        if not (release.LYRICS / f"{slug}.txt").exists():
            continue
        rel = str(reel.relative_to(ROOT))
        for platform, cfg in PLATFORMS.items():
            items.append({
                "id": f"{cfg['state_key']}:lyric-{slug}",
                "platform": platform,
                "slug": slug,
                "hook": 0,
                "kind": "lyric",
                "video": rel,
                "caption": caption(slug, platform, 0, "lyric"),
            })
    return items


def build_queue() -> list[dict]:
    """The FB/TK queue, led by the new absurd-exhibit format.

    K (2026-11-09): tear down the old rotation and adopt the new format. So the
    exhibit is the primary lane — it leads the queue and is the largest share —
    and the song Shorts, the mood beds and the funnel formats fold in behind it.
    The lead matters because the committed queue is what actually posts, and an
    appended lane (how the exhibits arrived before) sat weeks out and never ran.

    K (2026-11-09, later): add the live-concert lane, so the queue now leads with
    two new formats. The concert takes alternate with the exhibits near the top
    (one every third item), then the song Shorts, the mood beds and the funnel
    formats fold in behind them.
    """
    # The new format leads. One exhibit after every item of the song layer, so the
    # two alternate and an exhibit is reached within the first post of a run.
    base = interleave(surreal_items(), song_items(), every=1, chunk=1)
    # The concert takes are the second new format: folded in one after every third
    # item of the exhibit/song stream, so a live take is reached on the first day
    # while the two new lanes share the top of the feed.
    base = interleave(base, concert_items(), every=3, chunk=1)
    if not FEED_FORMATS:
        return base
    # The mood clips — the real-instrument beds K approved (2026-11-09) — one at a
    # time and spaced, so six clips that share a shape do not land as a burst.
    base = interleave(base, mood_items(), every=4, chunk=1)
    # One product card pair (both surfaces) after every 6 items — the ~25% product
    # share PLAN-30D-AI asks for, still reaching the first affiliate post on day one.
    base = interleave(base, affiliate_items(), every=6, chunk=2)
    # Facebook also gets a cover-art photo and a Shopee link post, so its feed is
    # not wall-to-wall Reels (advisor panel 2026-11-05: Reel for reach, photo for
    # identity, <=1 link a day). A photo lands after every 3 items and a link after
    # every 8, which at the post cadence is well under one link a day. The photos
    # are `spread` because there are fewer of them than queue slots: a fixed
    # stride ran them out at item 138 of 279 and the tail carried none.
    base = interleave(base, photo_items(), every=3, chunk=1, spread=True)
    # A plain question every 6 items: the one post that invites a comment, so the
    # feed reads as a page with a person behind it (K, 2026-11-18).
    base = interleave(base, text_items(), every=6, chunk=1)
    return interleave(base, link_items(), every=8, chunk=1)


def photo_items() -> list[dict]:
    """Cover-art photo posts, Facebook only.

    A photo is a feed post, not a Reel, and the TikTok API path only publishes
    video — so this format exists only where it can actually be posted. The
    image lives in `library/covers/`, gitignored like every other asset, so on a
    fresh pod the image is pulled from the media release by `fetch_media`.
    """
    items = []
    for cov in sorted(COVERS.glob("cover-*.jpg")):
        slug = cov.stem[len("cover-"):]
        items.append({
            "id": f"facebook-page:photo-{slug}",
            "platform": "facebook",
            "slug": slug,
            "hook": 0,
            "kind": "photo",
            "image": str(cov.relative_to(ROOT)),
            "caption": photo_caption(slug),
        })
    return items


def link_items() -> list[dict]:
    """Shopee link posts, Facebook only. One per product, guarded to <=1/day.

    The link post is the format whose whole job is the click, so it is the one
    that must not repeat too often; the cadence guard in `post()` enforces the
    daily ceiling on top of this spacing.
    """
    try:
        import make_affiliate_short as aff
    except ImportError:
        return []
    items = []
    for product in aff.load_products():
        items.append({
            "id": f"facebook-page:link-{product['id']}",
            "platform": "facebook",
            "slug": product["id"],
            "hook": 0,
            "kind": "link",
            "link": monetize.link("facebook"),
            "caption": link_caption(product),
        })
    return items


def text_items() -> list[dict]:
    """Text-only statuses, Facebook only: the page talking, not selling.

    K (2026-11-18): a page posts text, images, video and Reels — building it
    means all of them. A plain question is the one post that invites a comment,
    so the feed reads as a page with a person behind it instead of a catalogue.
    The prompts live in `content/page-prompts.json` (a list of {id, text}), so
    adding one is adding a line, not editing code.
    """
    path = ROOT / "content" / "page-prompts.json"
    try:
        prompts = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [{
        "id": f"facebook-page:text-{p['id']}",
        "platform": "facebook",
        "slug": p["id"],
        "hook": 0,
        "kind": "text",
        "caption": text_caption(p),
    } for p in prompts]


def affiliate_items() -> list[dict]:
    """Product-card Shorts as queue items, captioned by the affiliate module.

    A product clip is a different kind of post from a song clip, so it carries
    its own caption (the product card's, with the per-surface link) rather than
    a song caption that happens to sit under a product video. The id is stable
    (`<state_key>:aff-<product-id>`), so once posted it never re-enters.
    """
    try:
        import make_affiliate_short as aff
    except ImportError:
        return []
    if not AFF_SHORTS.exists():
        return []
    by_id = {p["id"]: p for p in aff.load_products()}
    items = []
    for clip in sorted(AFF_SHORTS.glob("short-aff-*.mp4")):
        pid = clip.stem[len("short-aff-"):]
        product = by_id.get(pid)
        if not product:
            continue
        for platform, cfg in PLATFORMS.items():
            items.append({
                "id": f"{cfg['state_key']}:{clip.stem}",
                "platform": platform,
                "slug": pid,
                "hook": 0,
                "kind": "affiliate",
                "video": str(clip.relative_to(ROOT)),
                "caption": aff.caption(product, platform),
            })
    return items


def surreal_items() -> list[dict]:
    """The absurdist "exhibit" clips, captioned by the surreal identity module.

    K (2026-11-09): the FB/TK surfaces become an unhinged art project. Each clip
    is one song turned into a moving painting, filed as an exhibit. It carries
    the museum-label caption from `surreal.py`, which is the same on both
    surfaces except for the cross-promo line, so the identity reads as one
    project and not two feeds. The id is stable (`<state_key>:surreal-<slug>`),
    so a posted exhibit never re-enters.
    """
    try:
        import surreal
    except ImportError:
        return []
    if not SURREAL.exists():
        return []
    items = []
    for clip in sorted(SURREAL.glob("surreal-*.mp4")):
        slug = clip.stem[len("surreal-"):]
        for platform, cfg in PLATFORMS.items():
            items.append({
                "id": f"{cfg['state_key']}:{clip.stem}",
                "platform": platform,
                "slug": slug,
                "hook": 0,
                "kind": "surreal",
                "video": str(clip.relative_to(ROOT)),
                "caption": surreal.caption(slug, platform),
            })
    return items


def concert_items() -> list[dict]:
    """The live-concert clips, captioned by the concert identity module.

    K (2026-11-09): the surfaces should carry songs that sound like a live show.
    Each clip is one of our own songs mixed through the hall/PA/crowd recipe
    (`concert.py`) and filmed as a stage-light take. The caption is the live-show
    identity, the same on both surfaces except the cross-promo line, so the two
    feeds read as one project. The id is stable (`<state_key>:concert-<slug>`),
    so a posted take never re-enters.
    """
    try:
        import concert
    except ImportError:
        return []
    if not CONCERT.exists():
        return []
    items = []
    for clip in sorted(CONCERT.glob("concert-*.mp4")):
        slug = clip.stem[len("concert-"):]
        for platform, cfg in PLATFORMS.items():
            items.append({
                "id": f"{cfg['state_key']}:{clip.stem}",
                "platform": platform,
                "slug": slug,
                "hook": 0,
                "kind": "concert",
                "video": str(clip.relative_to(ROOT)),
                "caption": concert.caption(slug, platform),
            })
    return items


def mood_caption(mood: str, platform: str) -> str:
    """Caption for a mood clip.

    A mood clip is instrumental, so there are no lyrics to quote and no chorus
    prompt to reuse; the caption sells the *feeling* and the listening occasion
    instead. Both surfaces carry the Shopee link and the AI-performance
    disclosure, because the music is a synthetic performance of a written
    arrangement (COMPLIANCE.md) even though the instruments are real.
    """
    import make_mood_short as M  # noqa: PLC0415

    info = M.MOODS[mood]
    title = f"เพลง{info['name']} (เครื่องดนตรีจริง)"
    if platform == "facebook":
        shopee = monetize.link("facebook")
        return (f"🎵 {title}\n"
                f"🎧 {info['tagline']}\n"
                f"{M.AI_NOTE}\n"
                f"❤️ กดติดตามเพจ · ของน่าซื้อ 👉 {shopee}\n"
                f"🎬 ดูใหม่ทุกวัน: YouTube {YOUTUBE_HANDLE} · TikTok {TIKTOK_HANDLE}\n"
                f"#เพลงบรรเลง #เพลงผ่อนคลาย #ห้องเพลงของเรา #ค่ายเพลงAI")
    shopee = monetize.link("tiktok")
    return (f"🎵 {title}\n"
            f"🎧 {info['tagline']}\n"
            f"{M.AI_NOTE}\n"
            f"🎧 กดติดตาม · ของน่าซื้อ 👉 {shopee}\n"
            f"🎬 ฟังเต็ม ๆ ได้ที่ YouTube {YOUTUBE_HANDLE} · เพจ FB {BRAND}\n"
            f"#fyp #เพลงบรรเลง #เพลงผ่อนคลาย #ห้องเพลงของเรา #TikTokเพลงไทย #ค่ายเพลงAI")


def mood_items() -> list[dict]:
    """The real-instrument mood clips, captioned by `mood_caption`.

    K (2026-11-09) approved the six instrument beds and asked for clips. The id
    is stable (`<state_key>:mood-<mood>`), so a posted clip never re-enters. A
    fresh pod with no rendered clips adds none.
    """
    if not MOODS.exists():
        return []
    items = []
    for clip in sorted(MOODS.glob("mood-*.mp4")):
        mood = clip.stem[len("mood-"):]
        for platform, cfg in PLATFORMS.items():
            items.append({
                "id": f"{cfg['state_key']}:{clip.stem}",
                "platform": platform,
                "slug": mood,
                "hook": 0,
                "kind": "mood",
                "video": str(clip.relative_to(ROOT)),
                "caption": mood_caption(mood, platform),
            })
    return items


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"posted": {}}


def load_queue() -> list[dict]:
    """The queue to act on: the committed file if present, else a fresh build.

    `build_queue()` enumerates `library/shorts/`, which is gitignored and empty
    on a fresh pod — so rebuilding there yields only the handful of Shorts that
    happen to be on disk and silently drops the real backlog. The committed
    queue file is the backlog; prefer it and fall back to a build only when it
    is missing (first run, or after `--rebuild-queue`).
    """
    if QUEUE.exists():
        try:
            return json.loads(QUEUE.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return build_queue()


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def order_for(platform: str, todo: list[dict]) -> list[dict]:
    """Video before photo on the Page.

    A Reel is the one Facebook format still shown to strangers; a photo post
    reaches the followers the Page already has, which on a young Page is almost
    nobody. Same starvation the browser path had: a photo at the head spends the
    limited slot. sorted() is stable, so the rotation inside each group is
    untouched — the photos keep their order behind the video.
    """
    if platform != "facebook":
        return todo
    return sorted(todo, key=lambda it: (it.get("kind") or "song")
                  in ("photo", "link", "text"))


# The Page's own numbers decided this (2026-12-03): 3 followers, 96 views in 28
# days. A photo post reaches the three people who already follow it; a Reel is the
# one format Facebook still shows to people who do not. So the Page spends its
# daily slots on video first and keeps the photos as the filler that stops a dark
# day, rather than the other way round.
VIDEO_KINDS = {"song", "mood", "karaoke", "surreal", "affiliate"}


def video_first(items: list[dict], platform: str | None) -> list[dict]:
    """Put the Page's videos ahead of its stills; every other surface keeps order."""
    if platform != "facebook":
        return items
    return ([it for it in items if it.get("kind") in VIDEO_KINDS]
            + [it for it in items if it.get("kind") not in VIDEO_KINDS])


def pending(queue: list[dict], state: dict, platform: str | None) -> list[dict]:
    done = state.get("posted", {})
    # A refused item stays pending (the gate is not bypassed), but it must not
    # hold the head of the queue: with `--limit 1` an unreviewed clip at the front
    # consumed the only slot every hour and the surface posted nothing at all.
    # Sink it so the rotation advances; it returns once it is reviewed.
    refused = state.get("refused", {})
    # K (2026-12-01): "เพลง ภาพ ชื่อ ไม่ควรซ้ำกัน". A song has several shorts
    # (ท่อนที่ 1/2/3), so filtering by item id alone ships the same song again
    # under a new wrapper. Once a (surface, song) pair is posted, its other
    # items are spent — the song waits for a new master, not a new clip.
    spent = {(it["platform"], it.get("slug")) for it in queue if it["id"] in done}
    # K (2026-12-03): an instrumental is not a song. The queue was already
    # holding posts for masters whose vocal never rendered, so the gate has to
    # sit here too, not only in the album builder.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))
    import vocal_gate  # noqa: PLC0415

    no_voice = vocal_gate.quarantined()
    live = [it for it in queue
            if it["id"] not in done
            and it.get("slug") not in no_voice
            and (platform is None or it["platform"] == platform)
            and (it["platform"], it.get("slug")) not in spent]
    return video_first([it for it in live if it["id"] not in refused]
                       + [it for it in live if it["id"] in refused], platform)


# --- cadence ----------------------------------------------------------------

# K (2026-11-10): "ระยะห่างกัน 2 ชั่วโมง" — a steady two-hour rhythm: post, wait
# two hours, read how the clip did, post the next. This supersedes the 2026-11-09
# 2-5 h band. A small jitter (up to +15 min) keeps the feed off an exact
# metronome, which the burst analysis flagged as a tell, while still landing
# "about every two hours".
#
# 2 h -> 6 h on 2026-11-13, when K ordered the held rails fixed before release.
# The 2 h rhythm is a *volume* setting, and volume is what the measured result
# indicted: posting 4-10 clips/day produced 60 Facebook views/28 d and 0 TikTok
# likes, so ~12 posts/day per surface was flooding two surfaces that show no
# audience. The 2026-11-13 advisor panel (duck + pollinations, quorum PASS) named
# this first -- cap the pilot, stop clearing the backlog. The rhythm is still
# steady; it is just slow enough to read a result before the next post.
MIN_GAP_SECONDS = 6 * 60 * 60
MAX_GAP_SECONDS = 6 * 60 * 60 + 15 * 60

# A hard ceiling, not the pacing. At a 6 h gap a surface naturally posts ~4 times
# a day, so this sits just above that and only stops a retry storm or a manual
# burst from emptying a whole day's queue at once. Lowered 12 -> 4 with the gap
# so the cap and the rhythm agree.
DAILY_CAP = 4
# Facebook is a 4-follower page with ~0 organic reach (2026-12-25 report): two
# reels a day earn nothing. Hold it to one a day — presence kept, compute cut —
# until followers come from the YouTube/TikTok funnel. Raise this once FB shows
# real reach again.
FACEBOOK_DAILY_CAP = 1

# At most one *link* post a day. A link post is the format that reads as an ad,
# so the rule is "never two links in a row, <=1 a day"; a photo or a Reel
# between links is what keeps the feed from looking like an ad wall.
LINK_DAILY_CAP = 1


def _seed(text: str) -> int:
    """A small stable hash, so a value drawn from an id is the same on every pod.

    The same trick `surreal._seed` uses: a rebuild on a fresh pod must produce
    the identical schedule, or the cadence would drift run to run.
    """
    n = 0
    for ch in text:
        n = (n * 131 + ord(ch)) % (2 ** 31)
    return n


def _gap_for(key: str) -> int:
    """The humanised interval to wait after the post keyed by `key`.

    Drawn from the post's own id, so it is stable for that post — a re-run waits
    the same amount and the guard does not flap — yet varies post to post, which
    is what stops the feed reading as a metronome.
    """
    if MAX_GAP_SECONDS <= MIN_GAP_SECONDS:
        return MIN_GAP_SECONDS
    return MIN_GAP_SECONDS + (_seed(key) % (MAX_GAP_SECONDS - MIN_GAP_SECONDS + 1))


def _daily_cap(platform: str) -> int:
    return FACEBOOK_DAILY_CAP if platform == "facebook" else DAILY_CAP


def _last_post_key(state: dict, platform: str) -> str | None:
    """The id of the newest post on `platform`, whose id seeds the next gap."""
    sk = PLATFORMS.get(platform, {}).get("state_key", platform)
    prefix = f"{sk}:"
    best, best_t = None, -1.0
    for key, rec in state.get("posted", {}).items():
        if not key.startswith(prefix):
            continue
        try:
            t = _parse_ts(rec.get("at", ""))
        except ValueError:
            continue
        if t > best_t:
            best_t, best = t, key
    return best


def _posted_times(state: dict, platform: str) -> list[float]:
    """Epoch seconds of every successful post on `platform`, from the state file.

    Posts are keyed by the platform's *state key*, which is not always the
    platform name: Facebook Page posts live under `facebook-page`, not
    `facebook` (the 60 pre-Page posts). Keying off the raw platform name made
    the cadence guard blind to every Page post — it compared against the legacy
    personal-profile posts and let a second Reel out 45 s later.
    """
    sk = PLATFORMS.get(platform, {}).get("state_key", platform)
    prefix = f"{sk}:"
    out = []
    for key, rec in state.get("posted", {}).items():
        if not key.startswith(prefix):
            continue
        try:
            out.append(_parse_ts(rec.get("at", "")))
        except ValueError:
            continue
    return sorted(out)


def _parse_ts(s: str) -> float:
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))


def pace_ok(state: dict, platform: str, now: float | None = None,
            kind: str | None = None) -> tuple[bool, str]:
    """May one more post go out on `platform` right now?

    Returns (allowed, reason). Two rules, both from the observed burst: at least
    the *humanised* gap since the last post (~2 h, drawn from the last post's id
    so it jitters by a few minutes), and at most DAILY_CAP in the trailing 24 h. A
    `kind` of "link" adds a third: at most LINK_DAILY_CAP link posts a day,
    because that is the format that reads as an ad.
    """
    now = time.time() if now is None else now
    times = _posted_times(state, platform)
    if times:
        since = now - times[-1]
        gap = _gap_for(_last_post_key(state, platform) or f"{platform}:?")
        if since < gap:
            wait = int(gap - since)
            return False, (f"last post {int(since)}s ago; wait {wait}s "
                           f"(humanised gap {gap}s)")
    day = [t for t in times if now - t < 86400]
    cap = _daily_cap(platform)
    if len(day) >= cap:
        return False, f"{len(day)} posts in the last 24h (cap {cap})"
    if kind == "link":
        links = _posted_link_times(state, platform, now)
        if len(links) >= LINK_DAILY_CAP:
            return False, f"{len(links)} link posts in the last 24h (cap {LINK_DAILY_CAP})"
    return True, "ok"


# K (2026-11-30): the feed is awake in the Thai evening. Outside this window the
# rail stays quiet instead of spending a daily slot on a post nobody scrolls past.
PEAK_HOURS_ICT = (18, 23)

# The evening window is a preference, not a reason for a surface to go a whole
# day silent. GitHub throttles this cron: it fired at 07:20, 15:41 and 00:32 ICT
# on 2026-12-04/05 — none of them inside 18-23 — so Facebook and TikTok posted
# nothing for two days while 60 clips waited and every run stayed green. Past
# this many hours a surface posts on the first run that finds work, whatever the
# clock says.
STARVE_HOURS = 20


def window_allows(state: dict, platform: str, now: float | None = None) -> tuple[bool, str]:
    """May `platform` post right now, clock-wise? Returns (allowed, reason)."""
    if in_peak_window(now):
        return True, "inside the peak window (18-23 ICT)"
    starved = hours_since_post(state, platform, now)
    if starved is None:
        return False, "outside the peak window (18-23 ICT) - quiet until the evening"
    if starved < STARVE_HOURS:
        return False, (f"outside the peak window (18-23 ICT) - last post "
                       f"{starved:.1f}h ago, quiet until the evening")
    return True, (f"outside the peak window, but {platform} has not posted in "
                  f"{starved:.1f}h - posting anyway so the surface does not go silent")


def hours_since_post(state: dict, platform: str, now: float | None = None) -> float | None:
    """Hours since the last successful post on `platform`; None if it never has."""
    times = _posted_times(state, platform)
    if not times:
        return None
    return ((time.time() if now is None else now) - times[-1]) / 3600


def in_peak_window(now: float | None = None) -> bool:
    """Is `now` inside the posting window, in ICT (UTC+7)?

    `AX_PEAK_HOURS_ICT=19-22` overrides the window; `off` disables it entirely,
    which is what a backfill run wants.
    """
    raw = (os.environ.get("AX_PEAK_HOURS_ICT") or "").strip().lower()
    if raw in ("off", "0", "none", "all"):
        return True
    lo, hi = PEAK_HOURS_ICT
    if raw:
        try:
            lo, hi = (int(x) for x in raw.split("-", 1))
        except ValueError:
            print(f"AX_PEAK_HOURS_ICT={raw!r} is not LO-HI; using {lo}-{hi}")
    hour = (time.gmtime(time.time() if now is None else now).tm_hour + 7) % 24
    return lo <= hour < hi


def _posted_link_times(state: dict, platform: str, now: float) -> list[float]:
    """Epoch seconds of this platform's link posts in the trailing 24 h.

    A link post's id is `<state_key>:link-<product>`, so the id alone identifies
    the format without a separate ledger.
    """
    sk = PLATFORMS.get(platform, {}).get("state_key", platform)
    prefix = f"{sk}:link-"
    out = []
    for key, rec in state.get("posted", {}).items():
        if not key.startswith(prefix):
            continue
        try:
            t = _parse_ts(rec.get("at", ""))
        except ValueError:
            continue
        if now - t < 86400:
            out.append(t)
    return out


# --- desktop -----------------------------------------------------------------

def _connect():
    from playwright.sync_api import sync_playwright
    return sync_playwright()


def _signed_in(page) -> bool:
    url = page.url.lower()
    return "/login" not in url and "login" not in url.split("?")[0]


def _paused() -> set[str]:
    """Surfaces halted entirely: not posted and not probed, from channel.json.

    channel.json is the single source of truth for which surfaces AR grows. A
    `paused` surface is a deliberate halt and is not posted, not probed and not
    counted as blocked. This is the seam that keeps a paused Facebook from taking
    TikTok down with it: the rail posts the live surface and skips the paused one,
    instead of one dead surface turning the whole run red and getting the rail
    disabled.

    An `api-only` surface is *not* in this set: it still posts (through its API,
    see `API_ONLY`). Only `paused` means "post nothing".
    """
    cfg = ROOT.parent / "aeris938-2" / "channel.json"
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return set()
    return {name for name in PLATFORMS
            if (data.get(name) or {}).get("status") == "paused"}


def probe(platform: str | None = None) -> int:
    """Report, per platform, whether the desktop reaches the upload page signed in.

    Pass `platform` to ask about one surface. A rail that gates the whole run on
    "all surfaces signed in" stops posting to the healthy surface the moment one
    other login expires — the sessions are independent, so the caller can probe
    each and post to the ones that answer.
    """
    rc = 0
    names = [platform] if platform else list(PLATFORMS)
    # A paused surface (channel.json status) is not a live surface: report it
    # paused and skip it. rc 4 tells the rail "deliberately off" so it is neither
    # posted nor counted as a blocked login — this is what lets the FB pause stop
    # without stopping TikTok, and without paging K.
    paused = _paused()
    for n in sorted(set(names) & paused):
        print(f"PAUSED {n:9} channel.json status=paused — not posted, not probed")
    names = [n for n in names if n not in paused]
    if not names:
        return 4 if paused else 0
    # A surface with an API token is "signed in" without any browser: the probe
    # must not report a healthy API surface as dead just because the cookie
    # session it no longer uses has expired.
    api_names = {n for n in names if api_poster(n) is not None}
    # An API-only surface with no live poster is one of two things, and they need
    # different handling. With no token configured it is *parked*: it will never
    # use the browser, nothing is broken, and rc 3 keeps the rail green. With a
    # token configured but rejected (the Facebook one returned "API access
    # blocked") it is *blocked*: the surface is down with work waiting and only a
    # fresh token fixes it, so rc 1 must reach K. Collapsing the two hid a dead
    # Facebook token behind a green run for days.
    parked = {n for n in names if n in API_ONLY and n not in api_names}
    no_token, rejected = set(), set()
    for n in parked:
        if n == "facebook" and fb_graph is not None and fb_graph.available():
            rejected.add(n)
        else:
            no_token.add(n)
    for n in sorted(no_token):
        print(f"PARKED {n:9} API-only; no token configured — set it once "
              f"(docs/k-free-runbook.md), then it posts on its own")
    for n in sorted(rejected):
        print(f"BLOCKED {n:9} API-only; token present but rejected by the API "
              f"(API access blocked / OAuthException) — re-provision the token")
        rc = 1
    if api_names:
        print(f"API-token surfaces (no browser needed): {', '.join(sorted(api_names))}")
    browser_names = [n for n in names if n not in api_names and n not in parked]
    if not browser_names:
        return rc or (3 if no_token else 0)
    with _connect() as p:
        br, ctx = B.connect(p)
        for name in browser_names:
            cfg = PLATFORMS[name]
            pg = ctx.new_page()
            try:
                pg.goto(cfg["upload"], wait_until="domcontentloaded", timeout=60000)
                pg.wait_for_timeout(4000)
                ok = _signed_in(pg)
                shot = WORK / f"probe-{name}.png"
                pg.screenshot(path=str(shot))
                print(f"{'OK ' if ok else 'OUT'} {name:9} {pg.url}")
                if not ok:
                    rc = 1
            except Exception as exc:  # noqa: BLE001
                print(f"ERR {name:9} {exc}")
                rc = 1
            finally:
                pg.close()
    return rc


def _abort(page, name: str, why: str) -> None:
    shot = WORK / f"crosspost-fail-{name}.png"
    page.screenshot(path=str(shot))
    print(f"    abort: {why}  (screenshot {shot.name})")


def _js_click_text(page, labels) -> bool:
    """Click the nearest button ancestor of an element whose text is in `labels`.

    FB wraps its controls in div[role=button] that Playwright refuses to click
    (an overlay intercepts pointer events), so a real click must be dispatched
    from inside the page.
    """
    for label in labels:
        hit = page.evaluate("""(label) => {
          const els = [...document.querySelectorAll('*')]
            .filter(e => (e.innerText || '').trim() === label);
          for (let i = els.length - 1; i >= 0; i--) {
            let node = els[i];
            for (let k = 0; k < 8 && node; k++) {
              if (node.tagName === 'BUTTON' || node.getAttribute('role') === 'button') {
                node.click();
                return 'ok';
              }
              node = node.parentElement;
            }
          }
          return 'miss';
        }""", label)
        if hit == "ok":
            return True
    return False


def _fill_caption(page, box, text: str) -> bool:
    """Focus the editor from inside the page, clear it, then insert the caption.

    Two FB/TikTok traps: a transparent overlay refuses a plain Playwright click,
    and TikTok pre-fills the box with the file name while keyboard.type() drops
    Thai codepoints. So focus via JS, select-all, and insert_text (atomic).
    """
    box.evaluate("el => { el.focus(); el.click(); }")
    page.wait_for_timeout(300)
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    page.wait_for_timeout(300)
    page.keyboard.insert_text(text)
    page.wait_for_timeout(1500)
    return text[:20] in box.inner_text()


def post_tiktok(page, video: Path, text: str) -> str | None:
    # K's hold. The browser composer reaches TikTok without passing through
    # `tiktok_api`, so the API-level gate does not cover this route.
    import hold_gate  # noqa: E402  (ops/ is on sys.path)
    hold_gate.assert_open("crosspost.post_tiktok")
    # K (2026-11-17): nothing below the channel floor may be uploaded anywhere.
    import clip_standard  # noqa: E402  (ops/ is on sys.path)
    clip_standard.assert_ok(str(video))
    page.goto(PLATFORMS["tiktok"]["upload"], wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)
    if not _signed_in(page):
        return None
    # The studio shell paints before the upload widget, so the file input is not
    # in the DOM at first paint (it landed ~10 s in on 2026-11-09). Racing it with
    # a bare `set_input_files` timed out at 30 s and looked like a signed-out
    # session. Wait for the input to attach, then hand it the file.
    page.wait_for_selector('input[type="file"]', timeout=60000, state="attached")
    # A 30 MB clip took ~40 s to hand over, so the default 30 s timeout fails
    # while the file is still transferring and reads as a broken upload.
    page.locator('input[type="file"]').first.set_input_files(str(video), timeout=180000)
    # The editor appears once the file is accepted; the caption box is a
    # contenteditable draft editor.
    page.wait_for_selector('[contenteditable="true"]', timeout=180000)
    page.wait_for_timeout(3000)
    box = page.locator('[contenteditable="true"]').first
    if not _fill_caption(page, box, text):
        _abort(page, "tiktok", "caption did not land in the editor")
        return None
    if not _js_click_text(page, ["Post", "โพสต์"]):
        _abort(page, "tiktok", "Post button not found")
        return None
    page.wait_for_timeout(10000)
    return page.url


def post_facebook(page, video: Path, text: str) -> str | None:
    """Post one Reel to the ห้องเพลงของเรา Page through the Business Suite composer.

    Four facts this encodes, each verified live:
      * The composer's upload control opens a **native file chooser**, so the file
        must be handed to `filechooser`, not to `input.set_input_files`.
      * The composer is **three steps**: caption -> edit/trim -> publish. Two
        "ถัดไป" (Next) clicks reach the publish screen, where the real button is
        "แชร์เลย" (Share now); the header "แชร์" is only a stage label.
      * An onboarding banner ("เรากำลังทำให้วิธีการสร้างของคุณง่ายขึ้น") covers the
        page and must be dismissed first, or the upload control is unclickable.
      * Buttons repeat across the header/footer, so click the *last* match.
    """
    import hold_gate  # noqa: E402  (ops/ is on sys.path)
    hold_gate.assert_open("crosspost.post_facebook")
    # K (2026-11-17): nothing below the channel floor may be uploaded anywhere.
    import clip_standard  # noqa: E402  (ops/ is on sys.path)
    clip_standard.assert_ok(str(video))
    page.goto(PLATFORMS["facebook"]["upload"], wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(7000)
    if not _signed_in(page):
        return None
    _js_click_text(page, ["ปิด", "Close"])
    page.wait_for_timeout(1500)

    chosen: dict = {}
    page.once("filechooser", lambda fc: (fc.set_files(str(video)), chosen.update(ok=1)))
    if not _js_click_text(page, ["เพิ่มวิดีโอ", "Add video"]):
        _abort(page, "facebook", "upload control not found")
        return None
    for _ in range(40):
        page.wait_for_timeout(500)
        if chosen.get("ok"):
            break
    if not chosen.get("ok"):
        _abort(page, "facebook", "file chooser never opened")
        return None

    page.wait_for_selector('[contenteditable="true"]', timeout=120000)
    page.wait_for_timeout(2500)
    box = page.locator('[contenteditable="true"]').first
    if not _fill_caption(page, box, text):
        _abort(page, "facebook", "caption did not land in the editor")
        return None

    for step in ("ถัดไป", "ถัดไป"):
        if not _js_click_text(page, [step, "Next"]):
            _abort(page, "facebook", f"{step} not found")
            return None
        page.wait_for_timeout(7000)

    # Publish is the footer "แชร์เลย" (Share now). "แชร์" is NOT the publish
    # button — it is the tab that reveals the share options, and clicking it
    # leaves the Reel unpublished. The old code clicked "แชร์" and then failed to
    # find the processing dialog, so every Facebook post was abandoned at the
    # last step while the log blamed the login. Verified live 2026-11-04: after
    # "แชร์เลย" the composer navigates to the content planner.
    _js_click_text(page, ["แชร์"])
    page.wait_for_timeout(2500)
    try:
        page.get_by_role("button", name="แชร์เลย", exact=True).last.click(timeout=8000, force=True)
    except Exception:  # noqa: BLE001
        _abort(page, "facebook", "publish button (แชร์เลย) not found")
        return None
    # Success is either the "กำลังประมวลผลคลิป Reels" dialog or a navigation away
    # from the composer (Meta now sends a published Reel to the content planner,
    # so the dialog is not guaranteed). Accepting both stops a real publish from
    # being reported as a failure — and, worse, retried into a duplicate.
    try:
        page.wait_for_selector("text=กำลังประมวลผลคลิป Reels", timeout=30000)
    except Exception:  # noqa: BLE001
        if "reels_composer" in page.url:
            _abort(page, "facebook", "publish not confirmed")
            return None
    page.wait_for_timeout(6000)
    return page.url


POSTERS = {"tiktok": post_tiktok, "facebook": post_facebook}

# Surfaces that post ONLY through their API, never the browser.
#
# Facebook is listed here again (K, 2026-11-15: "ระบบออโต้เราไม่เนียนมันจับได้").
# A logged-in browser posting Reels on a cron cadence is the automation signature
# Meta catches, and reading the Page while it is under review is itself a risk.
# So a missing Graph token now *parks* the Facebook queue (rc 3, rail stays green)
# instead of driving a cookie session. The safe automation is the Graph API, and
# it needs a Meta System User token (`FB_PAGE_TOKEN`); without one, FB posts
# nothing rather than posting dangerously. To revive the API route see
# docs/k-free-runbook.md.
API_ONLY: set[str] = {"facebook"}

# Where each platform lists its own posts, newest first. `post_*` used to return
# `page.url`, which after publishing is the studio/composer page - so 114 of the
# first 122 records stored a URL that identifies nothing and the surface could
# not be checked afterwards. Reading the list gives the real post.
CONTENT_LIST = {
    "tiktok": "https://www.tiktok.com/tiktokstudio/content",
    # `/61595890900382/reels/` is the Page's Reels tab (verified 2026-11-04).
    # The old `profile.php?id=...&sk=reels` form returns "page not available"
    # with the asset id and never yielded a post URL.
    "facebook": f"https://www.facebook.com/{FACEBOOK_PAGE_ID}/reels/",
}


def _posted_urls(state: dict) -> set:
    """Every post URL already recorded, so the readback can skip them.

    A stored URL carries tracking params (`?notif_id=...&ref=notif`), so compare
    on the stable `/reel/<id>` or `/video/<id>` part — otherwise the same post
    looks new each time and the "skip seen" test never fires.
    """
    out = set()
    for rec in state.get("posted", {}).values():
        url = rec.get("url") or ""
        m = re.search(r"/(reel|video)/\d+", url)
        if m:
            out.add(m.group(0))
    return out


def newest_post_url(page, platform: str, seen: set | None = None) -> str:
    """The URL of the post that was just published, or "" if it cannot be read.

    Best effort and never fatal: a URL that cannot be read is recorded as empty
    rather than as a page URL, so the state never again claims a post exists
    where it does not.

    The list is *not* strictly newest-first, so taking the first link returned a
    reel that had already been posted (run 13 recorded run 12's URL). `seen`
    holds the URLs already in the state; the first link that is not in it is the
    new post.
    """
    seen = seen or set()

    def pick(locator, pattern, base):
        fallback = ""
        for a in locator.all():
            href = a.get_attribute("href") or ""
            m = re.search(pattern, href)
            if not m:
                continue
            url = href if href.startswith("http") else base + href
            # Compare the stable id, not the full URL: a stored URL carries
            # tracking params that a fresh one will not have.
            if m.group(0) not in seen:
                return url
            fallback = fallback or url
        return fallback

    try:
        if platform == "tiktok":
            page.goto(CONTENT_LIST["tiktok"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            return pick(page.locator('a[href*="/video/"]'), r"/video/\d+",
                        "https://www.tiktok.com")
        elif platform == "facebook":
            page.goto(CONTENT_LIST["facebook"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            return pick(page.locator('a[href*="/reel/"]'), r"/reel/\d+",
                        "https://www.facebook.com")
    except Exception:  # noqa: BLE001
        return ""
    return ""


def api_poster(platform: str):
    """Return the headless API poster for a surface, or None to use the browser.

    The API route exists so the rail does not need K to sign in when a cookie
    session dies. It is only used when its credentials are actually configured
    *and* the surface's token is live; otherwise the browser path runs exactly as
    before, so a missing token never breaks a run. The liveness check matters for
    an API-only surface: a token can be present but rejected (the Facebook one
    returned "API access blocked" from 2026-11-08), and treating that as
    configured made the rail fail every post instead of parking quietly.
    """
    if platform == "facebook" and fb_graph is not None \
            and fb_graph.available() and fb_graph.token_alive():
        return fb_graph.post_reel
    if platform == "tiktok" and tiktok_api is not None and tiktok_api.available() \
            and os.environ.get("TT_POLICY_EMAIL"):
        # `available()` only means the app keys exist. On a runner there is no
        # vault, so the rotating refresh token cannot be written back and the API
        # route has no access token to spend — it returned None on every post and
        # said nothing, which is why TikTok went 14 days without one (measured
        # 2026-12-05) while the browser session was signed in the whole time.
        # Only take the API route when a token is in hand *and* the account may
        # publish publicly; an unaudited client is SELF_ONLY, so returning the API
        # poster there silently skipped the signed-in browser fallback.
        if tiktok_api.access_token() and tiktok_api.public_ok():
            return tiktok_api.post_video
        print("  tiktok: token cannot publish public (unaudited/SELF_ONLY) — using the browser route")
    return None


def _publish_api(platform: str, it: dict, media, api) -> str | None:
    """Publish one queue item through the headless API; return its public URL.

    Three formats share the Facebook surface: a Reel (video), a cover-art photo,
    and a Shopee link post (no file). The video path stays on the `api` callable
    `api_poster` already chose, so the TikTok route is untouched; only the two
    Facebook-only formats are special-cased here.
    """
    kind = it.get("kind") or "song"
    if platform == "facebook" and kind in ("photo", "link", "text"):
        if kind == "photo":
            pid = fb_graph.post_photo(media, it["caption"])
        elif kind == "text":
            pid = fb_graph.post_text(it["caption"])
        else:
            pid = fb_graph.post_link(it["caption"], it["link"])
        # A feed post id is "<page>_<post>"; the canonical permalink uses the
        # page node and the post half.
        return (f"https://www.facebook.com/{fb_graph.PAGE_ID}/posts/"
                f"{pid.split('_')[-1]}") if pid else None
    vid = api(media, it["caption"])
    if not vid:
        return None
    return (f"https://www.facebook.com/reel/{vid}" if platform == "facebook"
            else f"https://www.tiktok.com/@aeris.music4/video/{vid}")


def post(platform: str, limit: int, only: str | None = None) -> int:
    import clip_standard  # noqa: F401  (ops/ is on sys.path; the except clause below names it)

    if platform in _paused():
        # channel.json status=paused. Refuse at the source, not only in the rail:
        # a re-enabled workflow or a manual `grow.py facebook --post` must not be
        # able to publish to a paused surface. rc 0 so a deliberate halt is not an
        # outage.
        print(f"{platform}: paused in channel.json — not posting (status=paused)")
        return 0
    state = load_state()
    queue = load_queue()
    todo = pending(queue, state, platform)
    if only:
        # Post one named item out of order. The queue is a long rotation and the
        # lead is a different format; when K asks for a specific song to go now,
        # waiting a week behind the rotation is the wrong answer.
        todo = [it for it in todo if it["id"] == only]
        if not todo:
            print(f"nothing pending for {only}")
            return 0
    api = api_poster(platform)
    # K (2026-11-18): a PARKED genre must never be uploaded. The posters enforce
    # it, but a refused item still consumes the one slot `--limit 1` gives, so a
    # parked song at the head starves the queue exactly like an unreviewed clip
    # did. Drop them before the limit is applied; they stay in the queue.
    todo = [it for it in todo if _genre_ok(it)]
    # A browser poster drives only the Reels composer, so on the browser path a
    # photo/link item can never be published. Drop them *before* the limit is
    # applied: with `--limit 1` a photo sitting at the head of the queue ate the
    # one slot every hour, so Facebook posted nothing while 100+ videos waited
    # behind it (FB 22/154 vs TikTok 31/121, 2026-11-13).
    if api is None and platform == "facebook":
        todo = [it for it in todo
                if (it.get("kind") or "song") not in ("photo", "link", "text")]
    todo = order_for(platform, todo)[:limit]
    if not todo:
        print("nothing pending")
        return 0
    # Base surface rules only (hourly gap + daily cap). The per-format link cap
    # is checked per item, so a link-blocked head of the queue does not abort a
    # run that could still post a photo or a Reel.
    window_ok, why = window_allows(state, platform)
    print(why)
    if not window_ok:
        return 0
    allowed, why = pace_ok(state, platform)
    if not allowed:
        print(f"held back by cadence: {why}")
        return 1
    posted = 0
    if platform in API_ONLY and api is None:
        # Park, do not fall back to the browser. This is the deliberate end of the
        # K loop: a missing Facebook token holds the queue quietly and prints the
        # one-time setup, instead of driving a cookie session that dies and needs
        # K to sign in again. `--pending-count` still reports the backlog, so the
        # rail can tell "parked" from "empty".
        if platform == "facebook" and fb_graph is not None and fb_graph.available():
            # The token exists but was rejected. Saying "no token configured" here
            # would send K to the wrong fix; the token must be re-provisioned.
            print(f"{platform}: token present but rejected by the API "
                  f"(API access blocked / OAuthException) — re-provision the token; "
                  f"see docs/k-free-runbook.md. Not opening a browser.")
            return 3
        print(f"{platform}: parked — API-only surface, no token configured "
              f"({len(todo)} pending). One-time Meta System User token; see "
              f"docs/k-free-runbook.md. Not opening a browser.")
        return 3
    print(f"posting {platform} via {'Graph/Content API' if api else 'browser session'}")
    # With an API token there is no browser to launch at all — that is the point
    # of the API route, and it is what lets the rail run on a runner with no
    # Chromium and no cookie session.
    ctxmgr = contextlib.nullcontext(None) if api is not None else _connect()
    with ctxmgr as p:
        ctx = None if api is not None else B.connect(p)[1]
        for it in todo:
            kind = it.get("kind") or "song"
            # Re-check before each item: one run must not be able to burst.
            allowed, why = pace_ok(load_state(), platform, kind=kind)
            if not allowed:
                # A link post blocked by its own daily cap must not stall the
                # whole queue: skip it and keep going, or the rail posts nothing
                # for a day while photos and Reels sit ready behind it. Any other
                # hold (the hourly gap, or the surface cap) stops the run.
                if kind == "link" and "link posts" in why:
                    print(f"  skip {it['id']}: {why}")
                    continue
                print(f"stopping: {why}")
                break
            # A photo carries an image, a link carries no file at all, and every
            # other format is a video. The browser poster only drives the Reels
            # composer, so a Facebook-only photo/link item is skipped when the API
            # is unavailable — it stays pending for when a live token returns,
            # instead of aborting the run that could still post the videos behind
            # it.
            if api is None and kind in ("photo", "link", "text"):
                print(f"  skip {it['id']}: {kind} needs the Graph API; "
                      f"browser path posts video only")
                continue
            if kind in ("link", "text"):
                media = None
            else:
                media = ROOT / (it["image"] if kind == "photo" else it["video"])
                # A fresh pod has no library/, so pull the asset from the media
                # release on demand rather than skipping the post.
                if not media.exists():
                    media = release.fetch_media(media)
                if not media.exists():
                    print(f"  skip {it['id']}: {media} missing")
                    continue
            pg = ctx.new_page() if ctx is not None else None
            try:
                print(f"  posting {it['id']} ...", flush=True)
                if api is not None:
                    # The API returns an id; the browser poster returns the page
                    # URL it landed on. Normalise to a URL for the ledger.
                    url = _publish_api(platform, it, media, api)
                else:
                    url = POSTERS[it["platform"]](pg, media, it["caption"])
                if url is None:
                    print(f"  {it['id']}: not published — left pending "
                          f"(the poster gave no reason; see its log lines above)")
                    continue
                real = url if api is not None else newest_post_url(pg, it["platform"], seen=_posted_urls(state))
                if not real:
                    print(f"  {it['id']}: posted, but the post URL could not be read")
                state.setdefault("posted", {})[it["id"]] = {
                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "url": real,
                }
                save_state(state)
                posted += 1
                print(f"  {it['id']}: posted -> {real or '(url unknown)'}")
                # A re-reviewed clip that now posts must leave the sink list, or
                # the stale refusal would keep demoting it on every future tick.
                if it["id"] in state.get("refused", {}):
                    state["refused"].pop(it["id"], None)
                    save_state(state)
            except clip_standard.GateUnavailable as exc:
                # Not a verdict on the clip: the gate could not measure it. The
                # item stays queued and un-sunk, so it posts once the tool is
                # back instead of being marked refused forever.
                if pg is not None:
                    _abort(pg, it["platform"], str(exc))
                print(f"  {it['id']}: GATE UNAVAILABLE — {exc} (left pending, not refused)")
            except SystemExit as exc:
                # The clip gates (`clip_standard` / `genre_gate`) refuse by
                # raising SystemExit, which `except Exception` does not catch —
                # so one refused clip used to kill the whole run, and because the
                # refused item stays first in the queue the next tick died on it
                # again. The gate still refuses this file; only the queue survives.
                if pg is not None:
                    _abort(pg, it["platform"], str(exc))
                # Record the refusal so `pending()` sinks this item behind the
                # rest. It is NOT marked posted: it stays queued and the gate
                # refuses it again until the clip is fixed.
                state.setdefault("refused", {})[it["id"]] = {
                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "reason": str(exc)[:300],
                }
                save_state(state)
                print(f"  {it['id']}: REFUSED by a gate — left pending ({exc})")
            except Exception as exc:  # noqa: BLE001
                if pg is not None:
                    _abort(pg, it["platform"], str(exc))
                print(f"  {it['id']}: FAILED {exc}")
            finally:
                if pg is not None:
                    pg.close()
    print(f"posted {posted}/{len(todo)}")
    return 0 if posted else 1


# K (2026-12-05): "ลบทิ้งให้หมด อย่าให้เหลืออีก" — the feed formats are gone. The
# hourly augment step re-added the cover-art photos, text statuses and Shopee link
# cards on every tick, which is why FB still had pending posts after the first
# delete order (2026-11-20). Off by default; turn it back on only if K asks by name.
FEED_FORMATS = False


# --- cli --------------------------------------------------------------------

def augment_formats() -> int:
    """Insert the Facebook-only text/photo/link formats into the committed queue.

    Add-only: it keeps every existing item — including the photo/link items a
    previous run inserted and every video item — and inserts only the format
    items whose id is not already present, interleaved so a new one is reached
    within about a day. It deliberately does NOT rebuild the photo/link set from
    disk: `photo_items()` enumerates `library/covers/`, which is gitignored, so
    on a pod holding only some of the covers a rebuild silently drops the items
    whose cover is absent (observed 2026-11-18: 41 photos -> 20). Returns the
    number of format items now in the queue.
    """
    if not FEED_FORMATS:
        print("feed formats are off (K 2026-12-05) — nothing to augment")
        return 0
    if not QUEUE.exists():
        return 0
    cur = json.loads(QUEUE.read_text(encoding="utf-8"))
    seen = {it["id"] for it in cur}
    base = cur
    for lane, every in ((photo_items(), 3), (text_items(), 6), (link_items(), 8)):
        fresh = [it for it in lane if it["id"] not in seen]
        if fresh:
            base = interleave(base, fresh, every=every, chunk=1)
            seen.update(it["id"] for it in fresh)
    QUEUE.write_text(json.dumps(base, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
    return len([it for it in base if it.get("kind") in ("photo", "link", "text")])


def merge_queue(fresh: list[dict]) -> int:
    """Add items the queue does not yet carry, keep everything already in it.

    A plain rebuild enumerates `library/shorts/` and replaces the committed
    backlog, so new karaoke clips would silently drop the 83 pending posts. This
    adds only genuinely new (platform, video) pairs and never removes an item.

    The new items are *spread through* the backlog, not appended to it. Appending
    put a fresh format behind the whole pending queue, which at the post cadence
    is weeks away — the same trap `interleave` was written to fix for the product
    cards. Folding them in every `NEW_FORMAT_EVERY` positions reaches the first
    one in about a day, so a newly rendered lane is live now, not next month.
    Returns the number of items added.
    """
    if not QUEUE.exists():
        QUEUE.parent.mkdir(parents=True, exist_ok=True)
        QUEUE.write_text(json.dumps(fresh, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
        return len(fresh)
    try:
        cur = json.loads(QUEUE.read_text(encoding="utf-8"))
    except ValueError:
        cur = []
    seen = {it["id"] for it in cur}
    added = [it for it in fresh if it["id"] not in seen]
    if added:
        merged = interleave(cur, added, every=NEW_FORMAT_EVERY, chunk=1)
        QUEUE.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    return len(added)


def promote_surreal() -> int:
    """Move the absurdist exhibit clips to the front of the queue.

    K (2026-11-09): "รื้อระบบเก่า แล้วเริ่มปรับเปลี่ยนรูปแบบใหม่" — tear the old
    FB/TK system down and lead with the new form. `merge_queue` folds a new lane
    in every `NEW_FORMAT_EVERY` positions, so at the post cadence the first
    exhibit is still about a day out and the rest are weeks behind the song
    backlog. Promoting makes the new form the *front* of both feeds while the
    songs and karaoke still rotate underneath. Stable and idempotent: the
    relative order inside each group is preserved, so re-running is a no-op.
    """
    return _promote_kind("surreal")


def promote_concert() -> int:
    """Move the live-concert takes to the front of the queue.

    The same move as `promote_surreal`, for K's live-show lane (2026-11-09):
    "ทำเพลงที่ใช้เสียงร้องแบบแสดงสดคอนเสิร์ต". Run after `promote_surreal` so the
    two new lanes share the top of both feeds and the song backlog rotates below.
    """
    return _promote_kind("concert")


def _promote_kind(kind: str) -> int:
    """Front every queue item of `kind`, grouped slug-by-slug, both surfaces.

    Stable and idempotent: the order inside the lane and inside the rest is
    preserved, so re-running changes nothing.
    """
    if not QUEUE.exists():
        return 0
    cur = json.loads(QUEUE.read_text(encoding="utf-8"))
    lane = [it for it in cur if it.get("kind") == kind]
    rest = [it for it in cur if it.get("kind") != kind]
    # A tidy gallery walk: the same slug on both surfaces back to back, slugs in
    # order, so the two feeds stay in step instead of the merge's scattered order.
    by_slug: dict[str, dict[str, dict]] = {}
    for it in lane:
        by_slug.setdefault(it["slug"], {})[it["platform"]] = it
    order: list[dict] = []
    for slug in sorted(by_slug):
        order.extend(by_slug[slug][p] for p in sorted(by_slug[slug]))
    if cur == order + rest:
        return 0
    QUEUE.write_text(json.dumps(order + rest, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
    return len(order)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", action="store_true", help="show what would post")
    ap.add_argument("--probe", action="store_true", help="is the desktop signed in?")
    ap.add_argument("--post", action="store_true", help="actually post")
    ap.add_argument("--status", action="store_true", help="counts by platform")
    ap.add_argument("--pending-count", action="store_true",
                    help="print the number of pending posts for --platform "
                         "(or every platform); used by the rail to tell an "
                         "empty queue from a blocked one")
    ap.add_argument("--platform", choices=sorted(PLATFORMS), default=None)
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--only", help="post this queue item id out of order")
    ap.add_argument("--rebuild-queue", action="store_true")
    ap.add_argument("--merge-queue", action="store_true",
                    help="append newly rendered Shorts without dropping the backlog")
    ap.add_argument("--promote-surreal", action="store_true",
                    help="lead both feeds with the absurdist exhibit clips")
    ap.add_argument("--promote-concert", action="store_true",
                    help="lead both feeds with the live-concert clips")
    ap.add_argument("--augment-formats", action="store_true",
                    help="insert the Facebook photo/link formats into the queue")
    ap.add_argument("--refresh-captions", action="store_true",
                    help="rewrite pending captions in the committed queue")
    args = ap.parse_args()

    if args.probe:
        return probe(args.platform)
    if args.refresh_captions:
        n = refresh_captions()
        print(f"refreshed {n} pending caption(s)")
        return 0
    if args.augment_formats:
        n = augment_formats()
        # Newly rendered clips (karaoke, songs) must enter the rotation too, not
        # just the photo/link formats — else the queue drains to ~1 pending and
        # the rail idles while rendered clips sit unposted. merge_queue is
        # add-only and never drops an existing pending post.
        a = merge_queue(build_queue())
        print(f"queue: {n} photo/link item(s) present; added {a} new video item(s)")
        return 0
    if args.merge_queue:
        n = merge_queue(build_queue())
        print(f"queue: added {n} new item(s)")
        return 0
    if args.promote_surreal:
        n = promote_surreal()
        print(f"queue: {n} exhibit(s) moved to the front")
        return 0
    if args.promote_concert:
        n = promote_concert()
        print(f"queue: {n} concert take(s) moved to the front")
        return 0
    if args.rebuild_queue or not QUEUE.exists():
        q = build_queue()
        QUEUE.parent.mkdir(parents=True, exist_ok=True)
        QUEUE.write_text(json.dumps(q, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"queue: {len(q)} items -> {QUEUE.name}")
        if not (args.plan or args.post or args.status or args.pending_count):
            return 0
    queue = json.loads(QUEUE.read_text(encoding="utf-8"))
    state = load_state()
    if args.pending_count:
        plats = [args.platform] if args.platform else list(PLATFORMS)
        for plat in plats:
            todo = pending(queue, state, plat)
            postable = [it for it in todo if _genre_ok(it)]
            # Count what the rail can post, not what sits in the queue: a backlog
            # of parked-genre items used to read as work waiting while every item
            # was refused, so the surface looked busy and every run went green.
            refused = len(todo) - len(postable)
            if refused:
                print(f"::warning::{plat}: {refused} queued item(s) can never post "
                      f"(genre gate) — the queue needs songs from an active lane")
            print(len(postable))
        return 0
    if args.status:
        for plat in PLATFORMS:
            total = sum(1 for it in queue if it["platform"] == plat)
            done = sum(1 for it in queue if it["platform"] == plat
                       and it["id"] in state.get("posted", {}))
            ok, why = pace_ok(state, plat)
            print(f"{plat:9} {done}/{total} posted   cadence: "
                  f"{'ready' if ok else 'hold - ' + why}")
        return 0
    if args.plan:
        todo = pending(queue, state, args.platform)
        if args.platform:
            todo = order_for(args.platform, todo)
        print(f"{len(todo)} pending" + (f" for {args.platform}" if args.platform else ""))
        for plat in (PLATFORMS if not args.platform else [args.platform]):
            ok, why = pace_ok(state, plat)
            print(f"  cadence {plat:9}: {'ready' if ok else 'hold - ' + why}")
        for it in todo[:args.limit if args.limit else 20]:
            print(f"  {it['id']}\n    {it['caption'].splitlines()[0]}")
        return 0
    if args.post:
        return post(args.platform or "tiktok", args.limit, args.only)
    ap.error("choose --plan, --probe, --post or --status")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
