"""POC 2: which serial protocol do the lights speak? Quit Ambit first.

  python probe.py query                  ask the controller to identify itself
  python probe.py fill PROTO BAUD R G B  paint every LED one colour for 4 s
"""
import sys
import time

PORT = "COM3"
BAUDS = (115200, 500000, 921600)


def adalight(rgb):
    """Standard Adalight: 'Ada', count-1, checksum, RGB..."""
    hi, lo = divmod(len(rgb) - 1, 256)
    return b"Ada" + bytes([hi, lo, hi ^ lo ^ 0x55]) + bytes(v for c in rgb for v in c)


def skydimo(rgb):
    """Skydimo-style variant used by many CH340 monitor kits."""
    return b"Ada\x00\x00" + bytes([len(rgb)]) + bytes(v for c in rgb for v in c)


PROTOCOLS = {"adalight": adalight, "skydimo": skydimo}


def open_port(baud):
    import serial
    return serial.Serial(PORT, baud, timeout=0.5)


def query():
    for baud in BAUDS:
        with open_port(baud) as s:
            time.sleep(2)  # CH340 boards may reset on open
            print(baud, "on open:", s.read(128))
            for q in (b"Moni-A", b"Ada?\n"):
                s.reset_input_buffer()
                s.write(q)
                print(baud, q, "->", s.read(128))


def fill(proto, baud, color, leds=100):
    frame = PROTOCOLS[proto]([color] * leds)
    with open_port(baud) as s:
        time.sleep(2)
        end = time.time() + 4
        while time.time() < end:
            s.write(frame)
            time.sleep(0.05)
    print("sent", proto, baud, color)


if __name__ == "__main__":
    assert adalight([(1, 2, 3)]) == b"Ada\x00\x00\x55\x01\x02\x03"
    assert skydimo([(1, 2, 3)]) == b"Ada\x00\x00\x01\x01\x02\x03"
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "query":
        query()
    elif cmd == "fill":
        fill(sys.argv[2], int(sys.argv[3]), tuple(map(int, sys.argv[4:7])))
    else:
        print(__doc__)
