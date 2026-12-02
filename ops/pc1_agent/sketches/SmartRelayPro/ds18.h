#ifndef DS18_H
#define DS18_H

#include <Arduino.h>

// DS18B20 on the board's 1-Wire port (J17 / J18). The board carries the 4.7k
// pull-up already, so the sensor plugs in with no extra parts.
#define DS18_PIN 4

bool ds18Begin();
bool ds18Read(float &celsius);

#endif
