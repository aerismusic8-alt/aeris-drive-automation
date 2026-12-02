#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include "config.h"
#include "relay.h"
#include "lcd.h"

static LiquidCrystal_I2C lcd(LCD_ADDRESS, LCD_COLUMNS, LCD_ROWS);
static bool ready = false;

static void row(uint8_t r, const char *text) {
    if (!ready) return;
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

void lcdPaint(uint8_t channel, bool on, bool onHigh) {
    char line[24];
    row(0, "SMART RELAY V3");
    snprintf(line, sizeof(line), "CH%u GPIO%u  %s", channel + 1, relayPin[channel],
             on ? "ON" : "off");
    row(1, line);
    snprintf(line, sizeof(line), "ON=%s  K1 next", onHigh ? "HIGH" : "LOW");
    row(2, line);
    row(3, "K2 on K3 off K4");
}

void lcdMessage(const char *line1, const char *line2) {
    row(0, line1);
    row(1, line2);
    row(2, "");
    row(3, "");
}
