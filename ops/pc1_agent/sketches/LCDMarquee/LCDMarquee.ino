/*
 * LCDMarquee - ข้อความวิ่งบนจอ LCD I2C + เปิด/ปิดจอด้วยปุ่มกด
 *
 * จอ : LCD I2C 16x4 ที่ 0x27 (SDA=GPIO21, SCL=GPIO22)
 * ปุ่ม: GPIO 32, 33, 25, 4, 16, 17 — กดปุ่มไหนก็ได้ = สลับ เปิด/ปิดจอ
 *       ตรวจ "ขอบสัญญาณ" ทั้งขาขึ้นและขาลง ไม่สนว่าวงจรเป็น active-low
 *       หรือ active-high (บอร์ดนี้บางขาต่อ pull-down ภายนอก อ่านได้ LOW ตอนยังไม่กด)
 *
 * ปิดจอ = ล้างข้อความ + ดับไฟ backlight (ไม่ใช่แค่หยุดวิ่ง)
 * ไม่แตะรีเลย์เลย
 *
 * หมายเหตุ: จอ HD44780 มาตรฐานไม่มีฟอนต์ไทย — ใช้ภาษาอังกฤษ
 */

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---- ฮาร์ดแวร์ ----
#define LCD_ADDR   0x27
#define LCD_COLS   16
#define LCD_ROWS   4
#define I2C_SDA    21
#define I2C_SCL    22

// ---- รีเลย์: ไม่ได้ควบคุม แต่ต้อง "ปิดให้เงียบ" ----
// ขารีเลย์ของโปรเจกต์ V3 = 26, 27, 14, 12, 13, 15 (Active LOW)
// ถ้าปล่อยลอย รีเลย์จะสั่น/คราง => ตั้ง OUTPUT HIGH (OFF) ทันทีตั้งแต่ boot
#define RELAY_COUNT 6
const uint8_t relayPin[RELAY_COUNT] = {26, 27, 14, 12, 13, 15};

// ---- ปุ่มกด ----
#define BTN_COUNT  6
const uint8_t btnPin[BTN_COUNT] = {32, 33, 25, 4, 16, 17};
const uint16_t DEBOUNCE_MS = 250;   // กันกดครั้งเดียวติดหลายรอบ

// ---- การวิ่ง ----
#define STEP_MS    300
#define GAP        "   *   "

const char* TITLE = "*** AERIS MUSIC ***";
const char* MSG[3] = {
  "THAI SONGS EVERY DAY",
  "FOLLOW: FB PAGE  /  TIKTOK @aeris.music4",
  "NEW CLIP EVERY EVENING 18:00"
};

LiquidCrystal_I2C lcd(LCD_ADDR, LCD_COLS, LCD_ROWS);

bool displayOn = true;
bool btnLast[BTN_COUNT];
unsigned long lastPress = 0;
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

void drawAll() {
  lcd.setCursor(0, 0);
  lcd.print(TITLE);
  for (int r = 0; r < 3; r++) drawRow(r);
}

void displayOff() {
  lcd.clear();
  lcd.noBacklight();
  displayOn = false;
  Serial.println("DISPLAY: OFF");
}

void displayOnNow() {
  lcd.backlight();
  lcd.clear();
  drawAll();
  displayOn = true;
  Serial.println("DISPLAY: ON");
}

void scanI2C() {
  Serial.println("I2C scan:");
  int found = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  found 0x%02X%s\n", a, a == LCD_ADDR ? "  <-- LCD" : "");
      found++;
    }
  }
  if (!found) Serial.println("  nothing on the bus: check SDA=21 SCL=22 5V GND");
}

void setup() {
  Serial.begin(115200);
  Serial.println();
  Serial.println("LCDMarquee: scroll + button on/off (no relays)");

  for (int i = 0; i < RELAY_COUNT; i++) {
    pinMode(relayPin[i], OUTPUT);
    digitalWrite(relayPin[i], HIGH);   // Active LOW = OFF
  }

  // บอร์ดนี้บางขามี pull-down ภายนอกอยู่แล้ว (อ่านได้ LOW ตอนไม่กด)
  // การเปิด pull-up ทับลงไปทำให้แรงดันครึ่ง ๆ -> โมดูลที่ต่ออยู่สั่น/คราง
  // จึงตรวจเองว่า "ขานี้มี pull-down ไหม" แล้วเลือกโหมดให้ตรง
  for (int i = 0; i < BTN_COUNT; i++) {
    pinMode(btnPin[i], INPUT_PULLUP);
    delay(5);
    if (digitalRead(btnPin[i]) == LOW) pinMode(btnPin[i], INPUT);  // มี pull-down ภายนอก
    btnLast[i] = digitalRead(btnPin[i]);
  }
  Serial.print("buttons:");
  for (int i = 0; i < BTN_COUNT; i++) {
    Serial.printf(" GPIO%d=%s", btnPin[i], btnLast[i] == HIGH ? "HIGH" : "LOW");
  }
  Serial.println();

  Wire.begin(I2C_SDA, I2C_SCL);
  scanI2C();
  lcd.init();
  lcd.backlight();
  lcd.clear();

  for (int r = 0; r < 3; r++) offset[r] = (cycleLength(r) / 3) * r;
  displayOnNow();
}

void loop() {
  // ---- ปุ่มกด: กดปุ่มไหนก็ได้ สลับ เปิด/ปิด ----
  for (int i = 0; i < BTN_COUNT; i++) {
    bool now = digitalRead(btnPin[i]);
    // เปลี่ยนสถานะไม่ว่าทิศไหน = มีคนกด (กันทั้งวงจร active-low และ active-high)
    if (now != btnLast[i] && millis() - lastPress > DEBOUNCE_MS) {
      lastPress = millis();
      Serial.printf("BTN GPIO%d pressed -> ", btnPin[i]);
      if (displayOn) displayOff(); else displayOnNow();
    }
    btnLast[i] = now;
  }

  // ---- ข้อความวิ่ง (เฉพาะตอนจอเปิด) ----
  if (!displayOn) return;
  if (millis() - lastTick < STEP_MS) return;
  lastTick = millis();
  for (int r = 0; r < 3; r++) {
    drawRow(r);
    offset[r] = (offset[r] + 1) % cycleLength(r);
  }
}
