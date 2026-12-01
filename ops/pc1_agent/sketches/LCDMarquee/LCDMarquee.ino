/*
 * LCDMarquee - ข้อความวิ่งบนจอ LCD + เปิด/ปิดจอด้วยปุ่มกด
 *
 * จอ  : LCD I2C 16x4 @ 0x27  (SDA=GPIO21, SCL=GPIO22)
 * ปุ่ม : GPIO 36, 39, 34, 35  (ขา input-only, บอร์ดมี pull-up ภายนอก = idle HIGH)
 *        กดปุ่มไหนก็ได้ = สลับ เปิด/ปิดจอ
 * รีเลย์: ตรึง OFF ไว้ (ไม่ควบคุม) เพราะปล่อยลอยแล้วโมดูลรีเลย์สั่น/คราง
 *
 * หมายเหตุ: จอ HD44780 มาตรฐานไม่มีฟอนต์ไทย — ข้อความเป็นภาษาอังกฤษ
 */

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// ---- จอ ----
#define LCD_ADDR 0x27
#define LCD_COLS 16
#define LCD_ROWS 4
#define I2C_SDA  21
#define I2C_SCL  22

// ---- รีเลย์: ตรึง OFF (รวมทุกขาที่เคยถูกใช้เป็นรีเลย์ในโปรเจกต์เดิม) ----
const uint8_t relayPin[] = {33, 25, 26, 27, 14, 12, 13, 15};
const int RELAY_N = sizeof(relayPin) / sizeof(relayPin[0]);

// ---- ปุ่มกด ----
const uint8_t btnPin[] = {36, 39, 34, 35};
const int BTN_N = sizeof(btnPin) / sizeof(btnPin[0]);
const uint16_t DEBOUNCE_MS = 40;    // ต้องนิ่งขนาดนี้ถึงนับว่ากดจริง
const uint16_t COOLDOWN_MS = 300;   // กันกดครั้งเดียวกลายเป็นหลายรอบ

bool btnStable[BTN_N];
unsigned long btnChangeAt[BTN_N];
unsigned long lastToggle = 0;

// ---- ข้อความ ----
#define STEP_MS 300
#define GAP     "   *   "
const char* TITLE = "*** AERIS MUSIC ***";
const char* MSG[3] = {
  "THAI SONGS EVERY DAY",
  "FOLLOW: FB PAGE  /  TIKTOK @aeris.music4",
  "NEW CLIP EVERY EVENING 18:00"
};

LiquidCrystal_I2C lcd(LCD_ADDR, LCD_COLS, LCD_ROWS);

bool displayOn = true;
unsigned long lastTick = 0;
int offset[3] = {0, 0, 0};

String spaces(int n) { String s; for (int i = 0; i < n; i++) s += ' '; return s; }
int cycleLength(int r) { return (int)strlen(MSG[r]) + (int)strlen(GAP) + LCD_COLS; }

void drawRow(int r) {
  String canvas = spaces(LCD_COLS) + MSG[r] + GAP + spaces(LCD_COLS);
  lcd.setCursor(0, r + 1);
  lcd.print(canvas.substring(offset[r], offset[r] + LCD_COLS));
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
  // รีเลย์ OFF ก่อนอย่างอื่น เพื่อไม่ให้ได้ยินเสียงสั่นตอนบูต
  for (int i = 0; i < RELAY_N; i++) {
    pinMode(relayPin[i], OUTPUT);
    digitalWrite(relayPin[i], HIGH);
  }

  Serial.begin(115200);
  Serial.println();
  Serial.println("LCDMarquee: scroll + buttons 36/39/34/35 (relays held OFF)");

  // 34-39 เป็นขา input-only: ใส่ pull-up ภายในไม่ได้ บอร์ดมี pull-up ภายนอกให้แล้ว
  for (int i = 0; i < BTN_N; i++) {
    pinMode(btnPin[i], INPUT);
    btnStable[i] = digitalRead(btnPin[i]);
    btnChangeAt[i] = millis();
    Serial.printf("BTN GPIO%d idle=%s\n", btnPin[i], btnStable[i] ? "HIGH" : "LOW");
  }

  Wire.begin(I2C_SDA, I2C_SCL);
  scanI2C();
  lcd.init();
  lcd.backlight();
  lcd.clear();

  for (int r = 0; r < 3; r++) offset[r] = (cycleLength(r) / 3) * r;
  displayOnNow();
}

void loop() {
  // ---- ปุ่ม: นับว่ากดเมื่อสถานะนิ่งเกิน DEBOUNCE_MS ----
  for (int i = 0; i < BTN_N; i++) {
    bool now = digitalRead(btnPin[i]);
    if (now != btnStable[i]) {
      if (millis() - btnChangeAt[i] > DEBOUNCE_MS) {
        btnStable[i] = now;
        btnChangeAt[i] = millis();
        if (millis() - lastToggle > COOLDOWN_MS) {
          lastToggle = millis();
          Serial.printf("BTN GPIO%d -> %s\n", btnPin[i], now ? "HIGH" : "LOW");
          if (displayOn) displayOff(); else displayOnNow();
        }
      }
    } else {
      btnChangeAt[i] = millis();
    }
  }

  // ---- ข้อความวิ่ง ----
  if (!displayOn) return;
  if (millis() - lastTick < STEP_MS) return;
  lastTick = millis();
  for (int r = 0; r < 3; r++) {
    drawRow(r);
    offset[r] = (offset[r] + 1) % cycleLength(r);
  }
}
