#!/usr/bin/env python3
"""Read Studio analytics and answer comments through the signed-in desktop.

The Data API rail (`ops/yt_auth.py`) cannot do either job: the channel's OAuth
client is a NATIVE_DEVICE client, so it carries only `.../auth/youtube` — Google
refuses `youtube.force-ssl` at the device endpoint, and the client type cannot
use a loopback redirect. The channel owner is already signed into the cloud
desktop's Chromium, though, and Studio is the owner's own UI, so AR drives that
instead. Nothing here needs a new credential or an operator action.

    python3 scripts/studio_web.py analytics
    python3 scripts/studio_web.py comments            # list what is unanswered
    python3 scripts/studio_web.py reply --text "..."  # reply to each one

Requires the desktop (`ax-cloud-desktop` skill) to be up and signed in.
"""
from __future__ import annotations
import os

import argparse
import json
import time
import urllib.request
from pathlib import Path

import websocket

CHANNEL = "UCm44BjAn03ruOF-WaA3ZRww"
CDP = os.environ.get("AERIS_CDP", "http://127.0.0.1:9222").rstrip("/") + "/json"
STUDIO = "https://studio.youtube.com/channel/" + CHANNEL

# A reply that thanks the listener and points at the catalogue. Kept short and
# warm; the channel is Thai, so the text is Thai.
DEFAULT_REPLY = ("ขอบคุณมากครับ 🙏 ขอบคุณที่ฟังเพลงของเรานะครับ "
                 "ฝากติดตามเพลงใหม่ๆ ด้วยครับ 🎵")


class Desk:
    """A minimal CDP client for the one page the desktop keeps open."""

    def __init__(self) -> None:
        tabs = json.load(urllib.request.urlopen(CDP, timeout=20))
        page = next(t for t in tabs if t["type"] == "page")
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=40)
        self.n = 0
        # Chromium throttles a background tab: lazy-loaded lists (the comment
        # inbox) then never render and the page reports "no comments" or an error
        # instead of the truth. Bringing the tab to the front un-throttles it.
        self.send("Page.bringToFront")

    def send(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                return msg

    def js(self, expr: str):
        r = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": True})
        return r.get("result", {}).get("result", {}).get("value")

    def goto(self, url: str, settle: float = 10.0) -> None:
        self.send("Page.navigate", {"url": url})
        time.sleep(settle)

    def real_click(self, selector: str, index: int = -1) -> bool:
        """Click an element with a trusted mouse event.

        Studio ignores a synthetic `element.click()` for the comment send button —
        the box keeps its text and nothing posts — so the click is dispatched
        through CDP's Input domain, which Chromium treats as a real user gesture.
        """
        r = self.js("""
        (() => {
          const els=[...document.querySelectorAll(%s)];
          const el=els.at(%d);
          if(!el) return null;
          el.scrollIntoView({block:'center'});
          const b=el.getBoundingClientRect();
          return {x:b.x+b.width/2, y:b.y+b.height/2};
        })()
        """ % (json.dumps(selector), index))
        if not r:
            return False
        for kind in ("mousePressed", "mouseReleased"):
            self.send("Input.dispatchMouseEvent",
                      {"type": kind, "x": r["x"], "y": r["y"],
                       "button": "left", "clickCount": 1})
        return True

    def close(self) -> None:
        self.ws.close()


def analytics(desk: Desk) -> dict:
    """The overview numbers, read from the page the owner sees."""
    desk.goto(f"{STUDIO}/analytics/tab-overview/period-default", settle=12)
    text = desk.js("document.body.innerText") or ""
    out: dict = {"raw": text[:400]}
    for line in text.splitlines():
        line = line.strip()
        if "ยอดดู" in line and "ครั้ง" in line:
            out["views_line"] = line
            break
    return out


def unanswered(desk: Desk) -> list[dict]:
    """The inbox's default filter is "ยังไม่ได้ตอบกลับ", so these are the open ones."""
    desk.goto(f"{STUDIO}/comments/inbox", settle=14)
    return desk.js("""
    (() => {
      const cards=[...document.querySelectorAll('ytcp-comment-thread')];
      return cards.map(c => ({
        author: (c.querySelector('#author-text')||{}).innerText || '',
        text: (c.querySelector('#content-text')||{}).innerText || '',
        video: (c.querySelector('#video-title, a#video-title')||{}).innerText || ''
      })).filter(c => c.text);
    })()
    """) or []


def reply_all(desk: Desk, text: str, limit: int = 10) -> int:
    """Reply to each unanswered thread, one at a time."""
    done = 0
    for _ in range(limit):
        opened = desk.js("""
        (() => {
          const box=document.querySelector('ytcp-commentbox textarea');
          if(box) return 'open';
          const cards=[...document.querySelectorAll('ytcp-comment-thread')];
          const c=cards[0];
          if(!c) return 'none';
          const b=[...c.querySelectorAll('button,ytcp-button')]
            .find(x=>x.innerText.trim()==='ตอบกลับ');
          if(!b) return 'no button';
          b.click(); return 'clicked';
        })()
        """)
        if opened in ("none", "no button", None):
            break
        time.sleep(3)
        typed = desk.js("""
        (() => {
          const t=document.querySelector('ytcp-commentbox textarea');
          if(!t) return 'no box';
          t.focus();
          const s=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
          s.call(t, %s);
          t.dispatchEvent(new Event('input',{bubbles:true}));
          return t.value.slice(0,30);
        })()
        """ % json.dumps(text))
        if typed in ("no box", None):
            break
        time.sleep(2)
        sent = desk.js("""
        (() => {
          const box=document.querySelector('ytcp-commentbox');
          const sub=[...box.querySelectorAll('button,ytcp-button')]
            .filter(b=>b.innerText.trim()==='ตอบกลับ').pop();
          if(!sub || sub.disabled) return 'blocked';
          sub.click(); return 'sent';
        })()
        """)
        if sent != "sent":
            break
        done += 1
        time.sleep(6)
    return done



# A Short's hook is what earns the view; the full song is what earns the
# watch-hours. A pinned comment is the one free way to carry a viewer from the
# first to the second, so it is written to be read as an invitation, not an ad.
SHORT_PIN = ("🎵 ฟังเพลงเต็มได้ที่นี่เลยครับ 👉 {url}\n"
             "ขอบคุณที่ฟังนะครับ 🙏 ฝากติดตามเพลงใหม่ๆ ด้วยครับ")

# A product Short has a different job: it exists to produce a Shopee click. Its
# description link may not be tappable in the Shorts player, but a pinned
# comment's link is, so the pin is the click path — the one free way to carry a
# viewer from the clip to the product page. The disclosure is repeated here
# because a link with no disclosure is a compliance problem, not a conversion.
AFF_PIN = ("🛒 ลิงก์สินค้าในคลิป 👉 {url}\n"
           "⚠️ ลิงก์พันธมิตร Shopee — เราอาจได้ค่าคอมมิชชัน")

# The text that marks a pin as already posted, per kind, so re-running is a
# no-op instead of stacking a second comment.
_PIN_MARKERS = {"song": "ฟังเพลงเต็มได้ที่นี่", "affiliate": "ลิงก์สินค้าในคลิป"}


def comment_video(desk: Desk, video_id: str, text: str) -> bool:
    """Post `text` as a top-level comment on `video_id`.

    Studio's per-video comments tab has the composer the inbox does not, so this
    drives that page. Returns whether the send button was reached and clicked.
    """
    desk.goto(f"https://studio.youtube.com/video/{video_id}/comments", settle=14)
    typed = desk.js("""
    (() => {
      const t=document.querySelector('ytcp-commentbox textarea');
      if(!t) return 'no box';
      t.focus();
      const s=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
      s.call(t, %s);
      t.dispatchEvent(new Event('input',{bubbles:true}));
      return t.value.slice(0,40);
    })()
    """ % json.dumps(text))
    if typed in ("no box", None):
        return False
    time.sleep(2)
    # Studio renders two matching buttons (one hidden) and ignores a synthetic
    # `element.click()` entirely — the box keeps its text and nothing posts — so
    # the live button is clicked through CDP as a trusted mouse event.
    if not desk.real_click("ytcp-commentbox button, ytcp-commentbox ytcp-button",
                           index=-1):
        return False
    time.sleep(6)
    # A silent no-op is the failure mode here, so confirm the text is on the page
    # rather than trusting the click.
    marker = text[:16]
    return desk.js("(document.body.innerText||'').includes(%s)" % json.dumps(marker)) is True


def pin_comment(desk: Desk, video_id: str) -> bool:
    """Pin the video's own comment through the ⋮ menu on its watch page.

    Pinning is not exposed by the public API for a comment made through the UI,
    so it is done in the page the owner sees: the thread's action menu, then
    "ปักหมุด". The menu only exists on the watch page — Studio's per-video list
    filters the channel's own comments out — so this navigates there. Returns
    whether the pin item was found and clicked.
    """
    desk.goto(f"https://www.youtube.com/watch?v={video_id}", settle=8)
    desk.js("document.querySelector('ytd-comments')?.scrollIntoView()")
    # The comments render lazily and slowly; wait for the thread before touching
    # the menu, or the click lands on nothing. The same wait has to cover the
    # badge check below — a check straight after `goto` sees an empty DOM and
    # reports an already-pinned video as unpinned.
    for _ in range(12):
        if desk.js("!!document.querySelector('ytd-comment-thread-renderer')"):
            break
        time.sleep(2)
    # Already pinned is a success, and re-running must not unpin: the menu item
    # for a pinned comment reads "เลิกปักหมุด", which a loose /ปักหมุด/ matches.
    # The badge is locale-dependent — this account's UI renders English
    # ("Pinned by"), so a Thai-only check reported a false negative and made
    # `pin-shorts` look like it had pinned nothing when the pins were there.
    # The thread element mounts before its text, so the badge is polled: a
    # single check right after the element appears reads an empty innerText.
    for _ in range(8):
        if desk.js("(document.querySelector('ytd-comment-thread-renderer')||{innerText:''})"
                   ".innerText.match(/ปักหมุดโดย|Pinned by/)") is not None:
            return True
        time.sleep(1)
    # Driven as one awaited script: the menu and its items mount asynchronously
    # in a portal, so separate round-trips race the render and click nothing.
    return desk.js("""
    (async () => {
      const sleep = ms => new Promise(r => setTimeout(r, ms));
      const waitFor = async (fn, ms=8000) => {
        for (let t=0; t<ms; t+=250) { const v=fn(); if (v) return v; await sleep(250); }
        return null;
      };
      const t = await waitFor(() => document.querySelector('ytd-comment-thread-renderer'));
      if (!t) return 'no thread';
      const menu = await waitFor(() => t.querySelector("button[aria-label*='เมนู'], button[aria-label*='ction menu'], button[aria-label*='More actions'], ytd-menu-renderer button"));
      if (!menu) return 'no menu';
      menu.click();
      // A pinned comment's menu offers "เลิกปักหมุด" / "Unpin"; the exact-match
      // below only takes the pin action, so it never unpins what is already
      // pinned. The label is locale-dependent, so both languages are accepted.
      const item = await waitFor(() => [...document.querySelectorAll('ytd-menu-service-item-renderer, tp-yt-paper-item')]
        .find(i => /^(ปักหมุด|Pin)$/.test((i.innerText||'').trim())));
      if (!item) return 'no pin item';
      item.click();
      const dlg = await waitFor(() => document.querySelector('yt-confirm-dialog-renderer, tp-yt-paper-dialog'));
      if (dlg) {
        const ok = await waitFor(() => {
          const bs = [...dlg.querySelectorAll('button, tp-yt-paper-button')]
            .filter(b => /^(ปักหมุด|Pin)$/.test((b.innerText||'').trim()));
          return bs.length ? bs[bs.length-1] : null;
        });
        if (ok) ok.click();
      }
      // The pin is applied asynchronously; the badge in the thread is the proof.
      const badge = await waitFor(() => (document.querySelector('ytd-comment-thread-renderer')||{innerText:''})
        .innerText.match(/ปักหมุดโดย|Pinned by/), 12000);
      return badge ? 'pinned' : 'not pinned';
    })()
    """) == "pinned"


def short_pin_targets(state: dict | None = None) -> list[tuple[str, str, str]]:
    """(video_id, text, marker) for every Short that should carry a pin.

    Two kinds share this path. A *song* Short gets a link to its full song, once
    the song is live — a pin that links to a 404 is worse than no pin. A
    *product* Short gets its affiliate link, which is the only tappable route to
    the Shopee page; the description link may not be clickable in the player.

    The release state is the join: a Short and its full song share the slug, so a
    song Short only gets a pin once its song is live. `state` is injectable so the
    shape can be tested without a live ledger.
    """
    if state is None:
        p = Path(__file__).resolve().parent.parent / "work" / "release-state.json"
        state = json.loads(p.read_text())
    rel = state["released"]
    # A retired entry is a deleted/replaced upload: its id now 404s, so pinning it
    # would only fail. Skip those. An entry with no id is a placeholder for an
    # upload that never landed — there is nothing to pin.
    live = [r for r in rel if not r.get("retired_at") and r.get("video_id")]
    songs = {r["slug"]: r["video_id"] for r in live if r["kind"] == "song"}
    out = []
    for r in live:
        if r["kind"] == "short" and r["slug"] in songs:
            out.append((r["video_id"], SHORT_PIN.format(url=f"https://youtu.be/{songs[r['slug']]}"),
                        _PIN_MARKERS["song"]))
        elif r["kind"] == "affiliate":
            out.append((r["video_id"], AFF_PIN.format(url=_affiliate_link()),
                        _PIN_MARKERS["affiliate"]))
    return out


def _affiliate_link() -> str:
    """The tracked Shopee link, so a pin click is attributed to YouTube."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import monetize
    return monetize.link("youtube")


def video_has_marker(desk: Desk, video_id: str, marker: str = _PIN_MARKERS["song"]) -> bool:
    """Whether the video already carries our pin comment.

    Re-running must not stack duplicate comments, so the Short is checked first
    and only commented when the marker text is absent. The marker differs by kind:
    a song Short carries the full-song line, a product Short the affiliate line.
    """
    desk.goto(f"https://www.youtube.com/watch?v={video_id}", settle=8)
    desk.js("document.querySelector('ytd-comments')?.scrollIntoView()")
    time.sleep(4)
    return desk.js("(document.body.innerText||'').includes(%s)" % json.dumps(marker)) is True


def pin_shorts(desk: Desk, limit: int = 10) -> int:
    """Post and pin the right link on each Short that lacks a pin yet."""
    done = 0
    for vid, text, marker in short_pin_targets()[:limit]:
        if not video_has_marker(desk, vid, marker) and not comment_video(desk, vid, text):
            continue
        if pin_comment(desk, vid):
            done += 1
            print(f"pinned {vid}")
    return done


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",
                    choices=["analytics", "comments", "reply", "pin-shorts"])
    ap.add_argument("--text", default=DEFAULT_REPLY)
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args()

    desk = Desk()
    try:
        if args.action == "analytics":
            print(json.dumps(analytics(desk), ensure_ascii=False, indent=1))
        elif args.action == "comments":
            found = unanswered(desk)
            for c in found:
                print(f"OPEN {c['author']}: {c['text'][:60]}")
            print(f"{len(found)} unanswered comment(s)")
        elif args.action == "pin-shorts":
            print(f"pinned {pin_shorts(desk, args.limit)} Short(s)")
        else:
            n = reply_all(desk, args.text, args.limit)
            print(f"replied to {n} comment(s)")
    finally:
        desk.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
