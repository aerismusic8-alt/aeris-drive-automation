#include "dht11.h"

static bool waitLevel(uint8_t pin, uint8_t level, uint32_t limit, uint32_t &duration) {
    uint32_t t0 = micros();
    while (digitalRead(pin) == level) {
        if (micros() - t0 > limit) { duration = micros() - t0; return false; }
    }
    duration = micros() - t0;
    return true;
}

void dht11Begin() { pinMode(DHT11_PIN, INPUT_PULLUP); }

bool dht11Read(float &celsius, float &humidity, char *why) {
    uint8_t data[5] = {0, 0, 0, 0, 0};
    uint32_t d;

    pinMode(DHT11_PIN, OUTPUT);
    digitalWrite(DHT11_PIN, LOW);
    delay(20);
    pinMode(DHT11_PIN, INPUT_PULLUP);

    if (!waitLevel(DHT11_PIN, HIGH, 300, d)) { snprintf(why, 32, "no response (low)"); return false; }
    if (!waitLevel(DHT11_PIN, LOW, 300, d)) { snprintf(why, 32, "no response (high)"); return false; }
    if (!waitLevel(DHT11_PIN, HIGH, 300, d)) { snprintf(why, 32, "gap too long"); return false; }

    for (uint8_t i = 0; i < 40; i++) {
        if (!waitLevel(DHT11_PIN, LOW, 150, d)) { snprintf(why, 32, "timeout low %u", i); return false; }
        if (!waitLevel(DHT11_PIN, HIGH, 200, d)) { snprintf(why, 32, "timeout high %u", i); return false; }
        data[i / 8] = (uint8_t)((data[i / 8] << 1) | (d > 45 ? 1 : 0));
    }

    uint8_t sum = (uint8_t)(data[0] + data[1] + data[2] + data[3]);
    if (sum != data[4]) { snprintf(why, 32, "checksum %02X!=%02X", sum, data[4]); return false; }

    humidity = data[0] + data[1] / 10.0f;
    celsius = (data[2] & 0x7F) + (data[3] & 0x7F) / 10.0f;

    // A loose plug still produces checksummed frames, but of nonsense: 60.1 C
    // and 3 % is what an unconnected line decodes to. Reject anything outside
    // the part's own range so a bad read can never switch a load.
    if (celsius < 0.0f || celsius > 50.0f || humidity < 1.0f || humidity > 100.0f) {
        snprintf(why, 32, "bad %.1fC/%.0f%%", celsius, humidity);
        return false;
    }
    snprintf(why, 32, "ok");
    return true;
}
