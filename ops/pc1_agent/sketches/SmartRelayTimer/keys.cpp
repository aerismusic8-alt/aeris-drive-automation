#include "keys.h"

static const uint8_t keyPin[KEY_COUNT] = {KEY_NEXT, KEY_TOGGLE, KEY_ALLOFF, KEY_FLIP};
static const KeyEvent eventOf[KEY_COUNT] = {KEYEV_NEXT, KEYEV_TOGGLE, KEYEV_ALLOFF, KEYEV_FLIP};
static bool held[KEY_COUNT] = {false, false, false, false};
static uint32_t lastAt = 0;

void keysBegin() {
    for (uint8_t i = 0; i < KEY_COUNT; i++) pinMode(keyPin[i], INPUT);  // external pull-up
}

KeyEvent keysPoll() {
    for (uint8_t i = 0; i < KEY_COUNT; i++) {
        bool now = (digitalRead(keyPin[i]) == LOW);
        bool edge = now && !held[i];
        held[i] = now;
        if (edge && millis() - lastAt > 400) {
            lastAt = millis();
            return eventOf[i];
        }
    }
    return KEY_NONE;
}
