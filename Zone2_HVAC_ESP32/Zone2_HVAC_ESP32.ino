#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <DHT.h>

#define DHT_PIN 4
#define DHT_TYPE DHT22
#define PIR_PIN 13
#define FAN_PIN 6
#define HEAT_PIN 14

const char* ssid = "";
const char* password = "";
const char* broker = "";

const char* telemetryTopic = "home/zone2/telemetry";
const char* commandTopic = "home/zone2/command";

WiFiClient espClient;
PubSubClient mqtt(espClient);
DHT dht(DHT_PIN, DHT_TYPE);

float temperature = 0;
float humidity = 0;

float targetTempC = 22.5;
float minTempC = 18.0;
float maxTempC = 28.0;

const float plantMin = 15.0;
const float plantMax = 30.0;

bool occupied = false;
bool autoMode = true;
bool customTarget = false;
bool heatOn = false;
bool plantRisk = false;
bool sensorValid = false;
bool motionPending = false;
bool pendingPublish = false;

int fanSpeed = 0;

String systemStatus = "starting";

unsigned long motionStart = 0;
unsigned long lastMotion = 0;
unsigned long lastPublish = 0;
unsigned long lastSensorRead = 0;
unsigned long lastReconnect = 0;
unsigned long sequenceNumber = 0;

const unsigned long occupancyConfirm = 3000;
const unsigned long occupancyHold = 10000;
const unsigned long publishInterval = 5000;
const unsigned long sensorInterval = 2500;

void updateOutputs() {
  fanSpeed = constrain(fanSpeed, 0, 255);
  analogWrite(FAN_PIN, fanSpeed);
  digitalWrite(HEAT_PIN, heatOn ? HIGH : LOW);
}

String getFanPreset() {
  if (fanSpeed == 0) return "off";
  if (fanSpeed <= 85) return "low";
  if (fanSpeed <= 170) return "medium";
  return "high";
}

void updateOccupancy() {
  unsigned long now = millis();
  bool motion = digitalRead(PIR_PIN) == HIGH;

  if (motion) {
    if (!motionPending) {
      motionStart = now;
      motionPending = true;

      if (!occupied) {
        Serial.println("Motion detected. Confirming occupancy...");
      }
    }

    lastMotion = now;

    if (!occupied && now - motionStart >= occupancyConfirm) {
      occupied = true;
      pendingPublish = true;
      Serial.println("Occupancy detected");
    }
  } else {
    motionPending = false;

    if (occupied && now - lastMotion >= occupancyHold) {
      occupied = false;
      pendingPublish = true;
      Serial.println("Room unoccupied");
    }
  }
}

void readSensors() {
  float newTemp = dht.readTemperature();
  float newHumidity = dht.readHumidity();

  if (isnan(newTemp) || isnan(newHumidity)) {
    sensorValid = false;
    Serial.println("DHT22 reading failed");
    return;
  }

  temperature = newTemp;
  humidity = newHumidity;
  sensorValid = true;

  plantRisk = temperature < plantMin || temperature > plantMax;

  Serial.print("Temperature: ");
  Serial.print(temperature);
  Serial.print(" C | Humidity: ");
  Serial.print(humidity);
  Serial.println(" %");
}

void automaticControl() {
  if (!autoMode) {
    systemStatus = "manual";
    return;
  }

  if (!sensorValid) {
    fanSpeed = 0;
    heatOn = false;
    systemStatus = "sensor_error";
    return;
  }

  if (occupied) {
    fanSpeed = 255;
    heatOn = false;
    systemStatus = "cooling";
    return;
  }

  float heatThreshold;
  float coolThreshold;

  if (customTarget) {
    heatThreshold = targetTempC - 0.5;
    coolThreshold = targetTempC + 0.5;
  } else {
    heatThreshold = minTempC;
    coolThreshold = maxTempC;
  }

  heatThreshold = constrain(heatThreshold, plantMin, plantMax);
  coolThreshold = constrain(coolThreshold, plantMin, plantMax);

  if (temperature > coolThreshold) {
    fanSpeed = constrain((int)((temperature - coolThreshold) * 85), 150, 255);
    heatOn = false;
    systemStatus = "cooling";
  } else if (temperature < heatThreshold) {
    fanSpeed = 0;
    heatOn = true;
    systemStatus = "heating";
  } else {
    fanSpeed = 0;
    heatOn = false;
    systemStatus = "goal_reached";
  }
}

void mqttCallback(char* topic, byte* payload, unsigned int length) {
  StaticJsonDocument<512> doc;

  DeserializationError error = deserializeJson(doc, payload, length);
  if (error) {
    Serial.println("Invalid MQTT command");
    return;
  }

  Serial.print("Command received: ");
  serializeJson(doc, Serial);
  Serial.println();

  if (doc.containsKey("mode")) {
    String mode = doc["mode"].as<String>();
    if (mode == "auto") {
      autoMode = true;
    } else if (mode == "manual") {
      autoMode = false;
    } else if (mode == "off") {
      autoMode = false;
      fanSpeed = 0;
      heatOn = false;
      systemStatus = "manual";
      updateOutputs();
      pendingPublish = true;
      Serial.println("System OFF");
      return;
    }
  }

  if (doc.containsKey("targetTempC")) {
    targetTempC = constrain(doc["targetTempC"].as<float>(), plantMin, plantMax);
    customTarget = true;
  }

  float newMin = minTempC;
  float newMax = maxTempC;

  if (doc.containsKey("minTempC")) {
    newMin = constrain(doc["minTempC"].as<float>(), plantMin, plantMax);
  }

  if (doc.containsKey("maxTempC")) {
    newMax = constrain(doc["maxTempC"].as<float>(), plantMin, plantMax);
  }

  if (newMin < newMax) {
    minTempC = newMin;
    maxTempC = newMax;
  }

  if (doc.containsKey("fan")) {
    autoMode = false;
    if (doc["fan"].is<bool>()) {
      fanSpeed = doc["fan"].as<bool>() ? 255 : 0;
    } else {
      fanSpeed = constrain(doc["fan"].as<int>(), 0, 255);
    }
    if (fanSpeed > 0) {
      heatOn = false;
    }
  }

  if (doc.containsKey("heat")) {
    autoMode = false;
    if (doc["heat"].is<bool>()) {
      heatOn = doc["heat"].as<bool>();
    } else {
      heatOn = doc["heat"].as<int>() != 0;
    }
    if (heatOn) {
      fanSpeed = 0;
    }
  }

  automaticControl();
  updateOutputs();
  pendingPublish = true;

  Serial.print("Heating: ");
  Serial.println(heatOn ? "ON" : "OFF");

  Serial.print("Cooling PWM: ");
  Serial.println(fanSpeed);

  Serial.print("Operating mode: ");
  Serial.println(autoMode ? "AUTO" : "MANUAL");
}

void publishTelemetry() {
  StaticJsonDocument<512> doc;

  doc["z"] = 2;
  doc["seq"] = sequenceNumber++;

  if (sensorValid) {
    doc["t"] = temperature;
    doc["h"] = humidity;
  } else {
    doc["t"] = nullptr;
    doc["h"] = nullptr;
  }

  doc["tgt"] = targetTempC;
  doc["occ"] = occupied ? 1 : 0;
  doc["mode"] = autoMode ? "auto" : "manual";

  doc["fan"] = fanSpeed;
  doc["fanPreset"] = getFanPreset();

  doc["heat"] = heatOn ? 1 : 0;
  doc["red"] = heatOn ? 1 : 0;
  doc["blue"] = fanSpeed > 0 ? 1 : 0;

  doc["st"] = systemStatus;
  doc["risk"] = plantRisk ? 1 : 0;

  char message[512];
  serializeJson(doc, message, sizeof(message));

  bool published = mqtt.publish(telemetryTopic, message);

  Serial.print("Telemetry: ");
  Serial.println(message);

  if (!published) {
    Serial.println("MQTT publish failed");
  }
}

void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(ssid, password);
  Serial.println("Connecting to LeafGuard Hub...");
}

void reconnectMQTT() {
  if (WiFi.status() != WL_CONNECTED) return;
  if (mqtt.connected()) return;

  if (millis() - lastReconnect < 5000) return;

  lastReconnect = millis();

  Serial.println("Connecting to MQTT broker...");

  if (mqtt.connect("LeafGuard_Zone2_ESP32")) {
    Serial.println("MQTT connected");
    mqtt.subscribe(commandTopic);
    Serial.print("Subscribed to: ");
    Serial.println(commandTopic);
  } else {
    Serial.print("MQTT failed. State: ");
    Serial.println(mqtt.state());
  }
}

void setup() {
  Serial.begin(115200);

  pinMode(PIR_PIN, INPUT_PULLDOWN);
  pinMode(FAN_PIN, OUTPUT);
  pinMode(HEAT_PIN, OUTPUT);

  analogWrite(FAN_PIN, 0);
  digitalWrite(HEAT_PIN, LOW);

  dht.begin();

  Serial.println("Testing cooling LED...");
  analogWrite(FAN_PIN, 255);
  delay(1000);
  analogWrite(FAN_PIN, 0);

  Serial.println("Testing heating LED...");
  digitalWrite(HEAT_PIN, HIGH);
  delay(1000);
  digitalWrite(HEAT_PIN, LOW);

  Serial.println("LED test completed");

  connectWiFi();

  mqtt.setServer(broker, 1883);
  mqtt.setCallback(mqttCallback);
  mqtt.setBufferSize(512);
  mqtt.setSocketTimeout(2);

  Serial.println("LeafGuard Zone 2 started");
}

void loop() {
  unsigned long now = millis();

  updateOccupancy();

  if (now - lastSensorRead >= sensorInterval) {
    lastSensorRead = now;
    readSensors();
  }

  automaticControl();
  updateOutputs();

  reconnectMQTT();

  if (mqtt.connected()) {
    mqtt.loop();

    if (pendingPublish || now - lastPublish >= publishInterval) {
      lastPublish = now;
      pendingPublish = false;
      publishTelemetry();
    }
  }

  delay(20);
}
