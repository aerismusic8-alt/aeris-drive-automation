#include "keyspro.h"

#include "config.h"

static const uint8_t PINS[KEY_TOTAL] = {KEY_NEXT, KEY_TOGGLE, KEY_ALLOFF, KEY_FLIP};
static const uint16_t LONG_MS = 1200;
static const uint16_t REPEAT_START_MS = 700;
static const uint16_t REPEAT_EVERY_MS = 180;
static const uint16_t DEBOUNCE_MS = 25;

static bool down[KEY_TOTAL];
static bool longFired[KEY_TOTAL];
static uint32_t downAt[KEY_TOTAL];
static uint32_t repeatAt[KEY_TOTAL];

void keysProBegin() {
    for (uint8_t i = 0; i < KEY_TOTAL; i++) {
        pinMode(PINS[i], INPUT);  // external pull-ups on the board
        down[i] = false;
        longFired[i] = false;
        downAt[i] = 0;
        repeatAt[i] = 0;
    }
}

bool keysProDown(uint8_t key) { return key < KEY_TOTAL && down[key]; }

bool keysProPoll(KeyPress &press) {
    uint32_t now = millis();
    bool fired = false;
    for (uint8_t i = 0; i < KEY_TOTAL; i++) {
        bool isDown = (digitalRead(PINS[i]) == LOW);
        if (isDown && !down[i] && (now - downAt[i]) > DEBOUNCE_MS) {
            down[i] = true;
            longFired[i] = false;
            downAt[i] = now;
            repeatAt[i] = now + REPEAT_START_MS;
        } else if (!isDown && down[i]) {
            down[i] = false;
            if (!longFired[i]) {
                press.key = i;
                press.longPress = false;
                fired = true;
            }
        } else if (isDown && down[i] && !longFired[i] && (now - downAt[i]) >= LONG_MS) {
            longFired[i] = true;
            press.key = i;
            press.longPress = true;
            fired = true;
        }
    }
    return fired;
}

uint8_t keysProRepeat() {
    uint32_t now = millis();
    for (uint8_t i = 0; i < 2; i++) {
        if (down[i] && !longFired[i] && (int32_t)(now - repeatAt[i]) >= 0) {
            repeatAt[i] = now + REPEAT_EVERY_MS;
            return i + 1;
        }
    }
    return 0;
}
