# งานหลักปัจจุบัน — 2026-12-17

Canonical pointer: `AKATH-GROWTH-YOUTUBE-001`
Registry: `AKATH_CORE/CANONICAL_TASK_REGISTRY.json`
Latest reading: **2026-12-17 01:57 UTC** (`aeris938-2/work/history.jsonl`, `ops/trading/state.json`)

## ตัวเลขล่าสุด

| Surface | Metric | Value | Note |
|---|---|---:|---|
| YouTube `@aerismusicth` | subscribers | 25 | 2.5% of 1,000 YPP gate |
| | videos | 104 | |
| | views | 9,381 | |
| | public watch-hours | 23.5 | measured 2026-11-13, older than the rest |
| Facebook Page | followers | 4 | last live read 2026-12-16 |
| | 28-day views | 6 | last live read 2026-12-16 |
| | queue | 37 posted / 9 pending | `grow.py status` |
| TikTok `@aeris.music4` | followers | 3 | last live read 2026-12-16 |
| | 7-day views | 45 | last live read 2026-12-16 |
| | queue | 46 posted / 11 pending | `grow.py status` |
| Shopee Affiliate | clicks | 2 | cached, not live (2026-11-19) |
| | orders | 0 | dashboard read hit CAPTCHA |
| | commission | ฿0 | |
| Trading (paper) | equity | $148.28 | -1.15% of $150, 0 positions · dashboard `desk-up.sh` :12000 |
| | last session | 2026-12-15 | rail green 2026-12-17 01:55Z |
| | closed trades | 2 / 20 | CMG -$1.94, PFE +$0.21; real money locked |
| | scan 2026-12-15 | 0 A+ / 0 tradeable | 896 names, 4 watchlist |

## สถานะหลัก

- **YouTube คือช่องที่มี traction สูงสุด** — 9,381 views แต่ยังห่าง YPP มาก (23.5 ชม./4,000)
- **คอขวดคือ retention ไม่ใช่ reach** — ซับมาไวกว่าชั่วโมงดู; experiment `playlist-handoff` ตัดสิน ~2026-12-23
- **Facebook/TikTok ยังเป็น reach ขนาดเล็ก** — คิวเหลือ 9 และ 11 ชิ้น
- **Shopee ยังไม่มี conversion** — 2 คลิก 0 ออเดอร์ และค่าล่าสุดเก่าตั้งแต่ 2026-11-19
- **Trading ยัง paper-only** — 2 จาก 20 เทรด, ยังไม่ผ่านเกณฑ์ +0.20R, ห้ามเปิดเงินจริง
- Rails สีเขียว: release (01:22Z), MV 4K (12-16 16:17Z), weekly audit (12-16 19:10Z), memory guard, paper trader (01:55Z)

## ลำดับงานถัดไป

1. **YouTube + retention** — ตัดสิน `playlist-handoff` ด้วย watch-hours ที่สด (ต้อง scrape Studio ใหม่) และปล่อยเพลงที่ยังไม่ขึ้นช่อง (~1 ใน 3 ของที่ publish ได้)
2. **เคลียร์คิว FB/TikTok** — crosspost rail เดินเอง; ต้องอ่านเลขสดผ่าน desktop เพื่อเติมช่อง UNKNOWN
3. **Trading** — คง paper-only, เก็บสถิติให้ถึง 20 เทรดก่อน; ทดสอบ indicator 20 ตัวแล้ว
   ไม่มีตัวไหนชนะ SPY อย่างมีนัย (`ops/trading/indicator-study.md`) — scanner ไม่ใช่คำสั่ง
4. **Shopee** — รอ traffic ที่แข็งแรงก่อน แล้วค่อยอ่าน dashboard ใหม่

## สิ่งที่ห้ามทำ

- ห้ามใช้เลข Shopee เก่าเป็นข้อมูลสด — ต้องระบุว่า cached 2026-11-19
- ห้ามใช้ watch-hours 23.5 ชม. เป็นค่าของวันนี้ — วัดเมื่อ 2026-11-13
- ห้ามรัน `reconcile_growth_scope.py` แบบเดิมที่เขียนทับด้วยค่าฮาร์ดโค้ด
- ห้ามเปิดเงินจริงใน trading

## อ้างอิง

- Preflight: `docs/preflight-current-work-2026-12-16.md`
- Trading system: `ops/trading/README.md`, `ops/trading/gemini-review.md`
- รายงาน 4 ผิว: `aeris938-2/work/growth-report.md`
