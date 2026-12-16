#!/usr/bin/env python3
"""Run the same review prompt through every model in the AiPASS model menu.

The output is evidence, not a gate: it records each model's answer, timing,
length, keyword coverage and any 1-10 scores it produced. Use it to see whether
model choice changes the judgement on current work.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

CDP = "http://127.0.0.1:9222"
MODELS = [
    "Auto",
    "Gemini 4 Neon",
    "Gemini 4 Hydrogen",
    "Gemini 4 Carbon",
    "Gemini 4 Argon",
    "Gemini 3.8 Flash",
    "Gemini 3.5 Flash",
    "Gemini 3.1 Pro · Preview",
]
# The menu items are shadow-DOM slots with no accessible name, so select by
# their stable visual order rather than by text.
MODEL_INDEX = {name: i for i, name in enumerate(MODELS)}
KEYWORDS = {
    "trading_whole_share": r"whole.?share|เศษหุ้น|หุ้นเต็ม",
    "trading_2r": r"2\s*r|สองอาร์|target",
    "trading_stale": r"stale|ข้อมูลเก่า|ข้อมูลค้าง|ไม่ตรง",
    "trading_slippage": r"slippage|สลิป|ค่าถลื่น",
    "trading_cash": r"cash|เงินสด|ถือเงิน",
    "social_tiktok": r"tiktok",
    "social_self_only": r"self.?only|unaudited|ยังไม่อนุมัติ",
    "social_pace": r"pace|6\s*ชม|จังหวะโพสต์|สแปม",
    "shopee_affiliate": r"shopee|affiliate|ตะกร้า",
    "shopee_30_58": r"30\s*วิ|58\s*วิ",
    "system_test": r"test|ทดสอบ|workflow",
    "system_commit": r"commit|state|report",
}
SCORE_PATTERNS = {
    "trading": r"trading\D{0,30}(\d+(?:\.\d+)?)\s*/\s*10",
    "social": r"social\D{0,30}(\d+(?:\.\d+)?)\s*/\s*10",
    "shopee": r"shopee\D{0,30}(\d+(?:\.\d+)?)\s*/\s*10",
    "system": r"system\D{0,30}(\d+(?:\.\d+)?)\s*/\s*10",
    "overall": r"overall\D{0,30}(\d+(?:\.\d+)?)\s*/\s*10",
}


def body_text(pg) -> str:
    try:
        return pg.locator("body").inner_text() or ""
    except Exception:  # noqa: BLE001
        return ""


def click_visible(locator) -> None:
    for el in locator.all():
        try:
            if el.is_visible():
                el.click()
                return
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("no visible target")


def select_model(pg, model: str) -> None:
    btn = pg.get_by_label("Choose model").first
    btn.click()
    pg.wait_for_timeout(700)
    items = pg.get_by_role("menuitem")
    idx = MODEL_INDEX[model]
    if items.count() <= idx:
        raise RuntimeError(f"model menu has {items.count()} items, need index {idx}")
    items.nth(idx).click()
    pg.wait_for_timeout(900)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(300)


def wait_answer(pg, baseline: int, timeout: int) -> str:
    deadline = time.time() + timeout
    last = ""
    stable = 0
    while time.time() < deadline:
        time.sleep(4)
        txt = body_text(pg)
        if "Generating response" in txt:
            continue
        if len(txt) > baseline + 250:
            if txt == last:
                stable += 1
                if stable >= 2:
                    return txt
            else:
                stable = 0
            last = txt
    return last


def score_text(text: str) -> dict:
    low = text.lower()
    flags = {name: bool(re.search(pattern, low, re.I)) for name, pattern in KEYWORDS.items()}
    scores = {}
    for name, pattern in SCORE_PATTERNS.items():
        m = re.search(pattern, low, re.I)
        if m:
            scores[name] = float(m.group(1))
    return {"flags": flags, "scores": scores}


def ask(pg, model: str, prompt: str, timeout: int) -> dict:
    # A fresh chat keeps each model independent.
    click_visible(pg.get_by_text("New chat", exact=True))
    pg.wait_for_timeout(1800)
    select_model(pg, model)
    before = len(body_text(pg))
    ed = pg.locator('[contenteditable="true"]').first
    ed.click()
    ed.fill(prompt)
    pg.wait_for_timeout(500)
    ed.press("Enter")
    started = time.time()
    text = wait_answer(pg, before, timeout)
    elapsed = round(time.time() - started, 1)
    result = {
        "model": model,
        "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_s": elapsed,
        "chars": len(text),
        "text": text,
        "answer_present": bool(text and "Generating response" not in text),
    }
    result.update(score_text(text))
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="work/model-matrix-prompt.txt")
    ap.add_argument("--out", default="docs/model-matrix/2026-12-16")
    ap.add_argument("--only", help="comma-separated model names")
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    prompt = Path(args.prompt).read_text()
    models = [m.strip() for m in args.only.split(",")] if args.only else MODELS
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    results = []
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(CDP)
        ctx = br.contexts[0]
        pg = next((x for x in ctx.pages if "vertexaisearch" in x.url), None)
        if pg is None:
            print("AiPASS Gemini page is not open", file=sys.stderr)
            return 2
        pg.bring_to_front()
        for model in models:
            print(f"=== {model} ===", flush=True)
            try:
                result = ask(pg, model, prompt, args.timeout)
            except Exception as exc:  # noqa: BLE001
                result = {
                    "model": model,
                    "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "error": f"{type(exc).__name__}: {exc}",
                    "answer_present": False,
                }
            results.append(result)
            (out_dir / f"{re.sub(r'[^A-Za-z0-9]+', '-', model).strip('-').lower()}.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n"
            )
            print(json.dumps({k: v for k, v in result.items() if k != "text"},
                             ensure_ascii=False), flush=True)
    (out_dir / "matrix.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    print(f"saved {out_dir/'matrix.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
