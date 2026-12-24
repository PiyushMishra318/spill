"""dual-ambient: screen-synced lights across two monitors.

  python app.py [--open]     then use http://127.0.0.1:8737
"""
import json
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import mss
import numpy as np

import capture
import lights

ROOT = Path(__file__).parent
CONFIG = ROOT / "config.json"
WEB_PORT = 8737
URL = f"http://127.0.0.1:{WEB_PORT}"

# The strip in wiring order: (monitor, edge, reverse). Monitor 0 is the left one.
# reverse: capture zones run left->right / top->bottom, the strip runs the other way.
SEGMENTS = [(1, "bottom", False), (1, "right", True), (1, "top", True),
            (0, "top", True), (0, "left", False)]
CALIBRATION = [(160, 0, 0), (0, 160, 0), (0, 0, 160), (150, 110, 0), (130, 0, 150)]

DEFAULTS = {"mode": "sync", "color": "#ff8a3d", "brightness": 0.7, "smoothing": 0.5,
            "saturation": 1.2, "depth": 0.08, "counts": [21, 24, 23, 36],
            # per segment: a cable after N LEDs that is as wide as W LEDs
            "gaps": [[0, 0], [0, 0], [14, 8], [12, 10], [0, 0]]}
RANGES = {"brightness": (0, 1), "smoothing": (0, 1), "saturation": (0, 2), "depth": (0.02, 0.3)}


def clean(patch, current):
    """Merge an untrusted settings patch into current, dropping anything invalid."""
    out = dict(current)
    for key, value in patch.items():
        if key == "mode" and value in ("sync", "solid", "off", "calibrate"):
            out[key] = value
        elif key == "color" and isinstance(value, str) and len(value) == 7 and value[0] == "#":
            if all(c in "0123456789abcdefABCDEF" for c in value[1:]):
                out[key] = value
        elif key in RANGES and isinstance(value, (int, float)):
            low, high = RANGES[key]
            out[key] = float(min(high, max(low, value)))
        elif (key == "counts" and isinstance(value, list) and len(value) == 4
              and all(isinstance(n, int) and n >= 0 for n in value)
              and sum(value) <= lights.LEDS):
            out[key] = value
        elif (key == "gaps" and isinstance(value, list) and len(value) == 5
              and all(isinstance(g, list) and len(g) == 2
                      and all(isinstance(n, int) and 0 <= n <= lights.LEDS for n in g)
                      for g in value)):
            out[key] = value
    return out


def segment_counts(settings):
    """The last segment takes whatever is left, so the total is always LEDS."""
    return settings["counts"] + [lights.LEDS - sum(settings["counts"])]


def screen_colors(images, settings):
    """images: [left HxWx3, right HxWx3] -> one RGB per LED in wiring order."""
    out = []
    for (mon, edge, reverse), n, (after, width) in zip(
            SEGMENTS, segment_counts(settings), settings["gaps"]):
        if n:
            zones = capture.edge_colors(images[mon], edge, n + width, settings["depth"])
            if reverse:
                zones = zones[::-1]
            after = min(after, n)
            out += zones[:after] + zones[after + width:]  # nothing lights the cable
    return out


def grade(rgb, saturation, brightness):
    """rgb: Nx3 floats 0..255."""
    grey = rgb.mean(axis=1, keepdims=True)
    return np.clip(grey + (rgb - grey) * saturation, 0, 255) * brightness


class Engine(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.settings = dict(DEFAULTS)
        if CONFIG.exists():
            try:
                self.settings = clean(json.loads(CONFIG.read_text()), DEFAULTS)
            except (ValueError, AttributeError):
                print("config.json is unreadable, using defaults")
        if self.settings["mode"] == "calibrate":
            self.settings["mode"] = "sync"
        self.colors = [(0, 0, 0)] * lights.LEDS
        self.status, self.fps, self.stop = "Starting", 0.0, threading.Event()

    def update(self, patch):
        self.settings = clean(patch, self.settings)
        CONFIG.write_text(json.dumps(self.settings, indent=1))

    def target(self, sct, monitors, s):
        if s["mode"] == "off":
            return np.zeros((lights.LEDS, 3))
        if s["mode"] == "calibrate":
            return np.array([c for c, n in zip(CALIBRATION, segment_counts(s))
                             for _ in range(n)], float)
        if s["mode"] == "solid":
            rgb = [int(s["color"][i:i + 2], 16) for i in (1, 3, 5)]
            return np.full((lights.LEDS, 3), rgb, float) * s["brightness"]
        images = [capture.grab(sct, m) for m in monitors]
        rgb = np.array(screen_colors(images, s), float)
        return grade(rgb, s["saturation"], s["brightness"])

    def run(self):
        while not self.stop.is_set():
            try:
                with lights.open_port() as port, mss.MSS() as sct:
                    self.loop(port, sct)
            except Exception as e:  # unplugged, port held by Ambit, screen locked
                busy = "PermissionError" in str(e)
                self.status = ("Ambit is using the lights. Quit it from the system tray."
                               if busy else f"Can't reach the lights: {e}")
                self.stop.wait(2)

    def loop(self, port, sct):
        monitors = sorted(sct.monitors[1:], key=lambda m: m["left"])
        if len(monitors) < 2:
            monitors = monitors * 2
        current = np.zeros((lights.LEDS, 3))
        while not self.stop.is_set():
            start = time.perf_counter()
            s = self.settings
            goal = self.target(sct, [monitors[0], monitors[-1]], s)
            ease = 1.0 if s["mode"] == "calibrate" else 1 - 0.92 * s["smoothing"]
            current += (goal - current) * ease
            self.colors = current.round().astype(int).tolist()
            port.write(lights.colors(self.colors))
            port.reset_input_buffer()  # discard the controller's acks
            self.status = "Connected"
            time.sleep(max(0.0, 1 / 30 - (time.perf_counter() - start)))
            self.fps = 1 / (time.perf_counter() - start)
        port.write(lights.colors([(0, 0, 0)] * lights.LEDS))
        port.flush()


engine = Engine()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        # blocks DNS rebinding: a web page can't reach us under its own host name
        return self.headers.get("Host") == f"127.0.0.1:{WEB_PORT}"

    def do_GET(self):
        if not self.local():
            return self.reply(b"", code=403)
        if self.path == "/":
            return self.reply((ROOT / "ui.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/state":
            return self.reply(json.dumps({
                "settings": engine.settings, "counts": segment_counts(engine.settings),
                "colors": engine.colors, "status": engine.status,
                "fps": round(engine.fps)}).encode())
        self.reply(b"", code=404)

    def do_POST(self):
        # requiring JSON forces a CORS preflight, which we never answer
        if not self.local() or self.headers.get("Content-Type") != "application/json":
            return self.reply(b"", code=403)
        if self.path == "/quit":
            self.reply(b"{}")
            return threading.Thread(target=self.server.shutdown).start()
        length = int(self.headers.get("Content-Length", 0))
        try:
            patch = json.loads(self.rfile.read(min(length, 4096)))
            engine.update(dict(patch))
        except (ValueError, TypeError):
            return self.reply(b"{}", code=400)
        self.reply(b"{}")


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # so a second copy fails instead of sharing the port


if __name__ == "__main__":
    try:
        server = Server(("127.0.0.1", WEB_PORT), Handler)
    except OSError:
        webbrowser.open(URL)
        sys.exit("dual-ambient is already running")
    engine.start()
    if "--open" in sys.argv:
        webbrowser.open(URL)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    engine.stop.set()
    engine.join(timeout=3)
