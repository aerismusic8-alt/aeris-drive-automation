#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>

// Relay header on the Pad Expanded board, in the manual's J31/J40 order:
// channel 1..6 = GPIO 33, 25, 26, 27, 14, 12.
// K's module is ACTIVE HIGH: HIGH = relay ON.
#define RELAY_COUNT 6
#define RELAY_ON_LEVEL HIGH
#define RELAY_OFF_LEVEL LOW

// Board keys; input-only pins with external pull-ups, so pressed = LOW.
#define KEY_COUNT 4
#define KEY_NEXT   36
#define KEY_TOGGLE 39
#define KEY_ALLOFF 34
#define KEY_FLIP   35

// LCD 16x4 on I2C
#define LCD_ADDRESS 0x27
#define LCD_COLUMNS 16
#define LCD_ROWS 4
#define I2C_SDA 21
#define I2C_SCL 22

#endif
