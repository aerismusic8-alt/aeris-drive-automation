"""The media store is a chain of releases, because one of them ran out of room.

GitHub caps a release at **1000 assets** and answers
`422 file_count limited to 1000 assets per release`. `media-938` reached that on
2026-12-29 with 1000 assets, so the next new master, Short or MV had nowhere to
go. Replacing an existing name still works, which is why the day's release still
shipped — but a *new* file could not.

So the store spills: `media-938`, then `media-938-b`, then `media-938-c`, and on
in alphabetical order. Writers fill the first tag with room; readers look through
the whole chain, first tag wins. A file written to `-b` must stay visible to
`pull_media`, `release.py` and the publish tool alike — otherwise a fresh pod
reports it missing and the rail goes red for a file that exists.
"""

from __future__ import annotations

STORE = "media-938"
LIMIT = 1000
CHAIN = (STORE, f"{STORE}-b", f"{STORE}-c")


def chain(first: str = STORE) -> tuple[str, ...]:
    """The tags to consult, starting at `first`, in write/read order."""
    if first not in CHAIN:
        return (first,)
    return CHAIN[CHAIN.index(first):]


def discover(names: list[str]) -> list[str]:
    """The media store tags among `names`: the base first, then the spills.

    Readers use this instead of a fixed list, so a store that had to spill past
    `-c` is still fully visible without a code change.
    """
    found = [n for n in names if n == STORE or n.startswith(STORE + "-")]
    return sorted(found, key=lambda t: (t != STORE, t))


def spill(order: tuple[str, ...] | list[str]) -> str:
    """The next tag after the ones already full — `-b` -> `-c` -> `-d` ..."""
    last = order[-1] if order else STORE
    suffix = last[len(STORE) + 1:] if last.startswith(STORE + "-") else ""
    nxt = chr(ord(suffix) + 1) if suffix and len(suffix) == 1 else "b"
    return f"{STORE}-{nxt}"


def pick(counts: dict[str, int], order: tuple[str, ...] | list[str] | None = None) -> str:
    """The tag a writer should use, given how many assets each already holds."""
    order = tuple(order or CHAIN)
    for tag in order:
        if counts.get(tag, 0) < LIMIT:
            return tag
    return spill(order)


def merge(listings: list[tuple[str, list[dict]]]) -> dict[str, dict]:
    """name -> record across the chain, first tag winning on a name clash.

    Records are whatever the caller listed; the tag is attached as `_tag` so a
    caller that needs to delete or re-read can find it again.
    """
    out: dict[str, dict] = {}
    for tag, rows in listings:
        for row in rows:
            name = row.get("name")
            if name and name not in out:
                out[name] = {**row, "_tag": tag}
    return out
