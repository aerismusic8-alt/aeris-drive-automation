// SensorWatch - K's sensor is a DHT11 module, so ask for DHT11 timing.
//
// The earlier probes only spoke the DHT22 protocol, which a DHT11 does not
// answer: its humidity and temperature words are 8-bit, so a DHT22 read times
// out. This build tries DHT11 first, then DHT22, on every candidate pin, once
// every 3 s, and prints the moment one answers.
//
// Relays are parked LOW (OFF for this active-HIGH module); this build only reads.

#include <DHT.h>

struct Probe {
    uint8_t pin;
    uint8_t type;
};

const Probe PROBES[] = {
    {12, DHT11}, {12, DHT22},     // J22 data pin per the board manual
    {13, DHT11}, {13, DHT22},     // the one pin that sits idle-high
    {4, DHT11}, {4, DHT22},       // J17 / J18 data pin
};
const uint8_t PROBE_COUNT = sizeof(PROBES) / sizeof(PROBES[0]);

const uint8_t RELAY_PINS[] = {33, 25, 26, 27, 14, 12};
const uint8_t RELAY_COUNT = sizeof(RELAY_PINS) / sizeof(RELAY_PINS[0]);

void setup() {
    Serial.begin(115200);
    delay(3000);
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        pinMode(RELAY_PINS[i], OUTPUT);
        digitalWrite(RELAY_PINS[i], LOW);
    }
    Serial.println("SENSOR-WATCH start: DHT11/DHT22 on GPIO12, GPIO13, GPIO4 (read only)");
}

void loop() {
    for (uint8_t i = 0; i < PROBE_COUNT; i++) {
        uint8_t pin = PROBES[i].pin;
        uint8_t type = PROBES[i].type;
        DHT dht(pin, type);
        dht.begin();
        delay(1200);
        float t = dht.readTemperature();
        float h = dht.readHumidity();
        if (!isnan(t) && !isnan(h)) {
            Serial.printf("FOUND %s on GPIO%u: %.1fC %.0f%%\n", type == DHT11 ? "DHT11" : "DHT22",
                          pin, t, h);
        } else {
            Serial.printf("  no %s on GPIO%u\n", type == DHT11 ? "DHT11" : "DHT22", pin);
        }
    }
    Serial.println("--- cycle done");
    delay(3000);
}
