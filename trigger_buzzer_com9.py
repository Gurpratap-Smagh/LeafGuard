import argparse
import time
import serial


def pulse_p0(port: str = "COM9", baud: int = 9600, duration: float = 1.0) -> None:
    ser = serial.Serial(port, baud, timeout=0.5)
    try:
        ser.reset_input_buffer()
        time.sleep(1.1)
        ser.write(b"+++")
        time.sleep(1.1)
        ok = ser.read(32).decode("ascii", "ignore").strip()
        print(f"+++ -> {ok!r}")
        if "OK" not in ok:
            raise RuntimeError(f"Failed to enter AT mode on {port}: {ok!r}")

        ser.write(b"ATP05\r")
        time.sleep(0.25)
        high_ack = ser.read(32).decode("ascii", "ignore").strip()
        print(f"ATP05 (HIGH) -> {high_ack!r}")

        time.sleep(duration)

        ser.write(b"ATP04\r")
        time.sleep(0.25)
        low_ack = ser.read(32).decode("ascii", "ignore").strip()
        print(f"ATP04 (LOW) -> {low_ack!r}")

        ser.write(b"ATCN\r")
        time.sleep(0.1)
    finally:
        ser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pulse XBee DIO10/P0 buzzer via AT commands.")
    parser.add_argument("--port", default="COM9", help="Serial port (default: COM9)")
    parser.add_argument("--baud", type=int, default=9600, help="Baud rate (default: 9600)")
    parser.add_argument("--duration", type=float, default=1.0, help="Beep duration in seconds (default: 1.0)")
    args = parser.parse_args()
    pulse_p0(args.port, args.baud, args.duration)
