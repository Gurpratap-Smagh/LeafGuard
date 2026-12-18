import concurrent.futures
import http.client
import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8080"


def req(method, path, body=None):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return e.code, parsed


def raw_post(path, raw_bytes):
    r = urllib.request.Request(
        BASE + path,
        data=raw_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


def alert_ids(live_payload):
    return {n["id"] for n in live_payload.get("notifications", [])}


def wait_until(pred, timeout_s=45.0, poll_s=1.0):
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        _, last = req("GET", "/api/live")
        if pred(last):
            return True, last
        time.sleep(poll_s)
    return False, last


def reset_clean():
    req("POST", "/api/ingest", {"clear": True})
    req("POST", "/api/role", {"role": "child"})
    req("POST", "/api/debug/mode", {"operatingMode": "emulated"})
    req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "live_csv"})
    req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "normal"})
    req("POST", "/api/command", {"pin": "6677", "targetTempC": 22.0})
    req("POST", "/api/role", {"role": "child"})


def run_all():
    results = []

    def record(name, ok, detail=""):
        results.append((name, ok, detail))
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}: {detail}", flush=True)

    try:
        # 1. Nuclear Winter (-18 C) Full Auto-Recovery in Mode 2
        req("POST", "/api/debug/mode", {"operatingMode": "emulated"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "nuclear_winter"})
        _, live0 = req("GET", "/api/live")
        h0 = live0["hvac"]
        ok_start = (h0["redLedPct"] == 100 and h0["hvacState"] == "heating" and "climate_stress" in alert_ids(live0))
        ok_mid, live_mid = wait_until(
            lambda d: d["hvac"]["tempC"] is not None and d["hvac"]["tempC"] >= 17.0 and "climate_stress" not in alert_ids(d),
            timeout_s=35.0,
            poll_s=1.0,
        )
        ok_end, live_end = wait_until(
            lambda d: d["hvac"]["hvacState"] == "goal_reached" and d["hvac"]["redLedPct"] == 0 and d["hvac"]["blueLedPct"] == 0 and abs(d["hvac"]["tempC"] - 22.0) <= 0.25,
            timeout_s=45.0,
            poll_s=1.0,
        )
        record(
            "1_nuclear_winter_auto_recovery",
            ok_start and ok_mid and ok_end,
            f"start_red={h0['redLedPct']}, mid_temp={live_mid['hvac']['tempC']}, final_state={live_end['hvac']['hvacState']}, final_temp={live_end['hvac']['tempC']}, final_red={live_end['hvac']['redLedPct']}",
        )

        # 2. Nuke Heatwave (48.5 C) Auto-Recovery in Mode 2
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "nuke_heatwave"})
        _, hw0 = req("GET", "/api/live")
        ok_hw_start = (hw0["hvac"]["blueLedPct"] == 100 and hw0["hvac"]["hvacState"] == "cooling" and "climate_stress" in alert_ids(hw0))
        ok_hw_end, hw_end = wait_until(
            lambda d: d["hvac"]["hvacState"] == "goal_reached" and d["hvac"]["blueLedPct"] == 0 and abs(d["hvac"]["tempC"] - 22.0) <= 0.25,
            timeout_s=45.0,
            poll_s=1.0,
        )
        record(
            "2_nuke_heatwave_auto_recovery",
            ok_hw_start and ok_hw_end,
            f"start_blue={hw0['hvac']['blueLedPct']}, final_state={hw_end['hvac']['hvacState']}, final_temp={hw_end['hvac']['tempC']}, final_blue={hw_end['hvac']['blueLedPct']}",
        )

        # 3. Mid-Ramp Freeze (Emulated -> Static Mock)
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "nuclear_winter"})
        req("POST", "/api/debug/mode", {"operatingMode": "static_mock"})
        _, sm1 = req("GET", "/api/live")
        time.sleep(2.5)
        _, sm2 = req("GET", "/api/live")
        record(
            "3_mid_ramp_freeze_static_mock",
            sm1["hvac"]["tempC"] == sm2["hvac"]["tempC"] and sm2["operatingMode"] == "static_mock",
            f"t1={sm1['hvac']['tempC']} == t2={sm2['hvac']['tempC']}",
        )

        # 4. Mode 1 (Real Hardware) N/A Handling & Safe Nudge
        req("POST", "/api/ingest", {"clear": True})
        req("POST", "/api/debug/mode", {"operatingMode": "real"})
        _, r1 = req("GET", "/api/live")
        st_nudge, rn = req("POST", "/api/hvac/nudge", {"feeling": "cold"})
        record(
            "4_real_mode_na_and_nudge",
            (
                r1["hvac"]["tempC"] is None
                and r1["plant"]["moisturePct"] is None
                and r1["hvac"]["redLedPct"] == 0
                and r1["hvac"]["blueLedPct"] == 0
                and r1["hvac"]["hvacState"] == "offline"
                and st_nudge == 200
            ),
            f"plant={r1['plant']['status']}, hvacState={r1['hvac']['hvacState']}, nudge_http={st_nudge}",
        )

        # 5. Mode 1 Live Ingest replaces N/A
        req("POST", "/api/ingest", {"zone": 1, "moisturePct": 20.0, "sensorStatus": "OK"})
        req("POST", "/api/ingest", {"zone": 2, "tempC": 12.0, "occupied": True, "redLedPct": 85, "hvacState": "heating", "heatOn": True})
        _, ing = req("GET", "/api/live")
        ids = alert_ids(ing)
        record(
            "5_real_mode_live_ingest",
            (
                ing["plant"]["moisturePct"] == 20.0
                and ing["hvac"]["tempC"] == 12.0
                and ing["hvac"]["redLedPct"] == 85
                and ing["buzzer"]["active"] is True
                and {"thirsty_plant", "buzzer_backup", "climate_stress"}.issubset(ids)
            ),
            f"moist={ing['plant']['moisturePct']}, temp={ing['hvac']['tempC']}, buzzer={ing['buzzer']['state']}, alerts={sorted(ids)}",
        )

        # 6. Kid Butterfly-Click Spam Protection (8 rapid clicks)
        req("POST", "/api/role", {"role": "child"})
        req("POST", "/api/debug/mode", {"operatingMode": "emulated"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "normal"})
        _, first = req("POST", "/api/hvac/nudge", {"feeling": "cold"})
        spams = [req("POST", "/api/hvac/nudge", {"feeling": "cold"})[1] for _ in range(7)]
        ok_spam = (
            first.get("ok") is True
            and abs(first.get("targetTempC", 0) - 24.5) <= 1.0
            and all(s.get("ok") is False and s.get("cooldownLeft", 0) > 0 for s in spams)
            and all(s.get("targetTempC") == first.get("targetTempC") for s in spams)
        )
        record(
            "6_kid_butterfly_click_spam",
            ok_spam,
            f"first_ok={first.get('ok')} target={first.get('targetTempC')}, blocked={sum(1 for s in spams if s.get('ok') is False)}/7",
        )

        # 7. Contradictory Extreme Kid Clicks
        req("POST", "/api/debug/mode", {"operatingMode": "static_mock"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "nuke_heatwave"})
        req("POST", "/api/role", {"role": "child"})
        _, c_hot_cold = req("POST", "/api/hvac/nudge", {"feeling": "cold"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "nuclear_winter"})
        _, c_cold_hot = req("POST", "/api/hvac/nudge", {"feeling": "hot"})
        record(
            "7_contradictory_extreme_kid_clicks",
            c_hot_cold.get("targetTempC", 99) <= 26.0 and c_cold_hot.get("targetTempC", -99) >= 18.0,
            f"heatwave+cold->{c_hot_cold.get('targetTempC')}, winter+hot->{c_cold_hot.get('targetTempC')}",
        )

        # 8. Manual Override Priority vs Emulation Thread
        req("POST", "/api/debug/mode", {"operatingMode": "emulated"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "normal"})
        req("POST", "/api/role", {"role": "parent", "pin": "6677"})
        req("POST", "/api/command", {"heat": True, "fanPreset": "off"})
        time.sleep(2.5)
        _, man_check = req("GET", "/api/live")
        req("POST", "/api/command", {"mode": "auto"})
        _, auto_check = req("GET", "/api/live")
        record(
            "8_manual_override_priority",
            man_check["hvac"]["manualMode"] is True and man_check["hvac"]["heatOn"] is True and auto_check["hvac"]["manualMode"] is False,
            f"manual_heat={man_check['hvac']['heatOn']}, after_auto={auto_check['hvac']['manualMode']}",
        )

        # 9. Auth Security, Wrong PIN, Target Clamping, 5-min Countdown
        req("POST", "/api/role", {"role": "child"})
        c_unauth, _ = req("POST", "/api/command", {"targetTempC": 25.0})
        c_badpin, _ = req("POST", "/api/role", {"role": "parent", "pin": "0000"})
        c_good, good_r = req("POST", "/api/role", {"role": "parent", "pin": "6677"})
        _, clamp_hi = req("POST", "/api/command", {"targetTempC": 999})
        _, clamp_lo = req("POST", "/api/command", {"targetTempC": -50})
        _, timer_chk = req("GET", "/api/live")
        record(
            "9_auth_and_clamping",
            (
                c_unauth == 403
                and c_badpin == 403
                and c_good == 200
                and clamp_hi["hvac"]["targetTempC"] == 35.0
                and clamp_lo["hvac"]["targetTempC"] == 10.0
                and 285 <= timer_chk["parentSecondsLeft"] <= 300
            ),
            f"unauth={c_unauth}, badpin={c_badpin}, hi={clamp_hi['hvac']['targetTempC']}, lo={clamp_lo['hvac']['targetTempC']}, sec={timer_chk['parentSecondsLeft']}",
        )

        # 10. Plant Fault, Backup Buzzer & Scenario Rules
        req("POST", "/api/role", {"role": "child"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "normal"})
        req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "deadzone"})
        _, dz = req("GET", "/api/live")
        req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "short_gnd"})
        _, sg = req("GET", "/api/live")
        req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "flooding"})
        _, fl = req("GET", "/api/live")
        req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "thirsty"})
        _, th = req("GET", "/api/live")
        req("POST", "/api/buzzer", {"pin": "6677", "muted": True})
        _, th_muted = req("GET", "/api/live")
        req("POST", "/api/buzzer", {"pin": "6677", "muted": False})
        req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "healthy"})
        _, hl = req("GET", "/api/live")
        ok_plant = (
            dz["plant"]["moisturePct"] is None
            and "sensor_fault" in alert_ids(dz)
            and sg["plant"]["moisturePct"] is None
            and "over_watering" in alert_ids(fl)
            and fl["buzzer"]["active"] is True
            and "thirsty_plant" in alert_ids(th)
            and "buzzer_backup" in alert_ids(th)
            and th_muted["buzzer"]["muted"] is True
            and th_muted["buzzer"]["active"] is False
            and len(alert_ids(hl)) == 0
        )
        record(
            "10_plant_fault_and_alerts",
            ok_plant,
            f"dz_fault={'sensor_fault' in alert_ids(dz)}, fl={'over_watering' in alert_ids(fl)}, th_buz={th['buzzer']['state']}, muted={th_muted['buzzer']['state']}, hl_alerts={len(alert_ids(hl))}",
        )

        # 11. Malformed Input & Path Traversal Hardening
        bad_json = raw_post("/api/role", b"{not valid json")
        bad_mode, _ = req("POST", "/api/debug/mode", {"operatingMode": "turbo_bogus"})
        bad_sc, _ = req("POST", "/api/debug/scenario", {"domain": "plant", "scenario": "nonexistent"})
        bad_feel, _ = req("POST", "/api/hvac/nudge", {"feeling": "angry"})
        conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=5)
        conn.request("GET", "/../../Windows/win.ini")
        trav_code = conn.getresponse().status
        conn.close()
        record(
            "11_malformed_and_traversal",
            bad_json == 400 and bad_mode == 400 and bad_sc == 400 and bad_feel == 400 and trav_code in (403, 404),
            f"bad_json={bad_json}, bad_mode={bad_mode}, bad_sc={bad_sc}, bad_feel={bad_feel}, trav={trav_code}",
        )

        # 12. Concurrent API Load Under Thermal Tick
        req("POST", "/api/debug/mode", {"operatingMode": "emulated"})
        req("POST", "/api/debug/scenario", {"domain": "hvac", "scenario": "nuclear_winter"})
        paths = ["/api/live", "/api/notifications", "/api/shadow"] * 5
        with concurrent.futures.ThreadPoolExecutor(max_workers=15) as pool:
            statuses = list(pool.map(lambda p: req("GET", p)[0], paths))
        record(
            "12_concurrent_load",
            all(s == 200 for s in statuses),
            f"{sum(1 for s in statuses if s == 200)}/{len(statuses)} HTTP 200",
        )

    finally:
        reset_clean()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\nSUMMARY: {passed}/{len(results)} edge-case groups passed.", flush=True)
    if passed != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    run_all()
