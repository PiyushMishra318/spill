"""Listen to what the PC is playing (WASAPI loopback) and boil it down for the lights."""
import ctypes
import threading
import time
from collections import deque

import numpy as np

RATE, BLOCK = 48000, 1024  # ~21 ms per reading
BANDS = {"bass": (30, 250), "mid": (250, 2000), "treble": (2000, 12000)}
QUIET = {"level": 0.0, "bass": 0.0, "mid": 0.0, "treble": 0.0, "beat": 0.0, "beats": 0}


class Analyser:
    """Pure maths: feed it mono blocks, get levels 0..1 relative to the recent loudest."""

    def __init__(self):
        self.peaks = dict.fromkeys(BANDS, 1e-3)
        self.history = deque(maxlen=43)  # ~0.9 s of bass, for the beat threshold
        self.previous, self.beat, self.beats, self.since = 0.0, 0.0, 0, 99
        freqs = np.fft.rfftfreq(BLOCK, 1 / RATE)
        self.bins = {k: (freqs >= lo) & (freqs < hi) for k, (lo, hi) in BANDS.items()}
        self.window = np.hanning(BLOCK)

    def feed(self, mono):
        spectrum = np.abs(np.fft.rfft(mono * self.window)) / (BLOCK / 4)
        out = {}
        for name, mask in self.bins.items():
            value = float(np.sqrt((spectrum[mask] ** 2).sum()))
            # auto gain: jump to a new peak, forget it slowly; the floor keeps hiss dark
            self.peaks[name] = max(value, self.peaks[name] * 0.997, 0.01)
            out[name] = value / self.peaks[name]
        out["level"] = max(out.values()) * 0.4 + sum(out.values()) / 3 * 0.6
        bass = float(np.sqrt((spectrum[self.bins["bass"]] ** 2).sum()))
        usual = np.mean(self.history) if self.history else 0.0
        self.since += 1
        rising = bass > self.previous
        if rising and bass > 0.03 and bass > usual * 1.4 and self.since > 9:  # max ~5 beats a second
            self.beat, self.beats, self.since = 1.0, self.beats + 1, 0
        else:
            self.beat *= 0.85
        self.previous = bass
        self.history.append(bass)
        out.update(beat=self.beat, beats=self.beats)
        return out


class Listener(threading.Thread):
    """Follows the default output device. Call want(True) to start listening."""

    def __init__(self):
        super().__init__(daemon=True)
        self.wanted, self.stop = threading.Event(), threading.Event()
        self.readings = deque([(0.0, QUIET)], maxlen=64)  # ~1.3 s, for the delay setting
        self.device, self.error = "", ""

    def want(self, on):
        self.wanted.set() if on else self.wanted.clear()

    def heard(self, delay=0.0):
        """The reading from `delay` seconds ago, so lights can wait for Bluetooth audio."""
        limit = time.monotonic() - delay
        history = list(self.readings)
        for stamp, reading in reversed(history):
            if stamp <= limit:
                return reading if limit - stamp < 0.5 else QUIET
        return QUIET

    def run(self):
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        import soundcard
        while not self.stop.is_set():
            if not self.wanted.wait(0.2):
                continue
            try:
                name = soundcard.default_speaker().name
                analyser = Analyser()
                source = soundcard.get_microphone(name, include_loopback=True)
                with source.recorder(RATE, blocksize=512) as recorder:
                    self.device, self.error, checked = name, "", time.monotonic()
                    while self.wanted.is_set() and not self.stop.is_set():
                        data = recorder.record(numframes=BLOCK)
                        mono = data.mean(axis=1) if data.ndim > 1 else data
                        self.readings.append((time.monotonic(), analyser.feed(mono[:BLOCK])))
                        if time.monotonic() - checked > 2:
                            checked = time.monotonic()
                            if soundcard.default_speaker().name != name:
                                break  # you switched speakers or headphones
            except Exception as e:  # no output device, or it vanished mid-read
                self.error = f"Can't hear your PC: {e}"
                self.stop.wait(2)
