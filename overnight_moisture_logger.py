import csv
import json
import math
import os
import statistics
import time
import urllib.request
from collections import deque
from datetime import datetime

import serial
import serial.tools.list_ports
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

CSV_PATH = r"C:\Users\gurpr\school\sensor-network\project\moisture_overnight_log.csv"
INGEST_URL = "http://127.0.0.1:8080/api/ingest"
RAW_DRY = 905.0
RAW_WET = 550.0
EDGE_SAMPLE_INTERVAL_S = 5.0

console = Console()


def classify_raw(raw: int) -> str:
    if raw < 400:
        return "FAULT_SHORT_GND"
    if 505 <= raw <= 535:
        return "FAULT_FLOATING_VREF2"
    if raw > 960:
        return "FAULT_RAIL_CLIP"
    return "OK"


def push_to_dashboard(raw: int, volts: float, pct: float, status: str):
    payload = {
        "zone": 1,
        "raw": raw,
        "voltage": round(volts, 3),
        "moisturePct": round(pct, 1) if status == "OK" else None,
        "sensorStatus": status,
        "faultCode": status,
    }
    try:
        req = urllib.request.Request(
            INGEST_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=1.0).close()
    except Exception:
        pass


class LoggerState:
    def __init__(self):
        self.start_time = time.time()
        self.port = "SCANNING"
        self.mode = "WAIT"
        self.status_msg = "Searching for COM9 (Coordinator) or COM15 (Edge)..."
        self.count = 0
        self.fault_count = 0
        self.valid_history = []
        self.med_window = deque(maxlen=5)
        self.recent = deque(maxlen=10)
        self.last_raw = None
        self.last_med_raw = None
        self.last_v = None
        self.last_pct = None
        self.last_status = "WAIT"

    def record(self, source: str, raw: int):
        volts = raw * 1.2 / 1023.0
        sensor_status = classify_raw(raw)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.count += 1
        self.last_raw = raw
        self.last_v = volts
        self.last_status = sensor_status

        if sensor_status == "OK":
            self.med_window.append(raw)
            med_raw = int(round(statistics.median(self.med_window)))
            pct = max(0.0, min(100.0, (RAW_DRY - med_raw) / (RAW_DRY - RAW_WET) * 100.0))
            self.last_med_raw = med_raw
            self.last_pct = pct
            self.valid_history.append(raw)
            if len(self.valid_history) > 10000:
                self.valid_history.pop(0)
        else:
            self.fault_count += 1
            pct = -1.0
            self.last_pct = -1.0

        self.recent.appendleft((ts, source, raw, volts, pct, sensor_status))
        return ts, volts, pct, sensor_status

    def stats(self):
        if not self.valid_history:
            return None
        n = len(self.valid_history)
        mn = min(self.valid_history)
        mx = max(self.valid_history)
        mean = sum(self.valid_history) / n
        sd = math.sqrt(sum((x - mean) ** 2 for x in self.valid_history) / (n - 1)) if n > 1 else 0.0
        return mn, mx, mean, sd


def moisture_badge(pct: float, status: str):
    if status != "OK" or pct is None or pct < 0:
        return f"[bold red]{status}[/bold red]"
    if pct < 30.0:
        return "[bold yellow]THIRSTY (<30%)[/bold yellow]"
    if pct < 75.0:
        return "[bold green]OK (30-75%)[/bold green]"
    return "[bold cyan]WET (>=75%)[/bold cyan]"


def make_gauge(pct: float, status: str, width: int = 32) -> Text:
    if status != "OK" or pct is None or pct < 0:
        return Text(f"SENSOR FAULT: {status} (Check wiring)", style="bold red")
    filled = int(round(pct / 100.0 * width))
    color = "yellow" if pct < 30 else ("green" if pct < 75 else "cyan")
    bar = "#" * filled + "-" * (width - filled)
    t = Text()
    t.append(f"[{bar}] ", style=color)
    t.append(f"{pct:5.1f}%", style=f"bold {color}")
    return t


def render_dashboard(state: LoggerState) -> Layout:
    elapsed = int(time.time() - state.start_time)
    hrs, rem = divmod(elapsed, 3600)
    mins, secs = divmod(rem, 60)

    layout = Layout()
    layout.split_column(
        Layout(name="header", size=5),
        Layout(name="middle", size=11),
        Layout(name="history"),
    )

    hdr_text = (
        f"[bold cyan]Port:[/bold cyan] {state.port}   "
        f"[bold cyan]Mode:[/bold cyan] {state.mode}   "
        f"[bold cyan]Uptime:[/bold cyan] {hrs:02d}:{mins:02d}:{secs:02d}   "
        f"[bold cyan]Logged:[/bold cyan] {state.count} (Faults: {state.fault_count})\n"
        f"[bold cyan]CSV:[/bold cyan] {CSV_PATH}\n"
        f"[bold yellow]Status:[/bold yellow] {state.status_msg}"
    )
    layout["header"].update(Panel(hdr_text, title="XBee S2C Hardened Moisture Logger (Ctrl-C to Stop)", border_style="cyan"))

    stats_table = Table(expand=True, show_header=True, header_style="bold magenta")
    stats_table.add_column("Metric")
    stats_table.add_column("Value", justify="right")
    stats_table.add_column("Diagnostic / Calibration")

    if state.last_raw is not None:
        st = state.stats()
        med_str = f"{state.last_med_raw}" if state.last_med_raw is not None else "--"
        stats_table.add_row("Raw / 5-Median (AD0)", f"{state.last_raw} / {med_str}", f"Dry={int(RAW_DRY)}, Wet={int(RAW_WET)}")
        stats_table.add_row("Pin Voltage", f"{state.last_v:.4f} V", "XBee VREF = 1.200 V (1.173 mV/cnt)")
        stats_table.add_row("Sensor Health", moisture_badge(state.last_pct, state.last_status), "Bands: <400 GND | 505-535 VREF/2 | >960 Clip")
        if st:
            mn, mx, mean, sd = st
            stats_table.add_row("Valid Min / Max", f"{mn} / {mx}", f"Valid Span = {mx - mn} counts")
            stats_table.add_row("Valid Mean / Std", f"{mean:.2f} / {sd:.2f} cnts", f"Noise = +/-{sd * 1.173:.2f} mV")
    else:
        stats_table.add_row("Raw AD0", "--", f"Dry={int(RAW_DRY)}, Wet={int(RAW_WET)}")

    gauge_panel = Panel(
        Text.assemble(
            make_gauge(state.last_pct, state.last_status),
            "\n\n",
            Text(f"Raw Mode (Fault Guard Off) | Dry: {int(RAW_DRY)} (1.062V) | Water: {int(RAW_WET)} (0.645V)", style="dim"),
        ),
        title="Live Moisture Gauge",
        border_style="green",
    )
    layout["middle"].split_row(
        Layout(Panel(stats_table, title="Live Metrics", border_style="blue"), ratio=3),
        Layout(gauge_panel, ratio=2),
    )

    hist_table = Table(expand=True, show_header=True, header_style="bold white")
    hist_table.add_column("Timestamp", style="dim")
    hist_table.add_column("Source")
    hist_table.add_column("Raw AD0", justify="right")
    hist_table.add_column("Voltage", justify="right")
    hist_table.add_column("Moisture %", justify="right")
    hist_table.add_column("Status")
    for ts, src, raw, volts, pct, st_lbl in state.recent:
        m_str = "FAULT" if pct < 0 else f"{pct:5.1f}%"
        hist_table.add_row(ts, src, f"{raw} / 1023", f"{volts:.4f} V", m_str, st_lbl)
    layout["history"].update(Panel(hist_table, title="Last 10 Samples", border_style="white"))
    return layout


def init_csv(path):
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    f = open(path, "a", newline="", encoding="utf-8")
    w = csv.writer(f)
    if not exists:
        w.writerow(["timestamp", "source", "raw_ad0", "voltage_v", "moisture_pct"])
        f.flush()
    return f, w


def write_sample(f, w, state: LoggerState, live: Live, source: str, raw: int):
    ts, volts, pct, sensor_status = state.record(source, raw)
    w.writerow([ts, source, raw, f"{volts:.4f}", f"{pct:.2f}"])
    f.flush()
    push_to_dashboard(raw, volts, pct, sensor_status)
    live.update(render_dashboard(state))


def run_coord_api(port: str, f, w, state: LoggerState, live: Live):
    state.port = port
    state.mode = "API 0x92 (Passive OTA Stream)"
    state.status_msg = f"Receiving wireless 0x92 frames on {port}..."
    live.update(render_dashboard(state))
    ser = serial.Serial(port, 9600, timeout=0.5)
    buf = bytearray()
    try:
        while True:
            chunk = ser.read(64)
            if not chunk:
                live.update(render_dashboard(state))
                continue
            buf.extend(chunk)
            while len(buf) >= 4:
                if buf[0] != 0x7E:
                    buf.pop(0)
                    continue
                ln = (buf[1] << 8) | buf[2]
                if len(buf) < 4 + ln:
                    break
                frame = bytes(buf[3 : 3 + ln])
                chk = buf[3 + ln]
                del buf[: 4 + ln]
                if ((sum(frame) + chk) & 0xFF) != 0xFF:
                    continue
                if frame[0] == 0x92 and len(frame) >= 18:
                    dmask = (frame[13] << 8) | frame[14]
                    amask = frame[15]
                    off = 16 + (2 if dmask else 0)
                    if (amask & 0x01) and off + 1 < len(frame):
                        raw = (frame[off] << 8) | frame[off + 1]
                        write_sample(f, w, state, live, f"COORD_{port}_0x92", raw)
    finally:
        ser.close()


def run_edge_at(port: str, f, w, state: LoggerState, live: Live):
    state.port = port
    state.mode = f"AT ATIS (Direct Poll every {EDGE_SAMPLE_INTERVAL_S:.0f}s)"
    state.status_msg = f"Connected directly to Edge XBee on {port}..."
    live.update(render_dashboard(state))
    ser = serial.Serial(port, 9600, timeout=1.2)
    ser.dtr = False
    ser.rts = False

    def enter_at():
        ser.reset_input_buffer()
        time.sleep(1.05)
        ser.write(b"+++")
        time.sleep(1.05)
        return b"OK" in ser.read_all()

    try:
        in_at = enter_at()
        while True:
            if not in_at:
                state.status_msg = f"Re-entering AT mode on {port}..."
                live.update(render_dashboard(state))
                in_at = enter_at()
                if not in_at:
                    time.sleep(2.0)
                    continue
            ser.reset_input_buffer()
            ser.write(b"ATIS\r")
            time.sleep(0.2)
            resp = ser.read_all().decode(errors="ignore").strip().splitlines()
            if resp:
                try:
                    raw = int(resp[-1], 16)
                    state.status_msg = f"Streaming live AD0 from {port}..."
                    write_sample(f, w, state, live, f"EDGE_{port}_ATIS", raw)
                except ValueError:
                    in_at = False
            else:
                in_at = False
            for _ in range(int(EDGE_SAMPLE_INTERVAL_S)):
                time.sleep(1.0)
                live.update(render_dashboard(state))
    finally:
        try:
            ser.write(b"ATCN\r")
        except Exception:
            pass
        ser.close()


def detect_xbee_mode(port: str) -> str:
    """Return 'api' if XBee on port is AP=1/2 (Coordinator), else 'at' (Edge)."""
    ser = serial.Serial(port, 9600, timeout=0.6)
    try:
        ser.dtr = False
        ser.rts = False
        time.sleep(1.05)
        ser.reset_input_buffer()
        ser.write(b"+++")
        time.sleep(1.05)
        if b"OK" in ser.read_all():
            ser.write(b"ATAP\r")
            time.sleep(0.25)
            ap = ser.read_all().decode(errors="ignore").strip()
            ser.write(b"ATCN\r")
            time.sleep(0.2)
            return "api" if ap in ("1", "2") else "at"
        return "api"
    finally:
        ser.close()


def main():
    f, w = init_csv(CSV_PATH)
    state = LoggerState()
    try:
        with Live(render_dashboard(state), console=console, refresh_per_second=2, screen=False) as live:
            while True:
                ports = [p.device for p in serial.tools.list_ports.comports()]
                try:
                    # Prefer Coordinator (API 0x92) port if both COM15 & COM9 are present
                    target_port = None
                    target_mode = None
                    for candidate in ("COM15", "COM9"):
                        if candidate in ports:
                            m = detect_xbee_mode(candidate)
                            if m == "api":
                                target_port, target_mode = candidate, m
                                break
                            if target_port is None:
                                target_port, target_mode = candidate, m
                    if target_port:
                        if target_mode == "api":
                            run_coord_api(target_port, f, w, state, live)
                        else:
                            run_edge_at(target_port, f, w, state, live)
                    else:
                        state.port = "NONE"
                        state.mode = "IDLE"
                        state.status_msg = "Waiting for XBee on COM9 or COM15..."
                        live.update(render_dashboard(state))
                        time.sleep(3.0)
                except KeyboardInterrupt:
                    break
                except Exception as e:
                    state.status_msg = f"Serial error: {e}: retrying in 3s..."
                    live.update(render_dashboard(state))
                    time.sleep(3.0)
    finally:
        f.close()


if __name__ == "__main__":
    main()
