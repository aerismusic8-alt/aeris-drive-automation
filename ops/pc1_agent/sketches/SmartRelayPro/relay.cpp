#include "config.h"
#include "relay.h"

// J31/J40 header order from the board manual; on the bench channel 1 (GPIO33)
// and channel 2 (GPIO25) click a real relay, so the order is confirmed.
const uint8_t relayPin[RELAY_COUNT] = {33, 25, 26, 27, 14, 12};

static bool state[RELAY_COUNT] = {false, false, false, false, false, false};
static bool onHigh = (RELAY_ON_LEVEL == HIGH);

static uint8_t levelFor(bool on) { return (on == onHigh) ? HIGH : LOW; }

void relayBegin() {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        pinMode(relayPin[i], OUTPUT);
        digitalWrite(relayPin[i], levelFor(false));
        state[i] = false;
    }
}

void relayOn(uint8_t relay) {
    if (relay >= RELAY_COUNT) return;
    digitalWrite(relayPin[relay], levelFor(true));
    state[relay] = true;
}

void relayOff(uint8_t relay) {
    if (relay >= RELAY_COUNT) return;
    digitalWrite(relayPin[relay], levelFor(false));
    state[relay] = false;
}

void relayToggle(uint8_t relay) {
    if (relay >= RELAY_COUNT) return;
    if (state[relay]) relayOff(relay); else relayOn(relay);
}

bool relayStatus(uint8_t relay) {
    return relay < RELAY_COUNT ? state[relay] : false;
}

void relayAllOff() {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) relayOff(i);
}

bool relayOnLevelHigh() { return onHigh; }

void relayFlipLevel() {
    onHigh = !onHigh;
    for (uint8_t i = 0; i < RELAY_COUNT; i++) digitalWrite(relayPin[i], levelFor(state[i]));
}
