# งานหลักปัจจุบัน — 2026-12-16

Canonical pointer: `AKATH-GROWTH-YOUTUBE-001`  
Registry: `AKATH_CORE/CANONICAL_TASK_REGISTRY.json`  
Latest reading: **2026-12-16 07:27 UTC** (`aeris938-2/work/history.jsonl`)

## ตัวเลขล่าสุด

| Surface | Metric | Value | Note |
|---|---|---:|---|
| YouTube `@aerismusicth` | subscribers | 25 | 2.5% of 1,000 YPP gate |
| | videos | 94 | |
| | views | 8,727 | |
| | public watch-hours | 23.5 | measured 2026-11-13, older than the rest |
| Facebook Page | followers | 4 | |
| | 28-day views | 6 | |
| | queue | 37 posted / 9 pending | `grow.py status` |
| TikTok `@aeris.music4` | followers | 3 | |
| | 7-day views | 45 | |
| | queue | 46 posted / 11 pending | `grow.py status` |
| Shopee Affiliate | clicks | 2 | cached, not live |
| | orders | 0 | |
| | commission | ฿0 | dashboard read hit CAPTCHA |
| Trading (paper) | equity | $148.28 | -1.15%, 0 positions |
| | last session | 2026-12-14 | paper-only; no real money |

## สถานะหลัก

- **YouTube คือช่องที่มี traction สูงสุด** — 8,727 views แต่ยังห่าง YPP มาก
- **Facebook/TikTok ยังเป็น reach ขนาดเล็ก** — คิวเหลือ 9 และ 11 ชิ้น
- **Shopee ยังไม่มี conversion** — 2 คลิก 0 ออเดอร์ และค่าล่าสุดเก่าตั้งแต่ 2026-11-19
- **Trading ยัง paper-only** — ยังไม่ผ่านเกณฑ์ 20+ trades / +0.20R
- **ระบบ analysis-first routing** ใช้งานแล้ว (commit `f8789a0`)

## ลำดับงานถัดไป

จาก preflight `Gemini 3.1 Pro · Preview` (`docs/preflight-current-work-2026-12-16.md`):

1. **ปิดงานค้าง docs/ และ catalog** — ลด state drift ก่อนเริ่มงานใหม่
2. **YouTube + เคลียร์คิว FB/TikTok** — YouTube คือช่องที่ควรลงแรงที่สุด
3. **Trading** — ความสำคัญต่ำกว่า; คง paper-only
4. **Shopee** — รอ traffic ที่แข็งแรงก่อน แล้วค่อยอ่าน dashboard ใหม่

## สิ่งที่ห้ามทำ

- ห้ามใช้เลข Shopee เก่าเป็นข้อมูลสด — ต้องระบุว่า cached 2026-11-19
- ห้ามใช้ watch-hours 23.5 ชม. เป็นค่าของวันนี้ — วัดเมื่อ 2026-11-13
- ห้ามรัน `reconcile_growth_scope.py` แบบเดิมที่เขียนทับด้วยค่าฮาร์ดโค้ด
- ห้ามเปิดเงินจริงใน trading
