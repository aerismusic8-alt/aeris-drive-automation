// SmartRelayThermo - K's relay board with a temperature sensor driving relay 1.
//
// Sensor ports (Pad Expanded manual):
//   DS18B20 -> J18 (or J17):  VCC / GND / DATA = GPIO4,  4.7k pull-up on board
//   DHT22   -> J22:           GND / DATA = GPIO12 / NC / VCC, 4.7k pull-up on board
// Both are probed at boot, so either sensor works without a rebuild.
//
// Control
//   KEY1 next channel  KEY2 on/off  KEY3 all off  KEY4 flip ON level
//   serial: 1..6 toggle, N/F <ch>, A all off, S state, T<temp> threshold, M mode
//
// Relay 1 follows the temperature with a 2 C hysteresis: on at the threshold,
// off 2 C below it, so a heater or fan cannot chatter at the trip point.

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"
#include "sensor.h"

#define CONTROL_RELAY 0        // relay 1 carries K's device
#define DEFAULT_ON_AT 30.0f
#define HYSTERESIS 2.0f

uint8_t channel = 0;
float onAt = DEFAULT_ON_AT;
float tempC = NAN;
float humidity = NAN;
uint32_t lastRead = 0;
bool autoMode = false;   // K enables AUTO with serial M, so nothing switches by surprise

void paint() {
    char l1[24], l2[24], l3[24], l4[24];
    if (isnan(tempC)) {
        snprintf(l1, sizeof(l1), "%-7s no sensor", sensorName());
    } else if (isnan(humidity)) {
        snprintf(l1, sizeof(l1), "%-7s %5.1fC", sensorName(), tempC);
    } else {
        snprintf(l1, sizeof(l1), "%.1fC %.0f%% %s", tempC, humidity, sensorName());
    }
    snprintf(l2, sizeof(l2), "R1 %s trip %.1fC",
             relayStatus(CONTROL_RELAY) ? "ON " : "off", onAt);
    snprintf(l3, sizeof(l3), "%s CH%u GPIO%u %s", autoMode ? "AUTO" : "MAN",
             channel + 1, relayPin[channel], relayStatus(channel) ? "ON" : "off");
    snprintf(l4, sizeof(l4), "K1> K2=on K3=off");
    lcdLines(l1, l2, l3, l4);
}

void readSensor() {
    if (millis() - lastRead < 2000) return;
    lastRead = millis();
    float c, h;
    if (sensorRead(c, h)) { tempC = c; humidity = h; } else { tempC = NAN; }
}

void autoControl() {
    if (!autoMode || isnan(tempC)) return;
    if (!relayStatus(CONTROL_RELAY) && tempC >= onAt) {
        relayOn(CONTROL_RELAY);
        Serial.printf("AUTO: %.1fC >= %.1fC -> relay 1 ON\n", tempC, onAt);
    } else if (relayStatus(CONTROL_RELAY) && tempC <= onAt - HYSTERESIS) {
        relayOff(CONTROL_RELAY);
        Serial.printf("AUTO: %.1fC <= %.1fC -> relay 1 off\n", tempC, onAt - HYSTERESIS);
    }
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    char c = line.charAt(0);
    if (c >= '1' && c <= '6') {
        channel = c - '1';
        relayToggle(channel);
        Serial.printf("serial toggle -> CH%u GPIO%u %s\n", channel + 1,
                      relayPin[channel], relayStatus(channel) ? "ON" : "off");
    } else if (c == 'N' || c == 'F') {
        int n = line.substring(1).toInt();
        if (n < 1 || n > RELAY_COUNT) { Serial.printf("ERR channel %d\n", n); return; }
        if (c == 'N') relayOn(n - 1); else relayOff(n - 1);
        Serial.printf("OK CH%d %s\n", n, c == 'N' ? "ON" : "off");
    } else if (c == 'A') {
        relayAllOff();
        Serial.println("OK all off");
    } else if (c == 'M') {
        autoMode = !autoMode;
        Serial.printf("mode %s\n", autoMode ? "AUTO" : "MANUAL");
    } else if (c == 'T') {
        float v = line.substring(1).toFloat();
        if (v > -20 && v < 90) { onAt = v; Serial.printf("threshold %.1fC\n", onAt); }
        else Serial.println("ERR threshold out of range");
    } else if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u/GPIO%u=%s", i + 1, relayPin[i], relayStatus(i) ? "ON" : "off");
        if (isnan(tempC))
            Serial.printf("  temp=none sensor=%s threshold=%.1f mode=%s\n", sensorName(), onAt,
                          autoMode ? "AUTO" : "MANUAL");
        else
            Serial.printf("  temp=%.1fC sensor=%s threshold=%.1f mode=%s\n", tempC, sensorName(),
                          onAt, autoMode ? "AUTO" : "MANUAL");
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
    sensorBegin();
    Serial.printf("SMART-RELAY-THERMO ready: sensor=%s lcd=%d ON=HIGH trip=%.1fC\n",
                  sensorName(), lcdReady() ? 1 : 0, onAt);
    Serial.println("DS18B20 -> J18 (GPIO4) | DHT22 -> J22 (GPIO12)");
    Serial.println("keys: K1 next K2 toggle K3 all-off K4 flip | serial: 1-6, N/F ch, A, S, T<temp>, M");
    paint();
}

void loop() {
    readSensor();
    autoControl();
    KeyEvent ev = keysPoll();
    if (ev == KEYEV_NEXT) channel = (channel + 1) % RELAY_COUNT;
    else if (ev == KEYEV_TOGGLE) relayToggle(channel);
    else if (ev == KEYEV_ALLOFF) relayAllOff();
    else if (ev == KEYEV_FLIP) relayFlipLevel();
    if (ev != KEY_NONE) paint();
    serialCommands();
    if (millis() % 1000 < 12) paint();
    delay(10);
}
