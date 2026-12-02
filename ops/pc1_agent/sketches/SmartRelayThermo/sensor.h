#ifndef SENSOR_H
#define SENSOR_H

#include <Arduino.h>

// The board carries dedicated sensor ports (from the Pad Expanded manual):
//   J18 / J17   DS18B20   VCC / GND / DATA = GPIO4  (R3 4.7k pull-up, DIP2 selects the port)
//   J22         DHT22     GND / DATA = GPIO12 / NC / VCC  (R5 4.7k pull-up)
// Both are probed at boot so either sensor works without a rebuild.
#define SENSOR_DS_PIN 4
#define SENSOR_DHT_PIN 12

enum SensorKind { SENSOR_NONE, SENSOR_DS18B20, SENSOR_DHT22, SENSOR_DHT11 };

void sensorBegin();
SensorKind sensorKind();
const char *sensorName();
bool sensorRead(float &celsius, float &humidity);

#endif
