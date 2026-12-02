// SmartRelayTimer - relay 1 on a countdown, no sensor involved.
//
// K dropped the temperature rule (2026-12-02) and asked for a timer instead.
// The relay runs for the chosen number of minutes and switches itself off when
// the countdown reaches zero.
//
//   KEY1  cycle the preset     1 / 5 / 10 / 15 / 30 / 60 minutes
//   KEY2  start / pause the countdown
//   KEY3  stop and switch relay 1 off
//   KEY4  add one minute
//
//   serial: M<min> set, G start, X stop, S state, N1/F1 relay, A all off
//
// Every key press is printed with its GPIO so a mis-wired key can be identified
// from the log instead of guessed at.

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"

#define CONTROL_RELAY 0

const uint16_t PRESETS[] = {1, 5, 10, 15, 30, 60};
const uint8_t PRESET_COUNT = sizeof(PRESETS) / sizeof(PRESETS[0]);

uint8_t presetIndex = 2;
uint32_t remaining = 10UL * 60;   // seconds
bool running = false;
uint32_t lastTick = 0;
uint32_t lastPaint = 0;

void paint() {
    char l1[24], l2[24], l3[24], l4[24];
    uint32_t m = remaining / 60, s = remaining % 60;
    snprintf(l1, sizeof(l1), "%s %02lu:%02lu", running ? "RUN " : "STOP", (unsigned long)m,
             (unsigned long)s);
    snprintf(l2, sizeof(l2), "R1 %s  set %um", relayStatus(CONTROL_RELAY) ? "ON " : "off",
             PRESETS[presetIndex]);
    snprintf(l3, sizeof(l3), "K1=set K2=start");
    snprintf(l4, sizeof(l4), "K3=stop K4=+1m");
    lcdLines(l1, l2, l3, l4);
}

void startTimer() {
    if (remaining == 0) remaining = PRESETS[presetIndex] * 60UL;
    running = true;
    relayOn(CONTROL_RELAY);
    lastTick = millis();
    Serial.printf("TIMER start %lu s\n", (unsigned long)remaining);
    paint();
}

void stopTimer() {
    running = false;
    relayOff(CONTROL_RELAY);
    Serial.println("TIMER stop, relay 1 off");
    paint();
}

void tick() {
    if (!running) return;
    uint32_t now = millis();
    while (now - lastTick >= 1000) {
        lastTick += 1000;
        if (remaining > 0) remaining--;
        if (remaining == 0) {
            running = false;
            relayOff(CONTROL_RELAY);
            Serial.println("TIMER done, relay 1 off");
            paint();
            return;
        }
    }
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    char c = line.charAt(0);
    if (c == 'M') {
        long m = line.substring(1).toInt();
        if (m > 0 && m <= 600) {
            remaining = (uint32_t)m * 60UL;
            Serial.printf("set %ld min\n", m);
        } else Serial.println("ERR minutes 1-600");
    } else if (c == 'G') {
        startTimer();
    } else if (c == 'X') {
        stopTimer();
    } else if (c == 'N' || c == 'F') {
        int n = line.substring(1).toInt();
        if (n >= 1 && n <= RELAY_COUNT) {
            if (c == 'N') relayOn(n - 1); else relayOff(n - 1);
            Serial.printf("OK CH%d %s\n", n, c == 'N' ? "ON" : "off");
        } else Serial.println("ERR channel");
    } else if (c == 'A') {
        relayAllOff();
        running = false;
        Serial.println("OK all off");
    } else if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u=%s", i + 1, relayStatus(i) ? "ON" : "off");
        Serial.printf("  timer=%s %lu s set=%u min\n", running ? "RUN" : "STOP",
                      (unsigned long)remaining, PRESETS[presetIndex]);
    } else {
        Serial.printf("ERR unknown '%s'\n", line.c_str());
    }
    paint();
}

void setup() {
    Serial.begin(115200);
    delay(300);
    relayBegin();
    keysBegin();
    lcdBegin();
    Serial.printf("TIMER ready: LCD=%d, relay 1 = GPIO%u\n", lcdReady() ? 1 : 0, relayPin[0]);
    Serial.println("serial: M<min> G X S N1 F1 A");
    paint();
}

void keyDiagnostics() {
    static bool last[KEY_COUNT] = {false, false, false, false};
    const uint8_t pins[KEY_COUNT] = {KEY_NEXT, KEY_TOGGLE, KEY_ALLOFF, KEY_FLIP};
    for (uint8_t i = 0; i < KEY_COUNT; i++) {
        bool low = (digitalRead(pins[i]) == LOW);
        if (low != last[i]) {
            Serial.printf("KEY GPIO%u %s\n", pins[i], low ? "pressed" : "released");
            last[i] = low;
        }
    }
}

void loop() {
    tick();
    keyDiagnostics();
    KeyEvent ev = keysPoll();
    if (ev == KEYEV_NEXT) {
        presetIndex = (presetIndex + 1) % PRESET_COUNT;
        if (!running) remaining = PRESETS[presetIndex] * 60UL;
        Serial.printf("KEY1 preset %u min\n", PRESETS[presetIndex]);
    } else if (ev == KEYEV_TOGGLE) {
        if (running) { running = false; Serial.println("KEY2 pause"); }
        else startTimer();
    } else if (ev == KEYEV_ALLOFF) {
        stopTimer();
    } else if (ev == KEYEV_FLIP) {
        remaining += 60;
        Serial.printf("KEY4 +1 min -> %lu s\n", (unsigned long)remaining);
    }
    if (ev != KEY_NONE) paint();
    serialCommands();
    if (millis() - lastPaint > 500) { lastPaint = millis(); paint(); }
    delay(5);
}
