"""Draw a page as Claude reads it: white page, background contained and centred, then the ink.

Same colours and pressure widths as the page app's canvas; close to the screen, not identical.
"""

import itertools
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

COLORS = {
    "black": (0x11, 0x11, 0x11, 255),
    "blue": (0x1A, 0x4F, 0xD6, 255),
    "red": (0xC0, 0, 0, 255),
}
FONT = (
    Path(__file__).parent / "fonts" / "DejaVuSans.ttf"
)  # has ä ö ü ß; Pillow's own font draws boxes
LAYOUT_COLORS = {"black": "#111111", "grey": "#808080", "lightgrey": "#d0d0d0"}
SCALE = 2  # ink is drawn at 2x and scaled down, which smooths it like the canvas anti-aliasing


@lru_cache(maxsize=16)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size)


def _pressure(raw: float) -> float:
    return 0.5 if raw == 0 else min(1.0, max(0.0, raw))  # 0 means "no pressure", as on screen


def _diameter(width: float, pressure: float) -> int:
    return max(1, round(SCALE * width * (0.3 + 1.4 * _pressure(pressure))))


def draw_page(
    size: tuple[int, int], background: Path | None, strokes: Sequence[Any]
) -> Image.Image:
    """The page as an RGB image; stored points are clamped to the op ranges, never trusted."""
    w, h = size
    page = Image.new("RGB", size, "white")
    if background is not None:
        with Image.open(background) as raw:
            bg = raw.convert("RGB")  # JPEG may be CMYK or grey
        k = min(w / bg.width, h / bg.height)
        fit = (max(1, round(bg.width * k)), max(1, round(bg.height * k)))
        page.paste(bg.resize(fit, Image.Resampling.LANCZOS), ((w - fit[0]) // 2, (h - fit[1]) // 2))
    ink = Image.new("RGBA", (w * SCALE, h * SCALE), (0, 0, 0, 0))
    pen = ImageDraw.Draw(ink)

    def at(pt: Sequence[float]) -> tuple[float, float]:
        x = min(2.0 * w, max(-1.0 * w, pt[0]))
        y = min(2.0 * h, max(-1.0 * h, pt[1]))
        return (x * SCALE, y * SCALE)

    def dot(xy: tuple[float, float], d: int, color: tuple[int, int, int, int]) -> None:
        r = d / 2
        pen.ellipse((xy[0] - r, xy[1] - r, xy[0] + r, xy[1] + r), fill=color)

    for stroke in strokes:
        color = COLORS[stroke["color"]]
        if stroke.get("kind") == "text":  # a typed answer: baseline-left, in drawing order
            pen.text(
                at((stroke["x"], stroke["y"])),
                stroke["text"],
                fill=color,
                font=_font(SCALE * stroke["size"]),
                anchor="ls",
            )
            continue
        pts = stroke["points"]
        if len(pts) == 1:
            dot(at(pts[0]), _diameter(stroke["width"], pts[0][2]), color)
        for a, b in itertools.pairwise(pts):
            d = _diameter(stroke["width"], b[2])  # a segment takes its end point's pressure
            pen.line((at(a), at(b)), fill=color, width=d)
            dot(at(a), d, color)  # round caps and joins
            dot(at(b), d, color)
    small = ink.resize(size, Image.Resampling.LANCZOS)  # RGBA is resized premultiplied
    page.paste(small, (0, 0), small)
    return page


def draw_layout(size: tuple[int, int], items: Sequence[Any]) -> Image.Image:
    """A page background from a validated layout: text, lines and rectangles on white.

    Items are checked by the store before they get here (agent ADR 0020); a text anchors at its
    baseline-left, like a mark label.
    """
    page = Image.new("RGB", size, "white")
    pen = ImageDraw.Draw(page)
    for item in items:
        color = LAYOUT_COLORS[item.get("color", "black")]
        match item["kind"]:
            case "text":
                font = ImageFont.truetype(str(FONT), item["size"])
                pen.text((item["x"], item["y"]), item["text"], fill=color, font=font, anchor="ls")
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
