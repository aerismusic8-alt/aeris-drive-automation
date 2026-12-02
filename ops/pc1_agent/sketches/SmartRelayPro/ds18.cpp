#include "ds18.h"

#include <DallasTemperature.h>
#include <OneWire.h>

static OneWire *wire = nullptr;
static DallasTemperature *probe = nullptr;

bool ds18Begin() {
    if (wire) return probe->getDeviceCount() > 0;
    wire = new OneWire(DS18_PIN);
    probe = new DallasTemperature(wire);
    probe->begin();
    return probe->getDeviceCount() > 0;
}

bool ds18Read(float &celsius) {
    if (!probe || probe->getDeviceCount() == 0) return false;
    probe->requestTemperatures();
    float c = probe->getTempCByIndex(0);
    if (c == DEVICE_DISCONNECTED_C || c < -55.0f || c > 125.0f) return false;
    celsius = c;
    return true;
}
