#!/usr/bin/env python3
"""What can AR actually reach on Facebook with the token it has?

A Page token and a personal profile are different universes: the Graph API can
publish to a Page it holds a token for, and cannot publish to a profile at all.
This prints the difference instead of assuming it.

    python3 ops/fb_reach.py            # report
    python3 ops/fb_reach.py --name aeris-akath
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request

GRAPH = "https://graph.facebook.com/v21.0"


def get(path: str, token: str, **params) -> dict:
    q = urllib.parse.urlencode({**params, "access_token": token})
    try:
        with urllib.request.urlopen(f"{GRAPH}/{path}?{q}", timeout=30) as r:
            return json.load(r)
    except Exception as exc:  # noqa: BLE001 - the error body is the answer
        body = getattr(exc, "read", lambda: b"")()
        return {"error": body.decode("utf-8", "ignore")[:300] or str(exc)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="aeris-akath")
    ap.add_argument("--fields", default="id,name,username,followers_count,category",
                    help="Graph fields for the --name lookup")
    ap.add_argument("--page", action="store_true",
                    help="exchange the System User token for the Page token before --name")
    a = ap.parse_args()
    token = os.environ.get("FB_PAGE_TOKEN", "")
    if not token:
        print("FB_PAGE_TOKEN is not in the environment")
        return 2
    if a.page:
        import fb_graph  # noqa: PLC0415
        token = fb_graph.page_access_token(token)

    print("me      :", json.dumps(get("me", token, fields="id,name"), ensure_ascii=False))
    accounts = get("me/accounts", token,
                   fields="id,name,username,followers_count,tasks")
    print("accounts:", json.dumps(accounts, ensure_ascii=False)[:600])
    print("businesses:", json.dumps(get("me/businesses", token,
                                        fields="id,name,verification_status"), ensure_ascii=False)[:400])
    print("perms   :", json.dumps(get("me/permissions", token), ensure_ascii=False)[:600])
    print(f"by name :", json.dumps(get(a.name, token, fields=a.fields),
                                 ensure_ascii=False)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
