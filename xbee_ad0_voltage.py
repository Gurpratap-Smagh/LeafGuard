import time
from datetime import datetime
import serial
import serial.tools.list_ports

VREF = 1.2  # XBee S2C internal ADC reference (10-bit: 0..1023)
EDGE_ADDR_64 = bytes.fromhex("0013A200422040A0")


def build_remote_at_is(frame_id: int = 1) -> bytes:
    # Frame type 0x17 (Remote AT Command Request):
    # 64-bit dest, 16-bit dest (0xFFFE), options (0x00), cmd "IS"
    payload = bytes([0x17, frame_id]) + EDGE_ADDR_64 + bytes([0xFF, 0xFE, 0x00]) + b"IS"
    chk = 0xFF - (sum(payload) & 0xFF)
    ln = len(payload)
    return bytes([0x7E, (ln >> 8) & 0xFF, ln & 0xFF]) + payload + bytes([chk])


def print_reading(source: str, raw: int):
    volts = raw * VREF / 1023.0
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"{ts} | {source:<16} | Raw AD0: {raw:4d} / 1023 | Voltage: {volts:.4f} V", flush=True)


def parse_api_frames(buf: bytearray):
    readings = []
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
        if ((sum(frame) + chk) & 0xFF) != 0xFF or not frame:
            continue
        ftype = frame[0]
        # 0x92: ZigBee IO Data Sample Rx Indicator
        if ftype == 0x92 and len(frame) >= 18:
            dmask = (frame[13] << 8) | frame[14]
            amask = frame[15]
            off = 16 + (2 if dmask else 0)
            if (amask & 0x01) and off + 1 < len(frame):
                raw = (frame[off] << 8) | frame[off + 1]
                readings.append(("0x92", raw))
        # 0x97: Remote AT Command Response for "IS"
        elif ftype == 0x97 and len(frame) >= 20 and frame[12:14] == b"IS" and frame[14] == 0:
            # Payload starts at index 15: [num_samples, dmask_hi, dmask_lo, amask, ...]
            dmask = (frame[16] << 8) | frame[17]
            amask = frame[18]
            off = 19 + (2 if dmask else 0)
            if (amask & 0x01) and off + 1 < len(frame):
                raw = (frame[off] << 8) | frame[off + 1]
                readings.append(("0x97 IS", raw))
    return readings


def stream_coord_api(port: str):
    print(f"[{port}] Streaming/polling XBee AD0 every 1s (9600 baud)...", flush=True)
    with serial.Serial(port, 9600, timeout=0.2) as ser:
        buf = bytearray()
        req = build_remote_at_is(1)
        last_poll = 0.0
        while True:
            now = time.time()
            if now - last_poll >= 1.0:
                ser.write(req)
                last_poll = now
                time.sleep(0.25)
                chunk = ser.read(256)
                if chunk:
                    buf.extend(chunk)
                readings = parse_api_frames(buf)
                if readings:
                    for src, raw in readings:
                        print_reading(f"{port} {src}", raw)
                else:
                    print_reading(f"{port} no-frame", 0)
            else:
                chunk = ser.read(64)
                if chunk:
                    buf.extend(chunk)
                    for src, raw in parse_api_frames(buf):
                        print_reading(f"{port} {src}", raw)


def poll_edge_at(port: str, interval_s: float = 1.0):
    print(f"[{port}] Polling XBee AD0 via ATIS every 1s (9600 baud)...", flush=True)
    with serial.Serial(port, 9600, timeout=1.2) as ser:
        ser.dtr = False
        ser.rts = False

        def enter_at():
            ser.reset_input_buffer()
            time.sleep(1.05)
            ser.write(b"+++")
            time.sleep(1.05)
            return b"OK" in ser.read_all()

        in_at = enter_at()
        try:
            while True:
                if not in_at:
                    in_at = enter_at()
                if in_at:
                    ser.reset_input_buffer()
                    ser.write(b"ATIS\r")
                    time.sleep(0.2)
                    resp = ser.read_all().decode(errors="ignore").strip().splitlines()
                    if resp:
                        try:
                            raw = int(resp[-1], 16)
                            print_reading(f"{port} ATIS", raw)
                        except ValueError:
                            in_at = False
                            print_reading(f"{port} parse-err", 0)
                    else:
                        in_at = False
                        print_reading(f"{port} no-reply", 0)
                else:
                    print_reading(f"{port} no-AT", 0)
                time.sleep(interval_s)
        finally:
            try:
                ser.write(b"ATCN\r")
            except Exception:
                pass


def main():
    print("XBee AD0 Raw -> Voltage Monitor (VREF = 1.200 V). Ctrl+C to stop.", flush=True)
    while True:
        ports = [p.device for p in serial.tools.list_ports.comports()]
        try:
            if "COM9" in ports:
                stream_coord_api("COM9")
            elif "COM15" in ports:
                poll_edge_at("COM15")
            else:
                print_reading("NO_PORT", 0)
                time.sleep(1.0)
        except KeyboardInterrupt:
            print("\nStopped.")
            break
        except Exception as e:
            print(f"Serial error: {e}: retrying in 2s...", flush=True)
            time.sleep(2.0)


if __name__ == "__main__":
    main()
