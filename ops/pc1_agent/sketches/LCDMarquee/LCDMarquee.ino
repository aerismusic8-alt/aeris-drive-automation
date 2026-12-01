/*
 * LCDMarquee - ข้อความวิ่งบนจอ LCD I2C 16x4 (โหมดโฆษณา)
 *
 * ใช้จอ LCD 20x4/16x4 ที่มีโมดูล I2C (0x27) ตาม config.h ของโปรเจกต์ V3
 *   SDA = GPIO 21 , SCL = GPIO 22
 *
 * ไม่แตะรีเลย์เลย — sketch นี้ไม่รู้จักรีเลย์ ไม่สั่งขาใด ๆ นอกจาก I2C
 *
 * หมายเหตุภาษาไทย: จอ LCD มาตรฐาน (ชิป HD44780) ไม่มีฟอนต์ไทยในตัว
 * ถ้าพิมพ์ภาษาไทยลงไปจะขึ้นเป็นตัวประหลาด จอที่ขึ้นไทยได้ต้องเป็นรุ่นที่
 * มี ROM ภาษาไทย (หรือใช้จอกราฟิก) — ค่าเริ่มต้นในไฟล์นี้จึงเป็นอังกฤษ
 * ถ้าจอของคุณเป็นรุ่นไทย ให้แก้ข้อความใน MSG[] เป็นภาษาไทยได้เลย
 */

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---- ตั้งค่าฮาร์ดแวร์ ----
#define LCD_ADDR   0x27
#define LCD_COLS   16
#define LCD_ROWS   4
#define I2C_SDA    21
#define I2C_SCL    22

// ---- ตั้งค่าการวิ่ง ----
#define STEP_MS    300    // ยิ่งน้อยยิ่งวิ่งเร็ว (300 = ช้าแบบอ่านทัน)
#define GAP        "   *   "   // ตัวคั่นเมื่อข้อความวนจบรอบ

// ---- ข้อความ (บรรทัดบนสุดอยู่นิ่ง ที่เหลือวิ่ง) ----
const char* TITLE = "*** AERIS MUSIC ***";

const char* MSG[3] = {
  "THAI SONGS EVERY DAY",
  "FOLLOW: FB PAGE  /  TIKTOK @aeris.music4",
  "NEW CLIP EVERY EVENING 18:00"
};

LiquidCrystal_I2C lcd(LCD_ADDR, LCD_COLS, LCD_ROWS);

unsigned long lastTick = 0;
int offset[3] = {0, 0, 0};

String spaces(int n) {
  String s;
  for (int i = 0; i < n; i++) s += ' ';
  return s;
}

int cycleLength(int row) {
  return (int)strlen(MSG[row]) + (int)strlen(GAP) + LCD_COLS;
}

void drawRow(int row) {
  String canvas = spaces(LCD_COLS) + MSG[row] + GAP + spaces(LCD_COLS);
  lcd.setCursor(0, row + 1);
  lcd.print(canvas.substring(offset[row], offset[row] + LCD_COLS));
}

// สแกนบัส I2C ว่าจอต่ออยู่จริงไหม และอยู่ที่ address ไหน
void scanI2C() {
  Serial.println("I2C scan:");
  int found = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  found 0x%02X\n", a);
      found++;
      if (a == LCD_ADDR) Serial.println("  ^ LCD_ADDR - using this one");
    }
  }
  if (!found) {
    Serial.println("  nothing on the bus: check SDA=GPIO21, SCL=GPIO22, 5V, GND");
  }
}

void setup() {
  Serial.begin(115200);
  Serial.println();
  Serial.println("LCDMarquee: scrolling 3 lines, no relays");

  Wire.begin(I2C_SDA, I2C_SCL);
  scanI2C();
  lcd.init();
  lcd.backlight();
  lcd.clear();

  lcd.setCursor(0, 0);
  lcd.print(TITLE);

  // เริ่มแต่ละบรรทัดเหลื่อมกัน จะได้ดูเหมือนป้ายโฆษณา ไม่วิ่งพร้อมกันหมด
  for (int r = 0; r < 3; r++) {
    offset[r] = (cycleLength(r) / 3) * r;
    drawRow(r);
  }
}

void loop() {
  if (millis() - lastTick < STEP_MS) return;
  lastTick = millis();

  for (int r = 0; r < 3; r++) {
    drawRow(r);
    offset[r] = (offset[r] + 1) % cycleLength(r);
  }
}
