#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>

// Zone 1 Direct Wi-Fi Plant Edge Node (No Zigbee required)
// Connects Capacitive Soil Moisture v1.2 + Photodiode directly to ESP32 ADC1 (0-3.3V)
#define SOIL_PIN   35    // ADC1_CH7 (no 47k/30k divider needed on 3.3V ESP32!)
#define LIGHT_PIN  34    // ADC1_CH6 (photodiode + 33k load + 0.1uF ceramic cap)

const char* WIFI_SSID     = "";
const char* WIFI_PASSWORD = "";
const char* INGEST_URL = "http://10.111.51.167:8080/api/ingest";

// Calibrate these 2 values on your 3.3V ESP32 ADC (0..4095)
const int DRY_RAW   = 3200;
const int WET_RAW   = 1500;
const int DARK_RAW  = 150;
const int SUN_RAW   = 3600;

unsigned long lastPostMs = 0;
const unsigned long POST_INTERVAL_MS = 3000;

int readAvg(uint8_t pin, uint8_t samples = 16) {
  long sum = 0;
  for (uint8_t i = 0; i < samples; i++) {
    sum += analogRead(pin);
    delay(2);
  }
  return (int)(sum / samples);
}

void setup() {
  Serial.begin(115200);
  analogSetPinAttenuation(SOIL_PIN, ADC_11db);
  analogSetPinAttenuation(LIGHT_PIN, ADC_11db);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Zone1 Direct ESP32 connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.println("\nConnected! IP=" + WiFi.localIP().toString());
}

void loop() {
  if (millis() - lastPostMs < POST_INTERVAL_MS) return;
  lastPostMs = millis();

  if (WiFi.status() != WL_CONNECTED) {
    WiFi.reconnect();
    return;
  }

  int rawSoil  = readAvg(SOIL_PIN);
  int rawLight = readAvg(LIGHT_PIN);

  const char* statusStr = "OK";
  float moisturePct = constrain((float)(DRY_RAW - rawSoil) / (DRY_RAW - WET_RAW) * 100.0f, 0.0f, 100.0f);
  if (rawSoil < 200) {
    statusStr = "FAULT_SHORT_GND";
  } else if (rawSoil > 4000) {
    statusStr = "FAULT_RAIL_CLIP";
  }

  float lightPct = constrain((float)(rawLight - DARK_RAW) / (SUN_RAW - DARK_RAW) * 100.0f, 0.0f, 100.0f);

  JsonDocument doc;
  doc["zone"] = 1;
  doc["sensorStatus"] = statusStr;
  if (strcmp(statusStr, "OK") == 0) {
    doc["moisturePct"] = roundf(moisturePct * 10.0f) / 10.0f;
  }
  doc["lightPct"] = roundf(lightPct * 10.0f) / 10.0f;

  String body;
  serializeJson(doc, body);

  HTTPClient http;
  http.begin(INGEST_URL);
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  http.end();

  Serial.printf("POST %s -> HTTP %d | %s\n", INGEST_URL, code, body.c_str());
}
