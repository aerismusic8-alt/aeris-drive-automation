#!/usr/bin/env python3
"""Ask Gemini Enterprise for a preflight analysis before a task.

K's rule (2026-12-16): every task gets a Gemini analysis first. The answer is
input for AR, never a pass/fail gate. This helper drives the signed-in AiPASS
Gemini Enterprise tab on the cloud desktop, attaches optional review images, and
prints the answer.

    python3 ops/gemini_preflight.py --task "ตัดสินใจว่าจะทำ thumbnail ใหม่ไหม"
    python3 ops/gemini_preflight.py --task-file work/task.txt \
        --image out/song/cards/review-sheet.jpg --out work/gemini-preflight.md

The desktop must be running on CDP 9222 (scripts/desk-up.sh). If AiPASS is
signed out, run `ops/login_vault.py restore` first; if the cookie is dead, K has
to approve the Google 2FA once, then `login_vault.py save` immediately.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CDP = os.environ.get("AERIS_CDP", "http://127.0.0.1:9222")
GE_URL = "https://de.aipass.net/ge/open"
PREFIX = """ก่อนลงมือทำงานนี้ ช่วยวิเคราะห์ให้ก่อนแบบตรงไปตรงมา:
- ความเสี่ยง/จุดที่อาจพลาด
- วิธีที่ควรทำ (เรียงเป็นขั้น)
- เกณฑ์วัดว่าสำเร็จ
- สิ่งที่ไม่ควรทำ

งาน:
"""
SUFFIX = """

ตอบภาษาไทย กระชับ แต่ลงมือทำได้จริง ไม่ต้องถามกลับ"""


def _pages(ctx):
    return [p for p in ctx.pages if p.url]


def _find_ge(ctx):
    pages = _pages(ctx)
    for p in reversed(pages):
        if "vertexaisearch" in p.url:
            return p
    return None


def _body(pg) -> str:
    try:
        return pg.locator("body").inner_text() or ""
    except Exception:  # noqa: BLE001
        return ""


def _wait_for_answer(pg, timeout: int) -> str:
    deadline = time.time() + timeout
    last = ""
    stable = 0
    while time.time() < deadline:
        time.sleep(5)
        txt = _body(pg)
        if "Generating response" not in txt and len(txt) > 400:
            if txt == last:
                stable += 1
                if stable >= 2:
                    return txt
            else:
                stable = 0
            last = txt
    return last


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", help="task brief (or use --task-file)")
    ap.add_argument("--task-file", help="read the task brief from a file")
    ap.add_argument("--image", action="append", default=[], help="attach an image (repeatable)")
    ap.add_argument("--out", help="write the answer here")
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()

    task = args.task or (Path(args.task_file).read_text() if args.task_file else "")
    if not task.strip():
        ap.error("give --task or --task-file")
    for image in args.image:
        if not Path(image).is_file():
            ap.error(f"image not found: {image}")

    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    with sync_playwright() as p:
        try:
            br = p.chromium.connect_over_cdp(CDP)
        except Exception as exc:  # noqa: BLE001
            print(f"no cloud desktop on {CDP}: {exc}", file=sys.stderr)
            print("  start it: scripts/desk-up.sh", file=sys.stderr)
            return 2
        ctx = br.contexts[0] if br.contexts else br.new_context()
        pg = _find_ge(ctx)
        if pg is None:
            pg = ctx.new_page()
            pg.goto(GE_URL, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(8000)
        else:
            pg.bring_to_front()
        if "accounts.google.com" in pg.url or "signin" in pg.url:
            print("AiPASS is signed out; run `ops/login_vault.py restore` first.", file=sys.stderr)
            return 3
        # A fresh chat keeps each preflight separate.
        try:
            pg.get_by_text("New chat", exact=True).first.click(timeout=5000)
            pg.wait_for_timeout(2500)
        except Exception:  # noqa: BLE001
            pass
        if args.image:
            try:
                pg.locator("input[type=file]").first.set_input_files(args.image)
                pg.wait_for_timeout(3500)
            except Exception as exc:  # noqa: BLE001
                print(f"could not attach images: {exc}", file=sys.stderr)
                return 4
        ed = pg.locator('[contenteditable="true"]').first
        ed.click()
        ed.fill(PREFIX + task.strip() + SUFFIX)
        pg.wait_for_timeout(800)
        ed.press("Enter")
        answer = _wait_for_answer(pg, args.timeout)
        if not answer or "Generating response" in answer:
            print("Gemini did not answer in time; check the AiPASS tab.", file=sys.stderr)
            return 5
        answer = answer.replace("Gemini Enterprise replied: ", "", 1).strip()
        print(answer)
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                f"# Gemini preflight — {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n\n"
                f"## Task\n\n{task.strip()}\n\n## Gemini\n\n{answer}\n")
            print(f"\n[saved {out}]", file=sys.stderr)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
