// SmartRelayESP32_V3 - fixed build for the Pad Expanded board.
//
// What was broken in the original V3 sketch: the .ino never included its own
// headers, lcd.h declared lcdShowRelay(bool) while lcd.cpp defined
// lcdShowRelay(uint8_t, bool), relay.cpp drove GPIO13/15 which are not relay
// pins, and the WiFi block pulled the whole thing into a dependency the relay
// control never needed.
//
// Controls
//   KEY1 (GPIO36) next channel      KEY2 (GPIO39) on/off
//   KEY3 (GPIO34) all off           KEY4 (GPIO35) flip which level means ON
//   serial: 1..6 toggle that channel, N <ch> on, F <ch> off, A all off, S state
//
// Every action is echoed on the serial port and on the LCD.

#include "config.h"
#include "relay.h"
#include "keys.h"
#include "lcd.h"

uint8_t channel = 0;

void report(const char *why) {
    Serial.printf("%s -> CH%u GPIO%u %s (ON=%s)\n", why, channel + 1,
                  relayPin[channel], relayStatus(channel) ? "ON" : "off",
                  relayOnLevelHigh() ? "HIGH" : "LOW");
    lcdPaint(channel, relayStatus(channel), relayOnLevelHigh());
}

void serialCommands() {
    if (!Serial.available()) return;
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) return;
    char c = line.charAt(0);
    if (c >= '1' && c <= '6') {
        channel = c - '1';
        relayToggle(channel);
        report("serial toggle");
    } else if (c == 'N' || c == 'F') {
        int n = line.substring(1).toInt();
        if (n < 1 || n > RELAY_COUNT) { Serial.printf("ERR channel %d\n", n); return; }
        if (c == 'N') relayOn(n - 1); else relayOff(n - 1);
        Serial.printf("OK CH%d %s\n", n, c == 'N' ? "ON" : "off");
        report("serial");
    } else if (c == 'A') {
        relayAllOff();
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf("CH%u GPIO%u off  ", i + 1, relayPin[i]);
        Serial.println("(all off)");
        report("all off");
    } else if (c == 'S') {
        Serial.print("STATE");
        for (uint8_t i = 0; i < RELAY_COUNT; i++)
            Serial.printf(" CH%u/GPIO%u=%s", i + 1, relayPin[i],
                          relayStatus(i) ? "ON" : "off");
        Serial.printf("  ON=%s\n", relayOnLevelHigh() ? "HIGH" : "LOW");
    } else {
        Serial.printf("ERR unknown '%s'\n", line.c_str());
    }
}

void setup() {
    Serial.begin(115200);
    delay(300);
    relayBegin();
    keysBegin();
    lcdBegin();
    Serial.printf("SMART-RELAY-V3 ready: 6 channels off, lcd=%d, ON=HIGH\n",
                  lcdReady() ? 1 : 0);
    Serial.println("keys: K1 next K2 toggle K3 all-off K4 flip | serial: 1-6, N/F ch, A, S");
    report("boot");
}

void loop() {
    switch (keysPoll()) {
        case KEYEV_NEXT:
            channel = (channel + 1) % RELAY_COUNT;
            report("K1 next");
            break;
        case KEYEV_TOGGLE:
            relayToggle(channel);
            report("K2 toggle");
            break;
        case KEYEV_ALLOFF:
            relayAllOff();
            report("K3 all off");
            break;
        case KEYEV_FLIP:
            relayFlipLevel();
            report("K4 flip");
            break;
        default:
            break;
    }
    serialCommands();
    delay(10);
}
