"""python test_app.py"""
import numpy as np

from engine import DEFAULTS, clean, correct, screen_colors, segment_counts

left = np.zeros((100, 200, 3), np.uint8)
right = np.zeros_like(left)
left[:, :] = (255, 0, 0)
right[:, :] = (0, 0, 255)
out = screen_colors([left, right], DEFAULTS)
assert len(out) == 120
assert out[0] == (0, 0, 255) and out[-1] == (255, 0, 0)  # strip starts right, ends left

right[:, :100] = (0, 255, 0)  # bottom edge runs left -> right along the strip
out = screen_colors([left, right], DEFAULTS)
assert out[0] == (0, 255, 0) and out[20] == (0, 0, 255)

assert sum(segment_counts(clean({"counts": [30, 15, 30, 30]}, DEFAULTS))) == 120
assert clean({"counts": [120, 1, 0, 0]}, DEFAULTS) == DEFAULTS
assert clean({"mode": "boom", "color": "red", "brightness": 9}, DEFAULTS)["brightness"] == 1
# a cable as wide as the strip's middle third: no LED samples that part of the screen
left = np.zeros((100, 240, 3), np.uint8)
left[:, 80:160] = (9, 9, 9)
gapped = clean({"counts": [0, 0, 0, 40], "gaps": [[0, 0]] * 3 + [[20, 20], [0, 0]]}, DEFAULTS)
assert screen_colors([left, right], gapped)[:40] == [(0, 0, 0)] * 40
dark, white = correct(np.array([[27, 25, 26], [255, 255, 255]]), 2.2, 0.6).tolist()
assert dark == [0, 0, 0]  # a dark screen turns the lights off, no stray channel
assert white[0] == 255 > white[1] > white[2]
grey = correct(np.array([[v, v, v] for v in range(256)]), 1.8, 0.6)
assert all(r == g == b == 0 or r > g > b > 0 for r, g, b in grey.tolist())  # never a lone channel
print("ok")
