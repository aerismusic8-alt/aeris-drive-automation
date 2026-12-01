/*
 * ButtonScan - หาว่าปุ่มกดบนบอร์ดต่ออยู่กับ GPIO ตัวไหน (diagnostic)
 * ทำงานคู่กับจอ LCD: ข้อความยังวิ่งอยู่ และ log ทุกครั้งที่ขาเปลี่ยนสถานะ
 * รีเลย์ถูกตรึง OFF (HIGH) เพื่อไม่ให้สั่น
 */
#include <Wire.h>
#include <LiquidCrystal_I2C.h>

#define LCD_ADDR 0x27
#define LCD_COLS 16
#define LCD_ROWS 4
#define I2C_SDA  21
#define I2C_SCL  22


// ขาที่จะเฝ้าดู (ยกเว้น 21/22 ที่ใช้ I2C และขารีเลย์)
const uint8_t monPin[] = {4, 5, 12, 13, 14, 15, 16, 17, 18, 19, 23, 25, 26, 27, 32, 33, 34, 35, 36, 39};
const int MON_COUNT = sizeof(monPin) / sizeof(monPin[0]);
bool monLast[MON_COUNT];

// ขาที่มี pull-down ภายนอก (อ่าน LOW ตอนไม่กด) -> ใช้ INPUT เปล่า
bool needsPullup(uint8_t p) {
  return !(p == 25 || p == 32 || p == 33 || p >= 34);
}

LiquidCrystal_I2C lcd(LCD_ADDR, LCD_COLS, LCD_ROWS);

const char* TITLE = "*** AERIS MUSIC ***";
const char* MSG[3] = {
  "THAI SONGS EVERY DAY",
  "FOLLOW: FB PAGE  /  TIKTOK @aeris.music4",
  "NEW CLIP EVERY EVENING 18:00"
};
#define GAP "   *   "
#define STEP_MS 300
int offset[3] = {0, 0, 0};
unsigned long lastTick = 0;
unsigned long lastHb = 0;

String spaces(int n) { String s; for (int i = 0; i < n; i++) s += ' '; return s; }
int cycleLength(int r) { return (int)strlen(MSG[r]) + (int)strlen(GAP) + LCD_COLS; }

void drawRow(int r) {
  String canvas = spaces(LCD_COLS) + MSG[r] + GAP + spaces(LCD_COLS);
  lcd.setCursor(0, r + 1);
  lcd.print(canvas.substring(offset[r], offset[r] + LCD_COLS));
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println("BUTTONSCAN start");

  // ไม่ตั้งขาไหนเป็น OUTPUT เลย: ถ้าขาปุ่มถูกขับเป็น OUTPUT การกดจะมองไม่เห็น
  // (เสียงรีเลย์อาจกลับมาดังช่วงทดสอบนี้ - ยอมรับได้ เพราะเป็นโหมดตรวจ)
  for (int i = 0; i < MON_COUNT; i++) {
    pinMode(monPin[i], needsPullup(monPin[i]) ? INPUT_PULLUP : INPUT);
  }
  delay(50);
  for (int i = 0; i < MON_COUNT; i++) {
    monLast[i] = digitalRead(monPin[i]);
    Serial.printf("PIN GPIO%-2d idle=%s mode=%s\n", monPin[i],
                  monLast[i] ? "HIGH" : "LOW",
                  needsPullup(monPin[i]) ? "PULLUP" : "INPUT");
  }
  Serial.println("PRESS A BUTTON NOW - every change is logged");

  Wire.begin(I2C_SDA, I2C_SCL);
  lcd.init();
  lcd.backlight();
  lcd.clear();
  lcd.setCursor(0, 0);
  lcd.print(TITLE);
  for (int r = 0; r < 3; r++) { offset[r] = (cycleLength(r) / 3) * r; drawRow(r); }
}

unsigned long hitUntil = 0;
const char* hitText = "";

void showHit(uint8_t pin, bool level) {
  static char buf[22];
  snprintf(buf, sizeof(buf), "GPIO %-2d -> %s", pin, level ? "HIGH" : "LOW");
  hitText = buf;
  hitUntil = millis() + 2500;
}

void loop() {
  for (int i = 0; i < MON_COUNT; i++) {
    bool now = digitalRead(monPin[i]);
    if (now != monLast[i]) {
      Serial.printf("CHG t=%lu GPIO%-2d %s -> %s\n", millis(), monPin[i],
                    monLast[i] ? "HIGH" : "LOW", now ? "HIGH" : "LOW");
      monLast[i] = now;
      showHit(monPin[i], now);
    }
  }

  if (millis() - lastHb > 10000) {
    lastHb = millis();
    Serial.print("HB ");
    for (int i = 0; i < MON_COUNT; i++) Serial.printf("%d:%d ", monPin[i], monLast[i]);
    Serial.println();
  }

  if (hitUntil && millis() < hitUntil) {
    lcd.setCursor(0, 0);
    lcd.print(hitText);
    return;
  } else if (hitUntil) {
    hitUntil = 0;
    lcd.setCursor(0, 0);
    lcd.print(TITLE);
  }

  if (millis() - lastTick >= STEP_MS) {
    lastTick = millis();
    for (int r = 0; r < 3; r++) { drawRow(r); offset[r] = (offset[r] + 1) % cycleLength(r); }
  }
}
