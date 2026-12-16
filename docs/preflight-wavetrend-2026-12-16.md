# Gemini preflight — 2026-12-16T11:46:54+00:00

- task type: `trading`
- model: `Gemini 3.1 Pro · Preview`

## Task

งาน: เพิ่ม WaveTrend Oscillator [LazyBear] เข้าไปใช้หาหุ้นในงานเทรดดิ้ง paper

บริบท:
- ตอนนี้ ops/trading/paper_trader.py เป็น daily-bar growth account, ทุน $150, paper-only, A+ breakout, max 1 position, whole shares, risk 2-3%, เป้า 2R
- Gemini preflight เดิมบอกว่า strategy ยังไม่พร้อมเงินจริง: whole-share math, 2R ขัดกับ outlier edge, survivorship bias
- ผู้ใช้ต้องการใช้ WaveTrend [LazyBear] จาก TradingView: จุดเขียวใน oversold = buy ปลายรอบขาลง, จุดแดงใน overbought = sell
- ข้อมูลที่มี: Yahoo daily bars ผ่าน ops/trading/fetch_market_data.py; universe 897 หุ้น; ต้องไม่ใช้ lookahead

ต้องการ:
1) ควรใช้ WaveTrend เป็น scanner หาหุ้น หรือแทน strategy เดิม หรือเป็น filter เสริม — เพราะอะไร
2) สูตร LazyBear ที่ถูกต้อง (n1=10, n2=21) และการนิยามจุดเขียว/แดงแบบไม่ lookahead
3) วิธี integrate กับ paper_trader โดยไม่ทำให้ edge เดิมพัง และควร backtest อย่างไร
4) กับดัก: signal repaint, false cross, timeframe, liquidity, whole-share, survivorship bias
5) เกณฑ์วัดว่าควรShipหรือไม่
ตอบภาษาไทย ไม่เกิน 600 คำ ไม่ต้องถามกลับ

## Gemini

นี่คือการวิเคราะห์เชิงลึกแบบตรงไปตรงมา เพื่อเตรียมพร้อมก่อนเขียนโค้ดเพิ่ม WaveTrend เข้าสู่ระบบ: 1. บทบาทของ WaveTrend: ควรเป็น "Filter เสริม" หรือ "Scanner" ไม่ควรใช้แทน Strategy เดิม (A+ Breakout) แต่ควรใช้เป็น Filter เสริมสำหรับการหาจังหวะ Pullback (ย่อซื้อ) ในหุ้นที่เป็นขาขึ้นชัดเจน เหตุผล: A+ Breakout ซื้อเมื่อราคาทะลุแนวต้าน แต่ WaveTrend (WT) เป็น Oscillator แบบ Mean-reversion ที่ให้สัญญาณซื้อเมื่อราคา Oversold การใช้ WT เพียวๆ จะทำให้คุณไปรับมีดที่กำลังตก (Catching a falling knife) ซึ่งขัดแย้งกับหลักการ Breakout วิธีใช้ที่เหมาะสม: ใช้เป็น Scanner กรองหุ้น 897 ตัว ที่อยู่ในเทรนด์ขาขึ้น (เช่น ราคา > EMA 50) และ เพิ่งเกิดจุดเขียวใน WT เพื่อหาจุดเข้าที่มีความเสี่ยงต่ำ (Low-risk entry) 2. ความเสี่ยง / กับดักที่อาจพลาด (Traps) Signal Repaint & Lookahead Bias: อินดิเคเตอร์ที่ใช้ EMA จะคำนวณจากราคา Close หากใช้ราคาปัจจุบันที่ตลาดยังไม่ปิด สัญญาณจะกระพริบไปมา False Cross: จุดเขียวในตลาดหมี หรือหุ้นที่กำลังลงแรง มักเป็นสัญญาณหลอก (Dead cat bounce) Whole-share Math & $150 Capital: ทุน $150 + กฎเสี่ยง 2-3% (แปลว่ายอมขาดทุนได้แค่ $3-$4.5 ต่อไม้) หากใช้ซื้อหุ้นราคา $50 คุณซื้อได้แค่ 3 หุ้น และต้องตั้ง Stop loss แคบมาก ($1-$1.5) ซึ่งอาจถูกสะบัดโดน Stop loss ได้ง่าย Survivorship Bias: ข้อมูล Yahoo ปัจจุบันไม่มีหุ้นที่ถูกถอดออกจากตลาด (Delisted) การ Backtest จะดูดีเกินจริงเพราะคุณทดสอบเฉพาะหุ้นที่รอดตายมาถึงวันนี้ 3. สิ่งที่ไม่ควรทำ ห้ามเข้าซื้อเพียงเพราะมีจุดเขียวอย่างเดียว โดยไม่ดูโครงสร้างราคา (Price Action) และแนวโน้มหลัก ห้ามคำนวณสัญญาณซื้อขายจากบาร์ของวันนี้ (Day T) ต้องใช้สัญญาณที่คอนเฟิร์มแล้วจากบาร์เมื่อวาน (Day T-1) เพื่อเข้าซื้อที่ราคาเปิดของวันนี้ (Day T Open) ห้ามฝืนเทรดหุ้นที่มี Liquidity ต่ำ แม้จะมีจุดเขียวสวยแค่ไหน เพราะ Slippage จะกินกำไรหมด โดยเฉพาะพอร์ตขนาดเล็ก 4. วิธีที่ควรทำ (เรียงเป็นขั้น) Step 1: เขียนสูตร WaveTrend แบบไม่ Lookahead ใช้สูตร LazyBear ต้นฉบับ: ap = (High + Low + Close) / 3 esa = EMA(ap, 10) d = EMA(abs(ap - esa), 10) ci = (ap - esa) / (0.015 * d) wt1 = EMA(ci, 21) wt2 = SMA(wt1, 4) จุดเขียว (Buy Signal): wt1 ตัด wt2 ขึ้น และ wt1 < -60 (Oversold) จุดแดง (Sell Signal): wt1 ตัด wt2 ลง และ wt1 > 60 (Overbought) สำคัญ: ทำการ .shift(1) สัญญาณจุดเขียว/แดง เพื่อใช้เป็น Action ของวันถัดไป Step 2: Integrate เข้ากับ fetch_market_data.py คำนวณ WT ให้จบในฝั่ง Data Pipeline เพิ่มเงื่อนไข Filter: หุ้นต้องมีปริมาณการซื้อขายเฉลี่ย (Volume) เพียงพอ และโครงสร้างเป็นขาขึ้น Step 3: ปรับ paper_trader.py และ Backtest ปรับ Logic การเข้าซื้อ: ถ้าเกิดจุดเขียวเมื่อวาน + เข้าเงื่อนไข A+ Setup ให้สร้างคำสั่งซื้อที่ราคา Open การจำลองพอร์ต $150 ต้องปัดเศษจำนวนหุ้นลงเป็นจำนวนเต็ม (Floor) เสมอ และคำนวณ Position Sizing ให้เป๊ะ 5. เกณฑ์วัดว่าสำเร็จ (Ship Criteria) 1. No Lookahead: โค้ดสามารถรันบนข้อมูลรายวันได้โดยไม่ดึงราคาปิดของอนาคตมาใช้ 2. Sizing Valid: ระบบยอมให้เทรดเฉพาะหุ้นที่คำนวณ Position Size แบบ Whole-share แล้วไม่เกิน $150 ทุนรวม และ Risk ไม่เกิน 3% ($4.5) 3. Positive Expectancy: Backtest (บน Paper) แสดงให้เห็นว่า Win Rate และ Payoff Ratio (เช่น 2R) สามารถเอาชนะ False Cross ของ WT ได้เมื่อประกอบกับ Trend Filter
