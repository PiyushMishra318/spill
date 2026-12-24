"""The Ambit serial protocol, as captured by sniff.py.

  frame: AA 55 | cmd | length (2, big endian) | payload | 0D 0A
  cmd 00 = device info, cmd 01 = colours: payload is 00 + 3 bytes per LED

  python lights.py [seconds]   paint four 30-LED blocks: red, green, blue, white
"""
import sys
import time
from pathlib import Path

PORT, BAUD, LEDS = "COM3", 460800, 120


def frame(cmd, payload=b""):
    return b"\xaa\x55" + bytes([cmd]) + len(payload).to_bytes(2, "big") + payload + b"\r\n"


def colors(rgb):
    return frame(1, b"\x00" + bytes(v for c in rgb for v in c))


def open_port():
    import serial
    return serial.Serial(PORT, BAUD, timeout=0.5)


if __name__ == "__main__":
    assert frame(0).hex() == "aa550000000d0a"
    assert colors([(0, 0, 0)] * LEDS)[:6].hex() == "aa5501016900"
    log = Path(__file__).parent / "poc" / "sniff.log"
    if log.exists():  # every captured colour frame must rebuild byte for byte
        for line in log.read_text().splitlines():
            f = line.split()
            if f[1] == "tx" and f[3].startswith("aa5501"):
                raw = bytes.fromhex(f[3])
                assert frame(1, raw[5:-2]) == raw, line[:80]

    blocks = [(120, 0, 0), (0, 120, 0), (0, 0, 120), (90, 90, 90)]
    data = colors([c for c in blocks for _ in range(LEDS // 4)])
    with open_port() as s:
        time.sleep(1)
        s.write(frame(0))
        print("device info:", s.read(20).hex())
        end = time.time() + (int(sys.argv[1]) if len(sys.argv) > 1 else 30)
        while time.time() < end:
            s.write(data)
            time.sleep(0.06)
    print("done")
