// SmartRelayThermo3 - one sketch for either temperature sensor.
//
// K's DHT11 reports a frozen 25.0 C / 20 % and does not move even under hot air,
// so a DS18B20 is the likely replacement. Rather than keep two builds, this one
// looks for a DS18B20 on the 1-Wire port (J17/J18, GPIO4) at boot and falls back
// to the DHT11 on the DHT port (GPIO13). Whichever K has plugged in is the one
// that answers.
//
// Rule (K, 2026-12-02): above 25 C relay 1 on, at or below 25 C off.
// Serial: 1-6 toggle, N/F <ch>, A all off, S state, T<temp> threshold, M auto/manual

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"
#include "dht11.h"
#include "ds18.h"

#define CONTROL_RELAY 0
#define DEFAULT_TRIP 25.0f

enum SensorKind { SENSOR_NONE, SENSOR_DS18, SENSOR_DHT11 };

uint8_t channel = 0;
float trip = DEFAULT_TRIP;
float tempC = NAN;
float humidity = NAN;
char sensorWhy[32] = "start";
SensorKind sensor = SENSOR_NONE;
uint32_t lastRead = 0;
bool autoMode = true;

void paint() {
    char l1[24], l2[24], l3[24], l4[24];
    const char *name = sensor == SENSOR_DS18 ? "DS18B20" : (sensor == SENSOR_DHT11 ? "DHT11" : "--");
    if (isnan(tempC)) snprintf(l1, sizeof(l1), "TEMP -- %s", sensorWhy);
    else snprintf(l1, sizeof(l1), "TEMP %.1fC", tempC);
    if (sensor == SENSOR_DHT11 && !isnan(humidity))
        snprintf(l2, sizeof(l2), "HUM %.0f%%  >%.1fC", humidity, trip);
    else
        snprintf(l2, sizeof(l2), "%s  >%.1fC", name, trip);
    snprintf(l3, sizeof(l3), "%s R1 %s", autoMode ? "AUTO" : "MAN ",
             relayStatus(CONTROL_RELAY) ? "ON" : "off");
    snprintf(l4, sizeof(l4), "CH%u GPIO%u %s", channel + 1, relayPin[channel],
             relayStatus(channel) ? "ON" : "off");
    lcdLines(l1, l2, l3, l4);
}

void detectSensor() {
    if (ds18Begin()) {
        sensor = SENSOR_DS18;
        snprintf(sensorWhy, sizeof(sensorWhy), "ok");
        Serial.println("sensor: DS18B20 on GPIO4");
        return;
    }
    float c, h;
    if (dht11Read(c, h, sensorWhy)) {
        sensor = SENSOR_DHT11;
        tempC = c;
        humidity = h;
        Serial.printf("sensor: DHT11 on GPIO13 (%.1fC %.0f%%)\n", c, h);
        return;
    }
    sensor = SENSOR_NONE;
    Serial.printf("sensor: none (%s)\n", sensorWhy);
}

void readSensor() {
    if (millis() - lastRead < 2500) return;
    lastRead = millis();
    // A DS18B20 plugged in later must take over from the DHT11 without a reset.
    if (sensor != SENSOR_DS18 && millis() % 20000 < 30 && ds18Begin()) {
        sensor = SENSOR_DS18;
        humidity = NAN;
        snprintf(sensorWhy, sizeof(sensorWhy), "ok");
        Serial.println("sensor: DS18B20 found on GPIO4");
        paint();
    }
    float c, h;
    if (sensor == SENSOR_DS18) {
        if (ds18Read(c)) { tempC = c; snprintf(sensorWhy, sizeof(sensorWhy), "ok"); }
        else { tempC = NAN; snprintf(sensorWhy, sizeof(sensorWhy), "no reply"); }
    } else if (sensor == SENSOR_DHT11) {
        if (dht11Read(c, h, sensorWhy)) { tempC = c; humidity = h; }
        else { tempC = NAN; humidity = NAN; }
    } else if (millis() % 10000 < 30) {
        detectSensor();
    }
}

void thermostat() {
    if (!autoMode) return;
    if (isnan(tempC)) {
        // No trustworthy reading: fail safe, a heater must not run blind.
        if (relayStatus(CONTROL_RELAY)) {
            relayOff(CONTROL_RELAY);
            Serial.printf("sensor lost (%s) -> relay 1 off\n", sensorWhy);
            paint();
        }
        return;
    }
    bool on = relayStatus(CONTROL_RELAY);
    if (!on && tempC > trip) {
        relayOn(CONTROL_RELAY);
        Serial.printf("TEMP %.1fC > %.1fC -> relay 1 ON\n", tempC, trip);
        paint();
    } else if (on && tempC <= trip) {
        relayOff(CONTROL_RELAY);
        Serial.printf("TEMP %.1fC <= %.1fC -> relay 1 off\n", tempC, trip);
        paint();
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
        Serial.printf("toggle -> CH%u GPIO%u %s\n", channel + 1, relayPin[channel],
                      relayStatus(channel) ? "ON" : "off");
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
        if (v > -20 && v < 90) { trip = v; Serial.printf("trip %.1fC\n", trip); }
        else Serial.println("ERR trip out of range");
    } else if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u=%s", i + 1, relayStatus(i) ? "ON" : "off");
        const char *name = sensor == SENSOR_DS18 ? "DS18B20" : (sensor == SENSOR_DHT11 ? "DHT11" : "none");
        if (isnan(tempC))
            Serial.printf("  temp=none(%s) sensor=%s trip=%.1f mode=%s\n", sensorWhy, name, trip,
                          autoMode ? "AUTO" : "MANUAL");
        else
            Serial.printf("  temp=%.1fC hum=%.0f%% sensor=%s trip=%.1f mode=%s\n", tempC, humidity,
                          name, trip, autoMode ? "AUTO" : "MANUAL");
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
    dht11Begin();
    detectSensor();
    Serial.printf("THERMO3 ready: relay1 ON when temp > %.1fC, LCD=%d\n", trip, lcdReady() ? 1 : 0);
    Serial.println("serial: 1-6 toggle, N/F ch, A, S, T<temp>, M");
    paint();
}

void loop() {
    readSensor();
    thermostat();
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
