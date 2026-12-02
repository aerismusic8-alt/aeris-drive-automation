// SensorScan2 - which pin is the sensor on, and is it digital or analog?
//
// SensorScan found nothing on the documented sensor ports (no 1-Wire device on
// GPIO4, no DHT answer on GPIO12, no I2C device besides the LCD), so this pass
// looks at every ADC-capable pin instead:
//
//   * 1-Wire search on every candidate pin (a DS18B20 answers here)
//   * floating vs internally pulled-up millivolts (a pin with nothing on it
//     jumps to ~3.3 V when pulled up; a pin fed by a sensor does not)
//
// Relays stay parked LOW (OFF for this active-HIGH module) and the scan only
// ever reads, so K's load cannot switch.

#include <Wire.h>
#include <OneWire.h>

const uint8_t CANDIDATES[] = {2, 4, 5, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22,
                              23, 25, 26, 27, 32, 33};
const uint8_t CANDIDATE_COUNT = sizeof(CANDIDATES) / sizeof(CANDIDATES[0]);

const uint8_t ADC_PINS[] = {2, 4, 12, 13, 14, 15, 25, 26, 27, 32, 33, 34, 35, 36, 39};
const uint8_t ADC_COUNT = sizeof(ADC_PINS) / sizeof(ADC_PINS[0]);

const uint8_t RELAY_PINS[] = {33, 25, 26, 27, 14, 12};
const uint8_t RELAY_COUNT = sizeof(RELAY_PINS) / sizeof(RELAY_PINS[0]);

uint16_t averageMv(uint8_t pin, uint8_t samples) {
    uint32_t sum = 0;
    for (uint8_t i = 0; i < samples; i++) { sum += analogReadMilliVolts(pin); delay(2); }
    return sum / samples;
}

void parkRelays() {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        pinMode(RELAY_PINS[i], OUTPUT);
        digitalWrite(RELAY_PINS[i], LOW);
    }
}

void oneWireSearchAll() {
    uint8_t found = 0;
    for (uint8_t i = 0; i < CANDIDATE_COUNT; i++) {
        uint8_t pin = CANDIDATES[i];
        if (pin == 21 || pin == 22) continue;          // I2C bus, already scanned
        OneWire bus(pin);
        uint8_t addr[8];
        bus.reset_search();
        while (bus.search(addr)) {
            Serial.printf("  1-Wire FOUND on GPIO%u family 0x%02X\n", pin, addr[0]);
            found++;
        }
    }
    if (found == 0) Serial.println("  1-Wire: no device on any candidate pin");
}

void adcTable() {
    Serial.println("  pin  float  pullup");
    for (uint8_t i = 0; i < ADC_COUNT; i++) {
        uint8_t pin = ADC_PINS[i];
        pinMode(pin, INPUT);
        delay(3);
        uint16_t floating = averageMv(pin, 6);
        pinMode(pin, INPUT_PULLUP);
        delay(3);
        uint16_t pulled = averageMv(pin, 6);
        Serial.printf("  %-4u %5u  %5u\n", pin, floating, pulled);
    }
}

void i2cScan() {
    Wire.begin(21, 22);
    for (uint8_t addr = 1; addr < 127; addr++) {
        Wire.beginTransmission(addr);
        if (Wire.endTransmission() == 0) Serial.printf("  I2C 0x%02X\n", addr);
    }
}

void setup() {
    Serial.begin(115200);
    delay(4000);
    parkRelays();
    Serial.println("SENSOR-SCAN-2 start (relays parked OFF, read only)");
}

void loop() {
    Serial.printf("--- scan at %lu ms\n", (unsigned long)millis());
    i2cScan();
    oneWireSearchAll();
    adcTable();
    Serial.println("--- end of scan");
    delay(6000);
}
