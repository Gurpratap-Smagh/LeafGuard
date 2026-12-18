import csv
import json
import math
import mimetypes
import os
import re
import sqlite3
import ssl
import statistics
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    import paho.mqtt.client as paho_mqtt
except ImportError:
    paho_mqtt = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
CSV_PATH = os.path.join(PROJECT_DIR, "moisture_overnight_log.csv")
DB_PATH = os.path.join(BASE_DIR, "leafguard.db")
HOST = "0.0.0.0"
PORT = 8080
SECRETS_H_PATH = os.path.join(PROJECT_DIR, "Hub_Gateway_ESP32", "Secrets.h")


def _load_aws_iot_config():
    if not os.path.exists(SECRETS_H_PATH):
        return None
    try:
        with open(SECRETS_H_PATH, "r", encoding="utf-8") as f:
            src = f.read()
        endpoint = re.search(r'AWS_IOT_ENDPOINT\[\]\s*=\s*"([^"]+)"', src).group(1)
        ca = re.search(r'AWS_CERT_CA.*?R"EOF\((.*?)\)EOF"', src, re.S).group(1).strip() + "\n"
        crt = re.search(r'AWS_CERT_CRT.*?R"KEY\((.*?)\)KEY"', src, re.S).group(1).strip() + "\n"
        key = re.search(r'AWS_CERT_PRIVATE.*?R"KEY\((.*?)\)KEY"', src, re.S).group(1).strip() + "\n"
        if not endpoint.strip() or not ca.strip() or not crt.strip() or not key.strip():
            return None
        return {"endpoint": endpoint, "ca": ca, "crt": crt, "key": key}
    except Exception:
        return None


AWS_IOT_CFG = _load_aws_iot_config()
AWS_MQTT_LOCK = threading.Lock()
AWS_MQTT_CLIENT = None


def publish_aws_mqtt_async(topic, payload_dict):
    if paho_mqtt is None or AWS_IOT_CFG is None:
        return

    payload_str = payload_dict if isinstance(payload_dict, str) else json.dumps(payload_dict)

    def _worker():
        with AWS_MQTT_LOCK:
            cli_shared = AWS_MQTT_CLIENT
        if cli_shared is not None:
            try:
                info = cli_shared.publish(topic, payload_str, qos=1)
                info.wait_for_publish(timeout=4.0)
                if info.rc == 0:
                    print(f"[AWS MQTT PUB] {topic} -> {payload_str}", flush=True)
                    return
            except Exception as exc:
                print(f"[AWS MQTT PUB] shared publish failed, falling back: {exc}", flush=True)

        try:
            with tempfile.TemporaryDirectory() as td:
                ca_p = os.path.join(td, "ca.pem")
                crt_p = os.path.join(td, "crt.pem")
                key_p = os.path.join(td, "key.pem")
                with open(ca_p, "w", encoding="utf-8") as f:
                    f.write(AWS_IOT_CFG["ca"])
                with open(crt_p, "w", encoding="utf-8") as f:
                    f.write(AWS_IOT_CFG["crt"])
                with open(key_p, "w", encoding="utf-8") as f:
                    f.write(AWS_IOT_CFG["key"])

                connected_evt = threading.Event()
                cid = f"leafguard-webapp-{int(time.time() * 1000)}"
                cli = paho_mqtt.Client(paho_mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
                cli.tls_set(ca_certs=ca_p, certfile=crt_p, keyfile=key_p, tls_version=ssl.PROTOCOL_TLS_CLIENT)
                cli.on_connect = lambda c, u, fl, rc, props=None: connected_evt.set()
                cli.connect(AWS_IOT_CFG["endpoint"], 8883, keepalive=20)
                cli.loop_start()
                connected_evt.wait(timeout=4.0)
                info = cli.publish(topic, payload_str, qos=1)
                info.wait_for_publish(timeout=4.0)
                print(f"[AWS MQTT PUB] fallback {topic} rc={info.rc} -> {payload_str}", flush=True)
                cli.loop_stop()
                cli.disconnect()
        except Exception as exc:
            print(f"[AWS MQTT] publish skipped/failed: {exc}", flush=True)

    threading.Thread(target=_worker, daemon=True).start()
PARENT_PIN = "6677"
KID_COOLDOWN_SEC = 60.0
RAW_DRY = 580.0
RAW_WET = 853.0
IR_ENTRY_DEBOUNCE_SEC = 10.0
IR_EXIT_DEBOUNCE_SEC = 30.0
ECO_MIN_C = 17.0
ECO_MAX_C = 27.0

FAN_PRESETS = {
    "off": 0,
    "low": 85,
    "medium": 170,
    "high": 255,
}

PARENT_SESSION_SEC = 300.0

PLANT_SCENARIOS = {
    "live_csv": None,
    "healthy": {"status": "OK", "faultCode": "OK", "moisturePct": 72.0},
    "thirsty": {"status": "OK", "faultCode": "OK", "moisturePct": 18.0},
    "flooding": {"status": "OK", "faultCode": "OK", "moisturePct": 99.0, "forceOverWater": True},
    "deadzone": {"status": "FAULT", "faultCode": "FAULT_FLOATING_VREF2", "moisturePct": None},
    "short_gnd": {"status": "FAULT", "faultCode": "FAULT_SHORT_GND", "moisturePct": None},
}

HVAC_SCENARIOS = {
    "normal": {"tempC": 22.5, "occupied": True, "fanPreset": "off", "fanPwm": 0, "heatOn": False, "manualMode": False},
    "nuclear_winter": {"tempC": -18.0, "occupied": True, "fanPreset": "off", "fanPwm": 0, "heatOn": True, "manualMode": False},
    "nuke_heatwave": {"tempC": 48.5, "occupied": True, "fanPreset": "high", "fanPwm": 255, "heatOn": False, "manualMode": False},
    "empty_eco": {"tempC": 26.5, "occupied": False, "fanPreset": "off", "fanPwm": 0, "heatOn": False, "manualMode": False},
}

STATE_LOCK = threading.Lock()
APP_STATE = {
    "role": "child",
    "parentExpiresAt": 0.0,
    "cloudMode": "local",
    "operatingMode": "emulated",
    "dataMode": "simulated",
    "plantScenario": None,
    "hvacScenario": None,
    "buzzerMuted": False,
    "liveIngest": {
        "zone1": None,
        "zone2": None,
    },
    "hvac": {
        "tempC": 22.0,
        "humidity": None,
        "targetTempC": 22.5,
        "minTempC": 18.0,
        "maxTempC": 28.0,
        "ecoMode": False,
        "irPresentSince": None,
        "irClearSince": None,
        "lastCommandAt": 0.0,
        "hvacState": "goal_reached",
        "redLedPct": 0,
        "blueLedPct": 0,
        "kidCooldownUntil": 0.0,
        "comfortMessage": "Goal reached (22.5 \u00b0C). Central HVAC is resting.",
        "occupied": True,
        "fanPreset": "off",
        "fanPwm": 0,
        "heatOn": False,
        "manualMode": False,
    },
    "lastCommand": {
        "topic": "home/zone2/command",
        "payload": {"mode": "auto"},
    },
    "lastSyncedCsvCount": 0,
    "lastDeadbandMoist": None,
    "lastDeadbandStatus": None,
    "lastDeadbandEpoch": 0,
}

NOTIFICATION_SEED = [
    ("thirsty_plant", "Thirsty Plant Alert", "Soil moisture < 25% (clears >= 32%)", 1800),
    ("buzzer_backup", "Backup Buzzer Alert", "Beeps every 60s when moisture < 25% or > 95%", 60),
    ("climate_stress", "Heat or Frost Warning", "Room temp < 15.0 \u00b0C or > 30.0 \u00b0C", 900),
    ("sensor_fault", "Sensor Wire Alert", "Floating droop (505-535), short (< 400), or open (> 960)", 900),
    ("over_watering", "Drainage Check Warning", "Moisture > 95% for over 12 hours", 3600),
]


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                zone_name TEXT NOT NULL,
                role TEXT NOT NULL,
                protocol TEXT NOT NULL,
                last_seen_iso TEXT,
                status TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_rollups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                ts_epoch INTEGER NOT NULL,
                ts_iso TEXT NOT NULL,
                raw_adc INTEGER,
                voltage REAL,
                moisture_pct REAL,
                light_pct REAL,
                temp_c REAL,
                sensor_status TEXT NOT NULL,
                source TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_rollups_device_ts ON telemetry_rollups(device_id, ts_epoch DESC);"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS actuator_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_iso TEXT NOT NULL,
                actor TEXT NOT NULL,
                target TEXT NOT NULL,
                desired_value TEXT NOT NULL,
                applied_value TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notification_rules (
                rule_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                threshold_desc TEXT NOT NULL,
                cooldown_sec INTEGER NOT NULL,
                last_triggered_epoch INTEGER DEFAULT 0,
                active INTEGER DEFAULT 0
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_iso TEXT NOT NULL,
                category TEXT NOT NULL,
                actor TEXT NOT NULL,
                detail TEXT NOT NULL
            );
            """
        )

        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        devices = [
            ("zone1_xbee_edge", "Zone 1 Plant", "Moisture Edge Sensor", "Zigbee S2C", now_iso, "online"),
            ("zone2_hvac_esp32", "Zone 2 Room", "Comfort and Light Controller", "ESP32 + Zigbee", now_iso, "online"),
            ("hub_gateway_esp32", "Home Bridge", "Zigbee to Wi-Fi and AWS Hub", "ESP32 TLS MQTT", now_iso, "online"),
        ]
        for dev in devices:
            conn.execute(
                """
                INSERT INTO devices (device_id, zone_name, role, protocol, last_seen_iso, status)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO NOTHING;
                """,
                dev,
            )

        conn.execute("DELETE FROM notification_rules WHERE rule_id = 'low_sunlight';")
        for rule_id, title, desc, cooldown in NOTIFICATION_SEED:
            conn.execute(
                """
                INSERT INTO notification_rules (rule_id, title, threshold_desc, cooldown_sec)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET title=excluded.title, threshold_desc=excluded.threshold_desc;
                """,
                (rule_id, title, desc, cooldown),
            )
        conn.commit()
    finally:
        conn.close()


def classify_raw(raw: int) -> str:
    if raw < 400:
        return "FAULT_SHORT_GND"
    if 505 <= raw <= 535:
        return "FAULT_FLOATING_VREF2"
    if raw > 960:
        return "FAULT_RAIL_CLIP"
    return "OK"


def parse_ts_epoch(ts_str: str) -> int:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%H:%M:%S"):
        try:
            dt = datetime.strptime(ts_str.strip(), fmt)
            if fmt == "%H:%M:%S":
                today = datetime.now()
                dt = dt.replace(year=today.year, month=today.month, day=today.day)
            return int(dt.timestamp())
        except ValueError:
            continue
    return int(time.time())


def read_csv_rows(limit=None):
    if not os.path.exists(CSV_PATH):
        return []
    rows = []
    with open(CSV_PATH, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f)
        for r in reader:
            try:
                raw = int(r["raw_ad0"])
                st = classify_raw(raw)
                moist = float(r["moisture_pct"])
                if st != "OK":
                    moist = -1.0
                rows.append(
                    {
                        "timestamp": r["timestamp"],
                        "source": r["source"],
                        "raw": raw,
                        "voltage": float(r["voltage_v"]),
                        "moisture": moist,
                        "sensorStatus": st,
                    }
                )
            except (KeyError, ValueError, TypeError):
                continue
    if limit is not None and limit > 0:
        return rows[-limit:]
    return rows


def sync_csv_to_db(all_rows):
    if not all_rows:
        return {"rawCount": 0, "storedCount": 0, "reductionPct": 0.0}

    with STATE_LOCK:
        start_idx = APP_STATE["lastSyncedCsvCount"]
        if start_idx > len(all_rows):
            start_idx = 0
        new_rows = all_rows[start_idx:]
        last_m = APP_STATE["lastDeadbandMoist"]
        last_st = APP_STATE["lastDeadbandStatus"]
        last_ep = APP_STATE["lastDeadbandEpoch"]
        hvac_temp = APP_STATE["hvac"]["tempC"]
        hvac_light = None

    conn = get_db()
    try:
        row_max = conn.execute("SELECT COUNT(*), COALESCE(MAX(ts_epoch), 0) FROM telemetry_rollups").fetchone()
        existing = row_max[0]
        max_db_ep = row_max[1]
        if existing == 0 and start_idx > 0:
            new_rows = all_rows
            last_m = None
            last_st = None
            last_ep = 0

        inserts = []
        for r in new_rows:
            ep = parse_ts_epoch(r["timestamp"])
            if ep <= max_db_ep:
                last_m = r["moisture"]
                last_st = r["sensorStatus"]
                last_ep = ep
                continue
            m = r["moisture"]
            st = r["sensorStatus"]
            changed_status = st != last_st
            changed_moist = (
                last_m is None
                or (m >= 0 and last_m >= 0 and abs(m - last_m) >= 1.0)
            )
            heartbeat = (ep - last_ep) >= 900
            if changed_status or changed_moist or heartbeat:
                inserts.append(
                    (
                        "zone1_xbee_edge",
                        ep,
                        r["timestamp"],
                        r["raw"],
                        r["voltage"],
                        m,
                        hvac_light,
                        hvac_temp,
                        st,
                        r["source"],
                    )
                )
                last_m = m
                last_st = st
                last_ep = ep

        if inserts:
            conn.executemany(
                """
                INSERT INTO telemetry_rollups
                (device_id, ts_epoch, ts_iso, raw_adc, voltage, moisture_pct, light_pct, temp_c, sensor_status, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                inserts,
            )

        latest = all_rows[-1]
        dev_status = "online" if latest["sensorStatus"] == "OK" else "fault"
        conn.execute(
            "UPDATE devices SET last_seen_iso = ?, status = ? WHERE device_id = 'zone1_xbee_edge';",
            (latest["timestamp"], dev_status),
        )
        conn.execute(
            "DELETE FROM telemetry_rollups WHERE ts_epoch < ?;",
            (int(time.time()) - 30 * 86400,),
        )
        conn.commit()
        stored_count = conn.execute("SELECT COUNT(*) FROM telemetry_rollups").fetchone()[0]
    finally:
        conn.close()

    with STATE_LOCK:
        APP_STATE["lastSyncedCsvCount"] = len(all_rows)
        APP_STATE["lastDeadbandMoist"] = last_m
        APP_STATE["lastDeadbandStatus"] = last_st
        APP_STATE["lastDeadbandEpoch"] = last_ep

    raw_count = len(all_rows)
    reduction = round(max(0.0, (1.0 - (stored_count / raw_count)) * 100.0), 1) if raw_count > 0 else 0.0
    return {"rawCount": raw_count, "storedCount": stored_count, "reductionPct": reduction}


def compute_stats(rows):
    if not rows:
        return {"count": 0, "minRaw": None, "maxRaw": None, "meanRaw": None, "stdRaw": None, "meanMoisture": None}
    raws = [r["raw"] for r in rows]
    moists = [r["moisture"] for r in rows if r["moisture"] >= 0]
    n = len(rows)
    mean_raw = sum(raws) / n
    sd_raw = math.sqrt(sum((x - mean_raw) ** 2 for x in raws) / (n - 1)) if n > 1 else 0.0
    return {
        "count": n,
        "minRaw": min(raws),
        "maxRaw": max(raws),
        "meanRaw": round(mean_raw, 2),
        "stdRaw": round(sd_raw, 2),
        "meanMoisture": round(sum(moists) / len(moists), 2) if moists else None,
    }


def enforce_parent_expiry():
    now = time.time()
    expired = False
    with STATE_LOCK:
        if APP_STATE["role"] == "parent" and APP_STATE["parentExpiresAt"] > 0 and now >= APP_STATE["parentExpiresAt"]:
            APP_STATE["role"] = "child"
            APP_STATE["parentExpiresAt"] = 0.0
            expired = True
        secs = max(0, int(math.ceil(APP_STATE["parentExpiresAt"] - now))) if APP_STATE["role"] == "parent" else 0
    if expired:
        log_actuator_event("timer", "parent_session", "child", "Parent session expired after 5 minutes")
    return secs


def evaluate_notifications(plant_view, hvac, valid_rows):
    now_ep = int(time.time())
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    moist = plant_view.get("moisturePct")
    status = plant_view.get("status")
    raw_temp = hvac.get("tempC")
    temp_c = float(raw_temp) if raw_temp is not None else None

    over_water_12h = bool(plant_view.get("forceOverWater", False))
    if not over_water_12h and len(valid_rows) >= 120:
        recent_hi = [r for r in valid_rows[-720:] if r["moisture"] > 95.0]
        if len(recent_hi) >= 720:
            over_water_12h = True

    conn = get_db()
    notes = []
    try:
        rows = {r["rule_id"]: dict(r) for r in conn.execute("SELECT * FROM notification_rules").fetchall()}

        def update_rule(rule_id, trigger_on, clear_on, plain_msg, friendly_hint):
            row = rows.get(rule_id)
            if not row:
                return
            was_active = bool(row["active"])
            if trigger_on:
                new_active = True
            elif clear_on:
                new_active = False
            else:
                new_active = was_active

            last_ep = row["last_triggered_epoch"] or 0
            if new_active and not was_active and (now_ep - last_ep >= row["cooldown_sec"]):
                conn.execute(
                    "UPDATE notification_rules SET active = 1, last_triggered_epoch = ? WHERE rule_id = ?;",
                    (now_ep, rule_id),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts_iso, category, actor, detail) VALUES (?, 'notification', 'engine', ?);",
                    (now_iso, f"Alert raised: {row['title']}"),
                )
            elif new_active != was_active:
                conn.execute(
                    "UPDATE notification_rules SET active = ? WHERE rule_id = ?;",
                    (1 if new_active else 0, rule_id),
                )
                if not new_active:
                    conn.execute(
                        "INSERT INTO audit_log (ts_iso, category, actor, detail) VALUES (?, 'notification', 'engine', ?);",
                        (now_iso, f"Alert cleared: {row['title']}"),
                    )

            if new_active:
                notes.append({"id": rule_id, "title": row["title"], "message": plain_msg, "action": friendly_hint})

        update_rule(
            "sensor_fault",
            status == "FAULT",
            status == "OK",
            "My soil wire looks loose or unplugged right now.",
            "Ask an adult to check the green soil sensor plug gently.",
        )
        update_rule(
            "thirsty_plant",
            status == "OK" and moist is not None and moist < 25.0,
            status == "OK" and moist is not None and moist >= 32.0,
            "My soil is getting dry and I need a gentle drink of water.",
            "Give the mint plant a small cup of water soon.",
        )
        moist_now = plant_view.get("moisturePct")
        buz_on = plant_view.get("status") == "OK" and moist_now is not None and (moist_now < 25.0 or moist_now > 95.0)
        buz_muted = bool(APP_STATE.get("buzzerMuted", False)) if "APP_STATE" in globals() else False
        update_rule(
            "buzzer_backup",
            buz_on and not buz_muted,
            not buz_on or buz_muted,
            "Backup buzzer is sounding once every 60 seconds because soil moisture is out of range.",
            "Water or drain the plant, or mute the buzzer in Home Settings.",
        )
        update_rule(
            "climate_stress",
            temp_c is not None and (temp_c < 15.0 or temp_c > 30.0),
            temp_c is None or (17.0 <= temp_c <= 28.0),
            "The room feels either too chilly or too hot for me.",
            "Open Settings to check central heating or cooling.",
        )
        update_rule(
            "over_watering",
            over_water_12h,
            status == "NO_DATA" or (moist is not None and moist <= 90.0),
            "My pot has stayed soaked for many hours.",
            "Pause watering and make sure excess water can drain out.",
        )
        conn.commit()
    finally:
        conn.close()

    return notes


def build_shadow_document(plant_view, hvac, cloud_mode):
    with STATE_LOCK:
        fan_preset = hvac.get("fanPreset", "off")
        fan_pwm = hvac.get("fanPwm", 0)
        heat_on = hvac.get("heatOn", False)
        manual_mode = hvac.get("manualMode", False)

    return {
        "state": {
            "desired": {
                "auto_climate": not manual_mode,
                "fan_preset": "auto" if not manual_mode else fan_preset,
                "fan_pwm": fan_pwm,
                "heater_on": heat_on,
                "plant_safety_min_c": 15.0,
                "plant_safety_max_c": 30.0,
            },
            "reported": {
                "moisture_pct": plant_view.get("moisturePct"),
                "sensor_status": plant_view.get("faultCode", "WAIT"),
                "room_temp_c": hvac.get("tempC"),
                "humidity_pct": hvac.get("humidity"),
                "occupied": hvac.get("occupied"),
                "eco_mode": bool(hvac.get("ecoMode", False) or (hvac.get("occupied") is False)),
                "fan_preset": fan_preset,
                "fan_pwm": fan_pwm,
                "heater_on": heat_on,
                "cloud_mode": cloud_mode,
                "edge_deadband_active": True,
            },
        }
    }


def compute_plant_comfort(plant_view, hvac):
    status = plant_view.get("status")
    moist = plant_view.get("moisturePct")
    raw_temp = hvac.get("tempC")
    raw_hum = hvac.get("humidity")
    temp_c = float(raw_temp) if raw_temp is not None else None
    hum_pct = float(raw_hum) if raw_hum is not None else None

    if status == "NO_DATA":
        return None, "N/A", "Waiting for sensor"
    if status == "FAULT":
        return 20, "Stressed", "Sensor wire fault"
    if moist is not None and moist < 25.0:
        return 20, "Stressed", "Soil too dry"
    if moist is not None and moist > 95.0:
        return 20, "Stressed", "Soil soaked"
    if temp_c is not None and (temp_c < 15.0 or temp_c > 30.0):
        return 20, "Stressed", "Room temp unsafe"

    soil_score = None
    soil_note = None
    if moist is not None:
        m = float(moist)
        if 45.0 <= m <= 75.0:
            soil_score = 100.0
        elif 25.0 <= m < 45.0:
            soil_score = (m - 25.0) / 20.0 * 100.0
            soil_note = "Soil getting dry"
        elif 75.0 < m <= 95.0:
            soil_score = (95.0 - m) / 20.0 * 100.0
            soil_note = "Soil very wet"
        else:
            soil_score = 0.0
            soil_note = "Soil out of range"

    air_score = None
    air_note = None
    if temp_c is not None:
        if 18.0 <= temp_c <= 25.5:
            t_score = 100.0
        elif 15.0 <= temp_c < 18.0:
            t_score = (temp_c - 15.0) / 3.0 * 100.0
            air_note = "Air too cool"
        elif 25.5 < temp_c <= 30.0:
            t_score = (30.0 - temp_c) / 4.5 * 100.0
            air_note = "Air too warm"
        else:
            t_score = 0.0
            air_note = "Room temp unsafe"

        if hum_pct is not None:
            if 40.0 <= hum_pct <= 65.0:
                h_score = 100.0
            elif 25.0 <= hum_pct < 40.0:
                h_score = (hum_pct - 25.0) / 15.0 * 100.0
                if h_score < t_score:
                    air_note = "Air too dry"
            elif 65.0 < hum_pct <= 85.0:
                h_score = (85.0 - hum_pct) / 20.0 * 100.0
                if h_score < t_score:
                    air_note = "Air too humid"
            else:
                h_score = 0.0
                if h_score <= t_score:
                    air_note = "Air too dry" if hum_pct < 25.0 else "Air too humid"
            air_score = min(t_score, h_score)
        else:
            air_score = t_score

    if soil_score is None and air_score is None:
        return None, "N/A", "Waiting for readings"
    if soil_score is None:
        pct = int(round(air_score))
        reason = air_note or "Ideal air"
    elif air_score is None:
        pct = int(round(soil_score))
        reason = soil_note or "Ideal soil"
    else:
        pct = int(round(0.7 * min(soil_score, air_score) + 0.3 * ((soil_score + air_score) / 2.0)))
        if min(soil_score, air_score) >= 85.0:
            reason = "Ideal soil & air"
        elif soil_score <= air_score:
            reason = soil_note or "Soil needs attention"
        else:
            reason = air_note or "Air needs attention"

    if pct >= 80:
        label = "Thriving"
    elif pct >= 50:
        label = "Okay"
    elif pct >= 25:
        label = "Fair"
    else:
        label = "Stressed"
    return pct, label, reason


def describe_family_view(plant_view, hvac, notes, data_mode="simulated"):
    status = plant_view.get("status")
    moist = plant_view.get("moisturePct")
    raw_temp = hvac.get("tempC")
    temp_c = float(raw_temp) if raw_temp is not None else None

    if status == "NO_DATA":
        hero_state = "waiting"
        hero_title = "Waiting for live cloud data"
        hero_body = "Live mode is active, and no cloud telemetry has arrived yet (values show N/A)."
        soil_label = "N/A"
    elif status == "FAULT":
        hero_state = "attention"
        hero_title = "Check my sensor wire"
        hero_body = "I cannot feel the soil clearly right now. Ask a grown-up to press my sensor plug in gently."
        soil_label = "Check wire"
    elif status == "WAIT" or moist is None:
        hero_state = "waiting"
        hero_title = "Waking up my plant sensor"
        hero_body = "Waiting for the next reading from the garden corner."
        soil_label = "Waiting"
    elif moist < 25.0:
        hero_state = "thirsty"
        hero_title = "I need a sip of water"
        hero_body = "My soil is dry today. Give me a gentle cup of water."
        soil_label = "Thirsty"
    elif moist <= 85.0:
        hero_state = "happy"
        hero_title = "I feel happy and hydrated"
        hero_body = "My soil moisture and room comfort look healthy right now."
        soil_label = "Hydrated"
    else:
        hero_state = "soaked"
        hero_title = "My soil is very wet"
        hero_body = "No more water needed for now. Let the soil rest and breathe."
        soil_label = "Very wet"

    if temp_c is None:
        comfort_label = "N/A"
    elif temp_c < 15.0:
        comfort_label = "Freezing"
    elif temp_c < 18.0:
        comfort_label = "Cool"
    elif temp_c <= 25.5:
        comfort_label = "Comfortable"
    elif temp_c <= 30.0:
        comfort_label = "Warm"
    else:
        comfort_label = "Very hot"

    plant_comfort_pct, plant_comfort_label, plant_comfort_reason = compute_plant_comfort(plant_view, hvac)

    if not notes:
        if data_mode == "live" and status == "NO_DATA":
            quiet_note = "Live stream is connected and waiting for incoming cloud packets."
        else:
            quiet_note = "Everything looks steady. No extra chores needed right now."
    else:
        quiet_note = notes[0]["message"]

    return {
        "heroState": hero_state,
        "heroTitle": hero_title,
        "heroBody": hero_body,
        "soilLabel": soil_label,
        "comfortLabel": comfort_label,
        "plantComfortPct": plant_comfort_pct,
        "plantComfortLabel": plant_comfort_label,
        "plantComfortReason": plant_comfort_reason,
        "quietNote": quiet_note,
    }


def log_actuator_event(actor, target, desired_value, applied_value):
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO actuator_events (ts_iso, actor, target, desired_value, applied_value) VALUES (?, ?, ?, ?, ?);",
            (now_iso, actor, target, str(desired_value), str(applied_value)),
        )
        conn.execute(
            "INSERT INTO audit_log (ts_iso, category, actor, detail) VALUES (?, 'control', ?, ?);",
            (now_iso, actor, f"{target} changed to {applied_value}"),
        )
        conn.commit()
    finally:
        conn.close()


def resolve_runtime_views(all_rows, valid_rows):
    secs_left = enforce_parent_expiry()
    latest = all_rows[-1] if all_rows else None
    last5_valid = [r["raw"] for r in valid_rows[-5:]]
    med5_raw = int(round(statistics.median(last5_valid))) if last5_valid else None
    med5_moist = (
        round(max(0.0, min(100.0, (med5_raw - RAW_DRY) / (RAW_WET - RAW_DRY) * 100.0)), 1)
        if med5_raw is not None
        else None
    )

    with STATE_LOCK:
        role_val = APP_STATE["role"]
        cloud_mode = APP_STATE["cloudMode"]
        op_mode = APP_STATE["operatingMode"]
        data_mode = "live" if op_mode == "real" else "simulated"
        plant_sc = APP_STATE["plantScenario"]
        hvac_sc = APP_STATE["hvacScenario"]
        last_cmd = dict(APP_STATE["lastCommand"])
        hvac_copy = dict(APP_STATE["hvac"])
        live_z1 = dict(APP_STATE["liveIngest"]["zone1"]) if APP_STATE["liveIngest"]["zone1"] else None
        live_z2 = dict(APP_STATE["liveIngest"]["zone2"]) if APP_STATE["liveIngest"]["zone2"] else None

    now_ep = time.time()
    kid_cd_left = max(0, int(math.ceil(float(hvac_copy.get("kidCooldownUntil", 0.0)) - now_ep))) if role_val != "parent" else 0

    if op_mode == "real":
        if live_z1 and (now_ep - live_z1.get("receivedAt", 0) <= 90):
            plant_view = {
                "status": live_z1.get("status", "OK"),
                "faultCode": live_z1.get("faultCode", "OK"),
                "moisturePct": live_z1.get("moisturePct"),
                "timestamp": live_z1.get("timestamp", "Live"),
            }
        elif latest and (now_ep - parse_ts_epoch(latest["timestamp"]) <= 90):
            if latest["sensorStatus"] != "OK":
                plant_view = {
                    "status": "FAULT",
                    "faultCode": latest["sensorStatus"],
                    "moisturePct": None,
                    "timestamp": latest["timestamp"],
                }
            else:
                plant_view = {
                    "status": "OK",
                    "faultCode": "OK",
                    "moisturePct": med5_moist if med5_moist is not None else latest["moisture"],
                    "timestamp": latest["timestamp"],
                }
        else:
            plant_view = {"status": "NO_DATA", "faultCode": "NO_DATA", "moisturePct": None, "timestamp": "N/A"}

        if live_z2 and (now_ep - live_z2.get("receivedAt", 0) <= 90):
            hvac_copy["tempC"] = live_z2.get("tempC")
            hvac_copy["humidity"] = live_z2.get("humidity")
            cmd_at = float(hvac_copy.get("lastCommandAt", 0.0))
            if live_z2.get("receivedAt", 0) > cmd_at or (now_ep - cmd_at) > 8.0:
                hvac_copy["fanPreset"] = live_z2.get("fanPreset", "off")
                if live_z2.get("fanPwm") is not None:
                    hvac_copy["fanPwm"] = int(live_z2["fanPwm"])
                hvac_copy["heatOn"] = bool(live_z2.get("heatOn", False))
                hvac_copy["redLedPct"] = int(live_z2.get("redLedPct", 0))
                hvac_copy["blueLedPct"] = int(live_z2.get("blueLedPct", 0))
                hvac_copy["hvacState"] = str(live_z2.get("hvacState", "idle"))
                if live_z2.get("targetTempC") is not None:
                    hvac_copy["targetTempC"] = float(live_z2["targetTempC"])
                hvac_copy["manualMode"] = bool(live_z2.get("manualMode", hvac_copy.get("hvacState") == "idle"))
        else:
            hvac_copy["tempC"] = None
            hvac_copy["humidity"] = None
            hvac_copy["redLedPct"] = 0
            hvac_copy["blueLedPct"] = 0
            hvac_copy["hvacState"] = "offline"
            hvac_copy["comfortMessage"] = "Waiting for live HVAC controller telemetry from cloud."
    else:
        if plant_sc and PLANT_SCENARIOS.get(plant_sc):
            sc = PLANT_SCENARIOS[plant_sc]
            plant_view = {
                "status": sc["status"],
                "faultCode": sc["faultCode"],
                "moisturePct": sc["moisturePct"],
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "forceOverWater": bool(sc.get("forceOverWater", False)),
            }
        elif latest and latest["sensorStatus"] != "OK":
            plant_view = {
                "status": "FAULT",
                "faultCode": latest["sensorStatus"],
                "moisturePct": None,
                "timestamp": latest["timestamp"],
            }
        elif latest:
            disp_moist = med5_moist if med5_moist is not None else latest["moisture"]
            plant_view = {
                "status": "OK",
                "faultCode": "OK",
                "moisturePct": disp_moist,
                "timestamp": latest["timestamp"],
            }
        else:
            plant_view = {"status": "WAIT", "faultCode": "NO_DATA", "moisturePct": None, "timestamp": "Waiting"}

    notes = evaluate_notifications(plant_view, hvac_copy, valid_rows)
    family_copy = describe_family_view(plant_view, hvac_copy, notes, data_mode=data_mode)
    shadow_doc = build_shadow_document(plant_view, hvac_copy, cloud_mode)
    with STATE_LOCK:
        buz_muted = bool(APP_STATE.get("buzzerMuted", False))
    moist_val = plant_view.get("moisturePct")
    buz_active = plant_view.get("status") == "OK" and moist_val is not None and (moist_val < 25.0 or moist_val > 95.0)
    if op_mode == "real" and plant_view.get("status") == "NO_DATA":
        buz_state = "N/A"
    elif buz_muted:
        buz_state = "muted"
    elif buz_active:
        buz_state = "active"
    else:
        buz_state = "quiet"
    return {
        "plant": plant_view,
        "buzzer": {
            "active": buz_active and not buz_muted,
            "muted": buz_muted,
            "state": buz_state,
            "intervalSec": 60,
        },
        "family": family_copy,
        "notifications": notes,
        "shadow": shadow_doc,
        "role": role_val,
        "parentSecondsLeft": secs_left,
        "kidCooldownLeft": kid_cd_left,
        "cloudMode": cloud_mode,
        "operatingMode": op_mode,
        "dataMode": data_mode,
        "plantScenario": plant_sc,
        "hvacScenario": hvac_sc,
        "hvac": hvac_copy,
        "lastCommand": last_cmd,
    }


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, code, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/live":
            all_rows = read_csv_rows()
            storage_stats = sync_csv_to_db(all_rows)
            valid_rows = [r for r in all_rows if r["sensorStatus"] == "OK"]
            resolved = resolve_runtime_views(all_rows, valid_rows)

            payload = {
                **resolved,
                "storage": storage_stats,
                "statsValid": compute_stats(valid_rows),
                "faultCount": len(all_rows) - len(valid_rows),
                "aws": {
                    "endpoint": "au7u0t2uhx26h-ats.iot.us-east-1.amazonaws.com:8883",
                    "thing": "LeafGuard_Hub_ESP32",
                    "topics": [
                        "home/zone1/telemetry",
                        "home/zone2/telemetry",
                        "home/zone2/command",
                        "$aws/things/LeafGuard_Hub_ESP32/shadow/update",
                    ],
                },
            }
            self._send_json(200, payload)
            return

        if path == "/api/notifications":
            all_rows = read_csv_rows()
            valid_rows = [r for r in all_rows if r["sensorStatus"] == "OK"]
            resolved = resolve_runtime_views(all_rows, valid_rows)
            conn = get_db()
            try:
                rules = [dict(r) for r in conn.execute("SELECT * FROM notification_rules ORDER BY rule_id").fetchall()]
                audits = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 12").fetchall()]
            finally:
                conn.close()
            self._send_json(200, {"active": resolved["notifications"], "rules": rules, "auditLog": audits})
            return

        if path == "/api/shadow":
            all_rows = read_csv_rows()
            valid_rows = [r for r in all_rows if r["sensorStatus"] == "OK"]
            resolved = resolve_runtime_views(all_rows, valid_rows)
            self._send_json(200, resolved["shadow"])
            return

        if path == "/api/history":
            qs = parse_qs(parsed.query)
            try:
                limit = max(10, min(1000, int(qs.get("limit", ["120"])[0])))
            except ValueError:
                limit = 120
            rows = read_csv_rows(limit=limit)
            self._send_json(200, {"rows": rows})
            return

        if path == "/api/export-csv":
            if not os.path.exists(CSV_PATH):
                self.send_error(404, "CSV not found")
                return
            with open(CSV_PATH, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="moisture_overnight_log.csv"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/":
            path = "/index.html"
        rel = path.lstrip("/")
        if ".." in rel:
            self.send_error(403)
            return
        file_path = os.path.join(BASE_DIR, rel)
        if not os.path.isfile(file_path):
            self.send_error(404)
            return
        mime, _ = mimetypes.guess_type(file_path)
        with open(file_path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            body = self._read_json()
        except Exception:
            self._send_json(400, {"error": "Invalid request body"})
            return

        if parsed.path == "/api/role":
            req_role = str(body.get("role", "child")).lower()
            if req_role == "child":
                with STATE_LOCK:
                    APP_STATE["role"] = "child"
                    APP_STATE["parentExpiresAt"] = 0.0
                self._send_json(200, {"role": "child", "parentSecondsLeft": 0})
                return
            if req_role == "parent":
                if str(body.get("pin", "")) != PARENT_PIN:
                    self._send_json(403, {"error": "Incorrect PIN. Please try again."})
                    return
                with STATE_LOCK:
                    APP_STATE["role"] = "parent"
                    APP_STATE["parentExpiresAt"] = time.time() + PARENT_SESSION_SEC
                log_actuator_event("parent_pin_ui", "parent_session", "parent (5m)", "unlocked for 300s")
                self._send_json(200, {"role": "parent", "parentSecondsLeft": int(PARENT_SESSION_SEC)})
                return
            self._send_json(400, {"error": "Unknown role"})
            return

        if parsed.path == "/api/hvac/nudge":
            feeling = str(body.get("feeling", body.get("direction", ""))).lower()
            feeling_map = {"warmer": "cold", "cooler": "hot"}
            feeling = feeling_map.get(feeling, feeling)
            if feeling not in ("cold", "hot"):
                self._send_json(400, {"error": "Invalid comfort choice. Use cold or hot."})
                return
            now_ep = time.time()
            with STATE_LOCK:
                hvac = APP_STATE["hvac"]
                is_parent = APP_STATE["role"] == "parent"
                cd_left = max(0, int(math.ceil(float(hvac.get("kidCooldownUntil", 0.0)) - now_ep)))
                if not is_parent and cd_left > 0:
                    self._send_json(200, {
                        "ok": False,
                        "cooldownLeft": cd_left,
                        "targetTempC": hvac["targetTempC"],
                        "comfortMessage": f"Already adjusting for you. Try again in {cd_left}s.",
                        "hvac": dict(hvac),
                    })
                    return

                op_mode = APP_STATE["operatingMode"]
                cur_temp = hvac.get("tempC") if op_mode != "real" else (
                    APP_STATE["liveIngest"]["zone2"].get("tempC") if APP_STATE["liveIngest"].get("zone2") else None
                )

                # Smart relative target calculation (never stackable +1/+1)
                if feeling == "cold":
                    if cur_temp is not None and float(cur_temp) < 16.0:
                        target = 22.5
                    else:
                        base_val = float(cur_temp) if cur_temp is not None else float(hvac.get("targetTempC", 22.0))
                        target = min(26.0, round(base_val + 2.0, 1))
                else:
                    if cur_temp is not None and float(cur_temp) > 28.0:
                        target = 21.5
                    else:
                        base_val = float(cur_temp) if cur_temp is not None else float(hvac.get("targetTempC", 22.0))
                        target = max(18.0, round(base_val - 2.0, 1))

                was_manual = bool(hvac.get("manualMode", False))
                hvac["targetTempC"] = target
                hvac["manualMode"] = was_manual
                hvac["occupied"] = True
                hvac["ecoMode"] = False
                hvac["irPresentSince"] = None
                hvac["irClearSince"] = None
                hvac["lastCommandAt"] = now_ep
                if not is_parent:
                    hvac["kidCooldownUntil"] = now_ep + KID_COOLDOWN_SEC

                err = (target - float(cur_temp)) if cur_temp is not None else (2.0 if feeling == "cold" else -2.0)
                if was_manual:
                    live_z2 = APP_STATE["liveIngest"].get("zone2") or {}
                    cur_fan = int(live_z2.get("fanPwm") if live_z2.get("fanPwm") is not None else (hvac.get("fanPwm") or 0))
                    cur_heat = bool(live_z2.get("heatOn") if "heatOn" in live_z2 else hvac.get("heatOn", False))
                    msg = f"Target updated to {target:.1f} \u00b0C (Manual mode preserved)."
                    cmd_payload = {
                        "mode": "manual",
                        "feeling": feeling,
                        "targetTempC": target,
                        "fan": cur_fan,
                        "heat": cur_heat,
                    }
                else:
                    if op_mode == "real":
                        msg = f"Sent smart target {target:.1f} \u00b0C to real HVAC controller."
                    elif abs(err) <= 0.25:
                        hvac["redLedPct"] = 0
                        hvac["blueLedPct"] = 0
                        hvac["heatOn"] = False
                        hvac["fanPwm"] = 0
                        hvac["fanPreset"] = "off"
                        hvac["hvacState"] = "goal_reached"
                        msg = f"Goal reached ({target:.1f} \u00b0C). Central HVAC is resting."
                    elif err > 0:
                        intensity = min(100, max(20, int(round(err * 18))))
                        hvac["redLedPct"] = intensity
                        hvac["blueLedPct"] = 0
                        hvac["heatOn"] = True
                        hvac["fanPwm"] = 0
                        hvac["fanPreset"] = "off"
                        hvac["hvacState"] = "heating"
                        msg = f"Central heating active ({intensity}%) from {float(cur_temp):.1f} \u00b0C toward {target:.1f} \u00b0C."
                    else:
                        intensity = min(100, max(20, int(round(abs(err) * 18))))
                        hvac["blueLedPct"] = intensity
                        hvac["redLedPct"] = 0
                        hvac["heatOn"] = False
                        hvac["fanPwm"] = int(round(intensity * 2.55))
                        hvac["fanPreset"] = "high" if intensity > 70 else ("medium" if intensity > 40 else "low")
                        hvac["hvacState"] = "cooling"
                        msg = f"Central cooling active ({intensity}%) from {float(cur_temp):.1f} \u00b0C toward {target:.1f} \u00b0C."
                    cmd_payload = {"feeling": feeling, "targetTempC": target}

                hvac["comfortMessage"] = msg
                cmd_obj = {"topic": "home/zone2/command", "payload": cmd_payload}
                APP_STATE["lastCommand"] = cmd_obj
                publish_aws_mqtt_async("home/zone2/command", cmd_obj["payload"])
                resp = {
                    "ok": True,
                    "feeling": feeling,
                    "cooldownLeft": 0 if is_parent else int(KID_COOLDOWN_SEC),
                    "targetTempC": target,
                    "comfortMessage": msg,
                    "hvac": dict(hvac),
                }
            log_actuator_event("family_comfort", "target_temp", feeling, f"target={target:.1f} C")
            self._send_json(200, resp)
            return

        if parsed.path == "/api/debug/mode":
            req_op = str(body.get("operatingMode", "")).lower()
            legacy_dm = str(body.get("dataMode", "")).lower()
            if not req_op:
                req_op = "real" if legacy_dm == "live" else "emulated"
            if req_op not in ("real", "emulated", "static_mock"):
                self._send_json(400, {"error": "Invalid operatingMode. Use real, emulated, or static_mock."})
                return
            with STATE_LOCK:
                APP_STATE["operatingMode"] = req_op
                APP_STATE["dataMode"] = "live" if req_op == "real" else "simulated"
                if req_op == "real":
                    APP_STATE["plantScenario"] = None
                    APP_STATE["hvacScenario"] = None
                elif req_op == "emulated":
                    APP_STATE["hvac"]["manualMode"] = False
            log_actuator_event("debug_panel", "operating_mode", req_op, req_op)
            self._send_json(200, {"ok": True, "operatingMode": req_op, "dataMode": APP_STATE["dataMode"]})
            return

        if parsed.path == "/api/debug/zone2-mode":
            z2_mode = str(body.get("mode", "")).lower()
            if z2_mode not in ("auto", "manual"):
                self._send_json(400, {"error": "Invalid mode. Use auto or manual."})
                return
            is_manual = z2_mode == "manual"
            with STATE_LOCK:
                APP_STATE["hvac"]["manualMode"] = is_manual
                APP_STATE["hvac"]["lastCommandAt"] = time.time()
                if APP_STATE["liveIngest"].get("zone2"):
                    APP_STATE["liveIngest"]["zone2"]["manualMode"] = is_manual
            publish_aws_mqtt_async("home/zone2/command", {"mode": z2_mode})
            log_actuator_event("debug_panel", "zone2_mode", z2_mode, z2_mode)
            self._send_json(200, {"ok": True, "mode": z2_mode, "manualMode": is_manual})
            return

        if parsed.path == "/api/debug/scenario":
            domain = str(body.get("domain", "")).lower()
            sc_id = str(body.get("scenario", "")).lower()
            if domain == "plant":
                if sc_id not in PLANT_SCENARIOS:
                    self._send_json(400, {"error": "Unknown plant scenario"})
                    return
                with STATE_LOCK:
                    if APP_STATE["operatingMode"] == "real":
                        APP_STATE["operatingMode"] = "emulated"
                    APP_STATE["dataMode"] = "simulated"
                    APP_STATE["plantScenario"] = None if sc_id == "live_csv" else sc_id
                if sc_id in ("thirsty", "flooding", "deadzone"):
                    publish_aws_mqtt_async("home/zone1/buzzer", "on")
                else:
                    publish_aws_mqtt_async("home/zone1/buzzer", "off")
                log_actuator_event("debug_panel", "plant_scenario", sc_id, sc_id)
                self._send_json(200, {"ok": True, "domain": "plant", "scenario": sc_id})
                return
            if domain == "hvac":
                if sc_id not in HVAC_SCENARIOS:
                    self._send_json(400, {"error": "Unknown hvac scenario"})
                    return
                cfg = HVAC_SCENARIOS[sc_id]
                with STATE_LOCK:
                    if APP_STATE["operatingMode"] == "real":
                        APP_STATE["operatingMode"] = "emulated"
                    APP_STATE["dataMode"] = "simulated"
                    APP_STATE["hvacScenario"] = sc_id
                    APP_STATE["hvac"].update(cfg)
                    APP_STATE["hvac"]["targetTempC"] = 22.0
                    APP_STATE["hvac"]["kidCooldownUntil"] = 0.0
                    cur_t = float(cfg["tempC"])
                    err = 22.0 - cur_t
                    if abs(err) <= 0.25:
                        APP_STATE["hvac"]["redLedPct"] = 0
                        APP_STATE["hvac"]["blueLedPct"] = 0
                        APP_STATE["hvac"]["hvacState"] = "goal_reached"
                        APP_STATE["hvac"]["comfortMessage"] = "Goal reached (22.0 \u00b0C). Central HVAC is resting."
                    elif err > 0:
                        intensity = min(100, max(20, int(round(err * 18))))
                        APP_STATE["hvac"]["redLedPct"] = intensity
                        APP_STATE["hvac"]["blueLedPct"] = 0
                        APP_STATE["hvac"]["hvacState"] = "heating"
                        APP_STATE["hvac"]["comfortMessage"] = (
                            f"Central heating ({intensity}%) warming from {cur_t:.1f} \u00b0C toward 22.0 \u00b0C."
                            if APP_STATE["operatingMode"] == "emulated"
                            else f"Static mock frozen at {cur_t:.1f} \u00b0C (no thermal ramp)."
                        )
                    else:
                        intensity = min(100, max(20, int(round(abs(err) * 18))))
                        APP_STATE["hvac"]["blueLedPct"] = intensity
                        APP_STATE["hvac"]["redLedPct"] = 0
                        APP_STATE["hvac"]["hvacState"] = "cooling"
                        APP_STATE["hvac"]["comfortMessage"] = (
                            f"Central cooling ({intensity}%) cooling from {cur_t:.1f} \u00b0C toward 22.0 \u00b0C."
                            if APP_STATE["operatingMode"] == "emulated"
                            else f"Static mock frozen at {cur_t:.1f} \u00b0C (no thermal ramp)."
                        )
                if sc_id in ("nuclear_winter", "nuke_heatwave"):
                    publish_aws_mqtt_async("home/zone1/buzzer", "on")
                else:
                    publish_aws_mqtt_async("home/zone1/buzzer", "off")
                log_actuator_event("debug_panel", "hvac_scenario", sc_id, f"{cfg['tempC']} C")
                self._send_json(200, {"ok": True, "domain": "hvac", "scenario": sc_id, "operatingMode": APP_STATE["operatingMode"]})
                return
            self._send_json(400, {"error": "Unknown domain"})
            return

        if parsed.path == "/api/ingest":
            if body.get("clear"):
                with STATE_LOCK:
                    APP_STATE["liveIngest"]["zone1"] = None
                    APP_STATE["liveIngest"]["zone2"] = None
                self._send_json(200, {"ok": True, "cleared": True})
                return
            zone, now_iso = apply_live_ingest(body)
            self._send_json(200, {"ok": True, "zone": zone, "timestamp": now_iso})
            return

        if parsed.path == "/api/cloud-mode":
            mode = str(body.get("cloudMode", "local"))
            if mode not in ("local", "aws_ready"):
                self._send_json(400, {"error": "Invalid cloudMode"})
                return
            with STATE_LOCK:
                APP_STATE["cloudMode"] = mode
            log_actuator_event("parent_pin_ui", "cloud_mode", mode, mode)
            self._send_json(200, {"cloudMode": mode})
            return

        if parsed.path == "/api/buzzer":
            enforce_parent_expiry()
            with STATE_LOCK:
                is_parent = APP_STATE["role"] == "parent" or str(body.get("pin", "")) == PARENT_PIN
                if not is_parent:
                    self._send_json(403, {"error": "Home PIN required to mute backup buzzer."})
                    return
                muted = bool(body.get("muted", False))
                APP_STATE["buzzerMuted"] = muted
            log_actuator_event("parent_pin_ui", "buzzer_mute", str(muted), "muted" if muted else "armed")
            self._send_json(200, {"ok": True, "muted": muted})
            return

        if parsed.path == "/api/command":
            enforce_parent_expiry()
            with STATE_LOCK:
                is_parent = APP_STATE["role"] == "parent" or str(body.get("pin", "")) == PARENT_PIN
                if not is_parent:
                    self._send_json(403, {"error": "Parent PIN required before changing room controls."})
                    return

                hvac = APP_STATE["hvac"]
                hvac["lastCommandAt"] = time.time()
                if "minTempC" in body or "maxTempC" in body:
                    min_v = max(10.0, min(34.0, round(float(body.get("minTempC", hvac.get("minTempC", 18.0))), 1)))
                    max_v = max(min_v + 0.5, min(35.0, round(float(body.get("maxTempC", hvac.get("maxTempC", 28.0))), 1)))
                    hvac["minTempC"] = min_v
                    hvac["maxTempC"] = max_v
                    hvac["manualMode"] = False
                    hvac["comfortMessage"] = f"Comfort range set: {min_v:.1f} \u00b0C to {max_v:.1f} \u00b0C (Auto)."
                    mqtt_payload = {"mode": "auto", "minTempC": min_v, "maxTempC": max_v}
                    target_desc = "temp_bounds"
                    val_desc = f"min={min_v:.1f} C, max={max_v:.1f} C"
                elif "targetTempC" in body:
                    target_val = max(10.0, min(35.0, round(float(body["targetTempC"]), 1)))
                    was_manual = bool(hvac.get("manualMode", False))
                    hvac["targetTempC"] = target_val
                    if was_manual:
                        live_z2 = APP_STATE["liveIngest"].get("zone2") or {}
                        cur_fan = int(live_z2.get("fanPwm") if live_z2.get("fanPwm") is not None else (hvac.get("fanPwm") or 0))
                        cur_heat = bool(live_z2.get("heatOn") if "heatOn" in live_z2 else hvac.get("heatOn", False))
                        hvac["manualMode"] = True
                        hvac["comfortMessage"] = f"Parent target {target_val:.1f} \u00b0C (Manual mode preserved)."
                        mqtt_payload = {
                            "mode": "manual",
                            "targetTempC": target_val,
                            "fan": cur_fan,
                            "heat": cur_heat,
                        }
                    else:
                        hvac["manualMode"] = False
                        err = target_val - float(hvac.get("tempC") or target_val)
                        if abs(err) <= 0.25:
                            hvac["redLedPct"] = 0
                            hvac["blueLedPct"] = 0
                            hvac["heatOn"] = False
                            hvac["fanPwm"] = 0
                            hvac["fanPreset"] = "off"
                            hvac["hvacState"] = "goal_reached"
                            hvac["comfortMessage"] = f"Goal reached ({target_val:.1f} \u00b0C). Central HVAC is resting."
                        elif err > 0:
                            intensity = min(100, max(20, int(round(err * 18))))
                            hvac["redLedPct"] = intensity
                            hvac["blueLedPct"] = 0
                            hvac["heatOn"] = True
                            hvac["fanPwm"] = 0
                            hvac["fanPreset"] = "off"
                            hvac["hvacState"] = "heating"
                            hvac["comfortMessage"] = f"Parent target {target_val:.1f} \u00b0C: heating ({intensity}%)."
                        else:
                            intensity = min(100, max(20, int(round(abs(err) * 18))))
                            hvac["blueLedPct"] = intensity
                            hvac["redLedPct"] = 0
                            hvac["heatOn"] = False
                            hvac["fanPwm"] = int(round(intensity * 2.55))
                            hvac["fanPreset"] = "high" if intensity > 70 else ("medium" if intensity > 40 else "low")
                            hvac["hvacState"] = "cooling"
                            hvac["comfortMessage"] = f"Parent target {target_val:.1f} \u00b0C: cooling ({intensity}%)."
                        mqtt_payload = {"mode": "auto", "targetTempC": target_val}
                    target_desc = "parent_target"
                    val_desc = f"target={target_val:.1f} C"
                elif "ecoMode" in body:
                    eco = bool(body["ecoMode"])
                    hvac["ecoMode"] = eco
                    hvac["manualMode"] = False
                    if eco:
                        hvac["minTempC"] = ECO_MIN_C
                        hvac["maxTempC"] = ECO_MAX_C
                        hvac["comfortMessage"] = f"Eco Mode active ({ECO_MIN_C:.1f}–{ECO_MAX_C:.1f} \u00b0C deadband)."
                        mqtt_payload = {"mode": "auto", "minTempC": ECO_MIN_C, "maxTempC": ECO_MAX_C}
                    else:
                        hvac["comfortMessage"] = f"Normal Auto comfort resumed (target {hvac['targetTempC']:.1f} \u00b0C)."
                        mqtt_payload = {"mode": "auto", "targetTempC": hvac["targetTempC"]}
                    target_desc = "eco_mode"
                    val_desc = "eco" if eco else "normal"
                elif str(body.get("mode", "")).lower() == "auto" or str(body.get("fanPreset", "")).lower() == "auto":
                    hvac["manualMode"] = False
                    hvac["ecoMode"] = False
                    hvac["fanPreset"] = "off"
                    hvac["fanPwm"] = 0
                    hvac["heatOn"] = False
                    hvac["redLedPct"] = 0
                    hvac["blueLedPct"] = 0
                    hvac["hvacState"] = "idle"
                    mqtt_payload = {"mode": "auto"}
                    target_desc = "auto_climate"
                    val_desc = "auto (Human priority + plant risk alert)"
                else:
                    self._send_json(400, {"error": "Unsupported command. Use targetTempC, minTempC/maxTempC, ecoMode, or mode='auto'."})
                    return

                cmd_obj = {"topic": "home/zone2/command", "payload": mqtt_payload}
                APP_STATE["lastCommand"] = cmd_obj
                publish_aws_mqtt_async("home/zone2/command", mqtt_payload)
                resp = {"ok": True, "hvac": dict(hvac), "awsCommand": cmd_obj}

            log_actuator_event("parent_pin_ui", target_desc, json.dumps(mqtt_payload), val_desc)
            self._send_json(200, resp)
            return

        self._send_json(404, {"error": "Not found"})


def thermal_emulation_loop():
    while True:
        time.sleep(1.0)
        with STATE_LOCK:
            if APP_STATE["operatingMode"] != "emulated":
                continue
            hvac = APP_STATE["hvac"]
            if hvac.get("manualMode"):
                continue
            cur_t = hvac.get("tempC")
            target_t = hvac.get("targetTempC")
            if cur_t is None or target_t is None:
                continue
            cur_f = float(cur_t)
            tgt_f = float(target_t)
            eco_active = bool(hvac.get("ecoMode", False) or (hvac.get("occupied") is False))
            if eco_active:
                if ECO_MIN_C <= cur_f <= ECO_MAX_C:
                    hvac["redLedPct"] = 0
                    hvac["blueLedPct"] = 0
                    hvac["fanPwm"] = 0
                    hvac["fanPreset"] = "off"
                    hvac["heatOn"] = False
                    hvac["hvacState"] = "idle"
                    hvac["comfortMessage"] = f"Eco Mode resting ({ECO_MIN_C:.0f}–{ECO_MAX_C:.0f} \u00b0C deadband)."
                    continue
                tgt_f = max(15.0, ECO_MIN_C) if cur_f < ECO_MIN_C else min(30.0, ECO_MAX_C)
            err = tgt_f - cur_f
            if abs(err) <= 0.25:
                hvac["tempC"] = round(tgt_f, 1)
                hvac["redLedPct"] = 0
                hvac["blueLedPct"] = 0
                hvac["fanPwm"] = 0
                hvac["fanPreset"] = "off"
                hvac["heatOn"] = False
                hvac["hvacState"] = "goal_reached"
                hvac["comfortMessage"] = f"Goal reached ({tgt_f:.1f} \u00b0C). Central HVAC is resting."
            elif err > 0.25:
                intensity = min(100, max(20, int(round(err * 18))))
                step = min(err, max(0.35, err * 0.16))
                new_t = round(cur_f + step, 1)
                hvac["tempC"] = new_t
                hvac["redLedPct"] = intensity
                hvac["blueLedPct"] = 0
                hvac["heatOn"] = True
                hvac["fanPwm"] = 0
                hvac["fanPreset"] = "off"
                hvac["hvacState"] = "heating"
                hvac["comfortMessage"] = f"Central heating ({intensity}%) warming from {new_t:.1f} \u00b0C toward {tgt_f:.1f} \u00b0C."
            else:
                abs_e = abs(err)
                intensity = min(100, max(20, int(round(abs_e * 18))))
                step = min(abs_e, max(0.35, abs_e * 0.16))
                new_t = round(cur_f - step, 1)
                hvac["tempC"] = new_t
                hvac["blueLedPct"] = intensity
                hvac["redLedPct"] = 0
                hvac["heatOn"] = False
                hvac["fanPwm"] = int(round(intensity * 2.55))
                hvac["fanPreset"] = "high" if intensity > 70 else ("medium" if intensity > 40 else "low")
                hvac["hvacState"] = "cooling"
                hvac["comfortMessage"] = f"Central cooling ({intensity}%) cooling from {new_t:.1f} \u00b0C toward {tgt_f:.1f} \u00b0C."


def apply_live_ingest(body):
    now_ep = time.time()
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    raw_zone = str(body.get("zone", body.get("z", "1"))).lower().strip()
    zone = 2 if raw_zone in ("2", "zone2", "z2") else 1
    with STATE_LOCK:
        if zone == 1:
            raw_status = str(body.get("sensorStatus", body.get("sensor_status", "OK")))
            moist_val = body.get("moisturePct")
            if moist_val is None:
                moist_val = body.get("moisture_pct")
            if moist_val is None:
                moist_val = body.get("m")
            if moist_val is not None:
                moist_val = float(moist_val)
                if moist_val < 0:
                    raw_status = "FAULT_FLOATING_VREF2" if raw_status == "OK" else raw_status
                    moist_val = None
            ui_status = "OK" if raw_status == "OK" else "FAULT"
            APP_STATE["liveIngest"]["zone1"] = {
                "status": ui_status,
                "faultCode": raw_status,
                "moisturePct": moist_val,
                "timestamp": now_iso,
                "receivedAt": now_ep,
            }
        else:
            temp_val = body.get("tempC")
            if temp_val is None:
                temp_val = body.get("temp_c")
            if temp_val is None:
                temp_val = body.get("t")
            if temp_val is not None:
                temp_val = float(temp_val)
            hum_val = body.get("humidity")
            if hum_val is None:
                hum_val = body.get("h")
            if hum_val is not None:
                hum_val = float(hum_val)
            tgt_val = body.get("targetTempC")
            if tgt_val is None:
                tgt_val = body.get("tgt")
            if tgt_val is not None:
                tgt_val = float(tgt_val)
            fan_pwm = body.get("fanPwm")
            if fan_pwm is None:
                fan_pwm = body.get("fan")
            if fan_pwm is not None:
                fan_pwm = int(float(fan_pwm))
            occ_raw = body.get("occupied", body.get("occ"))
            if isinstance(occ_raw, bool):
                occ_val = occ_raw
            elif isinstance(occ_raw, (int, float)):
                occ_val = (int(occ_raw) != 0)
            elif isinstance(occ_raw, str):
                occ_s = occ_raw.strip().lower()
                if occ_s in ("1", "true", "yes", "occupied"):
                    occ_val = True
                elif occ_s in ("0", "false", "no", "vacant", ""):
                    occ_val = False
                else:
                    occ_val = None
            else:
                occ_val = None

            hvac = APP_STATE["hvac"]
            if occ_val is not None:
                hvac["occupied"] = occ_val
                hvac["irPresentSince"] = None
                hvac["irClearSince"] = None

            hvac_st = str(body.get("hvacState", body.get("hvac_state", body.get("st", "idle"))))
            mode_raw = str(body.get("mode", "")).strip().lower()
            if mode_raw in ("auto", "manual"):
                is_manual = (mode_raw == "manual")
                hvac["manualMode"] = is_manual
            elif hvac_st.lower() == "manual":
                is_manual = True
                hvac["manualMode"] = True
            else:
                is_manual = bool(hvac.get("manualMode", False))

            heat_raw = body.get("heatOn", body.get("heat_on", body.get("heat", False)))
            if isinstance(heat_raw, bool):
                heat_bool = heat_raw
            elif isinstance(heat_raw, (int, float)):
                heat_bool = (int(heat_raw) != 0)
            elif isinstance(heat_raw, str):
                heat_bool = heat_raw.strip().lower() in ("1", "true", "yes", "on")
            else:
                heat_bool = bool(heat_raw)

            red_raw = int(float(body.get("redLedPct", body.get("red_pct", body.get("red", 0))) or 0))
            if red_raw == 1 or (red_raw == 0 and heat_bool):
                red_pct = 100
            else:
                red_pct = max(0, min(100, red_raw))

            blue_raw = int(float(body.get("blueLedPct", body.get("blue_pct", body.get("blue", 0))) or 0))
            if fan_pwm is not None and fan_pwm > 0:
                blue_pct = min(100, max(1, int(round(fan_pwm / 2.55))))
            elif blue_raw == 1:
                blue_pct = 100
            else:
                blue_pct = max(0, min(100, blue_raw))

            APP_STATE["liveIngest"]["zone2"] = {
                "tempC": temp_val,
                "humidity": hum_val,
                "targetTempC": tgt_val,
                "occupied": hvac.get("occupied"),
                "fanPwm": fan_pwm,
                "fanPreset": str(body.get("fanPreset", "off")),
                "heatOn": heat_bool,
                "redLedPct": red_pct,
                "blueLedPct": blue_pct,
                "hvacState": hvac_st,
                "manualMode": is_manual,
                "receivedAt": now_ep,
            }
    return zone, now_iso


def aws_mqtt_subscriber_loop():
    if paho_mqtt is None or AWS_IOT_CFG is None:
        return
    while True:
        try:
            with tempfile.TemporaryDirectory() as td:
                ca_p = os.path.join(td, "ca.pem")
                crt_p = os.path.join(td, "crt.pem")
                key_p = os.path.join(td, "key.pem")
                with open(ca_p, "w", encoding="utf-8") as f:
                    f.write(AWS_IOT_CFG["ca"])
                with open(crt_p, "w", encoding="utf-8") as f:
                    f.write(AWS_IOT_CFG["crt"])
                with open(key_p, "w", encoding="utf-8") as f:
                    f.write(AWS_IOT_CFG["key"])

                cli = paho_mqtt.Client(paho_mqtt.CallbackAPIVersion.VERSION2, client_id="leafguard-webapp-sub")
                cli.tls_set(ca_certs=ca_p, certfile=crt_p, keyfile=key_p, tls_version=ssl.PROTOCOL_TLS_CLIENT)

                def _on_connect(c, u, fl, rc, props=None):
                    global AWS_MQTT_CLIENT
                    with AWS_MQTT_LOCK:
                        AWS_MQTT_CLIENT = c
                    print(f"[AWS MQTT SUB] connected rc={rc}", flush=True)
                    c.subscribe("home/zone1/telemetry", qos=0)
                    c.subscribe("home/zone2/telemetry", qos=0)
                    c.subscribe("$aws/things/LeafGuard_Hub_ESP32/shadow/update/accepted", qos=0)

                def _on_disconnect(c, u, fl, rc, props=None):
                    global AWS_MQTT_CLIENT
                    with AWS_MQTT_LOCK:
                        if AWS_MQTT_CLIENT is c:
                            AWS_MQTT_CLIENT = None

                def _on_message(c, u, msg):
                    try:
                        data = json.loads(msg.payload.decode("utf-8", "ignore"))
                        if "shadow/update/accepted" in msg.topic:
                            rep = data.get("state", {}).get("reported", {})
                            if "moisture_pct" in rep or "sensor_status" in rep:
                                apply_live_ingest({
                                    "zone": 1,
                                    "moisture_pct": rep.get("moisture_pct"),
                                    "sensor_status": rep.get("sensor_status", "OK"),
                                })
                            if "room_temp_c" in rep:
                                apply_live_ingest({
                                    "zone": 2,
                                    "temp_c": rep.get("room_temp_c"),
                                    "occupied": rep.get("occupied"),
                                    "fan": rep.get("fan_pwm", 0),
                                    "heat": rep.get("heater_on", False),
                                })
                            return
                        if "zone" not in data and "z" not in data:
                            data["zone"] = 2 if "zone2" in msg.topic else 1
                        z, ts_iso = apply_live_ingest(data)
                        print(f"[AWS MQTT SUB] ingested zone{z} at {ts_iso}: {data}", flush=True)
                    except Exception as exc:
                        print(f"[AWS MQTT SUB] parse error: {exc}", flush=True)

                cli.on_connect = _on_connect
                cli.on_disconnect = _on_disconnect
                cli.on_message = _on_message
                cli.connect(AWS_IOT_CFG["endpoint"], 8883, keepalive=30)
                cli.loop_forever()
        except Exception as exc:
            with AWS_MQTT_LOCK:
                AWS_MQTT_CLIENT = None
            print(f"[AWS MQTT SUB] reconnecting in 5s: {exc}", flush=True)
            time.sleep(5.0)


def main():
    init_db()
    t = threading.Thread(target=thermal_emulation_loop, daemon=True)
    t.start()
    t_aws = threading.Thread(target=aws_mqtt_subscriber_loop, daemon=True)
    t_aws.start()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    print(f"LeafPulse Dashboard running on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
