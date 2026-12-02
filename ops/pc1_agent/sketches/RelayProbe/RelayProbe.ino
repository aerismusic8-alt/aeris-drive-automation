// RelayProbe - read back what the relay header looks like electrically.
//
// No relay is switched here. Each candidate pin is released (INPUT, no
// pull-up) for 60 ms and sampled, then sampled again with the ESP32's weak
// pull-up on. A relay module's opto input pulls its IN line to the module's
// VCC through an LED+resistor, so a pin that is really wired to a powered
// module reads HIGH even when released; a pin wired to a grounded input, or
// left open, reads LOW. That separates "module is not powered / not there"
// from "module is there but the pin list is wrong".

const uint8_t PINS[] = {26, 27, 14, 12, 13, 15, 33, 25, 32, 4, 16, 17,
                        18, 19, 23, 5};
const uint8_t COUNT = sizeof(PINS) / sizeof(PINS[0]);

void setup() {
    Serial.begin(115200);
    delay(8000);   // let the serial reader attach before the table scrolls
    Serial.printf("RELAY-PROBE start: %u pins, no relay is switched\n", COUNT);
    Serial.println("pin  float  pullup");
    for (uint8_t i = 0; i < COUNT; i++) {
        pinMode(PINS[i], INPUT);
        delay(60);
        uint8_t flo = digitalRead(PINS[i]);
        pinMode(PINS[i], INPUT_PULLUP);
        delay(20);
        uint8_t pu = digitalRead(PINS[i]);
        pinMode(PINS[i], OUTPUT);
        digitalWrite(PINS[i], HIGH);   // park OFF (active LOW)
        Serial.printf("GPIO%-2u %s   %s\n", PINS[i], flo ? "HIGH" : "LOW ",
                      pu ? "HIGH" : "LOW");
        delay(40);
    }
    Serial.println("RELAY-PROBE done - all pins parked OUTPUT HIGH (OFF)");
}

void loop() {
    static uint32_t beat = 0;
    if (millis() - beat > 5000) {
        beat = millis();
        Serial.println("idle - probe finished, no relay switched");
    }
    delay(20);
}
