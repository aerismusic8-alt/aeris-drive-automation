#ifndef LCD_H
#define LCD_H

#include <Arduino.h>

// Glyph slots, defined once in lcdBegin(). A row string may embed the byte
// value of a slot to draw the icon inline.
#define GLYPH_ON    0
#define GLYPH_OFF   1
#define GLYPH_UP    2
#define GLYPH_DOWN  3
#define GLYPH_THERM 4
#define GLYPH_CLOCK 5
#define GLYPH_BULB  6
#define GLYPH_SEL   7

void lcdBegin();
bool lcdReady();
void lcdLines(const char *l1, const char *l2, const char *l3, const char *l4);
void lcdGlyph(uint8_t glyph, uint8_t col, uint8_t row);
void lcdFill(uint8_t col, uint8_t row, uint8_t count, uint8_t glyph);
void lcdAt(uint8_t col, uint8_t row, char c);

#endif
