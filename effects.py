"""Music styles. Each paints every LED from its position on the desk and what is playing.

pos is Nx2: x 0 (far left of the desk) to 1 (far right), y 0 (top) to 1 (bottom).
"""
import numpy as np

STYLES = {"auto": ("Auto", "Picks a style to suit the track"),
          "pulse": ("Pulse", "The whole desk breathes with the music"),
          "ripple": ("Ripple", "Each beat spreads out from between the screens"),
          "spectrum": ("Spectrum", "Bass in the middle, treble at the far edges"),
          "meter": ("Meter", "Loudness climbs from the bottom up")}

PALETTES = {"ember": ("Ember", ["#ff2d00", "#ff7a00", "#ffc400", "#ff3d6e"]),
            "neon": ("Neon", ["#ff0090", "#7a00ff", "#0047ff", "#00f0d0"]),
            "tide": ("Tide", ["#001cff", "#0077ff", "#00d4c8", "#7dffdc"]),
            "grove": ("Grove", ["#0a8f1e", "#7ed100", "#ffd000", "#00b894"]),
            "screen": ("From screen", [])}  # takes its colours from what you're looking at


def rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def blend(colours, where):
    """colours: Kx3; where: N values, wrapping at 1. Smooth gradient through the palette."""
    k = len(colours)
    x = (np.asarray(where) % 1.0) * k
    i = x.astype(int) % k
    f = (x - np.floor(x))[:, None]
    return colours[i] * (1 - f) + colours[(i + 1) % k] * f


class Player:
    """Holds the little state effects need between frames."""

    def __init__(self):
        self.waves, self.seen, self.turn = [], 0, 0.0
        self.auto, self.decided, self.mark = "spectrum", 0.0, 0
        self.energy = 0.0

    def choose(self, now, sound):
        """Auto style, re-decided every 8 s from beat rate and loudness. Not genre detection."""
        self.energy += (sound["level"] - self.energy) * 0.02
        if now - self.decided > 8:
            rate = (sound["beats"] - self.mark) / 8
            self.auto = ("ripple" if rate > 1.4 else "pulse" if rate > 0.7 else "spectrum")
            self.decided, self.mark = now, sound["beats"]
        return self.auto

    def render(self, style, colours, now, sound, pos):
        """colours: Kx3 floats. Returns Nx3 floats 0..255."""
        if style == "auto":
            style = self.choose(now, sound)
        x, y = pos[:, 0], pos[:, 1]
        level, beat = sound["level"], sound["beat"]
        self.turn += 0.002 + 0.01 * level
        if sound["beats"] != self.seen:
            self.seen = sound["beats"]
            self.waves.append((now, sound["beats"]))
        self.waves = [w for w in self.waves if now - w[0] < 1.2]

        if style == "pulse":
            glow = min(1.0, 0.15 + 0.7 * level + 0.4 * beat)
            return blend(colours, x * 0.35 + self.turn * 0.3) * glow
        if style == "ripple":
            out = blend(colours, x * 0.25 + self.turn * 0.2) * (0.08 + 0.2 * level)
            distance = np.abs(x - 0.5) * 2
            for born, number in self.waves:
                age = now - born
                ring = np.exp(-((distance - age * 1.3) / 0.16) ** 2) * (1 - age / 1.2)
                colour = colours[number % len(colours)]
                out = out + (colour - out) * ring[:, None]
            return out
        if style == "spectrum":
            distance = np.abs(x - 0.5) * 2
            energy = np.interp(distance, [0, 0.5, 1], [sound["bass"], sound["mid"], sound["treble"]])
            return blend(colours, distance * 0.75) * (0.06 + 0.94 * energy ** 1.5)[:, None]
        # meter: fill from the bottom; the top row lights last
        height = 1 - y
        lit = np.clip((level * 1.1 - height) * 6 + 0.5, 0, 1)
        return blend(colours, height * 0.75) * lit[:, None]
