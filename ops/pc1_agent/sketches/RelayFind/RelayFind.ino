// RelayFind - drive every output-capable GPIO on the board, one at a time,
// so K can see which pin makes a relay module LED light / a relay click.
//
// Why: RelaySweep drove the 8 pins the project's three sketches name, twice,
// and K reported no relay moved. Either the module's inputs sit on other pins,
// or the module has no coil supply. This sketch covers the whole board so the
// answer is "this GPIO" or "no GPIO", and the LCD + serial name each pin while
// it is driven. Runs once at boot (K asked for the test), then parks all OFF.

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// Every output-capable GPIO on an ESP32 devkit, minus the LCD's I2C pins.
// GPIO 34-39 are input-only; 0/2 are strapping pins and stay out.
const uint8_t PINS[] = {26, 27, 14, 12, 13, 15, 33, 25, 32, 4, 16, 17,
                        18, 19, 23, 5};
const uint8_t COUNT = sizeof(PINS) / sizeof(PINS[0]);
const uint16_t ON_MS = 6000;
const uint16_t GAP_MS = 2000;

LiquidCrystal_I2C lcd(0x27, 16, 4);
bool lcdOk = false;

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
        digitalWrite(PINS[i], HIGH);   // HIGH = OFF for an active-LOW module
    }
}

void setup() {
    Serial.begin(115200);
    delay(200);
    allOff();
    Wire.begin(21, 22);
    Wire.beginTransmission(0x27);
    lcdOk = (Wire.endTransmission() == 0);
    if (lcdOk) { lcd.init(); lcd.backlight(); lcd.clear(); }
    Serial.printf("RELAY-FIND start: %u pins, %u ms each, HIGH=OFF, lcd=%d\n",
                  COUNT, ON_MS, lcdOk ? 1 : 0);
    delay(2000);

    char line[24];
    for (uint8_t i = 0; i < COUNT; i++) {
        snprintf(line, sizeof(line), "GPIO%u ON  %u/%u", PINS[i], i + 1, COUNT);
        Serial.println(line);
        show(0, "RELAY FIND");
        show(1, line);
        show(2, "watch module LED");
        digitalWrite(PINS[i], LOW);
        delay(ON_MS);
        digitalWrite(PINS[i], HIGH);
        snprintf(line, sizeof(line), "GPIO%u OFF", PINS[i]);
        Serial.println(line);
        show(1, line);
        delay(GAP_MS);
    }
    // One all-LOW moment: on an active-LOW module this is "all ON", on an
    // active-HIGH module it is "all OFF". It tells which logic the module uses
    // even if no single pin ever matched.
    Serial.println("ALL LOW 5s (active-LOW module = all relays ON)");
    show(0, "ALL LOW 5s");
    show(1, "relays ON if LOW-ON");
    for (uint8_t i = 0; i < COUNT; i++) digitalWrite(PINS[i], LOW);
    delay(5000);
    allOff();
    Serial.println("RELAY-FIND done - all pins HIGH (OFF)");
    show(0, "FIND DONE");
    show(1, "all pins OFF");
    show(2, "");
    show(3, "");
}

void loop() {
    static uint32_t beat = 0;
    if (millis() - beat > 5000) {
        beat = millis();
        Serial.println("idle - all pins OFF");
    }
    delay(20);
}
