// SensorScan3 - GPIO13 is the one pin that is not floating.
//
// SensorScan2 measured every ADC pin. All of them read like an unconnected pin
// (a few hundred millivolts, noisy) except GPIO13, which sits at a stiff 3.15 V
// in both float and pull-up mode. A stiff idle-high line is the signature of a
// sensor data line with a pull-up resistor behind it, so this pass speaks the
// two protocols a temperature sensor uses on a single wire:
//
//   * DHT22 / DHT11 on GPIO13, then GPIO12, then GPIO4
//   * 1-Wire search on GPIO13, then GPIO4, then GPIO12
//
// Relays stay parked LOW (OFF for this active-HIGH module); the scan only reads.

#include <OneWire.h>
#include <DHT.h>

const uint8_t DHT_PINS[] = {13, 12, 4};
const uint8_t ONEWIRE_PINS[] = {13, 4, 12};

const uint8_t RELAY_PINS[] = {33, 25, 26, 27, 14, 12};
const uint8_t RELAY_COUNT = sizeof(RELAY_PINS) / sizeof(RELAY_PINS[0]);

void parkRelays() {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        pinMode(RELAY_PINS[i], OUTPUT);
        digitalWrite(RELAY_PINS[i], LOW);
    }
}

void tryDht(uint8_t pin) {
    DHT *d22 = new DHT(pin, DHT22);
    d22->begin();
    delay(2100);                       // DHT22 needs ~2 s after power-up
    float t = NAN, h = NAN;
    for (uint8_t attempt = 0; attempt < 4; attempt++) {
        t = d22->readTemperature();
        h = d22->readHumidity();
        if (!isnan(t) && !isnan(h)) break;
        delay(2100);
    }
    if (!isnan(t) && !isnan(h)) {
        Serial.printf("  DHT22 on GPIO%u: %.1fC %.0f%%\n", pin, t, h);
    } else {
        Serial.printf("  DHT22 on GPIO%u: no answer\n", pin);
    }
    delete d22;
}

void tryOneWire(uint8_t pin) {
    OneWire bus(pin);
    uint8_t addr[8];
    uint8_t found = 0;
    bus.reset_search();
    while (bus.search(addr)) {
        Serial.printf("  DS18B20 on GPIO%u: family 0x%02X rom %02X%02X%02X%02X%02X%02X%02X%02X\n",
                      pin, addr[0], addr[7], addr[6], addr[5], addr[4], addr[3], addr[2],
                      addr[1], addr[0]);
        found++;
    }
    if (!found) Serial.printf("  DS18B20 on GPIO%u: none\n", pin);
}

void setup() {
    Serial.begin(115200);
    delay(4000);
    parkRelays();
    Serial.println("SENSOR-SCAN-3 start (relays parked OFF, read only)");
}

void loop() {
    Serial.printf("--- probe at %lu ms\n", (unsigned long)millis());
    for (uint8_t i = 0; i < sizeof(ONEWIRE_PINS); i++) tryOneWire(ONEWIRE_PINS[i]);
    for (uint8_t i = 0; i < sizeof(DHT_PINS); i++) tryDht(DHT_PINS[i]);
    Serial.println("--- end of probe");
    delay(4000);
}
