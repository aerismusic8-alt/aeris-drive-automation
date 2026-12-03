// SmartRelayPro - one firmware for every function K tested, with a menu.
//
// Modes: MANUAL, TIMER (countdown), CYCLE (every N min, on M min), CLOCK (daily
// on/off window) and THERMO (threshold). The sensor, the RTC and the WiFi are all
// optional: a mode whose hardware is missing says so and stays inert instead of
// guessing, so the parts can be fitted later without a reflash.
//
// Keys, always the same four:
//   K1  up / increase      K2  down / decrease
//   K3  OK / action        K4  back to menu
//   K4 held 1.2 s          all off, from anywhere (safety)
//
// The bottom two LCD rows always say what the keys do on that screen.

#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <time.h>

#include "config.h"
#include "relay.h"
#include "lcd.h"
#include "keyspro.h"
#include "dht11.h"
#include "ds18.h"
#include "webui.h"

#define CONTROL_RELAY 0
#define TZ_OFFSET (7 * 3600)
#define MENU_COUNT 7

enum Mode { MODE_MANUAL, MODE_TIMER, MODE_CYCLE, MODE_CLOCK, MODE_THERMO, MODE_COUNT };
enum Screen { SCR_BOOT, SCR_MAIN, SCR_MENU, SCR_SETTIME, SCR_WIFI };

Preferences prefs;
Screen screen = SCR_BOOT;
Mode currentMode = MODE_MANUAL;
uint32_t bootAt = 0;

uint8_t selChannel = 0;

uint32_t timerLeft = 5UL * 60;
uint32_t timerSet = 5UL * 60;
bool timerRunning = false;
uint32_t timerTickAt = 0;

uint32_t cyclePeriod = 30UL * 60;
uint32_t cycleRun = 5UL * 60;
uint32_t cycleStart = 0;
bool cycleRunning = false;
bool cycleOn = false;

int onMinute = 18 * 60;
int offMinute = 22 * 60;
bool scheduleOn = true;
bool clockValid = false;
bool lastWindow = false;
bool haveWindow = false;

float threshold = 25.0f;
bool thermoAuto = true;
float tempC = NAN;
float humidity = NAN;
char sensorWhy[24] = "none";
uint8_t sensorKind = 0;  // 0 none, 1 ds18, 2 dht11
uint32_t lastSensorRead = 0;

uint8_t menuIndex = 0;
char wifiSsid[33] = "";
char wifiPass[65] = "";
bool ntpTried = false;
bool ntpWanted = false;   // set by the phone UI; startNtp() blocks ~15 s so never run it inside a request
bool mdnsOn = false;
uint32_t staDownAt = 0;
uint32_t lastPaint = 0;
WebServer server(80);
char apSsid[24] = "RelayPro";
char apPass[16] = "relay1234";
uint8_t clients = 0;

const char *MODE_NAMES[MODE_COUNT] = {"MANUAL", "TIMER", "CYCLE", "CLOCK", "THERMO"};
const char *MENU_NAMES[MENU_COUNT] = {"MANUAL", "TIMER", "CYCLE", "CLOCK", "THERMO", "SET TIME", "WIFI"};

void saveSettings() {
    prefs.putUChar("mode", (uint8_t)currentMode);
    prefs.putUInt("timer", timerSet);
    prefs.putUInt("period", cyclePeriod);
    prefs.putUInt("run", cycleRun);
    prefs.putInt("on", onMinute);
    prefs.putInt("off", offMinute);
    prefs.putBool("sched", scheduleOn);
    prefs.putFloat("thr", threshold);
    prefs.putBool("tauto", thermoAuto);
    prefs.putUChar("ch", selChannel);
}

void loadSettings() {
    prefs.begin("relaypro", false);
    currentMode = (Mode)prefs.getUChar("mode", MODE_MANUAL);
    if (currentMode >= MODE_COUNT) currentMode = MODE_MANUAL;
    timerSet = prefs.getUInt("timer", timerSet);
    timerLeft = timerSet;
    cyclePeriod = prefs.getUInt("period", cyclePeriod);
    cycleRun = prefs.getUInt("run", cycleRun);
    onMinute = prefs.getInt("on", onMinute);
    offMinute = prefs.getInt("off", offMinute);
    scheduleOn = prefs.getBool("sched", scheduleOn);
    threshold = prefs.getFloat("thr", threshold);
    thermoAuto = prefs.getBool("tauto", thermoAuto);
    selChannel = prefs.getUChar("ch", 0);
    if (selChannel >= RELAY_COUNT) selChannel = 0;
    String ssid = prefs.getString("ssid", "");
    String pass = prefs.getString("pass", "");
    ssid.toCharArray(wifiSsid, sizeof(wifiSsid));
    pass.toCharArray(wifiPass, sizeof(wifiPass));
}

int nowMinutes() {
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    return lt.tm_hour * 60 + lt.tm_min;
}

// ---------------------------------------------------------------- sensor

void readSensor() {
    if (millis() - lastSensorRead < 2500) return;
    lastSensorRead = millis();
    float c, h;
    if (sensorKind == 0 && ds18Begin()) {
        sensorKind = 1;
        snprintf(sensorWhy, sizeof(sensorWhy), "ok");
        Serial.println("sensor: DS18B20");
    }
    if (sensorKind == 1) {
        if (ds18Read(c)) { tempC = c; snprintf(sensorWhy, sizeof(sensorWhy), "ok"); }
        else { tempC = NAN; snprintf(sensorWhy, sizeof(sensorWhy), "no reply"); }
        return;
    }
    if (sensorKind == 2 || sensorKind == 0) {
        if (dht11Read(c, h, sensorWhy)) {
            sensorKind = 2;
            tempC = c;
            humidity = h;
        } else {
            tempC = NAN;
            humidity = NAN;
        }
    }
}

// ---------------------------------------------------------------- outputs

void stopAllModes() {
    timerRunning = false;
    cycleRunning = false;
    cycleOn = false;
    relayOff(CONTROL_RELAY);
}

void applyWindow() {
    if (!clockValid || !scheduleOn) return;
    int m = nowMinutes();
    bool want;
    if (onMinute == offMinute) want = false;
    else if (onMinute < offMinute) want = (m >= onMinute && m < offMinute);
    else want = (m >= onMinute || m < offMinute);
    if (!haveWindow || want != lastWindow) {
        haveWindow = true;
        lastWindow = want;
        if (want) relayOn(CONTROL_RELAY); else relayOff(CONTROL_RELAY);
        Serial.printf("CLOCK window %s -> relay %s\n", want ? "enter" : "leave", want ? "ON" : "off");
    }
}

void runModes() {
    if (currentMode == MODE_TIMER && timerRunning) {
        uint32_t now = millis();
        while (now - timerTickAt >= 1000) {
            timerTickAt += 1000;
            if (timerLeft > 0) timerLeft--;
            if (timerLeft == 0) {
                timerRunning = false;
                relayOff(CONTROL_RELAY);
                Serial.println("TIMER done");
                break;
            }
        }
    }
    if (currentMode == MODE_CYCLE && cycleRunning) {
        uint32_t elapsed = (millis() - cycleStart) / 1000UL;
        uint32_t phase = cyclePeriod ? elapsed % cyclePeriod : 0;
        bool want = phase < cycleRun;
        if (want != cycleOn) {
            cycleOn = want;
            if (want) relayOn(CONTROL_RELAY); else relayOff(CONTROL_RELAY);
            Serial.printf("CYCLE relay %s at %lu s\n", want ? "ON" : "off", (unsigned long)elapsed);
        }
    }
    if (currentMode == MODE_CLOCK) applyWindow();
    if (currentMode == MODE_THERMO) {
        readSensor();
        if (thermoAuto) {
            bool on = relayStatus(CONTROL_RELAY);
            if (isnan(tempC)) {
                if (on) { relayOff(CONTROL_RELAY); Serial.println("THERMO sensor lost -> off"); }
            } else if (!on && tempC > threshold) relayOn(CONTROL_RELAY);
            else if (on && tempC <= threshold) relayOff(CONTROL_RELAY);
        }
    }
}

// ---------------------------------------------------------------- paint

void paintIcons(uint8_t rowIndex, bool marker) {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        lcdAt(2 * i, rowIndex, (marker && i == selChannel) ? '>' : ' ');
        lcdGlyph(relayStatus(i) ? GLYPH_ON : GLYPH_OFF, 2 * i + 1, rowIndex);
    }
}

void paint() {
    char l0[17], l1[17], l2[17], l3[17];

    if (screen == SCR_BOOT) {
        lcdLines("SMART RELAY PRO", "   6 channel", "  starting...", "");
        return;
    }

    if (screen == SCR_MENU) {
        snprintf(l0, sizeof(l0), "MENU  %u/%u", menuIndex + 1, MENU_COUNT);
        uint8_t first = menuIndex < 2 ? 0 : menuIndex - 1;
        if (first + 2 > MENU_COUNT) first = MENU_COUNT - 2;
        for (uint8_t r = 0; r < 2; r++) {
            uint8_t idx = first + r;
            snprintf(r == 0 ? l1 : l2, sizeof(l1), "%c%s", idx == menuIndex ? '>' : ' ',
                     MENU_NAMES[idx]);
        }
        lcdLines(l0, l1, l2, "K3=ok   K4=back");
        return;
    }

    if (screen == SCR_WIFI) {
        snprintf(l0, sizeof(l0), "WIFI  %s", apSsid);
        if (WiFi.status() == WL_CONNECTED)
            snprintf(l1, sizeof(l1), "sta %s", WiFi.localIP().toString().c_str());
        else
            snprintf(l1, sizeof(l1), "pass %s", apPass);
        snprintf(l2, sizeof(l2), "http://%s", WiFi.softAPIP().toString().c_str());
        snprintf(l3, sizeof(l3), "K4=back");
        lcdLines(l0, l1, l2, l3);
        return;
    }

    if (screen == SCR_SETTIME) {
        time_t t = time(nullptr);
        struct tm lt;
        localtime_r(&t, &lt);
        snprintf(l1, sizeof(l1), "%02d:%02d", lt.tm_hour, lt.tm_min);
        lcdLines("SET TIME", l1, "K1=+1m K2=+1h", "K3=save K4=back");
        return;
    }

    switch (currentMode) {
        case MODE_MANUAL:
            snprintf(l0, sizeof(l0), "MANUAL    CH%u", selChannel + 1);
            lcdLines(l0, "", "K1< K2>  K3=tog", "K4=menu");
            paintIcons(1, true);
            break;
        case MODE_TIMER:
            snprintf(l0, sizeof(l0), "TIMER   %s %02lu:%02lu", timerRunning ? "RUN" : "SET",
                     (unsigned long)(timerLeft / 60), (unsigned long)(timerLeft % 60));
            snprintf(l2, sizeof(l2), "K1+ K2-  K3=%s", timerRunning ? "stop" : "start");
            snprintf(l1, sizeof(l1), "R1 %s  set %lum", relayStatus(CONTROL_RELAY) ? "ON " : "off",
                     (unsigned long)(timerSet / 60));
            lcdLines(l0, l1, l2, "K4=menu");
            lcdGlyph(relayStatus(CONTROL_RELAY) ? GLYPH_ON : GLYPH_OFF, 0, 1);
            break;
        case MODE_CYCLE: {
            // Read as ON + REST: a period of 5 min with a 1 min run rests 4 min,
            // which looked like a lost minute when the row only said "5m/1m".
            uint32_t rest = cyclePeriod > cycleRun ? cyclePeriod - cycleRun : 0;
            snprintf(l0, sizeof(l0), "CYCLE %lum+%lum", (unsigned long)(cycleRun / 60),
                     (unsigned long)(rest / 60));
            uint32_t left = 0;
            if (cycleRunning) {
                uint32_t phase = (millis() - cycleStart) / 1000UL % (cyclePeriod ? cyclePeriod : 1);
                left = (phase < cycleRun) ? cycleRun - phase : cyclePeriod - phase;
            }
            bool on = relayStatus(CONTROL_RELAY);
            if (cycleRunning)
                snprintf(l1, sizeof(l1), "R1 %s %02lu:%02lu>%s", on ? "ON " : "off",
                         (unsigned long)(left / 60), (unsigned long)(left % 60), on ? "off" : "on");
            else
                snprintf(l1, sizeof(l1), "R1 %s     --:--", on ? "ON " : "off");
            lcdLines(l0, l1, "K1=on K2=rest", cycleRunning ? "K3=stop K4=menu" : "K3=go   K4=menu");
            break;
        }
        case MODE_CLOCK: {
            time_t t = time(nullptr);
            struct tm lt;
            localtime_r(&t, &lt);
            if (clockValid)
                snprintf(l0, sizeof(l0), "CLOCK %02d:%02d  %s", lt.tm_hour, lt.tm_min,
                         scheduleOn ? "on " : "off");
            else
                snprintf(l0, sizeof(l0), "CLOCK --:--  %s", scheduleOn ? "on " : "off");
            snprintf(l1, sizeof(l1), "ON %02d:%02d OFF %02d:%02d", onMinute / 60, onMinute % 60,
                     offMinute / 60, offMinute % 60);
            snprintf(l2, sizeof(l2), "R1 %s  K1=ON+ K2=OFF+", relayStatus(CONTROL_RELAY) ? "ON " : "off");
            lcdLines(l0, l1, l2, "K3=sched K4=menu");
            break;
        }
        case MODE_THERMO:
            if (sensorKind == 0) snprintf(l0, sizeof(l0), "THERMO   NO SENSOR");
            else snprintf(l0, sizeof(l0), "THERMO  %s", thermoAuto ? "AUTO" : "MANUAL");
            if (isnan(tempC)) snprintf(l1, sizeof(l1), "TEMP --  >%.1fC", threshold);
            else snprintf(l1, sizeof(l1), "TEMP %.1fC >%.1fC", tempC, threshold);
            snprintf(l2, sizeof(l2), "R1 %s  K1+ K2-", relayStatus(CONTROL_RELAY) ? "ON " : "off");
            lcdLines(l0, l1, l2, thermoAuto ? "K3=manual K4=menu" : "K3=auto  K4=menu");
            break;
        default:
            break;
    }
}

// ---------------------------------------------------------------- actions

void enterMode(Mode m) {
    stopAllModes();
    currentMode = m;
    screen = SCR_MAIN;
    haveWindow = false;
    if (m == MODE_TIMER) timerLeft = timerSet;
    if (m == MODE_CYCLE) { cycleRunning = true; cycleStart = millis(); cycleOn = false; }
    if (m == MODE_CLOCK) scheduleOn = true;
    saveSettings();
    Serial.printf("mode %s\n", MODE_NAMES[m]);
    paint();
}

void allOff() {
    stopAllModes();
    relayAllOff();
    Serial.println("all off");
    paint();
}

void adjustMode(int8_t dir) {
    switch (currentMode) {
        case MODE_MANUAL:
            selChannel = (uint8_t)((selChannel + RELAY_COUNT + dir) % RELAY_COUNT);
            saveSettings();
            break;
        case MODE_TIMER:
            if (!timerRunning) {
                int32_t m = (int32_t)(timerSet / 60) + dir;
                if (m < 1) m = 1;
                if (m > 600) m = 600;
                timerSet = (uint32_t)m * 60UL;
                timerLeft = timerSet;
                saveSettings();
            }
            break;
        case MODE_CYCLE: {
            int32_t m = (int32_t)(cyclePeriod / 60) + dir * 5;
            if (m < 5) m = 5;
            if (m > 1440) m = 1440;
            cyclePeriod = (uint32_t)m * 60UL;
            if (cycleRun > cyclePeriod) cycleRun = cyclePeriod;
            saveSettings();
            break;
        }
        case MODE_CLOCK: {
            int &target = (dir > 0) ? onMinute : offMinute;
            int delta = (dir > 0) ? 30 : -30;
            target = (target + delta + 1440) % 1440;
            saveSettings();
            haveWindow = false;
            break;
        }
        case MODE_THERMO: {
            threshold += (dir > 0 ? 0.5f : -0.5f);
            if (threshold < 5.0f) threshold = 5.0f;
            if (threshold > 40.0f) threshold = 40.0f;
            saveSettings();
            break;
        }
        default:
            break;
    }
    paint();
}

void okAction() {
    switch (currentMode) {
        case MODE_MANUAL:
            relayToggle(selChannel);
            break;
        case MODE_TIMER:
            if (timerRunning) {
                timerRunning = false;
                relayOff(CONTROL_RELAY);
            } else {
                if (timerLeft == 0) timerLeft = timerSet;
                timerRunning = true;
                timerTickAt = millis();
                relayOn(CONTROL_RELAY);
            }
            break;
        case MODE_CYCLE:
            if (cycleRunning) {
                cycleRunning = false;
                relayOff(CONTROL_RELAY);
            } else {
                cycleRunning = true;
                cycleStart = millis();
                cycleOn = false;
            }
            break;
        case MODE_CLOCK:
            scheduleOn = !scheduleOn;
            if (!scheduleOn) relayOff(CONTROL_RELAY);
            haveWindow = false;
            saveSettings();
            break;
        case MODE_THERMO:
            thermoAuto = !thermoAuto;
            saveSettings();
            break;
        default:
            break;
    }
    paint();
}

void setTimeBy(int minutes) {
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    lt.tm_min += minutes;
    time_t newT = mktime(&lt);
    struct timeval tv = {newT, 0};
    settimeofday(&tv, nullptr);
    clockValid = true;
}

// Printed so a mis-wired key is identified from the log rather than guessed at.
void keyDiagnostics() {
    static bool last[KEY_TOTAL] = {false, false, false, false};
    const uint8_t pins[KEY_TOTAL] = {KEY_NEXT, KEY_TOGGLE, KEY_ALLOFF, KEY_FLIP};
    for (uint8_t i = 0; i < KEY_TOTAL; i++) {
        bool low = (digitalRead(pins[i]) == LOW);
        if (low != last[i]) {
            Serial.printf("KEY%u GPIO%u %s\n", i + 1, pins[i], low ? "down" : "up");
            last[i] = low;
        }
    }
}

void handleKey(const KeyPress &press) {
    Serial.printf("EVENT KEY%u %s screen=%d mode=%s\n", press.key + 1,
                  press.longPress ? "long" : "short", (int)screen, MODE_NAMES[currentMode]);
    if (press.key == KEY_4 && press.longPress) {
        allOff();
        screen = SCR_MAIN;
        return;
    }

    if (screen == SCR_MENU) {
        if (press.key == KEY_1) menuIndex = (menuIndex + MENU_COUNT - 1) % MENU_COUNT;
        else if (press.key == KEY_2) menuIndex = (menuIndex + 1) % MENU_COUNT;
        else if (press.key == KEY_3) {
            if (menuIndex == MENU_COUNT - 2) {
                screen = SCR_SETTIME;
            } else if (menuIndex == MENU_COUNT - 1) {
                screen = SCR_WIFI;
            } else {
                enterMode((Mode)menuIndex);
                return;
            }
        } else if (press.key == KEY_4) screen = SCR_MAIN;
        paint();
        return;
    }

    if (screen == SCR_WIFI) {
        if (press.key == KEY_4) screen = SCR_MENU;
        paint();
        return;
    }

    if (screen == SCR_SETTIME) {
        if (press.key == KEY_1) setTimeBy(1);
        else if (press.key == KEY_2) setTimeBy(60);
        else if (press.key == KEY_3) { Serial.println("time saved"); screen = SCR_MAIN; }
        else if (press.key == KEY_4) screen = SCR_MAIN;
        paint();
        return;
    }

    if (press.key == KEY_4) {
        screen = SCR_MENU;
        menuIndex = (uint8_t)currentMode;
        paint();
        return;
    }
    if (press.key == KEY_1) adjustMode(-1);
    else if (press.key == KEY_2) adjustMode(+1);
    else if (press.key == KEY_3) okAction();
}

// ---------------------------------------------------------------- serial

// The AP is how the phone finds the board the first time; the house network is
// how a computer finds it afterwards. Both must stay up at once, so every
// mode switch goes through ensureAp() and the name is re-published after join.
void ensureAp() {
    if (WiFi.softAPIP() == IPAddress(0, 0, 0, 0)) {
        WiFi.softAP(apSsid, apPass);
        Serial.printf("ap: %s / %s  http://%s\n", apSsid, apPass,
                      WiFi.softAPIP().toString().c_str());
    }
}

void announce() {
    if (!mdnsOn) {
        if (!MDNS.begin("relaypro")) { Serial.println("mdns: failed"); return; }
        MDNS.addService("http", "tcp", 80);
        mdnsOn = true;
    }
    Serial.println("mdns: http://relaypro.local");
}

void startNtp() {
    if (ntpTried || strlen(wifiSsid) == 0) return;
    ntpTried = true;
    Serial.printf("wifi: joining %s\n", wifiSsid);
    WiFi.mode(WIFI_AP_STA);   // WIFI_STA alone drops the AP and the page with it
    ensureAp();
    WiFi.begin(wifiSsid, wifiPass);
    uint32_t t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) delay(200);
    if (WiFi.status() != WL_CONNECTED) {
        // A station stuck retrying a network that is not there keeps the radio
        // busy and the access point stops passing traffic, so drop the station.
        Serial.println("wifi: failed");
        WiFi.disconnect(false, false);
        WiFi.mode(WIFI_AP);
        ensureAp();
        return;
    }
    Serial.printf("wifi: %s\n", WiFi.localIP().toString().c_str());
    staDownAt = 0;
    announce();
    configTime(TZ_OFFSET, 0, "pool.ntp.org", "time.google.com");
    for (uint8_t i = 0; i < 40 && time(nullptr) < 1600000000L; i++) delay(250);
    clockValid = time(nullptr) > 1600000000L;
    Serial.printf("ntp: %s\n", clockValid ? "synced" : "no answer");
}

// Shared by the serial parser and the phone UI: one implementation, so the two
// paths cannot drift apart the way the V3 pin lists did.
void setClockHM(int h, int mi) {
    if (h < 0 || h > 23 || mi < 0 || mi > 59) return;
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    lt.tm_hour = h;
    lt.tm_min = mi;
    lt.tm_sec = 0;
    time_t newT = mktime(&lt);
    struct timeval tv = {newT, 0};
    settimeofday(&tv, nullptr);
    clockValid = true;
    haveWindow = false;
    Serial.printf("clock %02d:%02d\n", h, mi);
}

void applyWifi(const String &ssid, const String &pass) {
    prefs.putString("ssid", ssid);
    prefs.putString("pass", pass);
    ssid.toCharArray(wifiSsid, sizeof(wifiSsid));
    pass.toCharArray(wifiPass, sizeof(wifiPass));
    ntpWanted = true;
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    String up = line;
    up.toUpperCase();
    char c = up.charAt(0);

    if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u=%s", i + 1, relayStatus(i) ? "ON" : "off");
        Serial.printf("  mode=%s screen=%d timer=%s %lu/%lu cycle=%s %lu/%lu clock=%s thr=%.1f auto=%d\n",
                      MODE_NAMES[currentMode], (int)screen, timerRunning ? "RUN" : "STOP",
                      (unsigned long)timerLeft, (unsigned long)timerSet,
                      cycleRunning ? "RUN" : "STOP", (unsigned long)cyclePeriod,
                      (unsigned long)cycleRun, clockValid ? "set" : "unset", threshold,
                      thermoAuto ? 1 : 0);
    } else if (c == 'M') {
        int m = up.substring(1).toInt() - 1;
        if (m >= 0 && m < MODE_COUNT) enterMode((Mode)m);
        else Serial.println("ERR mode 1-5");
    } else if (c == 'N' || c == 'F') {
        int n = up.substring(1).toInt();
        if (n >= 1 && n <= RELAY_COUNT) {
            if (c == 'N') relayOn(n - 1); else relayOff(n - 1);
            Serial.printf("OK CH%d %s\n", n, c == 'N' ? "ON" : "off");
        } else Serial.println("ERR channel");
    } else if (up == "A") {
        allOff();
    } else if (c == 'P') {
        long m = up.substring(1).toInt();
        if (m >= 1 && m <= 1440) { cyclePeriod = (uint32_t)m * 60UL; saveSettings(); Serial.printf("period %ld\n", m); }
        else Serial.println("ERR");
    } else if (c == 'D') {
        long m = up.substring(1).toInt();
        if (m >= 1 && m <= 1440) { cycleRun = (uint32_t)m * 60UL; saveSettings(); Serial.printf("run %ld\n", m); }
        else Serial.println("ERR");
    } else if (c == 'T') {
        long m = up.substring(1).toInt();
        if (m >= 1 && m <= 600) { timerSet = (uint32_t)m * 60UL; timerLeft = timerSet; saveSettings(); Serial.printf("timer %ld\n", m); }
        else Serial.println("ERR");
    } else if (up == "G") {
        if (!timerRunning) { timerRunning = true; timerTickAt = millis(); relayOn(CONTROL_RELAY); Serial.println("timer start"); }
    } else if (up == "X") {
        timerRunning = false;
        cycleRunning = false;
        relayOff(CONTROL_RELAY);
        Serial.println("stopped");
    } else if (c == 'K') {
        float v = up.substring(1).toFloat();
        if (v >= 5 && v <= 40) { threshold = v; saveSettings(); Serial.printf("thr %.1f\n", v); }
        else Serial.println("ERR");
    } else if (up.startsWith("ON ")) {
        int h, mi;
        if (sscanf(up.c_str() + 3, "%d:%d", &h, &mi) == 2) { onMinute = h * 60 + mi; saveSettings(); haveWindow = false; Serial.println("on time set"); }
        else Serial.println("ERR");
    } else if (up.startsWith("OFF ")) {
        int h, mi;
        if (sscanf(up.c_str() + 4, "%d:%d", &h, &mi) == 2) { offMinute = h * 60 + mi; saveSettings(); haveWindow = false; Serial.println("off time set"); }
        else Serial.println("ERR");
    } else if (up.startsWith("C ")) {
        int h, mi;
        if (sscanf(up.c_str() + 2, "%d:%d", &h, &mi) == 2) setClockHM(h, mi);
        else Serial.println("ERR");
    } else if (up.startsWith("W ")) {
        String body = line.substring(2);
        int bar = body.indexOf('|');
        applyWifi(bar < 0 ? body : body.substring(0, bar),
                  bar < 0 ? "" : body.substring(bar + 1));
        ntpWanted = false;
        ntpTried = false;
        startNtp();
    } else {
        Serial.printf("ERR '%s'\n", line.c_str());
    }
    paint();
}

// ---------------------------------------------------------------- web

void startAccessPoint() {
    uint8_t mac[6];
    WiFi.macAddress(mac);
    snprintf(apSsid, sizeof(apSsid), "RelayPro-%02X%02X", mac[4], mac[5]);
    WiFi.mode(strlen(wifiSsid) ? WIFI_AP_STA : WIFI_AP);
    WiFi.softAP(apSsid, apPass);
    Serial.printf("ap: %s / %s  http://%s\n", apSsid, apPass,
                  WiFi.softAPIP().toString().c_str());
}

void handleRoot() { server.send_P(200, "text/html; charset=utf-8", WEBUI_HTML); }

void handleState() {
    char buf[768];
    char clockStr[12];
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    if (clockValid) snprintf(clockStr, sizeof(clockStr), "%02d:%02d:%02d", lt.tm_hour, lt.tm_min, lt.tm_sec);
    else snprintf(clockStr, sizeof(clockStr), "--:--:--");

    uint32_t cycleLeft = 0;
    if (cycleRunning) {
        uint32_t phase = (millis() - cycleStart) / 1000UL % (cyclePeriod ? cyclePeriod : 1);
        cycleLeft = (phase < cycleRun) ? cycleRun - phase : cyclePeriod - phase;
    }
    float tv = isnan(tempC) ? -999.0f : tempC;

    snprintf(buf, sizeof(buf),
             "{\"mode\":\"%s\",\"clock\":\"%s\",\"valid\":%d,"
             "\"relays\":[%d,%d,%d,%d,%d,%d],"
             "\"timer\":{\"set\":%lu,\"left\":%lu,\"run\":%d},"
             "\"cycle\":{\"p\":%lu,\"r\":%lu,\"run\":%d,\"left\":%lu},"
             "\"clockCfg\":{\"on\":%d,\"off\":%d,\"en\":%d},"
             "\"thermo\":{\"t\":%.1f,\"thr\":%.1f,\"auto\":%d,\"sensor\":%d},"
             "\"wifi\":{\"ssid\":\"%s\",\"ip\":\"%s\"}}",
             MODE_NAMES[currentMode], clockStr, clockValid ? 1 : 0,
             relayStatus(0) ? 1 : 0, relayStatus(1) ? 1 : 0, relayStatus(2) ? 1 : 0,
             relayStatus(3) ? 1 : 0, relayStatus(4) ? 1 : 0, relayStatus(5) ? 1 : 0,
             (unsigned long)timerSet, (unsigned long)timerLeft, timerRunning ? 1 : 0,
             (unsigned long)cyclePeriod, (unsigned long)cycleRun, cycleRunning ? 1 : 0,
             (unsigned long)cycleLeft, onMinute, offMinute, scheduleOn ? 1 : 0, tv, threshold,
             thermoAuto ? 1 : 0, (int)sensorKind, wifiSsid,
             WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString().c_str() : "");
    server.send(200, "application/json", buf);
}

int parseClockArg(const String &v) {
    int h = 0, m = 0;
    if (sscanf(v.c_str(), "%d:%d", &h, &m) != 2) return -1;
    if (h < 0 || h > 23 || m < 0 || m > 59) return -1;
    return h * 60 + m;
}

void handleCmd() {
    if (server.hasArg("relay")) {
        int ch = server.arg("relay").toInt();
        if (ch >= 1 && ch <= RELAY_COUNT) relayToggle(ch - 1);
    }
    if (server.hasArg("alloff")) allOff();
    if (server.hasArg("mode")) {
        String m = server.arg("mode");
        for (uint8_t i = 0; i < MODE_COUNT; i++)
            if (m.equalsIgnoreCase(MODE_NAMES[i])) { enterMode((Mode)i); break; }
    }
    if (server.hasArg("timer_set")) {
        long minutes = server.arg("timer_set").toInt();
        if (minutes < 1) minutes = 1;
        if (minutes > 600) minutes = 600;
        timerSet = (uint32_t)minutes * 60UL;
        timerLeft = timerSet;
        saveSettings();
    }
    if (server.hasArg("timer_start")) {
        if (timerLeft == 0) timerLeft = timerSet;
        timerRunning = true;
        timerTickAt = millis();
        relayOn(CONTROL_RELAY);
    }
    if (server.hasArg("timer_stop")) {
        timerRunning = false;
        relayOff(CONTROL_RELAY);
    }
    if (server.hasArg("cycle_set")) {
        long p = server.arg("period").toInt();
        long r = server.arg("run").toInt();
        if (p >= 1 && p <= 1440) cyclePeriod = (uint32_t)p * 60UL;
        if (r >= 1 && r <= 1440) cycleRun = (uint32_t)r * 60UL;
        if (cycleRun > cyclePeriod) cycleRun = cyclePeriod;
        saveSettings();
    }
    if (server.hasArg("cycle_start")) {
        cycleRunning = true;
        cycleStart = millis();
        cycleOn = false;
    }
    if (server.hasArg("cycle_stop")) {
        cycleRunning = false;
        cycleOn = false;
        relayOff(CONTROL_RELAY);
    }
    if (server.hasArg("clock_set")) {
        int on = parseClockArg(server.arg("on"));
        int off = parseClockArg(server.arg("off"));
        if (on >= 0) onMinute = on;
        if (off >= 0) offMinute = off;
        haveWindow = false;
        saveSettings();
    }
    if (server.hasArg("clock_toggle")) {
        scheduleOn = !scheduleOn;
        if (!scheduleOn) relayOff(CONTROL_RELAY);
        haveWindow = false;
        saveSettings();
    }
    if (server.hasArg("thermo_set")) {
        float v = server.arg("thr").toFloat();
        if (v >= 5 && v <= 40) threshold = v;
        saveSettings();
    }
    if (server.hasArg("thermo_toggle")) {
        thermoAuto = !thermoAuto;
        saveSettings();
    }
    if (server.hasArg("time_set")) {
        setClockHM(server.arg("h").toInt(), server.arg("m").toInt());
    }
    if (server.hasArg("wifi_set")) {
        applyWifi(server.arg("ssid"), server.arg("pass"));
    }
    if (server.hasArg("ntp_now")) ntpWanted = true;
    paint();
    server.send(200, "application/json", "{\"ok\":1}");
}

void startServer() {
    server.on("/", handleRoot);
    server.on("/api/state", handleState);
    server.on("/api/cmd", handleCmd);
    server.onNotFound(handleRoot);
    server.begin();
}

void setup() {
    Serial.begin(115200);
    delay(300);
    relayBegin();
    keysProBegin();
    lcdBegin();
    loadSettings();
    bootAt = millis();
    Serial.printf("PRO ready: LCD=%d mode=%s\n", lcdReady() ? 1 : 0, MODE_NAMES[currentMode]);
    Serial.println("serial: S M<1-5> N<ch> F<ch> A P<min> D<min> T<min> G X K<deg> ON hh:mm OFF hh:mm C hh:mm W ssid|pass");
    paint();
    startAccessPoint();
    startServer();
    announce();
    startNtp();
}

void loop() {
    if (screen == SCR_BOOT) {
        if (millis() - bootAt > 1500) { screen = SCR_MAIN; paint(); }
        return;
    }

    runModes();
    server.handleClient();
    if (WiFi.getMode() == WIFI_AP_STA && WiFi.status() != WL_CONNECTED) {
        if (!staDownAt) staDownAt = millis();
        else if (millis() - staDownAt > 60000) {
            Serial.println("wifi: gave up, AP only");
            WiFi.disconnect(false, false);
            WiFi.mode(WIFI_AP);
            ensureAp();
            staDownAt = 0;
        }
    } else if (WiFi.status() == WL_CONNECTED) {
        staDownAt = 0;
    }
    if (ntpWanted) { ntpWanted = false; ntpTried = false; startNtp(); }
    keyDiagnostics();

    KeyPress press;
    if (keysProPoll(press)) handleKey(press);
    uint8_t rep = keysProRepeat();
    if (rep == 1) { if (screen == SCR_MAIN) adjustMode(-1); else if (screen == SCR_SETTIME) setTimeBy(-1); }
    else if (rep == 2) { if (screen == SCR_MAIN) adjustMode(+1); else if (screen == SCR_SETTIME) setTimeBy(1); }

    serialCommands();

    if (millis() - lastPaint > 400) { lastPaint = millis(); paint(); }
    delay(5);
}
