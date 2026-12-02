#ifndef LCD_H
#define LCD_H

#include <Arduino.h>

void lcdBegin();
bool lcdReady();
void lcdPaint(uint8_t channel, bool on, bool onHigh);
void lcdMessage(const char *line1, const char *line2);

#endif
