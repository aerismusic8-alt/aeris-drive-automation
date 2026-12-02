// RelaySweep - drive one candidate relay GPIO at a time so the physical relay
// that answers names its own pin, then park every relay OFF.
//
// K's board: "ESP32 Pad Expanded V1.3", 6-channel relay module on header J31.
// The project carries three contradicting pin lists, so the union is swept:
//   SmartRelayESP32_V3.ino  RELAY1..6 = 26, 27, 14, 12, 13, 15   (V3 / J31)
//   relay.cpp (copied from V4)        = 33, 25, 26, 14, 12, 13
//   SmartRelayESP32_V4.ino            = 33, 25, 26, 27, 14, 12   (V4 / J40)
// The module is active LOW: HIGH = OFF. Only one pin is ever LOW at a time,
// three passes then idle, so a forgotten board cannot chatter all night.
// Press any of 36/39/34/35 (the board's real buttons) to sweep again.

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

const uint8_t PINS[] = {26, 27, 14, 12, 13, 15, 33, 25};
const char *LABEL[] = {"J31-1", "J31-2", "J31-3", "J31-4", "J31-5", "J31-6",
                       "V4-1", "V4-2"};
const uint8_t COUNT = sizeof(PINS) / sizeof(PINS[0]);
const uint8_t PASSES = 2;
const uint16_t ON_MS = 4000;   // long enough for K to watch the wired relay
const uint16_t GAP_MS = 3000;   // a clear OFF window between pins
const uint8_t BTN[] = {36, 39, 34, 35};
const uint8_t BTC = sizeof(BTN) / sizeof(BTN[0]);

LiquidCrystal_I2C lcd(0x27, 16, 4);
bool lcdOk = false;
bool rerun = false;

void show(uint8_t row, const char *text) {
    if (!lcdOk) return;
    char buf[17];
    snprintf(buf, sizeof(buf), "%-16s", text);
    lcd.setCursor(0, row);
    lcd.print(buf);
}

void allOff() {
    for (uint8_t i = 0; i < COUNT; i++) {
        pinMode(PINS[i], OUTPUT);
        digitalWrite(PINS[i], HIGH);
    }
}

void setup() {
    Serial.begin(115200);
    delay(300);
    allOff();
    for (uint8_t i = 0; i < BTC; i++) pinMode(BTN[i], INPUT);  // 34-39: no internal pull-up

    Wire.begin(21, 22);
    Wire.beginTransmission(0x27);
    lcdOk = (Wire.endTransmission() == 0);
    if (lcdOk) {
        lcd.init();
        lcd.backlight();
        lcd.clear();
    }
    Serial.printf("RELAY-SWEEP ready: %u pins, %u passes, HIGH=OFF, lcd=%d\n",
                  COUNT, PASSES, lcdOk ? 1 : 0);
    show(0, "RELAY SWEEP");
    show(1, "6ch module J31");
    show(2, "ANY BUTTON = RUN");
    show(3, "all relays OFF");
    // No sweep on boot: K has a load on one relay, so a reset must not start
    // switching it. Press any button (36/39/34/35), or flash with AUTO_RUN 1.
#ifdef AUTO_RUN
    delay(3000);
    rerun = true;
#endif
}

void sweep() {
    char line[24];
    for (uint8_t pass = 1; pass <= PASSES; pass++) {
        Serial.printf("PASS %u begin\n", pass);
        for (uint8_t i = 0; i < COUNT; i++) {
            snprintf(line, sizeof(line), "%s GPIO%u ON", LABEL[i], PINS[i]);
            Serial.println(line);
            show(0, "RELAY TEST");
            show(1, line);
            digitalWrite(PINS[i], LOW);
            delay(ON_MS);
            digitalWrite(PINS[i], HIGH);
            snprintf(line, sizeof(line), "%s GPIO%u OFF", LABEL[i], PINS[i]);
            Serial.println(line);
            show(1, line);
            snprintf(line, sizeof(line), "pass %u/%u", pass, PASSES);
            show(2, line);
            delay(GAP_MS);
        }
        Serial.printf("PASS %u end\n", pass);
        Serial.println("all relays OFF");
        delay(1500);
    }
    allOff();
    Serial.println("SWEEP done - all relays OFF");
    show(0, "SWEEP DONE");
    show(1, "all relays OFF");
    show(2, "ANY BUTTON = RUN");
    show(3, "");
}

void loop() {
    if (rerun) {
        rerun = false;
        sweep();
    }
    static uint32_t lastBtn = 0;
    uint32_t now = millis();
    if (now - lastBtn > 400) {
        for (uint8_t i = 0; i < BTC; i++) {
            if (digitalRead(BTN[i]) == LOW) {   // pressed = LOW on this board
                Serial.printf("button GPIO%u -> sweep again\n", BTN[i]);
                rerun = true;
                lastBtn = now;
                break;
            }
        }
    }
    static uint32_t lastBeat = 0;
    if (now - lastBeat > 5000) {
        lastBeat = now;
        Serial.println("idle - all relays OFF");
    }
    delay(20);
}
