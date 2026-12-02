#ifndef LCD_H
#define LCD_H

#include <Arduino.h>

void lcdBegin();
bool lcdReady();
void lcdLines(const char *l1, const char *l2, const char *l3, const char *l4);

#endif
