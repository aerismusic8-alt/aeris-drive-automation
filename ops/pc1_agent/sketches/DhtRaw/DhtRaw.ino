// DhtRaw - read the DHT wire by hand and print what actually arrives.
//
// The Adafruit library only says "no answer" or a value, and after K plugged the
// sensor in, GPIO13 started reporting -26.0 C / 20 %, which is not a temperature
// and not a humidity. That means bits are arriving but the frame is wrong, so
// this build prints the 40 raw bits, the five bytes and the checksum, and names
// the exact failure (no response, stuck low, timeout on bit N).
//
// Relays are parked LOW (OFF for this active-HIGH module); this build only reads.

const uint8_t PINS[] = {13, 12};
const uint8_t RELAY_PINS[] = {33, 25, 26, 27, 14, 12};

void parkRelays() {
    for (uint8_t i = 0; i < 6; i++) {
        pinMode(RELAY_PINS[i], OUTPUT);
        digitalWrite(RELAY_PINS[i], LOW);
    }
}

bool waitLevel(uint8_t pin, uint8_t level, uint32_t limit, uint32_t &duration) {
    uint32_t t0 = micros();
    while (digitalRead(pin) == level) {
        if (micros() - t0 > limit) { duration = micros() - t0; return false; }
    }
    duration = micros() - t0;
    return true;
}

bool readDht(uint8_t pin, uint8_t *data, char *why) {
    memset(data, 0, 5);
    pinMode(pin, OUTPUT);
    digitalWrite(pin, LOW);
    delay(20);
    pinMode(pin, INPUT_PULLUP);

    uint32_t d;
    if (!waitLevel(pin, HIGH, 300, d)) { snprintf(why, 40, "no response (line stays low)"); return false; }
    if (!waitLevel(pin, LOW, 300, d)) { snprintf(why, 40, "no response (line stays high)"); return false; }
    if (!waitLevel(pin, HIGH, 300, d)) { snprintf(why, 40, "response gap too long"); return false; }

    for (uint8_t i = 0; i < 40; i++) {
        if (!waitLevel(pin, LOW, 150, d)) { snprintf(why, 40, "timeout low at bit %u", i); return false; }
        if (!waitLevel(pin, HIGH, 200, d)) { snprintf(why, 40, "timeout high at bit %u", i); return false; }
        data[i / 8] = (uint8_t)((data[i / 8] << 1) | (d > 45 ? 1 : 0));
    }
    snprintf(why, 40, "frame read");
    return true;
}

void setup() {
    Serial.begin(115200);
    delay(3000);
    parkRelays();
    Serial.println("DHT-RAW start (relays parked OFF, read only)");
}

void loop() {
    for (uint8_t p = 0; p < sizeof(PINS); p++) {
        uint8_t pin = PINS[p];
        uint8_t data[5];
        char why[40];
        bool ok = readDht(pin, data, why);
        if (ok) {
            uint8_t sum = (uint8_t)(data[0] + data[1] + data[2] + data[3]);
            Serial.printf("GPIO%-2u %02X %02X %02X %02X %02X  checksum %s\n", pin, data[0], data[1],
                          data[2], data[3], data[4], sum == data[4] ? "OK" : "BAD");
        } else {
            Serial.printf("GPIO%-2u %s\n", pin, why);
        }
        delay(1500);
    }
    Serial.println("--- cycle done");
    delay(2000);
}
