"""The metadata gate: what a description may never carry.

K's audit of `@ourroommusic` (2026-12-29) found three things a viewer sees
before anything else, and each was invisible to every other test:

- the subscribe link pointed at `@aerismusicth`, a handle that no longer exists,
  so the one action the 1,000-sub gate needs went to a dead page;
- the same Shopee and Facebook URLs appeared twice in one description;
- every upload carried the same blanket genre hashtags whether the song was a
  ballad or a rap.

A description is written by several call sites, so the rule lives here and is
called before the upload, not only from a test.
"""

from __future__ import annotations

import re

RETIRED_HANDLES = ("@aerismusicth",)
HANDLE = "@ourroommusic"
TITLE_MAX = 100
COMPILATION_TITLE_MAX = 75
HASHTAG_RANGE = (3, 6)


def _urls(desc: str) -> list[str]:
    return re.findall(r"https?://[^\s)>\]]+", desc)


def _hashtags(desc: str) -> list[str]:
    return re.findall(r"#[^\s#]+", desc)


def problems(title: str, desc: str, kind: str) -> list[str]:
    """Everything wrong with this title/description pair. Empty = may upload."""
    out: list[str] = []
    for h in RETIRED_HANDLES:
        if h in desc or h in title:
            out.append(f"points at the retired handle {h}")

    urls = _urls(desc)
    repeated = sorted({u for u in urls if urls.count(u) > 1})
    if repeated:
        out.append("URL repeated in one description: " + ", ".join(repeated))

    tags = _hashtags(desc)
    low, high = HASHTAG_RANGE
    if not low <= len(tags) <= high:
        out.append(f"{len(tags)} hashtags, want {low}-{high}: {' '.join(tags)}")

    if len(title) > TITLE_MAX:
        out.append(f"title is {len(title)} characters (max {TITLE_MAX})")

    if kind == "compilation":
        if "00:00" not in desc:
            out.append("a compilation needs 00:00 chapter timestamps")
        if len(title) > COMPILATION_TITLE_MAX:
            out.append(f"compilation title is {len(title)} characters "
                       f"(max {COMPILATION_TITLE_MAX})")
    return out


def assert_ok(title: str, desc: str, kind: str) -> None:
    bad = problems(title, desc, kind)
    if bad:
        raise SystemExit(f"{kind} metadata below the floor: " + "; ".join(bad))
