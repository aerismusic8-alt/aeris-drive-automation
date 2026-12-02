// SmartRelayAuto - manual, automatic and settable, all from the four keys.
//
// K's ask (2026-12-02): buttons for AUTO, for MANUAL, and to set the times.
// Four keys have to carry three jobs, so the keys change meaning with the mode:
//
//   MANUAL  K1 mode -> AUTO   K2 relay on/off   K3 setup   K4 all off
//   AUTO    K1 mode -> MANUAL K2 start/stop     K3 setup   K4 all off
//   SETUP   K1 -1 minute      K2 +1 minute      K3 next field, K4 save and exit
//   SETUP fields: PERIOD (every N min) -> RUN (on for M min) -> done
//
// The automatic mode counts from power-on rather than from the wall clock, so a
// power cut costs nothing: no WiFi, no RTC battery, no re-setting.
//
//   serial: A auto, U manual, P<min>, D<min>, G start, X stop, S state, N1 F1

#include <Preferences.h>

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"

#define CONTROL_RELAY 0
#define MIN_PERIOD 1
#define MAX_PERIOD 1440
#define MIN_RUN 1

enum Mode { MODE_MANUAL, MODE_AUTO };
enum Setup { SETUP_NONE, SETUP_PERIOD, SETUP_RUN };

Preferences prefs;
Mode mode = MODE_MANUAL;
Setup setField = SETUP_NONE;
bool manualOn = false;
bool cycleRunning = false;
bool cycleOn = false;
uint32_t periodSec = 30UL * 60;
uint32_t runSec = 5UL * 60;
uint32_t cycleStart = 0;

void saveSettings() {
    prefs.putUChar("mode", (uint8_t)mode);
    prefs.putUInt("period", periodSec);
    prefs.putUInt("run", runSec);
}

void relayApply(bool on) {
    if (on) relayOn(CONTROL_RELAY); else relayOff(CONTROL_RELAY);
}

void paint() {
    char l1[24], l2[24], l3[24], l4[24];
    bool on = relayStatus(CONTROL_RELAY);

    if (setField != SETUP_NONE) {
        snprintf(l1, sizeof(l1), "SET %s", setField == SETUP_PERIOD ? "PERIOD" : "RUN");
        snprintf(l2, sizeof(l2), "%s %lu min", setField == SETUP_PERIOD ? "every" : "on for",
                 (unsigned long)((setField == SETUP_PERIOD ? periodSec : runSec) / 60));
        snprintf(l3, sizeof(l3), "K1 -1  K2 +1");
        snprintf(l4, sizeof(l4), "K3 next  K4 save");
        lcdLines(l1, l2, l3, l4);
        return;
    }

    snprintf(l1, sizeof(l1), "%s  R1 %s", mode == MODE_AUTO ? "AUTO" : "MANUAL", on ? "ON " : "off");
    if (mode == MODE_AUTO) {
        snprintf(l2, sizeof(l2), "every %lum on %lum", (unsigned long)(periodSec / 60),
                 (unsigned long)(runSec / 60));
        if (!cycleRunning) snprintf(l3, sizeof(l3), "stopped");
        else {
            uint32_t elapsed = (millis() - cycleStart) / 1000UL;
            uint32_t phase = periodSec ? elapsed % periodSec : 0;
            uint32_t left = (phase < runSec) ? runSec - phase : periodSec - phase;
            snprintf(l3, sizeof(l3), "%s %02lu:%02lu", cycleOn ? "ON " : "off",
                     (unsigned long)(left / 60), (unsigned long)(left % 60));
        }
        snprintf(l4, sizeof(l4), "K1=man K2=%s", cycleRunning ? "stop" : "start");
    } else {
        snprintf(l2, sizeof(l2), "K2 = on/off");
        snprintf(l3, sizeof(l3), "K3 = set times");
        snprintf(l4, sizeof(l4), "K1=auto K4=all off");
    }
    lcdLines(l1, l2, l3, l4);
}

void startCycle() {
    cycleRunning = true;
    cycleStart = millis();
    cycleOn = false;
    Serial.printf("AUTO start: every %lu s on %lu s\n", (unsigned long)periodSec,
                  (unsigned long)runSec);
    paint();
}

void stopCycle() {
    cycleRunning = false;
    cycleOn = false;
    relayOff(CONTROL_RELAY);
    Serial.println("AUTO stopped, relay 1 off");
    paint();
}

void cycleStep() {
    if (mode != MODE_AUTO || !cycleRunning) return;
    uint32_t elapsed = (millis() - cycleStart) / 1000UL;
    uint32_t phase = periodSec ? elapsed % periodSec : 0;
    bool want = phase < runSec;
    if (want != cycleOn) {
        cycleOn = want;
        relayApply(want);
        Serial.printf("AUTO relay 1 %s at t=%lu s\n", want ? "ON" : "off", (unsigned long)elapsed);
        paint();
    }
}

void setMode(Mode m) {
    mode = m;
    if (mode == MODE_MANUAL) {
        cycleRunning = false;
        cycleOn = false;
        relayApply(manualOn);
    } else {
        manualOn = false;
        startCycle();
    }
    saveSettings();
    Serial.printf("mode %s\n", mode == MODE_AUTO ? "AUTO" : "MANUAL");
    paint();
}

void bumpTime(int8_t delta) {
    if (setField == SETUP_PERIOD) {
        long minutes = (long)(periodSec / 60) + delta;
        if (minutes < MIN_PERIOD) minutes = MIN_PERIOD;
        if (minutes > MAX_PERIOD) minutes = MAX_PERIOD;
        periodSec = (uint32_t)minutes * 60UL;
        if (runSec > periodSec) runSec = periodSec;
    } else if (setField == SETUP_RUN) {
        long minutes = (long)(runSec / 60) + delta;
        if (minutes < MIN_RUN) minutes = MIN_RUN;
        if (minutes > MAX_PERIOD) minutes = MAX_PERIOD;
        runSec = (uint32_t)minutes * 60UL;
    }
    Serial.printf("SET %s = %lu min\n", setField == SETUP_PERIOD ? "period" : "run",
                  (unsigned long)((setField == SETUP_PERIOD ? periodSec : runSec) / 60));
    paint();
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    char c = toupper(line.charAt(0));
    if (c == 'A') {
        setMode(MODE_AUTO);
    } else if (c == 'U') {
        setMode(MODE_MANUAL);
    } else if (c == 'P' || c == 'D') {
        float minutes = line.substring(1).toFloat();
        if (minutes < 1 || minutes > MAX_PERIOD) { Serial.println("ERR minutes 1-1440"); return; }
        if (c == 'P') periodSec = (uint32_t)(minutes * 60);
        else runSec = (uint32_t)(minutes * 60);
        saveSettings();
        if (mode == MODE_AUTO && cycleRunning) startCycle();
        Serial.printf("%s %lu min\n", c == 'P' ? "period" : "run",
                      (unsigned long)((c == 'P' ? periodSec : runSec) / 60));
    } else if (c == 'G') {
        setMode(MODE_AUTO);
    } else if (c == 'X') {
        stopCycle();
    } else if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u=%s", i + 1, relayStatus(i) ? "ON" : "off");
        Serial.printf("  mode=%s cycle=%s period=%lu s run=%lu s setField=%d\n",
                      mode == MODE_AUTO ? "AUTO" : "MANUAL", cycleRunning ? "RUN" : "STOP",
                      (unsigned long)periodSec, (unsigned long)runSec, (int)setField);
    } else if (c == 'N' || c == 'F') {
        int n = line.substring(1).toInt();
        if (n >= 1 && n <= RELAY_COUNT) {
            if (c == 'N') relayOn(n - 1); else relayOff(n - 1);
            Serial.printf("OK CH%d %s\n", n, c == 'N' ? "ON" : "off");
        } else Serial.println("ERR channel");
    } else {
        Serial.printf("ERR unknown '%s'\n", line.c_str());
    }
    paint();
}

void handleKeys(KeyEvent ev) {
    if (setField != SETUP_NONE) {
        if (ev == KEYEV_NEXT) bumpTime(-1);
        else if (ev == KEYEV_TOGGLE) bumpTime(+1);
        else if (ev == KEYEV_ALLOFF) {
            setField = (setField == SETUP_PERIOD) ? SETUP_RUN : SETUP_NONE;
            if (setField == SETUP_NONE) { saveSettings(); Serial.println("SET saved"); }
            paint();
        } else if (ev == KEYEV_FLIP) {
            setField = SETUP_NONE;
            saveSettings();
            Serial.println("SET saved");
            paint();
        }
        return;
    }

    if (ev == KEYEV_NEXT) {
        setMode(mode == MODE_AUTO ? MODE_MANUAL : MODE_AUTO);
    } else if (ev == KEYEV_TOGGLE) {
        if (mode == MODE_AUTO) {
            if (cycleRunning) stopCycle(); else startCycle();
        } else {
            manualOn = !manualOn;
            relayApply(manualOn);
            Serial.printf("MANUAL relay 1 %s\n", manualOn ? "ON" : "off");
            paint();
        }
    } else if (ev == KEYEV_ALLOFF) {
        setField = SETUP_PERIOD;
        Serial.println("SETUP period");
        paint();
    } else if (ev == KEYEV_FLIP) {
        manualOn = false;
        stopCycle();
        relayAllOff();
        Serial.println("all off");
        paint();
    }
}

void setup() {
    Serial.begin(115200);
    delay(300);
    relayBegin();
    keysBegin();
    lcdBegin();
    prefs.begin("relayauto", false);
    mode = (Mode)prefs.getUChar("mode", MODE_MANUAL);
    periodSec = prefs.getUInt("period", periodSec);
    runSec = prefs.getUInt("run", runSec);
    Serial.printf("AUTO ready: LCD=%d mode=%s every %lu s on %lu s\n", lcdReady() ? 1 : 0,
                  mode == MODE_AUTO ? "AUTO" : "MANUAL", (unsigned long)periodSec,
                  (unsigned long)runSec);
    Serial.println("serial: A auto, U manual, P<min>, D<min>, G, X, S, N1, F1");
    if (mode == MODE_AUTO) startCycle();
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
    cycleStep();
    keyDiagnostics();
    handleKeys(keysPoll());
    serialCommands();
    if (millis() % 500 < 8) paint();
    delay(5);
}
