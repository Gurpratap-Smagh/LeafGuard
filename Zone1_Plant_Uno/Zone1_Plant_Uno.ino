#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <SoftwareSerial.h>

// Zone 1: Plant Monitor Node (Arduino Uno + XBee S2C End Device, AP=0)
// Wiring: Soil Sensor -> A0 (VCC switched via D7), Light Sensor -> A1
// XBee S2C: TX -> D2, RX -> D3 (use voltage divider on Arduino TX -> XBee DIN)
#define SOIL_PIN       A0
#define LIGHT_PIN      A1
#define SOIL_PWR_PIN   7
#define XBEE_RX_PIN    2
#define XBEE_TX_PIN    3

// Calibration thresholds (adjust after bench calibration)
#define SOIL_DRY_RAW   780   // Raw ADC in dry air
#define SOIL_WET_RAW   320   // Raw ADC in water
#define MOIST_LOW_PCT  30    // Below this -> "THIRSTY"
#define LIGHT_LOW_RAW  200   // Below this -> "LOW LIGHT"

const unsigned long SAMPLE_INTERVAL = 5000;
unsigned long lastSampleTime = 0;
unsigned long packetSeq = 0;

SoftwareSerial xbeeSerial(XBEE_RX_PIN, XBEE_TX_PIN);
LiquidCrystal_I2C* lcd;

int soilPct = 0;
int lightRaw = 0;
String plantStatus = "OK";

int readSoilMoisturePct() {
  // Power soil probe only during read to prevent corrosion
  digitalWrite(SOIL_PWR_PIN, HIGH);
  delay(50);
  int raw = analogRead(SOIL_PIN);
  digitalWrite(SOIL_PWR_PIN, LOW);

  int pct = map(raw, SOIL_DRY_RAW, SOIL_WET_RAW, 0, 100);
  return constrain(pct, 0, 100);
}

String evaluatePlantStatus(int moistPct, int lightVal) {
  if (moistPct < MOIST_LOW_PCT) {
    return "THIRSTY";
  } else if (lightVal < LIGHT_LOW_RAW) {
    return "LOW LIGHT";
  }
  return "OK";
}

void updateLcd(int moistPct, int lightVal, const String& status) {
  lcd->clear();
  lcd->setCursor(0, 0);
  lcd->print("M:");
  lcd->print(moistPct);
  lcd->print("% L:");
  lcd->print(lightVal);

  lcd->setCursor(0, 1);
  lcd->print("Status: ");
  lcd->print(status);
}

void sendTelemetry() {
  packetSeq++;

  // Compact JSON (< 128 B) sent over XBee Transparent Mode to Coordinator
  String payload = "{\"z\":1,\"seq\":" + String(packetSeq) +
                   ",\"m\":" + String(soilPct) +
                   ",\"l\":" + String(lightRaw) +
                   ",\"st\":\"" + plantStatus + "\"}";

  xbeeSerial.println(payload);
  Serial.println("TX -> " + payload);
}

void setup() {
  Serial.begin(9600);
  xbeeSerial.begin(9600);

  pinMode(SOIL_PWR_PIN, OUTPUT);
  digitalWrite(SOIL_PWR_PIN, LOW);

  Wire.begin();

  // Auto-detect the LCD address (usually 0x27 or 0x3F)
  uint8_t addr = 0x27;
  bool found = false;
  for (uint8_t a = 0x08; a < 0x78; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      addr = a;
      found = true;
      Serial.print("I2C device found at 0x");
      Serial.println(addr, HEX);
      break;
    }
  }
  if (!found) Serial.println("No I2C device found - check SDA/SCL wiring!");

  lcd = new LiquidCrystal_I2C(addr, 16, 2);
  lcd->init();
  lcd->backlight();
  lcd->clear();
  lcd->setCursor(0, 0);
  lcd->print("Zone 1: Plant");
  lcd->setCursor(0, 1);
  lcd->print("Starting...");
  delay(1000);
}

void loop() {
  unsigned long now = millis();
  if (now - lastSampleTime >= SAMPLE_INTERVAL) {
    lastSampleTime = now;

    soilPct = readSoilMoisturePct();
    lightRaw = analogRead(LIGHT_PIN);
    plantStatus = evaluatePlantStatus(soilPct, lightRaw);

    updateLcd(soilPct, lightRaw, plantStatus);
    sendTelemetry();
  }
}
