# Gemini preflight — 2026-12-16T09:39:31+00:00

- task type: `system`
- model: `Gemini 3.1 Pro · Preview`

## Task

งาน: อัปเดต "งานหลักปัจจุบัน" ใน AKATH_CORE/CANONICAL_TASK_REGISTRY.json ให้ตรงกับข้อมูลจริงล่าสุด และปรับ AKATH_CORE/reconcile_growth_scope.py ไม่ให้รันแล้วย้อนตัวเลขเก่า

ข้อมูลจริง:
- growth-report.md วัดเมื่อ 2026-12-16 07:27 UTC: YouTube 25 subs, 94 videos, 8,727 views, 23.5 watch-hours (watch-hours วัดเมื่อ 2026-11-13); Facebook 4 followers, 6 views/28d; TikTok 3 followers, 45 views/7d; Shopee 2 clicks, 0 orders, ฿0 commission (ค่าสดอ่านไม่ได้ แคชเมื่อ 2026-11-19)
- grow.py status: Facebook posted 37 / pending 9; TikTok posted 46 / pending 11
- Trading paper: equity $148.28, -1.15%, 0 positions, last session 2026-12-14, paper-only
- ระบบใหม่ analysis-first routing เพิ่ง commit f8789a0
- registry current_work ยังชี้ AKATH-GROWTH-YOUTUBE-001 และ updated_at 2026-11-09
- ยังมี docs/ กับ catalog ที่ยังไม่ commit

ต้องการ:
1) ควรอัปเดตอะไรใน registry บ้าง และห้ามทำอะไร
2) ควรจัดอันดับงานหลักถัดไปอย่างไร (YouTube / Facebook / TikTok / Shopee / Trading / docs)
3) กับดักข้อมูลเก่า/ข้อมูลที่อ่านไม่ได้ที่ต้องระวัง
ตอบภาษาไทย ไม่เกิน 500 คำ ไม่ต้องถามกลับ

## Gemini

นี่คือการวิเคราะห์และแผนการทำงานที่กระชับเพื่อนำไปลงมือทำได้ทันทีครับ ความเสี่ยง / กับดักข้อมูลเก่าที่ต้องระวัง สคริปต์ทับข้อมูลใหม่: reconcile_growth_scope.py อาจดึงข้อมูลจากแคชเก่า (เช่น YT Watch-hours ของวันที่ 13 พ.ย. หรือ Shopee 19 พ.ย.) มาเขียนทับตัวเลขใหม่ที่อยู่ใน growth-report.md (16 ธ.ค.) State หาย: การแก้ Registry หรือรันสคริปต์อาจทำให้เกิดการรีเซ็ต state หรือ Git conflict กับไฟล์ docs/ และ catalog ที่ยังไม่ได้ Commit สิ่งที่ไม่ควรทำ และ สิ่งที่ควรอัปเดตใน Registry ห้ามทำ: ห้ามรัน reconcile_growth_scope.py ก่อนแก้ลอจิกเรื่อง Timestamp; ห้ามใช้ตัวเลข Shopee (0 orders) หรือ YT Watch-hours เก่ามาเนียนเป็นข้อมูลของวันนี้โดยไม่ระบุว่ามาจากแคช; ห้ามอัปเดต Registry ก่อนเคลียร์ Working tree ควรอัปเดต: แก้ updated_at เป็น 2026-12-16; อัปเดต current_work ให้บันทึกความคืบหน้าของ Commit f8789a0 (analysis-first routing) และใส่ตัวเลขล่าสุดของ YouTube (25 subs, 94 vids) รวมถึงคิวโพสต์ FB/TT วิธีที่ควรทำ (เรียงเป็นขั้น) 1. Commit ไฟล์ค้าง: Commit docs/ และ catalog ให้เรียบร้อยทันทีเพื่อล็อก State ปัจจุบัน 2. แก้ลอจิก Reconcile: เข้าไปแก้ AKATH_CORE/reconcile_growth_scope.py ให้เช็ค Timestamp ของข้อมูล หากข้อมูลใดเก่ากว่ากำหนด (Stale data เช่นเกิน 24 ชม.) ให้ข้ามการอัปเดตฟิลด์นั้นไป หรือบังคับให้ใช้ growth-report.md เป็น Source of Truth หลักในการ Reconcile 3. อัปเดต Registry: แก้ CANONICAL_TASK_REGISTRY.json ด้วยมือ (หรือรันสคริปต์ที่แก้แล้ว) เพื่อปรับ updated_at และสถานะงานปัจจุบัน 4. ทดสอบรัน: รันสคริปต์ Reconcile อีกครั้งเพื่อยืนยันว่าข้อมูลใหม่ (เช่น YT 25 subs) ไม่ถูกเขียนทับด้วยข้อมูลเก่า การจัดอันดับงานหลักถัดไป (Prioritization) 1. docs / catalog: ด่วนที่สุด เพื่อปิดความเสี่ยงเรื่อง Git working tree 2. YouTube & Content Queue (FB / TT): YT มี Traction ดีที่สุด (8.7k views) ควรโฟกัสเป็นช่องทางหลัก และรันระบบเพื่อเคลียร์คิวโพสต์ที่ค้างอยู่ของ FB (9 pending) และ TT (11 pending) ให้จบ 3. Trading: ความสำคัญต่ำ (สถานะ Paper-only, ไม่มี Position) พักไว้ก่อนได้ 4. Shopee: ความสำคัญต่ำสุด ยังไม่มี Conversion และแคชพังควรรอให้ Traffic จากช่องทางอื่นแข็งแรงกว่านี้ เกณฑ์วัดว่าสำเร็จ ไฟล์ CANONICAL_TASK_REGISTRY.json ระบุ updated_at เป็น 16 ธ.ค. 2026 พร้อมข้อมูลสถิติที่ตรงกับ growth-report.md สคริปต์ reconcile_growth_scope.py ทำงานสำเร็จโดยไม่เกิด Regression (ตัวเลขไม่ย้อนกลับไปค่าเก่า) ไม่มี Uncommitted files เหลืออยู่ใน Git
