#include <Wire.h>
#include <LiquidCrystal_I2C.h>

#include "config.h"
#include "lcd.h"

static LiquidCrystal_I2C lcd(LCD_ADDRESS, LCD_COLUMNS, LCD_ROWS);
static bool ready = false;

static const uint8_t GLYPHS[8][8] = {
    {0x0E, 0x1F, 0x1F, 0x1F, 0x1F, 0x0E, 0x00, 0x00},  // ON   filled dot
    {0x0E, 0x11, 0x11, 0x11, 0x11, 0x0E, 0x00, 0x00},  // OFF  hollow dot
    {0x04, 0x0E, 0x1F, 0x04, 0x04, 0x04, 0x00, 0x00},  // UP
    {0x04, 0x04, 0x04, 0x1F, 0x0E, 0x04, 0x00, 0x00},  // DOWN
    {0x04, 0x0A, 0x0A, 0x0A, 0x0E, 0x1F, 0x1F, 0x0E},  // thermometer
    {0x00, 0x0E, 0x11, 0x15, 0x15, 0x11, 0x0E, 0x00},  // clock
    {0x04, 0x0E, 0x0E, 0x0E, 0x04, 0x0E, 0x00, 0x00},  // bulb
    {0x00, 0x08, 0x0C, 0x0E, 0x0C, 0x08, 0x00, 0x00},  // selection arrow
};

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
    for (uint8_t i = 0; i < 8; i++) lcd.createChar(i, (uint8_t *)GLYPHS[i]);
}

bool lcdReady() { return ready; }

void lcdLines(const char *l1, const char *l2, const char *l3, const char *l4) {
    row(0, l1);
    row(1, l2);
    row(2, l3);
    row(3, l4);
}

void lcdGlyph(uint8_t glyph, uint8_t col, uint8_t rowIndex) {
    if (!ready || glyph > 7 || col >= LCD_COLUMNS) return;
    lcd.setCursor(col, rowIndex);
    lcd.write(glyph);
}

void lcdFill(uint8_t col, uint8_t rowIndex, uint8_t count, uint8_t glyph) {
    for (uint8_t i = 0; i < count; i++) lcdGlyph(glyph, col + i * 2, rowIndex);
}

void lcdAt(uint8_t col, uint8_t rowIndex, char c) {
    if (!ready || col >= LCD_COLUMNS) return;
    lcd.setCursor(col, rowIndex);
    lcd.write((uint8_t)c);
}
