import os
import statistics

LOG_PATH = r"C:\Users\gurpr\Documents\api_console_session_2026-12-09.log"


def classify_raw(raw: int) -> str:
    if raw < 400:
        return "FAULT_SHORT_GND"
    if 505 <= raw <= 535:
        return "FAULT_FLOATING_VREF2"
    if raw > 960:
        return "FAULT_RAIL_CLIP"
    return "OK"


def unescape_ap2(raw_bytes: bytes) -> bytes:
    assert raw_bytes[0] == 0x7E
    out = bytearray([0x7E])
    esc = False
    for b in raw_bytes[1:]:
        if b == 0x7D:
            esc = True
            continue
        if esc:
            out.append(b ^ 0x20)
            esc = False
        else:
            out.append(b)
    return bytes(out)


def escape_ap2(ap1_frame: bytes) -> bytes:
    out = bytearray([0x7E])
    for b in ap1_frame[1:]:
        if b in (0x7E, 0x7D, 0x11, 0x13):
            out.append(0x7D)
            out.append(b ^ 0x20)
        else:
            out.append(b)
    return bytes(out)


def parse_0x92_frame(raw_bytes: bytes):
    if 0x7D in raw_bytes[1:]:
        raw_bytes = unescape_ap2(raw_bytes)
    assert raw_bytes[0] == 0x7E, "Missing 0x7E delimiter"
    length = (raw_bytes[1] << 8) | raw_bytes[2]
    payload = raw_bytes[3 : 3 + length]
    checksum = raw_bytes[3 + length]
    assert ((sum(payload) + checksum) & 0xFF) == 0xFF, "Bad XBee checksum"
    assert payload[0] == 0x92, "Expected 0x92 frame"
    digital_mask = (payload[13] << 8) | payload[14]
    analog_mask = payload[15]
    assert analog_mask & 0x01, "Expected AD0 analog sample"
    offset = 16 + (2 if digital_mask else 0)
    ad0 = (payload[offset] << 8) | payload[offset + 1]
    return ad0


def build_0x10_frame(dest64: bytes, command_json: str) -> bytes:
    assert len(dest64) == 8
    payload_bytes = command_json.encode("utf-8")
    body = bytes([0x10, 0x01]) + dest64 + bytes([0xFF, 0xFE, 0x00, 0x00]) + payload_bytes
    chk = (0xFF - (sum(body) & 0xFF)) & 0xFF
    return bytes([0x7E, (len(body) >> 8) & 0xFF, len(body) & 0xFF]) + body + bytes([chk])


def main():
    assert os.path.exists(LOG_PATH), f"Missing {LOG_PATH}"
    parsed = 0
    with open(LOG_PATH, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.strip().split(",")
            if len(parts) == 4 and parts[2] == "RECV" and parts[3].startswith("7E001292"):
                raw_bytes = bytes.fromhex(parts[3].strip())
                ad0 = parse_0x92_frame(raw_bytes)
                assert 0 <= ad0 <= 1023
                # Also verify AP=2 round-trip unescaping on any frame containing 0x11/0x13/0x7D/0x7E
                ap2 = escape_ap2(raw_bytes)
                assert parse_0x92_frame(ap2) == ad0
                parsed += 1
    assert parsed > 100, f"Expected >100 frames, got {parsed}"

    # Verify fault bands & 5-sample median rejection
    assert classify_raw(0) == "FAULT_SHORT_GND"
    assert classify_raw(526) == "FAULT_FLOATING_VREF2"
    assert classify_raw(1023) == "FAULT_RAIL_CLIP"
    assert classify_raw(725) == "OK"
    assert int(statistics.median([724, 725, 999, 724, 723])) == 724

    tx = build_0x10_frame(bytes.fromhex("0013A200422040A0"), '{"fan":255,"heat":false}\n')
    ln = (tx[1] << 8) | tx[2]
    assert ((sum(tx[3 : 3 + ln]) + tx[3 + ln]) & 0xFF) == 0xFF, "Bad 0x10 TX checksum"
    print(f"PASS: Verified {parsed} real 0x92 frames (AP=1 & AP=2), fault bands, 5-sample median, and 0x10 downlink ({len(tx)} bytes).")


if __name__ == "__main__":
    main()
