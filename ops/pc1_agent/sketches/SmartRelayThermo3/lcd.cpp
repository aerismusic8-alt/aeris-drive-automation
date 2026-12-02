#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include "config.h"
#include "lcd.h"

static LiquidCrystal_I2C lcd(LCD_ADDRESS, LCD_COLUMNS, LCD_ROWS);
static bool ready = false;

static void row(uint8_t r, const char *text) {
    if (!ready || !text) return;
    char buf[LCD_COLUMNS + 1];
    snprintf(buf, sizeof(buf), "%-16s", text);
    lcd.setCursor(0, r);
    lcd.print(buf);
}

void lcdBegin() {
    Wire.begin(I2C_SDA, I2C_SCL);
    Wire.beginTransmission(LCD_ADDRESS);
    ready = (Wire.endTransmission() == 0);
    if (!ready) return;
    lcd.init();
    lcd.backlight();
    lcd.clear();
}

bool lcdReady() { return ready; }

void lcdLines(const char *l1, const char *l2, const char *l3, const char *l4) {
    row(0, l1);
    row(1, l2);
    row(2, l3);
    row(3, l4);
}
