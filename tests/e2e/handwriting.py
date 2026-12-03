"""Synthetic small cursive strokes and scratch-outs for the scratch-out tests.

There is no real Pencil data yet, so these are built from the sizes the writer reported:
letters 20 to 40 page units high, 8 to 15 units of sideways travel per leg.
"""

import math

Point = list[float]

# Turning points of a letter, as a share of the letter height below the x-height line
# (0 = top, 1 = baseline, 1.7 = bottom of the descender of a g). A joined stroke goes
# from one turning point to the next, one leg each.
LETTERS = {
    "u": [0, 1, 0, 1],
    "n": [1, 0, 1, 0, 1],
    "m": [1, 0, 1, 0, 1, 0, 1],
    "w": [0, 1, 0, 1, 0, 1, 0],
    "g": [0, 1.7, 1.0],
}


def cursive(word: str, x: float, y: float, height: float, step: float) -> list[Point]:
    """One pen stroke writing word: a leg between turning points, step units sideways per leg."""
    turns: list[float] = []
    for letter in word:
        for t in LETTERS[letter]:
            if not turns or turns[-1] != t:
                turns.append(t)
    pts: list[Point] = []
    cx = x
    for i in range(len(turns) - 1):
        y0, y1 = y + turns[i] * height, y + turns[i + 1] * height
        for k in range(6):
            t = k / 5
            ease = t * t * (3 - 2 * t)  # rounded turns, like a pen that does not stop
            wobble = 1.5 * math.sin(i * 1.7 + k)
            pts.append([round(cx + step * t + wobble, 1), round(y0 + (y1 - y0) * ease, 1)])
        cx += step
    return pts


def earlier_ink(x: float, y: float, height: float) -> list[Point]:
    """An earlier stroke of the same line: a small "n" that ends just past x, where the next stroke starts."""
    return cursive("n", x - 30, y, height, 11)


def word_ink(x: float, y: float, width: float) -> list[Point]:
    """Ink to scratch out: a wavy line of the given width, about as high as small writing."""
    return [[x + width * k / 12, y + (12 if k % 2 else -12)] for k in range(13)]


def scratch(x: float, y: float, width: float, legs: int, pitch: float) -> list[Point]:
    """A fast back-and-forth over a word: legs of width units, pitch units of travel down per leg."""
    pts: list[Point] = []
    for i in range(legs):
        x0, x1 = (x, x + width) if i % 2 == 0 else (x + width, x)
        yy = y + i * pitch
        for k in range(5):
            pts.append([round(x0 + (x1 - x0) * k / 4, 1), round(yy + pitch * k / 4, 1)])
    return pts
