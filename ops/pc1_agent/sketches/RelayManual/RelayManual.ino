// RelayManual - K drives the relay test from the board's own buttons, at K's
// own pace. This is the tool for "the silkscreen says RELAY3 but the physical
// channel is unknown": step through the six header pins, toggle each one, and
// watch the wired load and the module's own LEDs.
//
//   KEY1 (GPIO36) : next channel   (33, 25, 26, 27, 14, 12 = the J31/J40 order)
//   KEY2 (GPIO39) : toggle this channel ON / OFF
//   KEY3 (GPIO34) : all channels OFF
//   KEY4 (GPIO35) : flip which level means ON (HIGH-ON <-> LOW-ON)
//
// Starts on channel 3, because the wire on K's board is printed RELAY3.
// Nothing is switched until K presses a key, so the board is silent at boot.

#include <Wire.h>
#include <LiquidCrystal_I2C.h>

// J31 / J40 order from the board manual: ch1=33 ch2=25 ch3=26 ch4=27 ch5=14 ch6=12
const uint8_t CH_PIN[] = {33, 25, 26, 27, 14, 12};
const uint8_t CH_COUNT = sizeof(CH_PIN) / sizeof(CH_PIN[0]);

const uint8_t KEY_NEXT = 36;
const uint8_t KEY_TOGGLE = 39;
const uint8_t KEY_ALLOFF = 34;
const uint8_t KEY_INVERT = 35;

LiquidCrystal_I2C lcd(0x27, 16, 4);
bool lcdOk = false;
uint8_t ch = 2;            // channel 3 (0-based)
bool onLevelHigh = true;   // which level means ON
bool on[CH_COUNT] = {false, false, false, false, false, false};

void show(uint8_t row, const char *text) {
    if (!lcdOk) return;
    char buf[17];
    snprintf(buf, sizeof(buf), "%-16s", text);
    lcd.setCursor(0, row);
    lcd.print(buf);
}

uint8_t levelFor(bool want) { return (want == onLevelHigh) ? HIGH : LOW; }

void apply(uint8_t i) {
    pinMode(CH_PIN[i], OUTPUT);
    digitalWrite(CH_PIN[i], levelFor(on[i]));
}

void paint() {
    char line[24];
    snprintf(line, sizeof(line), "RELAY %u  GPIO%u", ch + 1, CH_PIN[ch]);
    show(0, line);
    snprintf(line, sizeof(line), "%s   ON=%s", on[ch] ? "ON **" : "off  ",
             onLevelHigh ? "HIGH" : "LOW");
    show(1, line);
    show(2, "K1 next K2 toggle");
    show(3, "K3 all off K4 flip");
    Serial.printf("CH%u GPIO%u %s  (ON=%s)\n", ch + 1, CH_PIN[ch],
                  on[ch] ? "ON" : "off", onLevelHigh ? "HIGH" : "LOW");
}

bool pressed(uint8_t pin, bool &lastState) {
    bool now = (digitalRead(pin) == LOW);
    bool edge = (now && !lastState);
    lastState = now;
    return edge;
}

void setup() {
    Serial.begin(115200);
    delay(200);
    for (uint8_t i = 0; i < CH_COUNT; i++) {
        pinMode(CH_PIN[i], OUTPUT);
        digitalWrite(CH_PIN[i], onLevelHigh ? LOW : HIGH);   // OFF
    }
    for (uint8_t k : {KEY_NEXT, KEY_TOGGLE, KEY_ALLOFF, KEY_INVERT}) pinMode(k, INPUT);
    Wire.begin(21, 22);
    Wire.beginTransmission(0x27);
    lcdOk = (Wire.endTransmission() == 0);
    if (lcdOk) { lcd.init(); lcd.backlight(); lcd.clear(); }
    Serial.printf("RELAY-MANUAL ready: 6 channels, all OFF, lcd=%d\n", lcdOk ? 1 : 0);
    paint();
}

void loop() {
    static bool n1 = false, n2 = false, n3 = false, n4 = false;
    if (pressed(KEY_NEXT, n1)) {
        ch = (ch + 1) % CH_COUNT;
        paint();
    }
    if (pressed(KEY_TOGGLE, n2)) {
        on[ch] = !on[ch];
        apply(ch);
        paint();
    }
    if (pressed(KEY_ALLOFF, n3)) {
        for (uint8_t i = 0; i < CH_COUNT; i++) { on[i] = false; apply(i); }
        Serial.println("ALL OFF");
        paint();
    }
    if (pressed(KEY_INVERT, n4)) {
        onLevelHigh = !onLevelHigh;
        Serial.printf("ON level is now %s\n", onLevelHigh ? "HIGH" : "LOW");
        for (uint8_t i = 0; i < CH_COUNT; i++) apply(i);
        paint();
    }
    delay(30);
}
