"""Draw a page as Claude reads it: white page, background contained and centred, then the ink.

Same colours and smooth ink outline as the page app's canvas; close to the screen, not identical
(agent ADR 0049 measures how close).
"""

import math
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, cast

from PIL import Image, ImageDraw, ImageFont

COLORS = {
    "black": (0x11, 0x11, 0x11, 255),
    "blue": (0x1A, 0x4F, 0xD6, 255),
    "red": (0xC0, 0, 0, 255),
}
FONT = (
    Path(__file__).parent / "fonts" / "DejaVuSans.ttf"
)  # has ä ö ü ß; Pillow's own font draws boxes
BENGALI_FONT = Path(__file__).parent / "fonts" / "NotoSansBengali-Regular.ttf"  # DejaVu has none
# A Bengali run: the Bengali block and the dandas, with joiners kept only inside a run. The page's
# @font-face unicode-range (web/app.css) lists the same characters, so canvas and PNG agree.
BENGALI = r"\u0980-\u09ff\u0964\u0965"  # the Bengali block and the dandas
# A run holds the spaces between its words too, so a Bengali sentence is one layout
BENGALI_RUN = re.compile(rf"([{BENGALI}](?:[{BENGALI}\u200c\u200d ]*[{BENGALI}])?)")
MAX_RUNS = 64  # each run is its own layout; a line with more is drawn in one font (render cost)
LAYOUT_COLORS = {
    "black": "#111111",
    "grey": "#808080",
    "lightgrey": "#d0d0d0",
    "white": "#ffffff",
    "blue": "#1a4fd6",  # the pen colours
    "red": "#c00000",
}
MARKS_RED = (0xFF, 0x17, 0x44)
MARKS_RED_NEAR = 60  # a layout colour this close (RGB distance) to the marks red is refused
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
RECOLOR_MIN_BLEND = 0.1  # a pixel this faint (0 white, 1 the from colour) is left alone
RECOLOR_MAX_OFF = 48  # RGB distance a pixel may lie from the white to from line
SCALE = 2  # ink is drawn at 2x and scaled down, which smooths it like the canvas anti-aliasing
MAX_POINTS = 5000  # the store's longest stroke; a longer one arrives split into parts
SMOOTH_SIDE = 2  # pressure is averaged over 2 points on each side: a 5-point window
PIECE_SAMPLES = 32  # at most this many samples along one piece, so a page costs per point
CHORD_REACH = 3  # the curve strays at most this far from the chord between two stored points


@lru_cache(maxsize=64)
def _font(size: int, path: Path = FONT) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size)


def _text(
    pen: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    fill: str | tuple[int, int, int, int],
    size: int,
) -> None:
    """One line, baseline-left: Bengali runs in Noto Sans Bengali, the rest in DejaVu Sans.

    Each run is laid out on its own (Raqm shapes conjuncts and vowel signs when Pillow has it).
    A line of more than MAX_RUNS runs, which only text that flips script every few letters
    reaches, is drawn whole in DejaVu Sans (its Bengali as boxes in the PNG): one layout, not
    hundreds, on the shared render worker.
    """
    parts = BENGALI_RUN.split(text)  # odd parts are the Bengali runs
    runs = [(run, BENGALI_FONT if i % 2 else FONT) for i, run in enumerate(parts) if run]
    if len(runs) > MAX_RUNS:
        runs = [(text, FONT)]  # ponytail: DejaVu is the cheapest layout; the text stays in ink.json
    x, y = xy
    for run, path in runs:
        font = _font(size, path)
        pen.text((x, y), run, fill=fill, font=font, anchor="ls")
        x += font.getlength(run)


def _pressure(raw: float) -> float:
    return 0.5 if raw == 0 else min(1.0, max(0.0, raw))  # 0 means "no pressure", as on screen


def rgb(color: str) -> tuple[int, int, int]:
    """A #rrggbb string as a tuple."""
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))


def layout_color(value: object) -> str | None:
    """A layout colour (name or #rrggbb) as #rrggbb; None if unknown or near the marks red."""
    if isinstance(value, str) and value in LAYOUT_COLORS:
        color = LAYOUT_COLORS[value]
    elif isinstance(value, str) and HEX_RE.fullmatch(value):
        color = value.lower()
    else:
        return None
    dist = sum((a - b) ** 2 for a, b in zip(rgb(color), MARKS_RED, strict=True)) ** 0.5
    return None if dist <= MARKS_RED_NEAR else color


def fit_background(size: tuple[int, int], background: Path | BinaryIO | None) -> Image.Image:
    """The page's background contained and centred on white (white when there is none)."""
    w, h = size
    page = Image.new("RGB", size, "white")
    if background is not None:
        with Image.open(background) as raw:
            bg = raw.convert("RGB")  # JPEG may be CMYK or grey
        k = min(w / bg.width, h / bg.height)
        fit = (max(1, round(bg.width * k)), max(1, round(bg.height * k)))
        page.paste(bg.resize(fit, Image.Resampling.LANCZOS), ((w - fit[0]) // 2, (h - fit[1]) // 2))
    return page


def recolor(page: Image.Image, boxes: Sequence[Sequence[float]], src: str, dst: str) -> int:
    """Repaint src-coloured pixels inside the boxes as dst, keeping edges; returns pixels matched.

    A pixel's blend a is its projection on the line from white to src (0 white, 1 src). It is
    repainted when a is at least RECOLOR_MIN_BLEND and it lies at most RECOLOR_MAX_OFF from that
    line; it becomes white blended to dst by the same a (capped at 1).
    """
    s, d = rgb(src), rgb(dst)
    v = [c - 255 for c in s]
    norm = sum(c * c for c in v)
    cache: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}

    def convert(px: tuple[int, int, int]) -> tuple[int, int, int] | None:
        if px not in cache:
            p = [c - 255 for c in px]
            a = sum(x * y for x, y in zip(p, v, strict=True)) / norm
            off = sum((x - a * y) ** 2 for x, y in zip(p, v, strict=True)) ** 0.5
            ok = a >= RECOLOR_MIN_BLEND and off <= RECOLOR_MAX_OFF
            cache[px] = (
                tuple(round(255 + min(a, 1.0) * (c - 255)) for c in d) if ok else None  # type: ignore[assignment]
            )
        return cache[px]

    changed = 0
    for x, y, w, h in boxes:
        box = (round(x), round(y), round(x + w), round(y + h))
        region = page.crop(box)
        pixels = cast("list[tuple[int, int, int]]", list(region.get_flattened_data()))
        out = []
        for px in pixels:
            new = convert(px)
            out.append(new if new is not None else px)
            changed += new is not None
        region.putdata(out)
        page.paste(region, box[:2])
    return changed


def _smooth_pressures(pts: Sequence[Sequence[float]], seed: float | None = None) -> list[float]:
    """Each point's pressure as drawn: raw 0 reads 0.5, then the mean over SMOOTH_SIDE points each
    side, the ends repeating their own value; a seed (a stroke continued after MAX_POINTS) stands
    for the points before the first, and the first takes it, so the seam has no step."""
    raw = [_pressure(p[2] if len(p) > 2 else 0) for p in pts]
    n = len(raw)

    def at(i: int) -> float:
        if i < 0:
            return raw[0] if seed is None else seed
        return raw[min(i, n - 1)]

    out = [
        sum(at(i + k) for k in range(-SMOOTH_SIDE, SMOOTH_SIDE + 1)) / (2 * SMOOTH_SIDE + 1)
        for i in range(n)
    ]
    if seed is not None and out:
        out[0] = seed
    return out


def _seam_seed(prev: Mapping[str, Any] | None, stroke: Mapping[str, Any]) -> float | None:
    """The pressure a stroke split at MAX_POINTS starts with: the last smoothed pressure of the
    part before it (same colour and width, ending at this one's first point), else None."""
    if (
        prev is None
        or prev.get("kind") == "text"
        or len(prev["points"]) < MAX_POINTS
        or prev["color"] != stroke["color"]
        or prev["width"] != stroke["width"]
    ):
        return None
    a, b = prev["points"][-1], stroke["points"][0]
    if a[0] != b[0] or a[1] != b[1]:
        return None
    return _smooth_pressures(prev["points"])[-1]


Point = tuple[float, float]


def _handle(a: Point, b: Point, c: Point, reach: float) -> Point:
    """The Bézier handle at b of the piece from b to c, a on b's other side: centripetal
    Catmull-Rom in Yuksel's Bézier form, shortened to lie over the chord and within reach x 4/3
    of its line (a cubic strays at most 3/4 as far as its handles)."""
    (ax, ay), (bx, by), (cx, cy) = a, b, c
    length = math.hypot(cx - bx, cy - by)
    back = math.hypot(bx - ax, by - ay)
    if not back or not length:
        return b  # a stroke's end: no handle
    d1, d2 = math.sqrt(back), math.sqrt(length)
    k = 3 * d1 * (d1 + d2)
    hx = (back * (cx - bx) - length * (ax - bx)) / k
    hy = (back * (cy - by) - length * (ay - by)) / k
    ux, uy = (cx - bx) / length, (cy - by) / length
    along = hx * ux + hy * uy
    if along <= 0:
        return b  # a turn sharper than a right angle: a corner, rounded by the discs
    off = abs(hx * uy - hy * ux)
    s = min(1.0, length / along, reach * 4 / 3 / off if off else 1.0)
    return (bx + hx * s, by + hy * s)


def _outline(xy: list[Point], r: list[float], widest: float) -> list[tuple[Point, float]]:
    """Samples (centre, half-width) about every 2 page units along the cubic pieces through the
    points; discs at the samples joined by quads make the stroke's one outline."""
    if len(xy) == 1:
        return [(xy[0], r[0])]
    out: list[tuple[Point, float]] = []
    for i in range(len(xy) - 1):
        ra, rb = r[i], r[i + 1]
        reach = min(CHORD_REACH, min(ra, rb) + 1, widest - max(ra, rb))
        (ax, ay), (bx, by) = xy[i], xy[i + 1]
        c1x, c1y = _handle(xy[i - 1] if i else xy[i], xy[i], xy[i + 1], reach)
        c2x, c2y = _handle(xy[i + 2] if i + 2 < len(xy) else xy[i + 1], xy[i + 1], xy[i], reach)
        # ponytail: every 2 units, at most PIECE_SAMPLES: a long piece is near-straight (within
        # CHORD_REACH of its chord); the cap keeps far-apart points cheap (PR #137 S1).
        n = max(1, min(math.ceil(math.hypot(bx - ax, by - ay) / 2), PIECE_SAMPLES))
        for k in range(1 if i else 0, n + 1):
            t = k / n
            u = 1 - t
            x = u * u * u * ax + 3 * u * u * t * c1x + 3 * u * t * t * c2x + t * t * t * bx
            y = u * u * u * ay + 3 * u * u * t * c1y + 3 * u * t * t * c2y + t * t * t * by
            out.append(((x, y), ra + (rb - ra) * t))
    return out


def draw_page(
    size: tuple[int, int], background: Path | BinaryIO | None, strokes: Sequence[Any]
) -> Image.Image:
    """The page as an RGB image; stored points are clamped to the op ranges, never trusted.

    Ink is drawn like the page app's smooth ink (agent ADRs 0047 and 0049): per stroke, pressure
    smoothed over 5 points, a centripetal Catmull-Rom centreline kept near its chords, and one
    outline of discs and quads whose half-width is width x (0.3 + 1.4 p) / 2.
    """
    w, h = size
    page = fit_background(size, background)
    ink = Image.new("RGBA", (w * SCALE, h * SCALE), (0, 0, 0, 0))
    pen = ImageDraw.Draw(ink)

    def at(pt: Sequence[float]) -> Point:
        return (min(2.0 * w, max(-1.0 * w, pt[0])), min(2.0 * h, max(-1.0 * h, pt[1])))

    prev: Mapping[str, Any] | None = None
    for stroke in strokes:
        color = COLORS[stroke["color"]]
        if stroke.get("kind") == "text":  # a typed answer: baseline-left, in drawing order
            x, y = at((stroke["x"], stroke["y"]))
            _text(pen, (x * SCALE, y * SCALE), stroke["text"], color, SCALE * stroke["size"])
            prev = stroke
            continue
        pts = stroke["points"]
        pressure = _smooth_pressures(pts, _seam_seed(prev, stroke))
        prev = stroke
        xy: list[Point] = []
        r: list[float] = []
        for pt, p in zip(pts, pressure, strict=True):
            xy_pt = at(pt)
            if xy and xy[-1] == xy_pt:
                continue  # a repeated point adds no length
            xy.append(xy_pt)
            r.append(stroke["width"] * (0.3 + 1.4 * p) / 2)
        if not xy:
            continue
        last: tuple[Point, float] | None = None
        for (x, y), rad in _outline(xy, r, stroke["width"] * 0.85 + 1.5):
            cx, cy, rs = x * SCALE, y * SCALE, rad * SCALE
            pen.ellipse((cx - rs, cy - rs, cx + rs, cy + rs), fill=color)
            if last is not None:
                (px, py), pr = last
                length = math.hypot(cx - px, cy - py)
                if length:
                    nx, ny = -(cy - py) / length, (cx - px) / length
                    quad = [
                        (px - nx * pr, py - ny * pr),
                        (cx - nx * rs, cy - ny * rs),
                        (cx + nx * rs, cy + ny * rs),
                        (px + nx * pr, py + ny * pr),
                    ]
                    pen.polygon(quad, fill=color)
            last = ((cx, cy), rs)
    small = ink.resize(size, Image.Resampling.LANCZOS)  # RGBA is resized premultiplied
    page.paste(small, (0, 0), small)
    return page


def draw_layout(
    size: tuple[int, int], items: Sequence[Any], base: Image.Image | None = None
) -> Image.Image:
    """A page background from a validated layout: text, lines and rectangles on white (or base).

    Items are checked by the store before they get here (agent ADR 0020); a text anchors at its
    baseline-left, like a mark label.
    """
    page = base.copy() if base is not None else Image.new("RGB", size, "white")
    pen = ImageDraw.Draw(page)
    for item in items:
        color = layout_color(item.get("color", "black")) or "#111111"
        match item["kind"]:
            case "text":
                _text(pen, (item["x"], item["y"]), item["text"], color, item["size"])
            case "line":
                pen.line(
                    [tuple(p) for p in item["points"]],
                    fill=color,
                    width=item["width"],
                    joint="curve",
                )
            case "rect":
                x, y = item["x"], item["y"]
                box = (x, y, x + item["w"], y + item["h"])
                if item.get("fill"):
                    pen.rectangle(box, fill=color)
                else:
                    pen.rectangle(box, outline=color, width=item["width"])
    return page
