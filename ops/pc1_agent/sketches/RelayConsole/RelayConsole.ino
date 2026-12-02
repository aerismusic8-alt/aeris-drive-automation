// RelayConsole - live remote control for the board's relay pins.
//
// The module on K's board turned out to be ACTIVE HIGH: parking every pin HIGH
// (the "off" of an active-LOW module) left all six coils energised, which is
// the continuous hum K heard on 2026-12-02. So the quiet state here is LOW and
// ON is HIGH; RELAY_ON_LEVEL is the one place that is decided.
//
//   N <pin>      relay ON  (drive to RELAY_ON_LEVEL)
//   F <pin>      relay OFF (drive to !RELAY_ON_LEVEL)
//   P <pin> <ms> pulse ON for ms, then OFF
//   A            every pin to RELAY_OFF_LEVEL (quiet)
//   S            state of every relay-header pin
//
// Every command is echoed so the caller can prove the board acted.

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

#define RELAY_ON_LEVEL  HIGH
#define RELAY_OFF_LEVEL (RELAY_ON_LEVEL == HIGH ? LOW : HIGH)

const uint8_t PINS[] = {26, 27, 14, 12, 13, 15, 33, 25, 32, 4, 16, 17,
                        18, 19, 23, 5};
const uint8_t COUNT = sizeof(PINS) / sizeof(PINS[0]);

LiquidCrystal_I2C lcd(0x27, 16, 4);
bool lcdOk = false;

void show(uint8_t row, const char *text) {
    if (!lcdOk) return;
    char buf[17];
    snprintf(buf, sizeof(buf), "%-16s", text);
    lcd.setCursor(0, row);
    lcd.print(buf);
}

bool known(uint8_t pin) {
    for (uint8_t i = 0; i < COUNT; i++) if (PINS[i] == pin) return true;
    return false;
}

void allQuiet() {
    for (uint8_t i = 0; i < COUNT; i++) digitalWrite(PINS[i], RELAY_OFF_LEVEL);
}

void drive(uint8_t pin, bool on) {
    pinMode(pin, OUTPUT);
    digitalWrite(pin, on ? RELAY_ON_LEVEL : RELAY_OFF_LEVEL);
    Serial.printf("OK GPIO%u %s\n", pin, on ? "ON" : "OFF");
    char line[24];
    snprintf(line, sizeof(line), "GPIO%u %s", pin, on ? "ON" : "OFF");
    show(0, "RELAY CONSOLE");
    show(1, line);
    show(2, "A = all quiet");
}

void setup() {
    Serial.begin(115200);
    delay(300);
    for (uint8_t i = 0; i < COUNT; i++) {
        pinMode(PINS[i], OUTPUT);
        digitalWrite(PINS[i], RELAY_OFF_LEVEL);   // quiet first
    }
    Wire.begin(21, 22);
    Wire.beginTransmission(0x27);
    lcdOk = (Wire.endTransmission() == 0);
    if (lcdOk) { lcd.init(); lcd.backlight(); lcd.clear(); }
    Serial.printf("RELAY-CONSOLE ready: %u pins quiet (active %s), lcd=%d\n",
                  COUNT, RELAY_ON_LEVEL == HIGH ? "HIGH" : "LOW", lcdOk ? 1 : 0);
    Serial.println("commands: N <pin> | F <pin> | P <pin> <ms> | A | S");
    show(0, "RELAY CONSOLE");
    show(1, "all relays OFF");
    show(2, "active HIGH");
}

void loop() {
    if (!Serial.available()) { delay(20); return; }
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    char cmd = line.charAt(0);
    int arg = 0, ms = 0;
    if (cmd == 'N' || cmd == 'F' || cmd == 'P') {
        int sp = line.indexOf(' ');
        arg = line.substring(sp + 1).toInt();
        if (cmd == 'P') {
            int sp2 = line.indexOf(' ', sp + 1);
            ms = line.substring(sp2 + 1).toInt();
        }
        if (!known((uint8_t)arg)) {
            Serial.printf("ERR GPIO%d is not a relay-header pin\n", arg);
            return;
        }
        if (cmd == 'P') {
            drive((uint8_t)arg, true);
            delay(ms > 0 ? ms : 1000);
            drive((uint8_t)arg, false);
        } else {
            drive((uint8_t)arg, cmd == 'N');
        }
        return;
    }
    if (cmd == 'A') {
        allQuiet();
        Serial.println("OK all pins quiet (relays OFF)");
        show(1, "all relays OFF");
        return;
    }
    if (cmd == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < COUNT; i++) {
            Serial.printf(" GPIO%u=%s", PINS[i], digitalRead(PINS[i]) == RELAY_ON_LEVEL ? "ON" : "off");
        }
        Serial.println();
        return;
    }
    Serial.printf("ERR unknown command '%s'\n", line.c_str());
}
