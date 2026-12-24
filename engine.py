"""The engine: watch both screens, listen to the PC, send one colour per LED. No UI here."""
import json
import threading
import time
from pathlib import Path

import mss
import numpy as np

import audio
import capture
import effects
import lights

CONFIG = Path.home() / ".dual-ambient.json"  # survives rebuilding the app

# The strip in wiring order: (monitor, edge, reverse). Monitor 0 is the left one.
# reverse: capture zones run left->right / top->bottom, the strip runs the other way.
SEGMENTS = [(1, "bottom", False), (1, "right", True), (1, "top", True),
            (0, "top", True), (0, "left", False)]
# where each segment sits on an 800x260 drawing of the desk: (x1, y1, x2, y2) in wiring order
LINES = [(408, 244, 768, 244), (784, 228, 784, 32), (768, 16, 408, 16),
         (392, 16, 32, 16), (16, 32, 16, 228)]
MODES = ("sync", "both", "music", "solid", "off", "calibrate")
CALIBRATION = [(160, 0, 0), (0, 160, 0), (0, 0, 160), (150, 110, 0), (130, 0, 150)]

DEFAULTS = {"mode": "sync", "color": "#ff8a3d", "brightness": 0.85, "smoothing": 0.35,
            "saturation": 1.3, "depth": 0.1,
            "gamma": 1.8, "warmth": 0.6,
            "style": "auto", "palette": "neon", "reaction": 0.7, "delay": 0.0, "counts": [20, 21, 29, 30],
            # per segment: a cable after N LEDs that is as wide as W LEDs
            "gaps": [[0, 0], [0, 0], [18, 9], [9, 8], [0, 0]]}
RANGES = {"brightness": (0, 1), "smoothing": (0, 1), "saturation": (0, 2), "depth": (0.02, 0.3),
          "gamma": (1, 3), "warmth": (0, 1),
          "reaction": (0, 1), "delay": (0, 0.5)}
CHOICES = {"mode": MODES, "style": effects.STYLES, "palette": effects.PALETTES}


def clean(patch, current):
    """Merge an untrusted settings patch into current, dropping anything invalid."""
    out = dict(current)
    for key, value in patch.items():
        if key in CHOICES and isinstance(value, str) and value in CHOICES[key]:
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


def led_positions(settings):
    """(x, y) of every LED on the desk drawing, leaving room where cables are."""
    out = []
    for (x1, y1, x2, y2), n, (after, width) in zip(
            LINES, segment_counts(settings), settings["gaps"]):
        for i in range(n):
            t = (i + 0.5 + (width if i >= after else 0)) / (n + width)
            out.append((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
    return np.array(out)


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
                print("settings file is unreadable, using defaults")
        if self.settings["mode"] == "calibrate":
            self.settings["mode"] = "sync"
        self.colors = [(0, 0, 0)] * lights.LEDS
        self.frames, self.watching = None, False  # screen pictures for the window preview
        self.sound = audio.QUIET
        self.ears, self.player = audio.Listener(), effects.Player()
        self.status, self.fps, self.stop = "Starting", 0.0, threading.Event()

    def update(self, patch):
        self.settings = clean(patch, self.settings)
        CONFIG.write_text(json.dumps(self.settings, indent=1))

    def palette(self, s, images):
        colours = effects.PALETTES[s["palette"]][1]
        if colours:
            return np.array([effects.rgb(c) for c in colours], float)
        if images is None:
            return np.array([effects.rgb(s["color"])] * 2, float)
        picked = np.array([capture.edge_colors(images[m], "bottom", 2, 1.0) for m in (0, 1)], float)
        picked = picked.reshape(-1, 3)
        picked = grade(picked, 2.0, 1.0)  # screen averages are muddy, so push them apart
        return picked * (255 / np.maximum(picked.max(axis=1, keepdims=True), 60))

    def target(self, images, s, sound):
        """Returns (colours to ease towards, gain applied after easing)."""
        mode = s["mode"]
        if mode == "off":
            return np.zeros((lights.LEDS, 3)), 1.0
        if mode == "calibrate":
            counts = segment_counts(s)
            out = np.array([c for c, n in zip(CALIBRATION, counts) for _ in range(n)], float)
            starts = np.cumsum(counts)[:-1]  # one white LED where each new side begins
            out[starts[starts < lights.LEDS]] = 255
            return out, 1.0
        if mode == "solid":
            return np.full((lights.LEDS, 3), effects.rgb(s["color"]), float) * s["brightness"], 1.0
        if mode == "music":
            desk = led_positions(s) / (800, 260)
            out = self.player.render(s["style"], self.palette(s, images), time.monotonic(),
                                     sound, desk)
            return out * s["brightness"], 1.0
        rgb = grade(np.array(screen_colors(images, s), float), s["saturation"], s["brightness"])
        if mode == "both":  # screen colours, music brightness
            swing = 0.25 + 0.75 * sound["level"] + 0.6 * sound["beat"]
            return rgb, 1 - s["reaction"] + s["reaction"] * swing
        return rgb, 1.0

    def run(self):
        self.ears.start()
        while not self.stop.is_set():
            try:
                with lights.open_port() as port, mss.MSS() as sct:
                    self.loop(port, sct)
            except Exception as e:  # unplugged, port held by Ambit, screen locked
                busy = "PermissionError" in str(e)
                self.status = ("Ambit is using the lights. Quit it from the system tray."
                               if busy else f"Can't reach the lights: {e}")
                self.stop.wait(2)
        self.ears.stop.set()

    def loop(self, port, sct):
        monitors = sorted(sct.monitors[1:], key=lambda m: m["left"])
        if len(monitors) < 2:
            monitors = monitors * 2
        monitors = [monitors[0], monitors[-1]]
        current = np.zeros((lights.LEDS, 3))
        tick = 0
        while not self.stop.is_set():
            start = time.perf_counter()
            s = self.settings
            listening = s["mode"] in ("music", "both")
            self.ears.want(listening)
            self.sound = self.ears.heard(s["delay"]) if listening else audio.QUIET
            needs_screen = s["mode"] in ("sync", "both") or (
                s["mode"] == "music" and s["palette"] == "screen")
            if needs_screen or (self.watching and tick % 6 == 0):
                self.frames = [capture.grab(sct, m) for m in monitors]
            tick += 1
            goal, gain = self.target(self.frames, s, self.sound)
            direct = s["mode"] in ("calibrate", "music")  # smoothing would blur the beat
            current += (goal - current) * (1.0 if direct else 1 - 0.92 * s["smoothing"])
            shown = np.clip(current * gain, 0, 255)
            self.colors = shown.round().astype(int).tolist()
            # calibration colours go out untouched; the preview always shows screen values
            out = (self.colors if s["mode"] == "calibrate"
                   else correct(shown, s["gamma"], s["warmth"]).tolist())
            port.write(lights.colors(out))
            port.reset_input_buffer()  # discard the controller's acks
            self.status = "Connected"
            time.sleep(max(0.0, 1 / 40 - (time.perf_counter() - start)))
            self.fps = 1 / (time.perf_counter() - start)
        port.write(lights.colors([(0, 0, 0)] * lights.LEDS))
        port.flush()
