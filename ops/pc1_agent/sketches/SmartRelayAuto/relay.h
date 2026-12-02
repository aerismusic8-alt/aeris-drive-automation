#ifndef RELAY_H
#define RELAY_H

#include <Arduino.h>

extern const uint8_t relayPin[RELAY_COUNT];

void relayBegin();
void relayOn(uint8_t relay);
void relayOff(uint8_t relay);
void relayToggle(uint8_t relay);
bool relayStatus(uint8_t relay);
void relayAllOff();
bool relayOnLevelHigh();
void relayFlipLevel();

#endif
