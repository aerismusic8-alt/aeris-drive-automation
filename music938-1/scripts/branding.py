"""The channel's brand identity, in one place.

K set the channel's live display name to **ห้องเพลงของเรา** (YouTube shows it
on `@ourroommusic`, which the handle follows). The name is Thai, so every mark
that draws it must use the bundled Thai font — the Latin wordmark font renders it
as tofu.

Every surface that shows or speaks the brand reads from here — the burned-in
video marks, the cover-art mark, the banner/avatar, the titles, the descriptions
and the hashtags — so a rename is one edit, not thirty. The old literals
("AERIS MUSIC", then "NEO VINCI") scattered across the scripts are what made each
rebrand expensive; keep the name out of the call sites.
"""
from __future__ import annotations

NAME = "ห้องเพลงของเรา"
# The wordmark is drawn on art; the spoken/typed form is the same string.
POSITIONING = "เพลงไทยใหม่ทุกวัน"
TAGLINE = "แดนซ์ · แรพ · ฮิปฮอป · ร็อก · อัลเทอร์นาทีฟ"

# The channel description, shared by the channel branding and the profile setup.
DESCRIPTION = (
    f"{NAME} — เพลงไทยใหม่ทุกวัน รวมเพลงไทยป็อป แดนซ์ ร็อก เพลงเศร้า "
    "และเพลงให้กำลังใจ เนื้อร้องและทำนองใหม่ สร้างด้วย AI"
)

# The handle DID change with the name. Measured 2026-12-29: `@aerismusicth`
# served nothing while `@ourroommusic` served ห้องเพลงของเรา, so every subscribe
# line built from the old handle sent the tap to a dead page — the one action the
# 1,000-sub gate needs. Verified from the public channel page, not from a doc.
HANDLE = "@ourroommusic"
CHANNEL_URL = f"https://www.youtube.com/{HANDLE}"

# Hashtags carry the brand. The retired #AERISMusic and #NEOVINCI are dropped.
# The blanket genre tags (#เพลงป็อป #เพลงแดนซ์ #เพลงร็อก) are gone too: they were
# pasted on every upload whether the song was a ballad or a rap, which tells
# YouTube the channel has no genre at all. A song's own genre tags are added by
# `genres.hashtags_for` at the call site, so the line describes this song.
HASHTAG = f"#{NAME}"
HASHTAGS = f"{HASHTAG} #เพลงไทย #ศิลปินไทย #เพลงใหม่"

# The honest AI-label line every description carries (K, 2026-11-04: say it
# plainly). The songs and the vocals are AI-generated; the copy must not claim
# otherwise.
LABEL = f"🤖 {NAME} — ค่ายเพลง AI สร้างเพลงและเสียงร้องด้วย AI"

# The follow ask burned onto the end of every Short. Text only, no emoji: the
# burned-in font is Noto Sans Thai, which has no emoji glyph and renders tofu.
FOLLOW_ASK = f"กดติดตาม {NAME}"
FOLLOW_PROMISE = "เพลงใหม่ทุกวัน"


def credit_line() -> str:
    """One line naming the brand and its channel, for captions and credits."""
    return f"{NAME} · {CHANNEL_URL}"
