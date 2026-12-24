"""The engine: capture both screens, send one colour per LED. No UI in here."""
import json
import threading
import time
from pathlib import Path

import mss
import numpy as np

import capture
import lights

CONFIG = Path.home() / ".dual-ambient.json"  # survives rebuilding the app

# The strip in wiring order: (monitor, edge, reverse). Monitor 0 is the left one.
# reverse: capture zones run left->right / top->bottom, the strip runs the other way.
SEGMENTS = [(1, "bottom", False), (1, "right", True), (1, "top", True),
            (0, "top", True), (0, "left", False)]
CALIBRATION = [(160, 0, 0), (0, 160, 0), (0, 0, 160), (150, 110, 0), (130, 0, 150)]

DEFAULTS = {"mode": "sync", "color": "#ff8a3d", "brightness": 0.7, "smoothing": 0.5,
            "saturation": 1.2, "depth": 0.08,
            "gamma": 1.8, "warmth": 0.6, "counts": [20, 21, 29, 30],
            # per segment: a cable after N LEDs that is as wide as W LEDs
            "gaps": [[0, 0], [0, 0], [18, 9], [9, 8], [0, 0]]}
RANGES = {"brightness": (0, 1), "smoothing": (0, 1), "saturation": (0, 2), "depth": (0.02, 0.3),
          "gamma": (1, 3), "warmth": (0, 1)}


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


def correct(rgb, gamma, warmth):
    """Screen values -> LED values. LEDs are linear (so darks glow) and their white is blue."""
    rgb = np.clip(rgb, 0, 255)
    # one dimming factor per LED, so hue survives; per-channel gamma left stray reds
    level = (rgb.max(axis=1, keepdims=True) / 255) ** (gamma - 1)
    out = rgb * level * [1.0, 1 - 0.25 * warmth, 1 - 0.45 * warmth]
    out[out.max(axis=1) < 8] = 0  # too faint to mix a true colour
    return out.round().astype(int)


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
            counts = segment_counts(s)
            out = np.array([c for c, n in zip(CALIBRATION, counts) for _ in range(n)], float)
            starts = np.cumsum(counts)[:-1]  # one white LED where each new side begins
            out[starts[starts < lights.LEDS]] = 255
            return out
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
            # calibration colours go out untouched; the preview always shows screen values
            out = (self.colors if s["mode"] == "calibrate"
                   else correct(current, s["gamma"], s["warmth"]).tolist())
            port.write(lights.colors(out))
            port.reset_input_buffer()  # discard the controller's acks
            self.status = "Connected"
            time.sleep(max(0.0, 1 / 30 - (time.perf_counter() - start)))
            self.fps = 1 / (time.perf_counter() - start)
        port.write(lights.colors([(0, 0, 0)] * lights.LEDS))
        port.flush()
