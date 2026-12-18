#include "Secrets.h"
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <WiFi.h>
#include <PicoMQTT.h>
#include <esp_task_wdt.h>

const char* AP_SSID = "LeafGuard_Hub";
const char* AP_PASS = "configure-me";
PicoMQTT::Server localMqtt;
bool localPublishInternal = false;

#define XBEE_RX_PIN 18
#define XBEE_TX_PIN 17
#define LED_PIN     2
#define BUZZER_PIN  4

#define AWS_IOT_TOPIC_Z1      "home/zone1/telemetry"
#define AWS_IOT_TOPIC_BUZZER  "home/zone1/buzzer"
#define AWS_IOT_TOPIC_Z2      "home/zone2/telemetry"
#define AWS_IOT_TOPIC_CMD     "home/zone2/command"
#define AWS_IOT_TOPIC_SUB_ALT "esp32/sub"
#define AWS_IOT_SHADOW_UPDATE "$aws/things/" THINGNAME "/shadow/update"
#define AWS_IOT_SHADOW_DELTA  "$aws/things/" THINGNAME "/shadow/update/delta"

#define WDT_TIMEOUT_MS         15000
#define WIFI_CONNECT_WINDOW_MS 15000
#define RING_CAP               50
#define Z1_TIMEOUT_MS          30000
#define DEADBAND_HEARTBEAT_MS  60000UL
#define DIAG_INTERVAL_MS       300000UL
#define BUZZER_INTERVAL_MS     60000UL
#define BUZZER_PULSE_MS        500UL

WiFiClientSecure net = WiFiClientSecure();
PubSubClient client(net);

// Learned 64-bit IEEE addresses of Zone 1 & Zone 2 nodes
uint8_t zone1Addr64[8] = {0x00, 0x13, 0xA2, 0x00, 0x42, 0x20, 0x40, 0xA0};
uint8_t zone2Addr64[8] = {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xFF, 0xFF};
unsigned long lastBuzzerBeepMs = 0;
unsigned long buzzerOffAtMs = 0;
bool buzzerBeeping = false;
bool wifiWasConnected = false;
bool wifiBegun = false;
bool awsConfigured = false;

void triggerBuzzer(unsigned long durationMs, const char* reason) {
  digitalWrite(BUZZER_PIN, HIGH);
  buzzerBeeping = true;
  buzzerOffAtMs = millis() + durationMs;
  Serial.printf("BUZZER (%lums): %s\n", durationMs, reason);
}

// Non-blocking network state machine with exponential backoff (5s -> 10s -> 20s -> 60s)
enum NetState { NET_WIFI_START, NET_WIFI_WAIT, NET_AWS_CONNECT, NET_ONLINE, NET_BACKOFF };
NetState netState = NET_WIFI_START;
unsigned long netStateMs = 0;
unsigned long backoffMs = 5000;
const unsigned long BACKOFF_MAX_MS = 60000;

// 50-entry RAM ring buffer for offline telemetry resilience
struct QueuedMsg {
  char topic[64];
  char payload[256];
};
QueuedMsg ringQueue[RING_CAP];
uint8_t ringHead = 0;
uint8_t ringTail = 0;
uint8_t ringCount = 0;

// Hardened XBee frame parser state (supports AP=1 and AP=2 escaped frames)
uint8_t frameBuf[256];
uint16_t frameLen = 0;
uint16_t framePos = 0;
uint8_t parseState = 0; // 0=wait 0x7E, 1=lenMSB, 2=lenLSB, 3=payload, 4=checksum
bool escapeNext = false;

// Diagnostics & 5-sample median filter for Zone 1 AD0
unsigned long z1RxCount = 0;
unsigned long z2RxCount = 0;
unsigned long xbeeChecksumErrors = 0;
unsigned long xbeeDroppedFrames = 0;
unsigned long lastZ1RxMs = 0;
bool z1TimeoutWarned = false;
unsigned long lastDiagMs = 0;
unsigned long diagSeq = 0;

// Edge deadband state (>= 1% moisture, >= 0.3 C temp, state change, or 60s heartbeat)
int lastPubMoisture = -999;
String lastPubStatus = "";
unsigned long lastPubZ1Ms = 0;
float lastPubTempC = -999.0f;
int lastPubOcc = -1;
int lastPubFan = -1;
int lastPubHeat = -1;
String lastPubZ2Status = "";
unsigned long lastPubZ2Ms = 0;

uint16_t ad0MedBuf[5] = {0, 0, 0, 0, 0};
uint8_t ad0MedCount = 0;
uint8_t ad0MedIdx = 0;

uint16_t median5(uint16_t sample) {
  ad0MedBuf[ad0MedIdx] = sample;
  ad0MedIdx = (ad0MedIdx + 1) % 5;
  if (ad0MedCount < 5) ad0MedCount++;

  uint16_t tmp[5];
  for (uint8_t i = 0; i < ad0MedCount; i++) tmp[i] = ad0MedBuf[i];
  for (uint8_t i = 1; i < ad0MedCount; i++) {
    uint16_t key = tmp[i];
    int8_t j = (int8_t)i - 1;
    while (j >= 0 && tmp[j] > key) {
      tmp[j + 1] = tmp[j];
      j--;
    }
    tmp[j + 1] = key;
  }
  return tmp[ad0MedCount / 2];
}

void enqueueTelemetry(const char* topic, const char* payload) {
  if (ringCount == RING_CAP) {
    // Overwrite oldest entry when ring is full
    ringHead = (ringHead + 1) % RING_CAP;
    ringCount--;
  }
  strncpy(ringQueue[ringTail].topic, topic, sizeof(ringQueue[ringTail].topic) - 1);
  ringQueue[ringTail].topic[sizeof(ringQueue[ringTail].topic) - 1] = '\0';
  strncpy(ringQueue[ringTail].payload, payload, sizeof(ringQueue[ringTail].payload) - 1);
  ringQueue[ringTail].payload[sizeof(ringQueue[ringTail].payload) - 1] = '\0';
  ringTail = (ringTail + 1) % RING_CAP;
  ringCount++;
}

void publishOrQueue(const char* topic, const char* payload) {
  localPublishInternal = true;
  localMqtt.publish(topic, payload);
  localPublishInternal = false;
  if (netState == NET_ONLINE && client.connected()) {
    if (client.publish(topic, payload)) return;
  }
  enqueueTelemetry(topic, payload);
}

void flushQueuedTelemetry(uint8_t maxPerLoop) {
  uint8_t sent = 0;
  while (ringCount > 0 && sent < maxPerLoop && client.connected()) {
    if (!client.publish(ringQueue[ringHead].topic, ringQueue[ringHead].payload)) {
      break;
    }
    ringHead = (ringHead + 1) % RING_CAP;
    ringCount--;
    sent++;
  }
}

void sendXbeeTxRequest(const uint8_t* dest64, const String& payload) {
  uint16_t payloadLen = payload.length();
  uint16_t apiLen = 14 + payloadLen;

  uint8_t header[17];
  header[0] = 0x7E;
  header[1] = (apiLen >> 8) & 0xFF;
  header[2] = apiLen & 0xFF;
  header[3] = 0x10;
  header[4] = 0x01;
  for (int i = 0; i < 8; i++) header[5 + i] = dest64[i];
  header[13] = 0xFF;
  header[14] = 0xFE;
  header[15] = 0x00;
  header[16] = 0x00;

  uint8_t sum = 0;
  for (int i = 3; i < 17; i++) sum += header[i];
  for (uint16_t i = 0; i < payloadLen; i++) sum += (uint8_t)payload[i];
  uint8_t checksum = 0xFF - sum;

  Serial1.write(header, 17);
  Serial1.print(payload);
  Serial1.write(checksum);

  Serial.println("XBEE 0x10 TX -> " + payload);
}

void sendXbeeRemoteAtP0(const uint8_t* dest64, uint8_t dioVal) {
  // XBee API 0x17 Remote AT Command: set P0 (DIO10, Pin 6) to 0x05 (HIGH) or 0x04 (LOW)
  uint8_t frame[20];
  frame[0] = 0x7E;
  frame[1] = 0x00;
  frame[2] = 0x10; // 16 bytes
  frame[3] = 0x17;
  frame[4] = 0x00; // no ACK frame needed
  for (int i = 0; i < 8; i++) frame[5 + i] = dest64[i];
  frame[13] = 0xFF;
  frame[14] = 0xFE;
  frame[15] = 0x02; // Apply changes immediately
  frame[16] = 'P';
  frame[17] = '0';
  frame[18] = dioVal;

  uint8_t sum = 0;
  for (int i = 3; i < 19; i++) sum += frame[i];
  frame[19] = 0xFF - sum;
  Serial1.write(frame, 20);
}

void handleBuzzerPayload(const char* rawPayload, unsigned int length) {
  String s;
  s.reserve(length + 1);
  for (unsigned int i = 0; i < length; i++) s += (char)rawPayload[i];
  s.trim();
  String low = s;
  low.toLowerCase();

  if (low == "on" || low == "1" || low == "true") {
    triggerBuzzer(1000UL, "MQTT ON");
    return;
  }
  if (low == "off" || low == "0" || low == "false") {
    digitalWrite(BUZZER_PIN, LOW);
    buzzerBeeping = false;
    Serial.println("BUZZER: MQTT OFF");
    return;
  }

  JsonDocument doc;
  if (!deserializeJson(doc, s)) {
    unsigned long ms = doc["ms"] | 1000UL;
    if (!doc["buzzer"].isNull()) {
      if (doc["buzzer"].as<bool>()) {
        triggerBuzzer(ms, "MQTT JSON");
      } else {
        digitalWrite(BUZZER_PIN, LOW);
        buzzerBeeping = false;
        Serial.println("BUZZER: MQTT JSON OFF");
      }
    } else if (!doc["ms"].isNull()) {
      triggerBuzzer(ms, "MQTT ms");
    }
  }
}

void messageHandler(char* topic, byte* payload, unsigned int length) {
  Serial.print("incoming: ");
  Serial.println(topic);

  if (strcmp(topic, AWS_IOT_TOPIC_BUZZER) == 0) {
    handleBuzzerPayload((const char*)payload, length);
    return;
  }

  JsonDocument doc;
  DeserializationError error = deserializeJson(doc, payload, length);
  if (error) {
    Serial.print("JSON parse failed: ");
    Serial.println(error.c_str());
    return;
  }

  if (strcmp(topic, AWS_IOT_SHADOW_DELTA) == 0 && doc["state"].is<JsonObject>()) {
    String deltaCmd;
    serializeJson(doc["state"], deltaCmd);
    localPublishInternal = true;
    localMqtt.publish(AWS_IOT_TOPIC_CMD, deltaCmd.c_str());
    localPublishInternal = false;
    deltaCmd += "\n";
    sendXbeeTxRequest(zone2Addr64, deltaCmd);
    return;
  }

  if (!doc["buzzer"].isNull()) {
    handleBuzzerPayload((const char*)payload, length);
  }

  String cmdStr;
  serializeJson(doc, cmdStr);
  localPublishInternal = true;
  localMqtt.publish(AWS_IOT_TOPIC_CMD, cmdStr.c_str());
  localPublishInternal = false;
  cmdStr += "\n";
  sendXbeeTxRequest(zone2Addr64, cmdStr);
}

void ensureAwsConfigured() {
  if (awsConfigured) return;
  net.setCACert(AWS_CERT_CA);
  net.setCertificate(AWS_CERT_CRT);
  net.setPrivateKey(AWS_CERT_PRIVATE);
  client.setServer(AWS_IOT_ENDPOINT, 8883);
  client.setBufferSize(1024);
  client.setCallback(messageHandler);
  awsConfigured = true;
}

void stepNetworkStateMachine() {
  unsigned long now = millis();

  switch (netState) {
    case NET_WIFI_START:
      if (!wifiBegun) {
        WiFi.setAutoReconnect(true);
        WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
        wifiBegun = true;
        Serial.println("Wi-Fi connecting (non-blocking)...");
      } else {
        wl_status_t st = WiFi.status();
        if (st == WL_DISCONNECTED || st == WL_CONNECT_FAILED || st == WL_NO_SSID_AVAIL) {
          WiFi.reconnect();
          Serial.println("Wi-Fi reconnecting (non-blocking)...");
        }
      }
      netState = NET_WIFI_WAIT;
      netStateMs = now;
      break;

    case NET_WIFI_WAIT:
      if (WiFi.status() == WL_CONNECTED) {
        Serial.println("Wi-Fi Connected! IP=" + WiFi.localIP().toString());
        if (!wifiWasConnected) {
          wifiWasConnected = true;
          triggerBuzzer(100UL, "Wi-Fi connected (0.1s)");
        }
        ensureAwsConfigured();
        netState = NET_AWS_CONNECT;
        netStateMs = now;
      } else if (now - netStateMs >= WIFI_CONNECT_WINDOW_MS) {
        Serial.printf("Wi-Fi unavailable; backoff %lu ms (local edge mode active, queued=%u)\n", backoffMs, ringCount);
        netState = NET_BACKOFF;
        netStateMs = now;
      }
      break;

    case NET_AWS_CONNECT:
      if (WiFi.status() != WL_CONNECTED) {
        if (wifiWasConnected) {
          wifiWasConnected = false;
          triggerBuzzer(3000UL, "Wi-Fi disconnected (3s)");
        }
        netState = NET_WIFI_START;
        break;
      }
      ensureAwsConfigured();
      Serial.print("Connecting to AWS IoT... ");
      if (client.connect(THINGNAME)) {
        client.subscribe(AWS_IOT_TOPIC_BUZZER);
        client.subscribe(AWS_IOT_TOPIC_CMD);
        client.subscribe(AWS_IOT_SHADOW_DELTA);
        backoffMs = 5000;
        netState = NET_ONLINE;
        Serial.println("AWS IoT Connected!");
        triggerBuzzer(100UL, "AWS IoT connected (0.1s)");
      } else {
        Serial.printf("AWS failed rc=%d; backoff %lu ms\n", client.state(), backoffMs);
        netState = NET_BACKOFF;
        netStateMs = now;
      }
      break;

    case NET_ONLINE:
      if (WiFi.status() != WL_CONNECTED) {
        Serial.println("Wi-Fi dropped -> entering backoff");
        if (wifiWasConnected) {
          wifiWasConnected = false;
          triggerBuzzer(3000UL, "Wi-Fi disconnected (3s)");
        }
        netState = NET_BACKOFF;
        netStateMs = now;
      } else if (!client.connected()) {
        Serial.println("AWS MQTT dropped -> entering backoff");
        triggerBuzzer(1000UL, "AWS IoT disconnected (1s)");
        netState = NET_BACKOFF;
        netStateMs = now;
      } else {
        client.loop();
        flushQueuedTelemetry(2);
      }
      break;

    case NET_BACKOFF:
      if (WiFi.status() == WL_CONNECTED) {
        Serial.println("Wi-Fi Connected! IP=" + WiFi.localIP().toString());
        if (!wifiWasConnected) {
          wifiWasConnected = true;
          triggerBuzzer(100UL, "Wi-Fi connected (0.1s)");
        }
        ensureAwsConfigured();
        netState = NET_AWS_CONNECT;
        netStateMs = now;
      } else if (now - netStateMs >= backoffMs) {
        backoffMs = min(backoffMs * 2, BACKOFF_MAX_MS);
        netState = NET_WIFI_START;
        netStateMs = now;
      }
      break;
  }
}

void handleXbee0x90Frame(const uint8_t* data, uint16_t len) {
  if (len < 12 || data[0] != 0x90) return;

  String rfPayload = "";
  for (uint16_t i = 12; i < len; i++) {
    char c = (char)data[i];
    if (c != '\r' && c != '\n') rfPayload += c;
  }
  rfPayload.trim();
  if (rfPayload.length() == 0) return;

  JsonDocument doc;
  DeserializationError error = deserializeJson(doc, rfPayload);
  if (error) {
    xbeeDroppedFrames++;
    Serial.println("Invalid RF JSON: " + rfPayload);
    return;
  }

  int zone = doc["z"] | 0;
  doc["hub_ms"] = millis();

  if (zone == 1) {
    z1RxCount++;
    lastZ1RxMs = millis();
    z1TimeoutWarned = false;
    doc["rx_cnt"] = z1RxCount;
  } else if (zone == 2) {
    z2RxCount++;
    doc["rx_cnt"] = z2RxCount;
    if (doc["source"].isNull()) doc["source"] = "esp32_zone2";
    for (int i = 0; i < 8; i++) zone2Addr64[i] = data[1 + i];
  }

  char jsonBuffer[256];
  serializeJson(doc, jsonBuffer);
  Serial.println("RX 0x90 -> " + String(jsonBuffer));

  unsigned long now = millis();
  if (zone == 2) {
    float tempC = doc["t"] | 0.0f;
    bool tempChanged = (lastPubZ2Ms == 0) || (fabsf(tempC - lastPubTempC) >= 0.3f);
    bool heartbeat = (now - lastPubZ2Ms) >= DEADBAND_HEARTBEAT_MS;
    if (tempChanged || heartbeat) {
      publishOrQueue(AWS_IOT_TOPIC_Z2, jsonBuffer);
      JsonDocument shadowDoc;
      JsonObject rep = shadowDoc["state"]["reported"].to<JsonObject>();
      rep["room_temp_c"] = tempC;
      rep["occupied"] = doc["occ"] | true;
      rep["fan_pwm"] = doc["fan"] | 0;
      rep["heater_on"] = doc["heat"] | false;
      char shBuf[256];
      serializeJson(shadowDoc, shBuf);
      publishOrQueue(AWS_IOT_SHADOW_UPDATE, shBuf);
      lastPubTempC = tempC;
      lastPubZ2Ms = now;
    }
  } else {
    publishOrQueue(AWS_IOT_TOPIC_Z1, jsonBuffer);
  }
}

void handleXbee0x92Frame(const uint8_t* data, uint16_t len) {
  if (len < 18 || data[0] != 0x92) return;

  uint16_t digitalMask = ((uint16_t)data[13] << 8) | data[14];
  uint8_t analogMask = data[15];
  uint16_t offset = 16 + (digitalMask ? 2 : 0);

  if (!(analogMask & 0x01) || offset + 1 >= len) return;

  uint16_t raw10 = ((uint16_t)data[offset] << 8) | data[offset + 1];
  float volts = raw10 * 1.2f / 1023.0f;

  // Sensor fault detection bands from EM357 datasheet & empirical tests
  const char* sensorStatus = "OK";
  int moisturePct = -1;
  uint16_t filteredRaw = raw10;

  if (raw10 < 400) {
    sensorStatus = "FAULT_SHORT_GND";
  } else if (raw10 >= 505 && raw10 <= 535) {
    sensorStatus = "FAULT_FLOATING_VREF2";
  } else if (raw10 > 960) {
    sensorStatus = "FAULT_RAIL_CLIP";
  } else {
    filteredRaw = median5(raw10);
    const float RAW_DRY = 580.0f;
    const float RAW_WET = 853.0f;
    moisturePct = (int)constrain((filteredRaw - RAW_DRY) / (RAW_WET - RAW_DRY) * 100.0f, 0.0f, 100.0f);
  }

  z1RxCount++;
  lastZ1RxMs = millis();
  z1TimeoutWarned = false;
  for (int i = 0; i < 8; i++) zone1Addr64[i] = data[1 + i];

  // Backup buzzer on Hub ESP32 GPIO 4: beep 500ms every 60s when moisture < 25% or > 95%
  if (moisturePct >= 0 && (moisturePct < 25 || moisturePct > 95)) {
    unsigned long nowMs = millis();
    if (lastBuzzerBeepMs == 0 || (nowMs - lastBuzzerBeepMs >= BUZZER_INTERVAL_MS)) {
      digitalWrite(BUZZER_PIN, HIGH);
      buzzerBeeping = true;
      buzzerOffAtMs = nowMs + BUZZER_PULSE_MS;
      lastBuzzerBeepMs = nowMs;
      Serial.println("BUZZER: 60s plant backup beep triggered on ESP32 GPIO 4");
    }
  }

  JsonDocument doc;
  doc["z"] = 1;
  doc["source"] = "zigbee";
  doc["raw"] = raw10;
  doc["raw_med"] = filteredRaw;
  doc["v"] = serialized(String(volts, 3));
  doc["m"] = moisturePct;
  doc["sensor_status"] = sensorStatus;
  if (moisturePct < 0) {
    doc["st"] = "CHECK_WIRE";
  } else {
    doc["st"] = (moisturePct < 30) ? "THIRSTY" : "OK";
  }
  doc["hub_ms"] = millis();
  doc["rx_cnt"] = z1RxCount;
  doc["chk_err"] = xbeeChecksumErrors;

  char jsonBuffer[256];
  serializeJson(doc, jsonBuffer);
  Serial.println("RX 0x92 AD0 -> " + String(jsonBuffer));

  unsigned long now = millis();
  bool statusChanged = !lastPubStatus.equals(sensorStatus);
  bool moistChanged = (lastPubZ1Ms == 0) || (moisturePct >= 0 && lastPubMoisture >= 0 && abs(moisturePct - lastPubMoisture) >= 1);
  bool heartbeat = (now - lastPubZ1Ms) >= DEADBAND_HEARTBEAT_MS;

  if (statusChanged || moistChanged || heartbeat) {
    publishOrQueue(AWS_IOT_TOPIC_Z1, jsonBuffer);

    JsonDocument shadowDoc;
    JsonObject rep = shadowDoc["state"]["reported"].to<JsonObject>();
    rep["moisture_pct"] = moisturePct;
    rep["sensor_status"] = sensorStatus;
    rep["edge_deadband_active"] = true;
    char shBuf[256];
    serializeJson(shadowDoc, shBuf);
    publishOrQueue(AWS_IOT_SHADOW_UPDATE, shBuf);

    lastPubMoisture = moisturePct;
    lastPubStatus = sensorStatus;
    lastPubZ1Ms = now;
  }
}

void sendXbeeLocalAt(const char* cmd2) {
  // XBee API 0x08 Local AT Command (e.g. "VR", "AP")
  uint8_t frame[8];
  frame[0] = 0x7E;
  frame[1] = 0x00;
  frame[2] = 0x04;
  frame[3] = 0x08;
  frame[4] = 0x01;
  frame[5] = (uint8_t)cmd2[0];
  frame[6] = (uint8_t)cmd2[1];
  uint8_t sum = frame[3] + frame[4] + frame[5] + frame[6];
  frame[7] = 0xFF - sum;
  Serial1.write(frame, 8);
}

void pollXbeeFrames() {
  while (Serial1.available()) {
    uint8_t b = (uint8_t)Serial1.read();

    // Support AP=1 and AP=2 escaped frames: 0x7E always resets frame sync
    if (b == 0x7E) {
      if (parseState != 0) xbeeDroppedFrames++;
      parseState = 1;
      escapeNext = false;
      continue;
    }
    if (b == 0x7D && parseState != 0) {
      escapeNext = true;
      continue;
    }
    if (escapeNext) {
      b ^= 0x20;
      escapeNext = false;
    }

    switch (parseState) {
      case 0:
        // Ignore stray idle bytes when XBee is disconnected or booting
        break;
      case 1:
        frameLen = ((uint16_t)b) << 8;
        parseState = 2;
        break;
      case 2:
        frameLen |= b;
        framePos = 0;
        if (frameLen == 0 || frameLen > sizeof(frameBuf)) {
          xbeeDroppedFrames++;
          parseState = 0;
        } else {
          parseState = 3;
        }
        break;
      case 3:
        frameBuf[framePos++] = b;
        if (framePos >= frameLen) parseState = 4;
        break;
      case 4: {
        uint8_t sum = 0;
        for (uint16_t i = 0; i < frameLen; i++) sum += frameBuf[i];
        if ((uint8_t)(sum + b) == 0xFF) {
          if (frameBuf[0] == 0x90) {
            handleXbee0x90Frame(frameBuf, frameLen);
          } else if (frameBuf[0] == 0x92) {
            handleXbee0x92Frame(frameBuf, frameLen);
          } else {
            Serial.printf("XBEE API 0x%02X len=%u:", frameBuf[0], frameLen);
            for (uint16_t i = 0; i < frameLen && i < 24; i++) Serial.printf(" %02X", frameBuf[i]);
            Serial.println();
          }
        } else {
          xbeeChecksumErrors++;
          Serial.printf("XBee checksum error #%lu\n", xbeeChecksumErrors);
        }
        parseState = 0;
        break;
      }
    }
  }
}

const char* netStateName() {
  switch (netState) {
    case NET_WIFI_START:  return "WIFI_START";
    case NET_WIFI_WAIT:   return "WIFI_WAIT";
    case NET_AWS_CONNECT: return "AWS_CONNECT";
    case NET_ONLINE:      return "ONLINE";
    case NET_BACKOFF:     return "BACKOFF";
    default:              return "UNKNOWN";
  }
}

void publishDiagnosticHeartbeat() {
  if (netState != NET_ONLINE || !client.connected()) return;
  diagSeq++;
  digitalWrite(LED_PIN, HIGH);

  JsonDocument doc;
  JsonObject d = doc["state"]["reported"]["hub_diag"].to<JsonObject>();
  d["board"] = "esp32s3-wroom";
  d["seq"] = diagSeq;
  d["up_s"] = millis() / 1000UL;
  d["heap"] = ESP.getFreeHeap();
  d["u2"] = "18/17@9600";
  d["z1"] = z1RxCount;
  d["z2"] = z2RxCount;
  d["err"] = xbeeChecksumErrors;
  d["q"] = ringCount;
  if (WiFi.status() == WL_CONNECTED) d["rssi"] = WiFi.RSSI();

  char diagBuf[256];
  size_t n = serializeJson(doc, diagBuf, sizeof(diagBuf));
  if (n < sizeof(diagBuf)) {
    Serial.println("DIAG -> " + String(diagBuf));
    client.publish(AWS_IOT_SHADOW_UPDATE, diagBuf);
  }

  delay(40);
  digitalWrite(LED_PIN, LOW);
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  pinMode(XBEE_RX_PIN, INPUT_PULLUP);
  Serial1.begin(9600, SERIAL_8N1, XBEE_RX_PIN, XBEE_TX_PIN);

  esp_task_wdt_config_t wdt_cfg = {
    .timeout_ms = WDT_TIMEOUT_MS,
    .idle_core_mask = 0,
    .trigger_panic = true
  };
  if (esp_task_wdt_reconfigure(&wdt_cfg) == ESP_ERR_INVALID_STATE) {
    esp_task_wdt_init(&wdt_cfg);
  }
  esp_task_wdt_add(NULL);

  lastZ1RxMs = millis();
  lastDiagMs = millis();

  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP(AP_SSID, AP_PASS);
  Serial.println("Local WiFi Hub started");
  Serial.print("Hub IP: ");
  Serial.println(WiFi.softAPIP());

  localMqtt.subscribe("#", [](const char* topic, const char* payload) {
    if (localPublishInternal) return;
    Serial.print("Local MQTT Topic: ");
    Serial.println(topic);
    Serial.print("Message: ");
    Serial.println(payload);
    Serial.println("----------------------");
    if (strcmp(topic, AWS_IOT_TOPIC_BUZZER) == 0) {
      handleBuzzerPayload(payload, strlen(payload));
      return;
    }
    if (strcmp(topic, AWS_IOT_TOPIC_Z2) == 0) {
      z2RxCount++;
      JsonDocument doc;
      if (!deserializeJson(doc, payload)) {
        float tempC = doc["t"] | -999.0f;
        int occ = doc["occ"] | 0;
        int fan = doc["fan"] | 0;
        int heat = doc["heat"] | 0;
        String st = doc["st"] | "";
        unsigned long now = millis();
        bool changed = (lastPubZ2Ms == 0) ||
                       (tempC > -100.0f && fabsf(tempC - lastPubTempC) >= 0.3f) ||
                       (occ != lastPubOcc) || (fan != lastPubFan) ||
                       (heat != lastPubHeat) || !st.equals(lastPubZ2Status);
        bool heartbeat = (now - lastPubZ2Ms) >= DEADBAND_HEARTBEAT_MS;
        if (changed || heartbeat) {
          if (netState == NET_ONLINE && client.connected()) {
            client.publish(topic, payload);
          } else {
            enqueueTelemetry(topic, payload);
          }
          Serial.println("AWS PUB Z2 -> " + String(payload));
          JsonDocument shadowDoc;
          JsonObject rep = shadowDoc["state"]["reported"].to<JsonObject>();
          if (tempC > -100.0f) rep["room_temp_c"] = tempC;
          if (!doc["h"].isNull()) rep["humidity"] = doc["h"].as<float>();
          rep["occupied"] = (occ == 1);
          rep["fan_pwm"] = fan;
          rep["heater_on"] = (heat == 1);
          char shBuf[256];
          serializeJson(shadowDoc, shBuf);
          if (netState == NET_ONLINE && client.connected()) {
            client.publish(AWS_IOT_SHADOW_UPDATE, shBuf);
          }
          lastPubTempC = tempC;
          lastPubOcc = occ;
          lastPubFan = fan;
          lastPubHeat = heat;
          lastPubZ2Status = st;
          lastPubZ2Ms = now;
        } else {
          Serial.println("Z2 deadband skip (local only)");
        }
      }
      return;
    }
    if (strcmp(topic, AWS_IOT_TOPIC_Z1) == 0 ||
        strcmp(topic, AWS_IOT_SHADOW_UPDATE) == 0) {
      if (netState == NET_ONLINE && client.connected()) {
        client.publish(topic, payload);
      } else {
        enqueueTelemetry(topic, payload);
      }
    }
  });
  localMqtt.begin();
  Serial.println("PicoMQTT Broker started on port 1883");

  Serial.println("Hub_Gateway_ESP32 hardened boot (Freenove ESP32-S3-WROOM, AP_STA + PicoMQTT:1883 + UART1 RX=18 TX=17 @9600)");
  digitalWrite(BUZZER_PIN, HIGH);
  delay(150);
  digitalWrite(BUZZER_PIN, LOW);
  Serial.println("BUZZER (150ms): Boot self-test");
  sendXbeeLocalAt("VR");
  sendXbeeLocalAt("AP");
}

void loop() {
  esp_task_wdt_reset();
  localMqtt.loop();
  pollXbeeFrames();
  stepNetworkStateMachine();

  if (millis() - lastDiagMs >= DIAG_INTERVAL_MS) {
    lastDiagMs = millis();
    publishDiagnosticHeartbeat();
  }

  if (Serial.available()) {
    char c = (char)Serial.read();
    if (c == 'b' || c == 'B') {
      digitalWrite(BUZZER_PIN, HIGH);
      buzzerBeeping = true;
      buzzerOffAtMs = millis() + 1000UL;
      Serial.println("BUZZER: Serial trigger -> ESP32 GPIO 4 HIGH (1000 ms)");
    } else if (c == 'x' || c == 'X') {
      Serial.printf("XBEE_PROBE: sending VR,AP,CE,ID,SH,SL on UART2 (z1=%lu z2=%lu chk_err=%lu drop=%lu)\n",
                    z1RxCount, z2RxCount, xbeeChecksumErrors, xbeeDroppedFrames);
      sendXbeeLocalAt("VR");
      sendXbeeLocalAt("AP");
      sendXbeeLocalAt("CE");
      sendXbeeLocalAt("ID");
      sendXbeeLocalAt("SH");
      sendXbeeLocalAt("SL");
    }
  }

  if (buzzerBeeping && (long)(millis() - buzzerOffAtMs) >= 0) {
    digitalWrite(BUZZER_PIN, LOW);
    buzzerBeeping = false;
    Serial.println("BUZZER: ESP32 GPIO 4 LOW");
  }

  if (z1RxCount > 0 && !z1TimeoutWarned && (millis() - lastZ1RxMs > Z1_TIMEOUT_MS)) {
    z1TimeoutWarned = true;
    Serial.println("WARN: Zone 1 silent >30s (possible Zigbee child-table timeout)");
  }
}
