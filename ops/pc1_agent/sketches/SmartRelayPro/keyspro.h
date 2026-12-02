#ifndef KEYSPRO_H
#define KEYSPRO_H

#include <Arduino.h>

// Key indices, left to right on the board.
enum { KEY_1 = 0, KEY_2 = 1, KEY_3 = 2, KEY_4 = 3, KEY_TOTAL = 4 };

// A key event fires once per press. A long press is reported at the threshold
// so the caller can give it a second meaning (KEY_4 held = all off).
struct KeyPress {
    uint8_t key;
    bool longPress;
};

void keysProBegin();
bool keysProPoll(KeyPress &press);
// Held-repeat for the two adjust keys: 1 for KEY_1, 2 for KEY_2, 0 for none.
uint8_t keysProRepeat();
bool keysProDown(uint8_t key);

#endif
