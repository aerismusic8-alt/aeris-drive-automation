// SmartRelayCycle - run for a while, wait, repeat.
//
// K's ask (2026-12-02): every N minutes run for M minutes, then stop, and keep
// repeating. Because the cycle is measured from power-on rather than from the
// wall clock, it keeps working after a power cut with no WiFi and no RTC.
//
//   KEY1  cycle the period    5 / 10 / 15 / 30 / 60 min
//   KEY2  cycle the run time  1 / 2 / 5 / 10 / 15 min
//   KEY3  stop the cycle (relay 1 off)
//   KEY4  start the cycle
//
//   serial: P<minutes> period, D<minutes> run, G start, X stop, S state, N1 F1 A
//
// Both times accept decimals, so P0.5 D0.2 is a 30 s cycle with a 12 s run —
// that is how the behaviour is tested without waiting minutes.

#include <Preferences.h>

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"

#define CONTROL_RELAY 0

const uint16_t PERIODS[] = {5, 10, 15, 30, 60};
const uint16_t RUNS[] = {1, 2, 5, 10, 15};
const uint8_t PERIOD_COUNT = sizeof(PERIODS) / sizeof(PERIODS[0]);
const uint8_t RUN_COUNT = sizeof(RUNS) / sizeof(RUNS[0]);

Preferences prefs;
uint32_t periodSec = 30UL * 60;
uint32_t runSec = 5UL * 60;
uint8_t periodIndex = 3;
uint8_t runIndex = 2;
bool enabled = false;
bool relayNow = false;
uint32_t startMs = 0;

void paint() {
    char l1[24], l2[24], l3[24], l4[24];
    snprintf(l1, sizeof(l1), "CYCLE %lu/%lum", (unsigned long)(periodSec / 60),
             (unsigned long)(runSec / 60));
    if (!enabled) {
        snprintf(l2, sizeof(l2), "R1 off  stopped");
    } else {
        uint32_t elapsed = (millis() - startMs) / 1000UL;
        uint32_t phase = periodSec ? elapsed % periodSec : 0;
        uint32_t left;
        if (phase < runSec) left = runSec - phase;
        else left = periodSec - phase;
        snprintf(l2, sizeof(l2), "R1 %s %02lu:%02lu %s", relayNow ? "ON " : "off",
                 (unsigned long)(left / 60), (unsigned long)(left % 60),
                 relayNow ? "left" : "next");
    }
    snprintf(l3, sizeof(l3), "K1=period K2=run");
    snprintf(l4, sizeof(l4), "K3=stop K4=start");
    lcdLines(l1, l2, l3, l4);
}

void startCycle() {
    enabled = true;
    startMs = millis();
    relayNow = false;
    Serial.printf("CYCLE start: every %lu s run %lu s\n", (unsigned long)periodSec,
                  (unsigned long)runSec);
    paint();
}

void stopCycle() {
    enabled = false;
    relayNow = false;
    relayOff(CONTROL_RELAY);
    Serial.println("CYCLE stopped, relay 1 off");
    paint();
}

void step() {
    if (!enabled) return;
    uint32_t elapsed = (millis() - startMs) / 1000UL;
    uint32_t phase = periodSec ? elapsed % periodSec : 0;
    bool want = phase < runSec;
    if (want != relayNow) {
        relayNow = want;
        if (want) relayOn(CONTROL_RELAY); else relayOff(CONTROL_RELAY);
        Serial.printf("CYCLE relay 1 %s at t=%lu s\n", want ? "ON" : "off", (unsigned long)elapsed);
        paint();
    }
}

void saveSettings() {
    prefs.putUInt("period", periodSec);
    prefs.putUInt("run", runSec);
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    char c = toupper(line.charAt(0));
    if (c == 'P' || c == 'D') {
        float minutes = line.substring(1).toFloat();
        if (minutes <= 0 || minutes > 1440) { Serial.println("ERR minutes 0-1440"); return; }
        if (c == 'P') {
            periodSec = (uint32_t)(minutes * 60);
            Serial.printf("period %lu s\n", (unsigned long)periodSec);
        } else {
            runSec = (uint32_t)(minutes * 60);
            Serial.printf("run %lu s\n", (unsigned long)runSec);
        }
        if (runSec >= periodSec) Serial.println("WARN run >= period, relay stays on");
        saveSettings();
        if (enabled) startMs = millis();
    } else if (c == 'G') {
        startCycle();
    } else if (c == 'X') {
        stopCycle();
    } else if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u=%s", i + 1, relayStatus(i) ? "ON" : "off");
        Serial.printf("  cycle=%s period=%lu s run=%lu s phase=%lu s\n", enabled ? "RUN" : "STOP",
                      (unsigned long)periodSec, (unsigned long)runSec,
                      enabled ? (unsigned long)(((millis() - startMs) / 1000UL) % periodSec) : 0);
    } else if (c == 'N' || c == 'F') {
        int n = line.substring(1).toInt();
        if (n >= 1 && n <= RELAY_COUNT) {
            if (c == 'N') relayOn(n - 1); else relayOff(n - 1);
            Serial.printf("OK CH%d %s\n", n, c == 'N' ? "ON" : "off");
        } else Serial.println("ERR channel");
    } else if (c == 'A') {
        stopCycle();
        relayAllOff();
        Serial.println("OK all off");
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
    prefs.begin("relaycycle", false);
    periodSec = prefs.getUInt("period", periodSec);
    runSec = prefs.getUInt("run", runSec);
    Serial.printf("CYCLE ready: LCD=%d every %lu s run %lu s\n", lcdReady() ? 1 : 0,
                  (unsigned long)periodSec, (unsigned long)runSec);
    Serial.println("serial: P<min> D<min> G X S N1 F1 A");
    paint();
}

void loop() {
    step();
    KeyEvent ev = keysPoll();
    if (ev == KEYEV_NEXT) {
        periodIndex = (periodIndex + 1) % PERIOD_COUNT;
        periodSec = PERIODS[periodIndex] * 60UL;
        saveSettings();
        if (enabled) startMs = millis();
        Serial.printf("KEY1 period %u min\n", PERIODS[periodIndex]);
    } else if (ev == KEYEV_TOGGLE) {
        runIndex = (runIndex + 1) % RUN_COUNT;
        runSec = RUNS[runIndex] * 60UL;
        saveSettings();
        if (enabled) startMs = millis();
        Serial.printf("KEY2 run %u min\n", RUNS[runIndex]);
    } else if (ev == KEYEV_ALLOFF) {
        stopCycle();
    } else if (ev == KEYEV_FLIP) {
        startCycle();
    }
    if (ev != KEY_NONE) paint();
    serialCommands();
    if (millis() % 500 < 8) paint();
    delay(5);
}
