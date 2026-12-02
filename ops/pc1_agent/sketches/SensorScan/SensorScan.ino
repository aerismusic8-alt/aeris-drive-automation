// SensorScan - find out what is plugged into which port, by measurement.
//
// K plugged a temperature sensor into a sensor port, but the thermo build
// reported "sensor=none", so guessing the model would waste another round trip.
// This sketch asks the hardware instead, once every 5 s:
//
//   * I2C scan on SDA 21 / SCL 22 (every I2C port on this board shares the bus)
//   * 1-Wire search on GPIO4 (J17 / J18, the DS18B20 ports)
//   * DHT22 read attempts on GPIO12 (J22)
//   * ADC millivolts on the analog-capable pins, to catch an LM35 / NTC module
//
// Nothing is driven: every relay pin is parked LOW, which is OFF for this
// active-HIGH module, so the scan cannot switch K's load.

#include <Wire.h>
#include <OneWire.h>
#include <DHT.h>

#define PIN_DS 4
#define PIN_DHT 12

const uint8_t ADC_PINS[] = {4, 12, 32, 33, 34, 35, 36, 39};
const uint8_t ADC_COUNT = sizeof(ADC_PINS) / sizeof(ADC_PINS[0]);

const uint8_t RELAY_PINS[] = {33, 25, 26, 27, 14, 12};
const uint8_t RELAY_COUNT = sizeof(RELAY_PINS) / sizeof(RELAY_PINS[0]);

OneWire oneWire(PIN_DS);
DHT dht(PIN_DHT, DHT22);

void parkRelays() {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        pinMode(RELAY_PINS[i], OUTPUT);
        digitalWrite(RELAY_PINS[i], LOW);
    }
}

void scanI2C() {
    Wire.begin(21, 22);
    uint8_t found = 0;
    for (uint8_t addr = 1; addr < 127; addr++) {
        Wire.beginTransmission(addr);
        if (Wire.endTransmission() == 0) {
            Serial.printf("  I2C 0x%02X\n", addr);
            found++;
        }
    }
    Serial.printf("  I2C devices: %u\n", found);
}

void scanOneWire() {
    uint8_t addr[8];
    uint8_t found = 0;
    oneWire.reset_search();
    while (oneWire.search(addr)) {
        Serial.print("  1-Wire ROM");
        for (uint8_t i = 0; i < 8; i++) Serial.printf(" %02X", addr[i]);
        Serial.printf("  family 0x%02X\n", addr[0]);
        found++;
    }
    Serial.printf("  1-Wire devices on GPIO%d: %u\n", PIN_DS, found);
}

void tryDHT() {
    float t = dht.readTemperature();
    float h = dht.readHumidity();
    if (isnan(t) || isnan(h)) {
        Serial.printf("  DHT on GPIO%d: no answer\n", PIN_DHT);
    } else {
        Serial.printf("  DHT on GPIO%d: %.1fC %.0f%%\n", PIN_DHT, t, h);
    }
}

void scanAnalog() {
    for (uint8_t i = 0; i < ADC_COUNT; i++) {
        uint8_t pin = ADC_PINS[i];
        pinMode(pin, INPUT);
        uint32_t mv = 0;
        for (uint8_t s = 0; s < 8; s++) { mv += analogReadMilliVolts(pin); delay(2); }
        Serial.printf("  ADC GPIO%-2u %4u mV\n", pin, (unsigned)(mv / 8));
    }
}

void setup() {
    Serial.begin(115200);
    delay(4000);          // let the serial reader attach before the first table
    parkRelays();
    dht.begin();
    Serial.println("SENSOR-SCAN start (relays parked OFF, nothing is driven)");
}

void loop() {
    Serial.printf("--- scan at %lu ms\n", (unsigned long)millis());
    scanI2C();
    scanOneWire();
    tryDHT();
    scanAnalog();
    Serial.println("--- end of scan");
    delay(5000);
}
