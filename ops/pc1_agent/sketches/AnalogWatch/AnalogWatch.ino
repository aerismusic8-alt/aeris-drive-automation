// AnalogWatch - is the sensor analog?
//
// Every digital protocol failed on every exposed pin: no 1-Wire device, no DHT22
// answer, no I2C device besides the LCD. An LM35 or NTC module is the remaining
// possibility, so this build prints the analog pins once a second and nothing
// else. Warm the sensor with a finger and the pin it sits on will move.
//
// Relays are parked LOW (OFF for this active-HIGH module); this build only reads.

const uint8_t PINS[] = {13, 4, 12, 32, 33, 14, 15, 25, 26, 27, 34, 35};
const uint8_t PIN_COUNT = sizeof(PINS) / sizeof(PINS[0]);

const uint8_t RELAY_PINS[] = {33, 25, 26, 27, 14, 12};
const uint8_t RELAY_COUNT = sizeof(RELAY_PINS) / sizeof(RELAY_PINS[0]);

void setup() {
    Serial.begin(115200);
    delay(3000);
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        pinMode(RELAY_PINS[i], OUTPUT);
        digitalWrite(RELAY_PINS[i], LOW);
    }
    Serial.println("ANALOG-WATCH start (mV, once a second)");
}

void loop() {
    Serial.print("A");
    for (uint8_t i = 0; i < PIN_COUNT; i++) {
        Serial.print(" ");
        Serial.print(PINS[i]);
        Serial.print("=");
        Serial.print(analogReadMilliVolts(PINS[i]));
    }
    Serial.println();
    delay(1000);
}
