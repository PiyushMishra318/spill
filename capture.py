"""POC 1: can we sample both monitors' edges fast enough? (no lights needed)"""
import time

import mss
import numpy as np


def edge_colors(img, edge, n, depth=0.08):
    """img: HxWx3 array. Average n RGB zones along one edge, top->bottom / left->right."""
    h, w = img.shape[:2]
    dx, dy = max(1, int(w * depth)), max(1, int(h * depth))
    strip = {"left": img[:, :dx], "right": img[:, -dx:],
             "top": img[:dy], "bottom": img[-dy:]}[edge]
    axis = 0 if edge in ("left", "right") else 1
    return [tuple(int(v) for v in z.reshape(-1, 3).mean(axis=0))
            for z in np.array_split(strip, n, axis=axis)]


def grab(sct, mon):
    # BGRA -> RGB, every 4th pixel: plenty for an average colour
    return np.asarray(sct.grab(mon))[::4, ::4, 2::-1]


if __name__ == "__main__":
    test = np.zeros((10, 100, 3), np.uint8)
    test[:, :50] = (255, 0, 0)
    test[:, 50:] = (0, 0, 255)
    assert edge_colors(test, "left", 1) == [(255, 0, 0)]
    assert edge_colors(test, "right", 1) == [(0, 0, 255)]
    assert edge_colors(test, "top", 2) == [(255, 0, 0), (0, 0, 255)]

    with mss.MSS() as sct:
        mons = sct.monitors[1:]
        print("monitors:", mons)
        frames, start = 0, time.perf_counter()
        while time.perf_counter() - start < 3:
            for m in mons:
                img = grab(sct, m)
                for e in ("left", "right", "top"):
                    edge_colors(img, e, 8)
            frames += 1
        print(f"both monitors: {frames / (time.perf_counter() - start):.1f} fps")
        for i, m in enumerate(mons):
            img = grab(sct, m)
            print(i, "left", edge_colors(img, "left", 3), "right", edge_colors(img, "right", 3))
