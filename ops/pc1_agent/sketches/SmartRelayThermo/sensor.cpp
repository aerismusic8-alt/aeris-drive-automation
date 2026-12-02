#include <OneWire.h>
#include <DallasTemperature.h>
#include <DHT.h>
#include "sensor.h"

static OneWire oneWire(SENSOR_DS_PIN);
static DallasTemperature ds(&oneWire);
static DHT dht(SENSOR_DHT_PIN, DHT22);
static SensorKind kind = SENSOR_NONE;

void sensorBegin() {
    ds.begin();
    if (ds.getDeviceCount() > 0) {
        kind = SENSOR_DS18B20;
        return;
    }
    dht.begin();
    // A DHT answers with a plausible value; a missing one returns NaN.
    float t = dht.readTemperature();
    if (!isnan(t) && t > -40.0f && t < 80.0f) {
        kind = SENSOR_DHT22;
    }
}

SensorKind sensorKind() { return kind; }

const char *sensorName() {
    switch (kind) {
        case SENSOR_DS18B20: return "DS18B20";
        case SENSOR_DHT22: return "DHT22";
        case SENSOR_DHT11: return "DHT11";
        default: return "none";
    }
}

bool sensorRead(float &celsius, float &humidity) {
    humidity = NAN;
    if (kind == SENSOR_DS18B20) {
        ds.requestTemperatures();
        celsius = ds.getTempCByIndex(0);
        return !(celsius == DEVICE_DISCONNECTED_C);
    }
    if (kind == SENSOR_DHT22 || kind == SENSOR_DHT11) {
        celsius = dht.readTemperature();
        humidity = dht.readHumidity();
        return !isnan(celsius);
    }
    celsius = NAN;
    return false;
}
