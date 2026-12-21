#!/usr/bin/env python3
"""Audit every published post on the Facebook Page, not just the latest clip.

The audit is deliberately read-only.  It records what the Graph API can see:
caption, link, date, type, and the AI-label ledger written by `fb_ai_label.py`.
It then flags the things a human would otherwise miss: a clip with no AI
disclosure, a Shopee link without the affiliate disclosure, or the same caption
posted twice.

    python3 ops/fb_post_audit.py --report
    python3 ops/fb_post_audit.py --report --no-page-insights
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))

import fb_graph  # noqa: E402

WORK = ROOT / "music938-1" / "work"
LEDGER = WORK / "fb-ai-label.json"
OUT = WORK / "fb-post-audit.json"
MD = WORK / "fb-post-audit.md"
CSV = WORK / "fb-post-audit.csv"
PAGE_REPORT = WORK / "fb-page-report.json"

EDGES = {
    "video_reels": "id,created_time,description,permalink_url",
    "videos": "id,created_time,description,permalink_url",
    "posts": "id,created_time,message,permalink_url,status_type",
    "photos": "id,created_time,name,link",
}
SHOPEE = re.compile(r"https?://s\.shopee\.co\.th/[A-Za-z0-9]+")
AI_WORD = re.compile(r"(?:\bAI\b|ค่ายเพลง\s*AI|AI-generated|สร้าง.*AI)", re.I)


def fetch_edge(edge: str, fields: str) -> tuple[list[dict], str]:
    rows: list[dict] = []
    path = f"{fb_graph.PAGE_ID}/{edge}"
    params = {"fields": fields, "limit": "100"}
    next_url = ""
    try:
        while True:
            data = fb_graph._get(next_url) if next_url else fb_graph.get(path, params)
            rows.extend(data.get("data") or [])
            next_url = (data.get("paging") or {}).get("next") or ""
            if not next_url:
                return rows, ""
    except Exception as exc:  # noqa: BLE001 - one bad edge must not hide the rest
        return rows, f"{edge}: {type(exc).__name__}: {str(exc)[:300]}"


def norm_caption(text: str) -> str:
    text = re.sub(r"https?://\S+", " ", text or "")
    text = re.sub(r"#\S+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def caption_category(text: str) -> str:
    text = text or ""
    if not text.strip():
        return "empty"
    if "Shopee" in text or "shopee.co.th" in text or "สินค้า" in text:
        return "shopee"
    if "🎵" in text or "เพลง" in text:
        return "music"
    return "other"


def load_ledger() -> set[str]:
    try:
        return set(json.loads(LEDGER.read_text(encoding="utf-8")).get("labeled") or [])
    except (OSError, ValueError):
        return set()


def collect() -> tuple[dict[str, dict], list[str]]:
    records: dict[str, dict] = {}
    errors: list[str] = []
    for edge, fields in EDGES.items():
        rows, err = fetch_edge(edge, fields)
        if err:
            errors.append(err)
        for row in rows:
            vid = row.get("id")
            if not vid:
                continue
            cap = row.get("description") or row.get("message") or row.get("name") or ""
            rec = records.setdefault(vid, {
                "id": vid,
                "edges": [],
                "created_time": row.get("created_time"),
                "permalink": row.get("permalink_url") or row.get("link"),
                "caption": "",
            })
            if edge not in rec["edges"]:
                rec["edges"].append(edge)
            rec["created_time"] = rec["created_time"] or row.get("created_time")
            rec["permalink"] = rec["permalink"] or row.get("permalink_url") or row.get("link")
            if len(cap) > len(rec["caption"]):
                rec["caption"] = cap
    return records, errors


def audit(records: dict[str, dict], ledger: set[str]) -> dict:
    rows = []
    groups: dict[str, list[str]] = defaultdict(list)
    daily: Counter[str] = Counter()
    for rec in records.values():
        cap = rec["caption"]
        edges = set(rec["edges"])
        kind = ("video" if edges & {"video_reels", "videos"}
                else "photo" if "photos" in edges else "post")
        links = SHOPEE.findall(cap)
        norm = norm_caption(cap)
        if len(norm) > 30:
            groups[norm].append(rec["id"])
        day = (rec.get("created_time") or "")[:10]
        if day:
            daily[day] += 1
        row = {
            **rec,
            "kind": kind,
            "caption_category": caption_category(cap),
            "caption_len": len(cap),
            "caption_sha": hashlib.sha1(norm.encode()).hexdigest()[:12] if norm else "",
            "ai_disclosure": bool(AI_WORD.search(cap)),
            "shopee_links": sorted(set(links)),
            "affiliate_disclosure": ("ลิงก์พันธมิตร" in cap or "สนับสนุนช่องผ่าน Shopee" in cap),
            "ai_label": ("api_set" if kind == "video" and rec["id"] in ledger
                         else "not_confirmed" if kind == "video" else "not_applicable"),
        }
        rows.append(row)

    rows.sort(key=lambda r: r.get("created_time") or "", reverse=True)
    duplicates = [{"caption_sha": hashlib.sha1(k.encode()).hexdigest()[:12],
                   "count": len(v), "ids": v}
                  for k, v in groups.items() if len(v) > 1]
    videos = [r for r in rows if r["kind"] == "video"]
    with_link = [r for r in rows if r["shopee_links"]]
    by_id = {r["id"]: r for r in rows}

    crosspost = multi_video = multi_post = 0
    for d in duplicates:
        kinds = [by_id[i]["kind"] for i in d["ids"]]
        if kinds.count("video") >= 2:
            multi_video += 1
        elif kinds.count("post") >= 2:
            multi_post += 1
        elif "video" in kinds and "post" in kinds:
            crosspost += 1
    summary = {
        "total": len(rows),
        "by_kind": dict(Counter(r["kind"] for r in rows)),
        "videos": len(videos),
        "videos_ai_label_api_set": sum(r["ai_label"] == "api_set" for r in videos),
        "videos_ai_label_unconfirmed": sum(r["ai_label"] == "not_confirmed" for r in videos),
        "ai_caption_disclosure": sum(r["ai_disclosure"] for r in rows),
        "missing_ai_caption_disclosure": sum(not r["ai_disclosure"] for r in rows),
        "missing_ai_by_category": dict(Counter(r["caption_category"] for r in rows if not r["ai_disclosure"])),
        "with_shopee_link": len(with_link),
        "shopee_with_affiliate_disclosure": sum(r["affiliate_disclosure"] for r in with_link),
        "shopee_without_affiliate_disclosure": sum(not r["affiliate_disclosure"] for r in with_link),
        "duplicate_caption_groups": len(duplicates),
        "duplicate_crosspost_pairs": crosspost,
        "duplicate_multi_video_groups": multi_video,
        "duplicate_multi_post_groups": multi_post,
        "oldest": rows[-1].get("created_time") if rows else None,
        "newest": rows[0].get("created_time") if rows else None,
    }
    issues = []
    for r in rows:
        if (not r["ai_disclosure"] and r["caption_category"] == "music"):
            issues.append({"id": r["id"], "issue": "music caption lacks AI disclosure"})
        if r["shopee_links"] and not r["affiliate_disclosure"]:
            issues.append({"id": r["id"], "issue": "Shopee link lacks affiliate disclosure"})
    for d in duplicates:
        kinds = [by_id[i]["kind"] for i in d["ids"]]
        if kinds.count("video") >= 2:
            issues.append({"ids": d["ids"], "issue": "duplicate video caption"})
        elif kinds.count("post") >= 2:
            issues.append({"ids": d["ids"], "issue": "duplicate post caption"})
    return {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "summary": summary, "daily": dict(sorted(daily.items())),
            "duplicates": duplicates, "issues": issues, "posts": rows}


def page_snapshot() -> dict:
    out: dict = {}
    try:
        out["insights"] = fb_graph.page_insights()
    except Exception as exc:  # noqa: BLE001
        out["insights"] = {"reachable": False, "note": f"{type(exc).__name__}: {str(exc)[:200]}"}
    try:
        out["fields"] = fb_graph.page_fields()
    except Exception as exc:  # noqa: BLE001
        out["fields"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    return out


def write_markdown(report: dict) -> None:
    s = report["summary"]
    lines = [
        "# Facebook Page — post audit",
        "",
        f"วัดเมื่อ: **{report['generated']}**",
        "",
        "## ภาพรวม",
        "",
        f"- โพสต์ทั้งหมด: **{s['total']}** ({', '.join(f'{k}={v}' for k, v in s['by_kind'].items())})",
        f"- คลิปวิดีโอ: **{s['videos']}** · AI label ผ่าน API: **{s['videos_ai_label_api_set']}** · ยังไม่ยืนยัน: **{s['videos_ai_label_unconfirmed']}**",
        f"- แคปชันมี AI disclosure: **{s['ai_caption_disclosure']}/{s['total']}** "
        f"(music/Shopee/empty: {s.get('missing_ai_by_category', {})})",
        f"- มีลิงก์ Shopee: **{s['with_shopee_link']}** · มีคำว่า “ลิงก์พันธมิตร/สนับสนุนช่อง”: **{s['shopee_with_affiliate_disclosure']}/{s['with_shopee_link']}**",
        f"- กลุ่มแคปชันซ้ำ: **{s['duplicate_caption_groups']}** "
        f"(video+post คู่ crosspost {s.get('duplicate_crosspost_pairs', 0)}, video ซ้ำ {s.get('duplicate_multi_video_groups', 0)}, post ซ้ำ {s.get('duplicate_multi_post_groups', 0)})",
        f"- ช่วงเวลา: **{s['oldest']} → {s['newest']}**",
        "",
        "## ปัญหาที่ต้องดู",
        "",
    ]
    if not report["issues"]:
        lines.append("ไม่พบปัญหา")
    else:
        for item in report["issues"][:80]:
            lines.append(f"- `{item.get('id') or item.get('ids')}` — {item['issue']}")
        if len(report["issues"]) > 80:
            lines.append(f"- … อีก {len(report['issues']) - 80} รายการ")
    lines += [
        "",
        "## ไฟล์ตรวจละเอียด",
        "",
        "ทุกโพสต์อยู่ใน `music938-1/work/fb-post-audit.csv` "
        "(id, วันที่, ประเภท, AI label, AI caption, Shopee link, affiliate disclosure, caption)",
        "",
        "## โพสต์ต่อวัน",
        "",
    ]
    for day, n in report["daily"].items():
        lines.append(f"- {day}: {n}")
    MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "id", "created_time", "kind", "ai_label", "ai_disclosure",
            "affiliate_disclosure", "shopee_links", "permalink",
            "caption_len", "caption",
        ])
        w.writeheader()
        fields = w.fieldnames
        for r in report["posts"]:
            row = {k: r.get(k) for k in fields}
            row["shopee_links"] = " ".join(r["shopee_links"])
            w.writerow(row)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--no-page-insights", action="store_true")
    a = ap.parse_args(argv)
    records, errors = collect()
    report = audit(records, load_ledger())
    report["errors"] = errors
    if not a.no_page_insights:
        report["page"] = page_snapshot()
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_markdown(report)
    if not a.no_page_insights:
        p = report.get("page", {})
        ins = p.get("insights", {})
        fields = p.get("fields", {})
        PAGE_REPORT.write_text(json.dumps({
            **ins,
            "source": ins.get("source", "graph-api"),
            "page": {"name": fields.get("name"), "about": fields.get("about")},
            "audit": report["summary"],
            "generated": report["generated"],
        }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    s = report["summary"]
    print(json.dumps({"summary": s, "errors": errors}, ensure_ascii=False, indent=1))
    print(f"wrote {OUT.relative_to(ROOT)}, {MD.relative_to(ROOT)} and {CSV.relative_to(ROOT)}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
