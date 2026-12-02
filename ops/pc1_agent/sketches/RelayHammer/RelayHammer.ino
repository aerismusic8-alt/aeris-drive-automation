// RelayHammer - try to free a stuck relay armature on channel 3 (GPIO26).
//
// Channel 1 (GPIO33) is hammered first as a control: K should hear it, which
// proves the burst pattern itself reaches a relay. Then channel 3 gets the same
// treatment followed by a 3 s hold. If a relay that never moved before starts
// clicking, the armature was stuck; if it stays silent with its LED lit, the
// coil is open and the channel is dead.
//
// The module on this board is ACTIVE HIGH: HIGH = ON, LOW = OFF.

const uint8_t CONTROL_PIN = 33;   // channel 1, known good
const uint8_t TARGET_PIN = 26;    // channel 3, the one K wired
const uint8_t BURSTS = 20;

void setup() {
    Serial.begin(115200);
    delay(6000);   // let the serial reader attach before anything moves
    pinMode(CONTROL_PIN, OUTPUT);
    pinMode(TARGET_PIN, OUTPUT);
    digitalWrite(CONTROL_PIN, LOW);
    digitalWrite(TARGET_PIN, LOW);

    Serial.println("HAMMER start (control = GPIO33, target = GPIO26)");

    Serial.println("control GPIO33: 5 bursts");
    for (uint8_t i = 0; i < 5; i++) {
        digitalWrite(CONTROL_PIN, HIGH);
        delay(80);
        digitalWrite(CONTROL_PIN, LOW);
        delay(120);
    }

    Serial.println("target GPIO26: 20 bursts");
    for (uint8_t i = 0; i < BURSTS; i++) {
        digitalWrite(TARGET_PIN, HIGH);
        delay(40);
        digitalWrite(TARGET_PIN, LOW);
        delay(40);
    }

    Serial.println("target GPIO26: hold ON 3s");
    digitalWrite(TARGET_PIN, HIGH);
    delay(3000);
    digitalWrite(TARGET_PIN, LOW);

    Serial.println("HAMMER done - both pins LOW (OFF)");
}

void loop() {
    delay(1000);
}
