#!/usr/bin/env python3
"""Thai web dashboard for the paper portfolio AR runs.

K (2026-12-17): "ทำเทรดในแอพ webul th ให้ ar คุมพอร์ตเทรดให้นะ" — the trading
lane gets a page, in Thai, on the phone, and AR is the one who runs the cycle.

Paper only: the only action this page can take is `paper_trader.py --once`,
which reads free Yahoo bars and advances the paper state. There is no broker
credential anywhere in the lane, so the worst a button can do is write a paper
trade. Real money stays locked until 20 closed paper trades and K's approval.

    python3 ops/trading/webui.py --self-test
    python3 ops/trading/webui.py --port 12000          # work-1 host
    python3 ops/trading/webui.py --port 12000 --host 0.0.0.0

The page is server-rendered (no CDN, no font, no script from anywhere else), so
it works on the sandbox link with no network of its own — the free-only rule.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
COOLDOWN_S = 120
RUN_TIMEOUT_S = 600
NOTES_MAX = 400

RUN_LOCK = threading.Lock()
LAST_RUN = {"at": None, "rc": None, "tail": "", "by": None}


# --------------------------------------------------------------------------
# data
# --------------------------------------------------------------------------

def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_notes(base: Path) -> list[dict]:
    path = base / "ar-notes.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out[-20:]


def add_note(text: str, base: Path, who: str = "AR") -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("empty note")
    note = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "by": who, "text": text[:NOTES_MAX]}
    path = base / "ar-notes.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(note, ensure_ascii=False) + "\n")
    return note


def closed_stats(state: dict) -> dict:
    closed = state.get("closed") or []
    pnl = [float(t.get("pnl_usd") or 0.0) for t in closed]
    wins = [p for p in pnl if p > 0]
    return {
        "n": len(closed),
        "wins": len(wins),
        "win_rate": (100.0 * len(wins) / len(closed)) if closed else None,
        "pnl": sum(pnl),
        "best": max(pnl) if pnl else None,
        "worst": min(pnl) if pnl else None,
        "to_gate": max(0, 20 - len(closed)),
    }


def equity_series(state: dict, limit: int = 80) -> list[list]:
    rows = []
    for h in state.get("history") or []:
        if "equity" in h:
            rows.append([h.get("at", ""), float(h["equity"])])
    return rows[-limit:]


def study_summary(base: Path) -> dict:
    payload = read_json(base / "indicator-study.json", {})
    results = payload.get("results") or {}
    if not results:
        return {"n": 0}
    buckets = {"PASS": [], "WEAK": [], "FAIL": []}
    for name, r in results.items():
        verdict = str(r.get("verdict") or "")
        key = "PASS" if verdict == "PASS" else ("WEAK" if verdict.startswith("WEAK") else "FAIL")
        buckets[key].append({
            "name": name,
            "excess": (r.get("all") or {}).get("excess_mean"),
            "n": (r.get("all") or {}).get("n"),
        })
    top = sorted(results.items(),
                 key=lambda kv: (kv[1].get("all") or {}).get("excess_mean") or -99,
                 reverse=True)[:5]
    short = {"PASS": "ผ่าน", "WEAK": "อ่อน", "FAIL": "ตก"}
    return {
        "n": len(results),
        "pass": len(buckets["PASS"]),
        "weak": len(buckets["WEAK"]),
        "fail": len(buckets["FAIL"]),
        "cut": payload.get("cut"),
        "top": [{"name": name,
                 "excess": (r.get("all") or {}).get("excess_mean"),
                 "verdict": r.get("verdict"),
                 "short": short["PASS" if str(r.get("verdict")) == "PASS"
                               else ("WEAK" if str(r.get("verdict")).startswith("WEAK") else "FAIL")]}
                for name, r in top],
    }


def build_payload(base: Path = HERE) -> dict:
    state = read_json(base / "state.json", {})
    scan = read_json(base / "scan.json", {})
    return {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "state": state,
        "closed": closed_stats(state),
        "equity": equity_series(state),
        "scan": scan,
        "study": study_summary(base),
        "notes": read_notes(base),
        "run": LAST_RUN,
        "cooldown_s": COOLDOWN_S,
    }


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

def sparkline(points: list[list], width: int = 640, height: int = 88) -> str:
    if len(points) < 2:
        return ""
    values = [p[1] for p in points]
    lo, hi = min(values), max(values)
    flat = hi - lo < 1e-9
    span = (hi - lo) or 1.0
    step = width / (len(values) - 1)
    coords = []
    for i, v in enumerate(values):
        x = round(i * step, 1)
        y = round(height / 2 if flat
                  else height - (v - lo) / span * (height - 12) - 6, 1)
        coords.append(f"{x},{y}")
    up = values[-1] >= values[0]
    colour = "#3fb950" if up else "#f85149"
    return (
        f'<svg viewBox="0 0 {width} {height}" preserveAspectRatio="none" '
        f'style="width:100%;height:88px;display:block" aria-hidden="true">'
        f'<polyline points="{" ".join(coords)}" fill="none" stroke="{colour}" '
        f'stroke-width="2.5" stroke-linejoin="round"/></svg>'
    )


def money(value) -> str:
    if value is None:
        return "—"
    return f"${value:,.2f}"


def pct(value) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}%"


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


CSS = """
:root{--bg:#0d1117;--card:#161b22;--line:#30363d;--txt:#e6edf3;--dim:#8b949e;
--up:#3fb950;--down:#f85149;--acc:#1f6feb}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);
font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans Thai",sans-serif}
header{position:sticky;top:0;z-index:5;background:rgba(13,17,23,.96);
border-bottom:1px solid var(--line);padding:12px 16px;display:flex;
justify-content:space-between;align-items:center}
h1{font-size:14px;margin:0;letter-spacing:2px}
main{padding:12px;display:grid;gap:12px;max-width:760px;margin:0 auto 28px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px}
h2{font-size:12px;text-transform:uppercase;letter-spacing:1.5px;color:var(--dim);
margin:0 0 10px;font-weight:600}
.big{font-size:38px;font-variant-numeric:tabular-nums;margin:0;letter-spacing:1px}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;
background:#21262d;color:var(--dim);margin-right:6px}
.pill.up{background:rgba(35,134,54,.25);color:var(--up)}
.pill.down{background:rgba(218,54,51,.2);color:var(--down)}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.stat{background:#0d1117;border:1px solid var(--line);border-radius:12px;padding:10px}
.stat b{display:block;font-size:17px;font-variant-numeric:tabular-nums;margin-top:3px}
.stat span{font-size:11px;color:var(--dim)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:right;padding:7px 4px;border-bottom:1px solid var(--line);
font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}
th{color:var(--dim);font-weight:500;font-size:11px}
.pos{color:var(--up)}.neg{color:var(--down)}
.dim{color:var(--dim);font-size:12px;line-height:1.5}
button{font-family:inherit}
.act{width:100%;padding:14px;border-radius:12px;border:none;background:var(--acc);
color:#fff;font-size:15px;font-weight:600;cursor:pointer;margin-top:10px}
.act.ghost{background:#21262d;border:1px solid var(--line);color:var(--txt)}
textarea{width:100%;background:#0d1117;border:1px solid var(--line);color:var(--txt);
border-radius:10px;padding:11px;font-size:14px;font-family:inherit;min-height:76px}
pre{white-space:pre-wrap;word-break:break-word;font-size:11px;color:var(--dim);
margin:8px 0 0;max-height:180px;overflow:auto}
.note{border-left:2px solid var(--acc);padding:2px 0 2px 10px;margin:8px 0}
.note time{display:block;font-size:10px;color:var(--dim)}
"""


def render_page(payload: dict) -> str:
    state = payload.get("state") or {}
    closed = payload.get("closed") or {}
    scan = payload.get("scan") or {}
    study = payload.get("study") or {}
    equity = float(state.get("equity_usd") or 0.0)
    ret = float(state.get("return_pct") or 0.0)
    ret_cls = "up" if ret >= 0 else "down"

    positions = state.get("positions") or []
    pos_rows = "".join(
        f"<tr><td>{esc(p.get('symbol'))}</td><td>{esc(p.get('shares'))}</td>"
        f"<td>{money(p.get('entry'))}</td><td>{money(p.get('stop'))}</td>"
        f"<td>{money(p.get('target_2r'))}</td></tr>" for p in positions)
    pos_block = (
        f"<table><tr><th>หุ้น</th><th>จำนวน</th><th>เข้า</th><th>ตัดขาดทุน</th>"
        f"<th>เป้า 2R</th></tr>{pos_rows}</table>" if positions
        else '<div class="dim">ไม่มีไม้เปิด — เงินสดคือสถานะ</div>')

    pending = state.get("pending_order")
    if pending:
        decision = (f'รอเข้าซื้อ {pending.get("symbol")} ที่ trigger '
                    f'{money(pending.get("stop_trigger"))}')
    elif positions:
        decision = "ถือ " + ", ".join(str(p.get("symbol")) for p in positions)
    else:
        decision = "ถือเงินสด — ยังไม่มี setup A+ ให้เข้า"
    pending_block = (
        f'<div class="dim">รอเข้าที่ <b>{esc(pending.get("symbol"))}</b> · '
        f'trigger {money(pending.get("stop_trigger"))} · limit '
        f'{money(pending.get("limit_price"))} · stop {money(pending.get("stop_loss"))} '
        f'· จำนวน {esc(pending.get("shares"))} หุ้น</div>' if pending
        else '<div class="dim">ไม่มีคำสั่งค้าง</div>')

    closed_rows = "".join(
        f"<tr><td>{esc(t.get('symbol'))}"
        f'<div class="dim" style="font-size:10px">{esc(t.get("reason"))}</div></td>'
        f"<td>{money(t.get('entry'))}</td><td>{money(t.get('exit'))}</td>"
        f'<td class="{"pos" if (t.get("pnl_usd") or 0) >= 0 else "neg"}">'
        f'{money(t.get("pnl_usd"))}</td></tr>'
        for t in (state.get("closed") or [])[-12:][::-1])

    watch = (scan.get("watchlist") or [])[:8]
    watch_rows = "".join(
        f"<tr><td>{esc(w.get('symbol'))}</td><td>{money(w.get('close'))}</td>"
        f"<td>{money(w.get('stop'))}</td><td>{esc(w.get('relvol'))}</td>"
        f"<td>{esc(w.get('rsi2'))}</td></tr>" for w in watch)
    watch_block = (
        f"<table><tr><th>หุ้น</th><th>ปิด</th><th>stop</th><th>relvol</th>"
        f"<th>RSI2</th></tr>{watch_rows}</table>" if watch
        else '<div class="dim">ไม่มีชื่อใน watchlist</div>')

    top_rows = "".join(
        f"<tr><td>{esc(t.get('name'))}</td>"
        f"<td>{'—' if t.get('excess') is None else format(t['excess'], '+.2f')}</td>"
        f'<td title="{esc(t.get("verdict"))}">{esc(t.get("short"))}</td></tr>'
        for t in (study.get("top") or []))

    cut_txt = "—" if not study.get("cut") else "แบ่ง OOS " + str(study["cut"])

    notes = payload.get("notes") or []
    note_html = "".join(
        f'<div class="note"><time>{esc(n.get("at"))} · {esc(n.get("by"))}</time>'
        f'{esc(n.get("text"))}</div>' for n in notes[::-1][:8]) or \
        '<div class="dim">ยังไม่มีบันทึกของ AR</div>'

    run = payload.get("run") or {}
    run_block = ""
    if run.get("at"):
        rc = run.get("rc")
        run_block = (f'<pre>รอบล่าสุด {esc(run.get("at"))} · rc={esc(rc)}'
                     f'\n{esc(run.get("tail"))}</pre>')

    return f"""<!doctype html>
<html lang="th"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0d1117">
<title>พอร์ตเทรด · AR</title>
<style>{CSS}</style></head>
<body>
<header><h1>พอร์ตเทรด · PAPER</h1>
<span class="dim">รอบล่าสุด {esc(state.get("last_processed"))}</span></header>
<main>
<section class="card">
  <h2>มูลค่าพอร์ต</h2>
  <p class="big">{money(equity)}</p>
  <span class="pill {ret_cls}">{pct(ret)} จาก $150</span>
  <span class="pill">paper only · ไม่มีคำสั่งจริง</span>
  <div class="stats" style="margin-top:12px">
    <div class="stat"><span>เงินสด</span><b>{money(state.get("cash_usd"))}</b></div>
    <div class="stat"><span>กำไร/ขาดทุนรวม</span><b>{money(closed.get("pnl"))}</b></div>
    <div class="stat"><span>ไม้ที่ปิด</span><b>{closed.get("n", 0)}/20</b></div>
  </div>
  <div class="dim" style="margin-top:8px">
    win rate {('—' if closed.get("win_rate") is None else format(closed["win_rate"], ".0f") + "%")}
    · เหลืออีก {closed.get("to_gate", 20)} ไม้ก่อนถึงเกณฑ์เปิดเงินจริง
  </div>
  {sparkline(payload.get("equity") or [])}
  <div class="dim">เริ่ม {money(state.get("capital_usd"))} ·
    วันนี้ {money(equity)}</div>
</section>

<section class="card">
  <h2>ไม้ที่เปิดอยู่</h2>
  {pos_block}
  <h2 style="margin-top:14px">คำสั่งค้าง</h2>
  {pending_block}
</section>

<section class="card">
  <h2>ไม้ที่ปิดแล้ว</h2>
  {'<table><tr><th>หุ้น</th><th>เข้า</th><th>ออก</th><th>P&amp;L</th></tr>'
   + closed_rows + '</table>' if closed_rows else '<div class="dim">ยังไม่มีไม้ที่ปิด</div>'}
</section>

<section class="card">
  <h2>สแกนล่าสุด {esc(scan.get("latest_date"))}</h2>
  <div class="dim">จักรวาล {esc(scan.get("universe"))} ชื่อ ·
    A+ {esc(scan.get("a_plus_count"))} ·
    WaveTrend เขียว {esc(scan.get("wavetrend_count"))} ·
    แดง {esc(scan.get("wavetrend_red_count"))}</div>
  <div style="margin-top:10px">{watch_block}</div>
</section>

<section class="card">
  <h2>AR คุมพอร์ต</h2>
  <div class="dim" style="color:var(--txt);font-size:14px;margin-bottom:6px">
    สถานะวันนี้: <b>{esc(decision)}</b></div>
  <div class="dim">รอบถัดไปอ่านแท่งปิดล่าสุด เติมคำสั่งค้าง จัดการไม้เปิด
    แล้วคิว A+ ได้ไม่เกินหนึ่งไม้ — ทั้งหมดเป็นกระดาษ</div>
  <button class="act" onclick="runCycle()" id="runBtn">ให้ AR รันรอบใหม่</button>
  <div id="runOut">{run_block}</div>
  <h2 style="margin-top:16px">บันทึกของ AR</h2>
  <textarea id="note" placeholder="เขียนสิ่งที่ตัดสินใจวันนี้ เช่น 'ไม่มี A+ จึงถือเงินสด'"></textarea>
  <button class="act ghost" onclick="saveNote()">บันทึก</button>
  {note_html}
</section>

<section class="card">
  <h2>ผลทดสอบ indicator ({esc(study.get("n"))} ตัว)</h2>
  <div class="dim">ผ่าน {esc(study.get("pass"))} · อ่อน {esc(study.get("weak"))} ·
    ตก {esc(study.get("fail"))} · เกณฑ์คือชนะ SPY ในช่วงวันเดียวกัน
    ({esc(cut_txt)})</div>
  <table style="margin-top:8px"><tr><th>กฎ</th><th>ชนะ SPY %/เทรด</th><th>ผล</th></tr>
  {top_rows}</table>
  <div class="dim" style="margin-top:6px">ยังไม่มีตัวไหนผ่าน — indicator เป็น scanner
    ไม่ใช่คำสั่ง</div>
</section>
</main>
<script>
async function runCycle(){{
  const b=document.getElementById("runBtn");
  b.disabled=true;b.textContent="กำลังรัน...";
  try{{
    const r=await fetch("/api/run",{{method:"POST",headers:{{"Content-Type":"application/json"}},body:"{{}}"}});
    const d=await r.json();
    document.getElementById("runOut").innerHTML=
      '<pre>rc='+d.rc+'\\n'+(d.tail||"").replace(/[&<>]/g,c=>({{"&":"&amp;","<":"&lt;",">":"&gt;"}}[c]))+'</pre>';
    setTimeout(()=>location.reload(),1200);
  }}catch(e){{b.textContent="เชื่อมต่อไม่ได้";}}
  b.disabled=false;b.textContent="ให้ AR รันรอบใหม่";
}}
async function saveNote(){{
  const t=document.getElementById("note").value.trim();
  if(!t)return;
  await fetch("/api/note",{{method:"POST",headers:{{"Content-Type":"application/json"}},
    body:JSON.stringify({{text:t}})}});
  location.reload();
}}
setTimeout(()=>{{ if(document.activeElement.tagName!=="TEXTAREA") location.reload(); }},30000);
</script>
</body></html>
"""


# --------------------------------------------------------------------------
# actions
# --------------------------------------------------------------------------

def run_cycle(base: Path = HERE, timeout: int = RUN_TIMEOUT_S) -> dict:
    """Advance the paper account one session. Paper only, and one at a time."""
    if not RUN_LOCK.acquire(blocking=False):
        return {"rc": -1, "tail": "รอบก่อนยังรันอยู่", "busy": True}
    try:
        if LAST_RUN.get("at"):
            last = dt.datetime.fromisoformat(LAST_RUN["at"])
            waited = (dt.datetime.now(dt.timezone.utc) - last).total_seconds()
            if waited < COOLDOWN_S:
                return {"rc": -1, "tail": f"เพิ่งรันไป {int(waited)} วินาที รออีก "
                                          f"{int(COOLDOWN_S - waited)} วินาที", "busy": True}
        started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        try:
            proc = subprocess.run(
                [sys.executable, str(base / "paper_trader.py"), "--once"],
                cwd=str(base), capture_output=True, text=True, timeout=timeout)
            tail = (proc.stdout + proc.stderr).strip().splitlines()[-12:]
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            tail, rc = ["หมดเวลา: รอบนี้ใช้เวลานานเกินกำหนด"], -2
        LAST_RUN.update({"at": started, "rc": rc, "tail": "\n".join(tail), "by": "AR"})
        state = read_json(base / "state.json", {})
        add_note(
            f"รันรอบ {state.get('last_processed')}: equity "
            f"{money(state.get('equity_usd'))}, ไม้เปิด {len(state.get('positions') or [])}, "
            f"คำสั่งค้าง {'มี' if state.get('pending_order') else 'ไม่มี'}",
            base)
        return {"rc": rc, "tail": LAST_RUN["tail"]}
    finally:
        RUN_LOCK.release()


# --------------------------------------------------------------------------
# server
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    base = HERE

    def log_message(self, fmt, *args):  # keep the job log readable
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 8192:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            page = render_page(build_payload(self.base))
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(200, build_payload(self.base))
        elif path == "/api/health":
            self._json(200, {"ok": True, "paper": True,
                             "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/api/run":
            self._json(200, run_cycle(self.base))
        elif path == "/api/note":
            body = self._body()
            try:
                note = add_note(body.get("text", ""), self.base,
                                who=str(body.get("who") or "AR")[:20])
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(200, note)
        else:
            self._json(404, {"error": "not found"})


def serve(host: str, port: int, base: Path = HERE) -> None:
    Handler.base = base
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"trading web UI on http://{host}:{port} (paper only)", flush=True)
    httpd.serve_forever()


# --------------------------------------------------------------------------
# self-test
# --------------------------------------------------------------------------

def self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "state.json").write_text(json.dumps({
            "capital_usd": 150.0, "cash_usd": 148.28, "equity_usd": 148.28,
            "return_pct": -1.15, "last_processed": "2026-12-15",
            "positions": [], "pending_order": None,
            "closed": [{"symbol": "CMG", "entry": 38.83, "exit": 36.97,
                        "pnl_usd": -1.94, "reason": "stop"},
                       {"symbol": "PFE", "entry": 27.69, "exit": 27.96,
                        "pnl_usd": 0.21, "reason": "free capital"}],
            "history": [{"at": "2026-12-14T21:00:00+00:00", "equity": 150.0},
                        {"at": "2026-12-15T21:00:00+00:00", "equity": 148.28}],
        }), encoding="utf-8")
        (base / "scan.json").write_text(json.dumps({
            "latest_date": "2026-12-15", "universe": 896, "a_plus_count": 0,
            "wavetrend_count": 0, "wavetrend_red_count": 0,
            "watchlist": [{"symbol": "AHR", "close": 61.86, "stop": 58.63,
                           "relvol": 1.13, "rsi2": 42.22}],
        }), encoding="utf-8")
        (base / "indicator-study.json").write_text(json.dumps({
            "cut": "2024-12-16",
            "results": {
                "good": {"all": {"n": 500, "excess_mean": 0.39}, "verdict": "WEAK (x)"},
                "bad": {"all": {"n": 500, "excess_mean": -0.15}, "verdict": "FAIL (y)"},
            },
        }), encoding="utf-8")

        payload = build_payload(base)
        page = render_page(payload)
        assert "พอร์ตเทรด" in page
        assert "$148.28" in page, "equity must come from the state file"
        assert "CMG" in page and "AHR" in page
        assert payload["closed"]["n"] == 2 and payload["closed"]["wins"] == 1
        assert payload["closed"]["to_gate"] == 18
        assert payload["study"]["weak"] == 1 and payload["study"]["fail"] == 1
        assert "http://" not in page and "https://" not in page, \
            "the page must not fetch anything from the network"
        assert sparkline([]) == "" and "polyline" in sparkline(payload["equity"])

        note = add_note("ถือเงินสด", base)
        assert note["text"] == "ถือเงินสด" and read_notes(base)[-1]["text"] == "ถือเงินสด"
        try:
            add_note("   ", base)
            raise AssertionError("an empty note must be refused")
        except ValueError:
            pass

        # One cycle at a time: a second click while the lock is held is refused,
        # and nothing is spawned.
        RUN_LOCK.acquire()
        try:
            busy = run_cycle(base, timeout=1)
            assert busy.get("busy") and busy["rc"] == -1, busy
        finally:
            RUN_LOCK.release()
        LAST_RUN.update({"at": None, "rc": None, "tail": "", "by": None})

    print("webui self-test: PASS")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=12000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    serve(args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
