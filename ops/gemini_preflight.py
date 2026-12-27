#!/usr/bin/env python3
"""Ask Gemini Enterprise for a preflight analysis before a task.

K's rule (2026-12-16): every task gets a Gemini analysis first. The answer is
input for AR, never a pass/fail gate. This helper drives the signed-in AiPASS
Gemini Enterprise tab on the cloud desktop, attaches optional review images, and
prints the answer. It selects the model from the task-type route table unless
`--model` overrides it.

    python3 ops/gemini_preflight.py --task "ตัดสินใจว่าจะทำ thumbnail ใหม่ไหม"
    python3 ops/gemini_preflight.py --task-type trading --task-file work/task.txt \
        --image out/song/cards/review-sheet.jpg --out work/gemini-preflight.md
    python3 ops/gemini_preflight.py --task-type system --dry-run

The desktop must be running on CDP 9222 (scripts/desk-up.sh). If AiPASS is
signed out, run `ops/login_vault.py restore` first; if the cookie is dead, K has
to approve the Google 2FA once, then `login_vault.py save` immediately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gemini_models import MODELS, model_index, route  # noqa: E402

CDP = os.environ.get("AERIS_CDP", "http://127.0.0.1:9222")
LEDGER = HERE / "analysis" / "preflight-ledger.jsonl"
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


def _click_visible(locator) -> None:
    for el in locator.all():
        try:
            if el.is_visible():
                el.click()
                return
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("no visible target")


def _drop_welcome_dialog(pg) -> None:
    """Remove the first-run `<ucs-welcome-dialog>` overlay.

    A profile that has not dismissed Gemini's welcome card renders it over the
    page — and "New chat" brings it back — so Playwright refuses every click
    with "intercepts pointer events" on the model button and the composer both.
    Its own dismiss button sits inside the same overlay, so removing the node is
    the reliable fix (the same shape as `flow_song._drop_consent_bar`). It is a
    welcome card, not a consent record, so removing it changes no setting.

    The node lives inside a shadow root, where `document.querySelectorAll`
    cannot see it (it answered 0 while the overlay was still intercepting
    clicks); Playwright's locator does pierce the shadow DOM, so it is used.
    """
    try:
        found = pg.locator("ucs-welcome-dialog")
        for i in range(found.count()):
            found.nth(i).evaluate("e => e.remove()")
    except Exception:  # noqa: BLE001 — no overlay is not a failure
        pass


def _click(pg, locator, timeout: int = 8000) -> None:
    """Click, clearing the welcome overlay if it is in the way.

    The overlay is re-rendered after "New chat", so one removal before the click
    is not enough; `force` is the last resort because the event still lands on
    the intended element.
    """
    for attempt in range(3):
        _drop_welcome_dialog(pg)
        try:
            locator.click(timeout=timeout)
            return
        except Exception:  # noqa: BLE001
            if attempt == 2:
                locator.click(timeout=timeout, force=True)
                return
            pg.wait_for_timeout(700)


def _select_model(pg, model: str) -> None:
    btn = pg.get_by_label("Choose model").first
    _click(pg, btn)
    pg.wait_for_timeout(700)
    items = pg.get_by_role("menuitem")
    idx = model_index(model)
    if items.count() <= idx:
        raise RuntimeError(f"model menu has {items.count()} items, need index {idx}")
    _click(pg, items.nth(idx))
    pg.wait_for_timeout(900)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(300)


def _append_ledger(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", help="task brief (or use --task-file)")
    ap.add_argument("--task-file", help="read the task brief from a file")
    ap.add_argument("--image", action="append", default=[], help="attach an image (repeatable)")
    ap.add_argument("--out", help="write the answer here")
    ap.add_argument("--task-type", default="system",
                    help="route key: trading, shopee, social, system, creative, routine")
    ap.add_argument("--model", choices=MODELS, help="override the route's model")
    ap.add_argument("--dry-run", action="store_true", help="print the route and exit")
    ap.add_argument("--ledger", default=str(LEDGER), help="append-only preflight ledger")
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()

    task = args.task or (Path(args.task_file).read_text() if args.task_file else "")
    if not task.strip():
        ap.error("give --task or --task-file")
    for image in args.image:
        if not Path(image).is_file():
            ap.error(f"image not found: {image}")

    try:
        if args.model:
            chosen = args.model
            task_type = args.task_type if args.task_type else "manual"
            route_info = {"task_type": task_type, "model": chosen,
                          "why": "explicit --model override"}
        else:
            route_info = route(args.task_type)
            chosen = route_info["model"]
            task_type = route_info["task_type"]
    except KeyError as exc:
        ap.error(str(exc))

    if args.dry_run:
        print(json.dumps({**route_info, "task_chars": len(task.strip())},
                         ensure_ascii=False, indent=2))
        return 0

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
            _click_visible(pg.get_by_text("New chat", exact=True))
            pg.wait_for_timeout(2500)
        except Exception:  # noqa: BLE001
            pass
        _select_model(pg, chosen)
        if args.image:
            try:
                pg.locator("input[type=file]").first.set_input_files(args.image)
                pg.wait_for_timeout(3500)
            except Exception as exc:  # noqa: BLE001
                print(f"could not attach images: {exc}", file=sys.stderr)
                return 4
        ed = pg.locator('[contenteditable="true"]').first
        _click(pg, ed)
        ed.fill(PREFIX + task.strip() + SUFFIX)
        pg.wait_for_timeout(800)
        started = time.time()
        ed.press("Enter")
        answer = _wait_for_answer(pg, args.timeout)
        elapsed = round(time.time() - started, 1)
        if not answer or "Generating response" in answer:
            print("Gemini did not answer in time; check the AiPASS tab.", file=sys.stderr)
            return 5
        answer = answer.replace("Gemini Enterprise replied: ", "", 1).strip()
        print(answer)
        out_path = None
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                f"# Gemini preflight — {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n\n"
                f"- task type: `{task_type}`\n- model: `{chosen}`\n\n"
                f"## Task\n\n{task.strip()}\n\n## Gemini\n\n{answer}\n")
            out_path = str(out)
            print(f"\n[saved {out}]", file=sys.stderr)
        _append_ledger(Path(args.ledger), {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "task_type": task_type,
            "model": chosen,
            "task_sha256": hashlib.sha256(task.strip().encode()).hexdigest(),
            "task_chars": len(task.strip()),
            "answer_chars": len(answer),
            "elapsed_s": elapsed,
            "out": out_path,
            "status": "answered",
        })
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
