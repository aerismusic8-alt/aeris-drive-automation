#!/usr/bin/env python3
"""Upload an episode to one of the 4 channels.

  python3 ops/yt_publish.py --ch ch2 --video FILE --thumb FILE \
      --title "..." --desc-file DESC.txt --tags-file TAGS.txt [--schedule ISO] [--now]

Two facts learned the hard way (2026-10-24):
  * `videos.update` returns a bare Video resource, NOT {"items": [...]}. Parsing it
    as a list makes every success look like a failure.
  * Releasing a scheduled video early means setting privacyStatus=public AND
    clearing publishAt in the SAME update. Setting only one leaves it scheduled.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "music938-1", "scripts"))
import yt_auth  # noqa: E402

UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMBS = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"


def multipart_upload(path, metadata, token, mime="video/mp4"):
    import urllib.request
    boundary = "axboundary" + str(int(time.time()))
    body = b""
    body += f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
    body += json.dumps(metadata, ensure_ascii=False).encode("utf-8")
    body += f"\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n".encode()
    body += open(path, "rb").read()
    body += f"\r\n--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        f"{UPLOAD}?uploadType=multipart&part=snippet,status",
        data=body,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": f"multipart/related; boundary={boundary}",
                 "Content-Length": str(len(body))},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3600) as f:
            return f.status, json.loads(f.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode(errors="replace") or "{}")


def set_thumbnail(video_id, path, token):
    # K (2026-11-17): a thumbnail is held to a floor like a clip. Measure it
    # before the upload, so a blank or failed render cannot reach a channel.
    import io
    import thumb_standard
    thumb_standard.assert_ok(path)
    # YouTube takes JPEG or PNG, but the Content-Type must be honest: a PNG sent
    # as image/jpeg is what silently dropped some thumbnails. Re-encode to JPEG
    # (smaller, always well under the 2 MB cap) so the declared type is true.
    from PIL import Image
    buf = io.BytesIO()
    Image.open(path).convert("RGB").save(buf, "JPEG", quality=92, optimize=True)
    data = buf.getvalue()
    import urllib.request
    req = urllib.request.Request(
        f"{THUMBS}?videoId={video_id}", data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=300) as f:
            return f.status, json.loads(f.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode(errors="replace") or "{}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ch", required=True, choices=list(yt_auth.CHANNELS))
    ap.add_argument("--video", required=True)
    ap.add_argument("--thumb")
    ap.add_argument("--title", required=True)
    ap.add_argument("--desc-file", required=True)
    ap.add_argument("--tags-file")
    ap.add_argument("--category", default="27")  # 27 = Education
    ap.add_argument("--schedule", help="ISO8601 UTC, e.g. 2026-10-25T11:00:00Z")
    ap.add_argument("--now", action="store_true", help="publish immediately")
    ap.add_argument("--privacy", default="private")
    # K (2026-11-19): a parked genre must never reach a channel again. The
    # caller has to say what the clip carries, because only the caller knows:
    # a song slug, a list of them for an album, or that it is not a song at all.
    # Silence is refused, so a new lane cannot ship by forgetting this gate.
    ap.add_argument("--song", action="append", default=[], metavar="SLUG",
                    help="a song slug this clip carries (repeatable)")
    ap.add_argument("--not-a-song", metavar="WHY", default=None,
                    help="declare non-song content, e.g. 'trivia' or 'ambient loop'")
    a = ap.parse_args()

    # Require a deliberate choice, but let an explicit --privacy count as one:
    # "private" is also the default, so the default alone must not be enough.
    explicit_privacy = "--privacy" in sys.argv
    if not (a.now or a.schedule or explicit_privacy):
        raise SystemExit("refusing to upload: pass --now, --schedule, or --privacy explicitly")

    # K's hold, first: a disabled workflow stops a cron, not a manual dispatch or
    # a script that calls this directly. This stops all of them.
    import hold_gate
    hold_gate.assert_open("yt_publish")

    # The genre gate. Declared songs are checked by name; a clip that declares
    # nothing falls back to the filename, and one that resolves to no song is
    # refused rather than assumed safe. Two เพื่อชีวิต clips shipped this way on
    # 2026-11-19 because the chokepoint looked at quality and not at genre.
    import genres
    declared = list(a.song)
    if not declared and not a.not_a_song:
        auto = genres.resolve_slug(os.path.basename(a.video))
        if auto is None:
            raise SystemExit(
                f"refusing to upload: {os.path.basename(a.video)} declares no song "
                f"and its name matches no lyric file. Pass --song SLUG (repeatable) "
                f"or --not-a-song WHY, so the genre gate can run.")
        print(f"GENRE: no --song given; name resolves to '{auto}'", file=sys.stderr)
        declared = [auto]
    for slug in declared:
        ok, why = genres.publishable(slug)
        if not ok:
            raise SystemExit(f"refusing to upload: {why}")
        print(f"GENRE: ok — {slug}: {why}")

    # K (2026-12-01): "เพลง ภาพ ชื่อ ไม่ควรซ้ำกัน และสลับเพื่อหลอก ก็ไม่ควรทำ".
    # The channel had 131 uploads and ~90 songs; this is the gate that stops the
    # next repeat. It looks at the song and at the file bytes, not at the title
    # string, so a rewritten title cannot smuggle an old MV back out.
    import yt_no_repeat
    try:
        yt_no_repeat.assert_new(a.ch, a.title, a.video, a.thumb)
    except SystemExit as exc:
        # A song the channel already has is the guard doing its job, not a
        # failure. A distinct exit code lets the caller record the item as done
        # and carry on; rc 1 stopped the daily release dead at the first
        # duplicate, so every song behind it never shipped and the run went red
        # every day (2026-12-02: 1 of 2 attempted, nothing uploaded).
        print(exc, file=sys.stderr)
        print("ALREADY_PUBLISHED")
        raise SystemExit(6) from None

    tags = []
    if a.tags_file and os.path.exists(a.tags_file):
        tags = [t.strip() for t in open(a.tags_file, encoding="utf-8").read().split(",") if t.strip()]

    # videos.update REPLACES the parts you send. Omitting `embeddable` or
    # `publicStatsViewable` makes the API return them false, which silently
    # breaks embedding on every release-early update. Send the complete
    # writable status every time. (ops/yt_video_status.py repairs the fallout.)
    status = {
        "selfDeclaredMadeForKids": False,
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": True,
    }
    if a.now:
        status["privacyStatus"] = "public"
    elif a.schedule:
        status["privacyStatus"] = "private"
        status["publishAt"] = a.schedule
    else:
        status["privacyStatus"] = a.privacy

    metadata = {
        "snippet": {
            "title": a.title[:100],
            "description": open(a.desc_file, encoding="utf-8").read()[:4900],
            "tags": tags[:30],
            "categoryId": a.category,
            "defaultLanguage": "th",
            "defaultAudioLanguage": "th",
        },
        "status": status,
    }

    tok = yt_auth.access_token(a.ch)

    # The channel standard (K, 2026-11-17): nothing below the floor may ship on
    # any channel — "ห้ามอัพขึ้นเด็ดขาด". Every upload to every channel passes
    # through here, so this is the one place to measure it, and the block is
    # unconditional: there is no override, so a below-floor clip cannot reach a
    # channel by any route. Fix the clip (or re-master the song) and retry.
    import clip_standard
    # A clip rendered before its song master was re-mastered keeps the old,
    # clipped audio; the floor gate would then refuse it and the whole release
    # batch goes red (three releases shipped nothing on 2026-11-16..18). Repair
    # the audio in place first — the video stream is copied, so the picture is
    # untouched — and only then measure. A clip that fails a *style* rule is not
    # repaired and still fails closed below. (Gemini's advice, 2026-11-18.)
    if clip_standard.needs_audio_repair(a.video):
        before = clip_standard.check(a.video)
        print("CLIP STANDARD: audio out of band — repairing "
              + "; ".join(f"{n} ({d})" for n, ok, d in before if not ok),
              file=sys.stderr)
        a.video = clip_standard.repair_audio(a.video)
    rows = clip_standard.check(a.video)
    bad = [(n, d) for n, ok, d in rows if not ok]
    if bad:
        print("CLIP STANDARD: below the floor — " + "; ".join(f"{n} ({d})"
                                                              for n, d in bad),
              file=sys.stderr)
        raise SystemExit("refusing to upload: clip below the channel standard")
    print(f"CLIP STANDARD: ok ({len(rows)}/{len(rows)} rules)")

    # The thumbnail is held to a floor too, and it is measured *here*, before
    # the upload. It used to be checked inside `set_thumbnail`, i.e. after the
    # video was already live: a below-floor thumbnail then refused the run while
    # leaving the video on the channel — three copies of one Short on 2026-11-30.
    if a.thumb:
        import thumb_standard
        thumb_standard.assert_ok(a.thumb)

    print(f"uploading {os.path.basename(a.video)} ({os.path.getsize(a.video)/1e6:.1f} MB) to {a.ch}")
    code, body = multipart_upload(a.video, metadata, tok)
    print(f"HTTP {code}")
    if code not in (200, 201):
        print(json.dumps(body, ensure_ascii=False)[:800])
        raise SystemExit(1)
    vid = body["id"]
    print(f"video id {vid}  privacy {body['status']['privacyStatus']}  "
          f"publishAt {body['status'].get('publishAt', '-')}")
    if a.thumb:
        tc, tb = set_thumbnail(vid, a.thumb, tok)
        print(f"thumbnail HTTP {tc}")
    yt_no_repeat.stamp(a.ch, a.title, vid, a.video, a.thumb, songs=declared)
    print(f"https://youtu.be/{vid}")


if __name__ == "__main__":
    main()
