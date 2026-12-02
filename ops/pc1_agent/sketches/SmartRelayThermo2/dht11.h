#ifndef DHT11_H
#define DHT11_H

#include <Arduino.h>

// DHT11 on the board's DHT port. The Adafruit library mis-reads this module:
// its decimal byte carries a spurious 0x80, which the library turns into
// -25 C. Reading the 40 bits by hand and ignoring that bit gives the real
// value, so the frame is decoded here instead.
#define DHT11_PIN 13

void dht11Begin();
bool dht11Read(float &celsius, float &humidity, char *why);

#endif
