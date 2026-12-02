// SmartRelayClock - relay 1 follows the wall clock.
//
// K asked for on/off at a set time of day (2026-12-02) instead of a countdown.
// The relay is on inside one daily window and off outside it, so a window that
// crosses midnight (22:00 -> 06:00) works too.
//
// Where the time comes from, in order:
//   1. NTP over WiFi, once K stores the network (`W mywifi|mypassword`)
//   2. the clock set by hand over serial (`C 14:30`)
// With neither, the board starts at 00:00 and the schedule runs on that clock,
// which is fine as long as it stays powered.
//
//   KEY1  schedule on/off      KEY2 relay on now
//   KEY3  relay off now        KEY4 sync clock from NTP
//
//   serial: C<HH:MM>  ON<HH:MM>  OFF<HH:MM>  W<ssid>|<pass>  E  S  N1  F1  A
//
// Settings are stored in NVS, so they survive a power cut.

#include <Preferences.h>
#include <WiFi.h>
#include <time.h>

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"

#define CONTROL_RELAY 0
#define TZ_OFFSET (7 * 3600)   // Thailand, UTC+7, no DST

Preferences prefs;
bool scheduleOn = true;
int onMinute = 18 * 60;
int offMinute = 22 * 60;
bool lastWant = false;
bool haveWindow = false;
char wifiSsid[33] = "";
char wifiPass[65] = "";
bool ntpTried = false;
// The ESP32 has no battery-backed clock, so a hand-set time starts at the epoch
// and an epoch comparison cannot tell "set" from "unset". Track it explicitly.
bool clockValid = false;

int nowMinutes() {
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    return lt.tm_hour * 60 + lt.tm_min;
}

bool clockSet() { return clockValid; }

bool windowActive() {
    if (onMinute == offMinute) return false;
    int m = nowMinutes();
    if (onMinute < offMinute) return m >= onMinute && m < offMinute;
    return m >= onMinute || m < offMinute;
}

void paint() {
    char l1[24], l2[24], l3[24], l4[24];
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    if (!clockSet()) snprintf(l1, sizeof(l1), "CLK --:--:--");
    else snprintf(l1, sizeof(l1), "CLK %02d:%02d:%02d", lt.tm_hour, lt.tm_min, lt.tm_sec);
    snprintf(l2, sizeof(l2), "ON %02d:%02d OFF %02d:%02d", onMinute / 60, onMinute % 60,
             offMinute / 60, offMinute % 60);
    snprintf(l3, sizeof(l3), "R1 %s  %s", relayStatus(CONTROL_RELAY) ? "ON " : "off",
             scheduleOn ? "SCHED on" : "SCHED off");
    snprintf(l4, sizeof(l4), "K2=on K3=off");
    lcdLines(l1, l2, l3, l4);
}

void loadSettings() {
    prefs.begin("relayclock", false);
    onMinute = prefs.getInt("on", onMinute);
    offMinute = prefs.getInt("off", offMinute);
    scheduleOn = prefs.getBool("sched", true);
    String ssid = prefs.getString("ssid", "");
    String pass = prefs.getString("pass", "");
    ssid.toCharArray(wifiSsid, sizeof(wifiSsid));
    pass.toCharArray(wifiPass, sizeof(wifiPass));
}

void saveTimes() {
    prefs.putInt("on", onMinute);
    prefs.putInt("off", offMinute);
    prefs.putBool("sched", scheduleOn);
}

void startNtp() {
    if (ntpTried || strlen(wifiSsid) == 0) return;
    ntpTried = true;
    Serial.printf("wifi: joining %s\n", wifiSsid);
    WiFi.mode(WIFI_STA);
    WiFi.begin(wifiSsid, wifiPass);
    uint32_t t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) delay(200);
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("wifi: failed, clock stays manual");
        return;
    }
    Serial.printf("wifi: connected %s\n", WiFi.localIP().toString().c_str());
    configTime(TZ_OFFSET, 0, "pool.ntp.org", "time.google.com");
    for (uint8_t i = 0; i < 40 && !clockSet(); i++) delay(250);
    if (clockSet()) clockValid = true;
    Serial.printf("ntp: %s\n", clockSet() ? "synced" : "no answer");
    paint();
}

bool parseHHMM(const String &s, int &minutes) {
    int colon = s.indexOf(':');
    if (colon < 1) return false;
    int h = s.substring(0, colon).toInt();
    int m = s.substring(colon + 1).toInt();
    if (h < 0 || h > 23 || m < 0 || m > 59) return false;
    minutes = h * 60 + m;
    return true;
}

void setClock(int minutes) {
    time_t t = time(nullptr);
    struct tm lt;
    localtime_r(&t, &lt);
    lt.tm_hour = minutes / 60;
    lt.tm_min = minutes % 60;
    lt.tm_sec = 0;
    time_t newT = mktime(&lt);
    struct timeval tv = {newT, 0};
    settimeofday(&tv, nullptr);
    clockValid = true;
    Serial.printf("clock set %02d:%02d\n", minutes / 60, minutes % 60);
    paint();
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    String upper = line;
    upper.toUpperCase();
    int v;
    if (upper.startsWith("ON ") && parseHHMM(line.substring(3), v)) {
        onMinute = v;
        saveTimes();
        Serial.printf("schedule on %02d:%02d\n", v / 60, v % 60);
    } else if (upper.startsWith("OFF ") && parseHHMM(line.substring(4), v)) {
        offMinute = v;
        saveTimes();
        Serial.printf("schedule off %02d:%02d\n", v / 60, v % 60);
    } else if (upper.startsWith("C ") && parseHHMM(line.substring(2), v)) {
        setClock(v);
    } else if (upper.startsWith("W ")) {
        String body = line.substring(2);
        int bar = body.indexOf('|');
        String ssid = bar < 0 ? body : body.substring(0, bar);
        String pass = bar < 0 ? "" : body.substring(bar + 1);
        prefs.putString("ssid", ssid);
        prefs.putString("pass", pass);
        ssid.toCharArray(wifiSsid, sizeof(wifiSsid));
        pass.toCharArray(wifiPass, sizeof(wifiPass));
        ntpTried = false;
        Serial.println("wifi saved, syncing");
        startNtp();
    } else if (upper == "E") {
        scheduleOn = !scheduleOn;
        saveTimes();
        Serial.printf("schedule %s\n", scheduleOn ? "on" : "off");
    } else if (upper == "S") {
        time_t t = time(nullptr);
        struct tm lt;
        localtime_r(&t, &lt);
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u=%s", i + 1, relayStatus(i) ? "ON" : "off");
        Serial.printf("  clock=%02d:%02d:%02d set=%s on=%02d:%02d off=%02d:%02d sched=%s\n",
                      lt.tm_hour, lt.tm_min, lt.tm_sec, clockSet() ? "yes" : "no", onMinute / 60,
                      onMinute % 60, offMinute / 60, offMinute % 60, scheduleOn ? "on" : "off");
    } else if (upper.startsWith("N") || upper.startsWith("F")) {
        int n = line.substring(1).toInt();
        if (n >= 1 && n <= RELAY_COUNT) {
            if (upper.startsWith("N")) relayOn(n - 1); else relayOff(n - 1);
            Serial.printf("OK CH%d %s\n", n, upper.startsWith("N") ? "ON" : "off");
        } else Serial.println("ERR channel");
    } else if (upper == "A") {
        relayAllOff();
        Serial.println("OK all off");
    } else {
        Serial.printf("ERR unknown '%s'\n", line.c_str());
    }
    paint();
}

void applySchedule() {
    if (!scheduleOn || !clockSet()) return;
    bool want = windowActive();
    if (!haveWindow || want != lastWant) {
        haveWindow = true;
        lastWant = want;
        if (want) relayOn(CONTROL_RELAY); else relayOff(CONTROL_RELAY);
        Serial.printf("schedule %s at %02d:%02d -> relay 1 %s\n", want ? "enter" : "leave",
                      nowMinutes() / 60, nowMinutes() % 60, want ? "ON" : "off");
        paint();
    }
}

void setup() {
    Serial.begin(115200);
    delay(300);
    relayBegin();
    keysBegin();
    lcdBegin();
    loadSettings();
    Serial.printf("CLOCK ready: LCD=%d, window %02d:%02d-%02d:%02d, sched %s\n", lcdReady() ? 1 : 0,
                  onMinute / 60, onMinute % 60, offMinute / 60, offMinute % 60,
                  scheduleOn ? "on" : "off");
    Serial.println("serial: C<HH:MM> ON<HH:MM> OFF<HH:MM> W<ssid>|<pass> E S N1 F1 A");
    paint();
    startNtp();
}

void loop() {
    applySchedule();
    KeyEvent ev = keysPoll();
    if (ev == KEYEV_NEXT) {
        scheduleOn = !scheduleOn;
        saveTimes();
        Serial.printf("KEY1 schedule %s\n", scheduleOn ? "on" : "off");
    } else if (ev == KEYEV_TOGGLE) {
        relayOn(CONTROL_RELAY);
        Serial.println("KEY2 relay 1 ON");
    } else if (ev == KEYEV_ALLOFF) {
        relayOff(CONTROL_RELAY);
        Serial.println("KEY3 relay 1 off");
    } else if (ev == KEYEV_FLIP) {
        ntpTried = false;
        startNtp();
    }
    if (ev != KEY_NONE) paint();
    serialCommands();
    if (millis() % 500 < 8) paint();
    delay(5);
}
