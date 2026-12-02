#ifndef KEYS_H
#define KEYS_H

#include <Arduino.h>
#include "config.h"

enum KeyEvent { KEY_NONE, KEYEV_NEXT, KEYEV_TOGGLE, KEYEV_ALLOFF, KEYEV_FLIP };

void keysBegin();
KeyEvent keysPoll();

#endif
