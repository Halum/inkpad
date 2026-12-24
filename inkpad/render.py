"""Draw a page as Claude reads it: white page, background contained and centred, then the ink.

Same colours and pressure widths as the page app's canvas; close to the screen, not identical.
"""

import itertools
import re
import unicodedata
import warnings
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, cast

from PIL import Image, ImageDraw, ImageFont, ImageOps

from inkpad.base import InvalidError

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
JOINERS = "\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"
MAX_PIXELS = 25_000_000  # of any picture that is opened
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
PHOTO_SIDE = 2400  # px: the long side of a stored photo, at most
PHOTO_QUALITY = 85  # of a JPEG that holds a photo
SCALE = 2  # ink is drawn at 2x and scaled down, which smooths it like the canvas anti-aliasing


@lru_cache(maxsize=64)
def _font(size: int, path: Path = FONT) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size)


def _runs(text: str) -> list[tuple[str, Path]]:
    """A line's runs in drawing order, each with the font that draws it (see _text)."""
    parts = BENGALI_RUN.split(text)  # odd parts are the Bengali runs
    runs = [(run, BENGALI_FONT if i % 2 else FONT) for i, run in enumerate(parts) if run]
    if len(runs) > MAX_RUNS:
        return [(text, FONT)]  # ponytail: DejaVu is the cheapest layout; the text stays in ink.json
    return runs


def _joined(text: str, at: int) -> bool:
    """Whether the characters around an index are drawn as one letter: a combining mark, a joiner
    or a Bengali conjunct."""
    if not 0 < at < len(text):
        return False
    before, after = text[at - 1], text[at]
    return (
        unicodedata.category(after).startswith("M")
        or after in JOINERS
        or before in JOINERS + "\N{BENGALI SIGN VIRAMA}"
    )


def text_extent(
    text: str, start: int, end: int, xy: tuple[float, float], size: int
) -> tuple[float, float, float, float]:
    """Where _text draws text[start:end] (whole letters): left, top (the font's ascent), right,
    bottom (its descent)."""
    while _joined(text, start):
        start -= 1
    while _joined(text, end):
        end += 1
    x, y = xy
    at = 0
    spans: list[tuple[float, float, float, float]] = []
    for run, path in _runs(text):
        font, a, b = _font(size, path), max(start - at, 0), min(end - at, len(run))
        width = font.getlength(run)
        if a < b:
            # Counted back from the run's end, so kerning with the letter before is in it
            left = x + width - font.getlength(run[a:])
            ascent, descent = font.getmetrics()
            spans.append((left, y - ascent, left + font.getlength(run[a:b]), y + descent))
        x += width
        at += len(run)
    lefts, tops, rights, bottoms = zip(*spans, strict=True)
    return min(lefts), min(tops), max(rights), max(bottoms)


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
    x, y = xy
    for run, path in _runs(text):
        font = _font(size, path)
        pen.text((x, y), run, fill=fill, font=font, anchor="ls")
        x += font.getlength(run)


def _pressure(raw: float) -> float:
    return 0.5 if raw == 0 else min(1.0, max(0.0, raw))  # 0 means "no pressure", as on screen


def _diameter(width: float, pressure: float) -> int:
    return max(1, round(SCALE * width * (0.3 + 1.4 * _pressure(pressure))))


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


def decode_picture(src: Path) -> Image.Image:
    """A picture decoded safely, upright: its size is checked against MAX_PIXELS before a pixel
    is decoded and a big JPEG decodes smaller (review S4). InvalidError when it cannot be read."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(src) as im:
                if im.width * im.height > MAX_PIXELS:
                    raise InvalidError(f"a photo can have at most {MAX_PIXELS} pixels")
                if im.format == "JPEG":
                    im.draft("RGB", (PHOTO_SIDE, PHOTO_SIDE))
                return ImageOps.exif_transpose(im)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Warning) as exc:
        raise InvalidError("the photo could not be read") from exc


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


def draw_page(
    size: tuple[int, int], background: Path | BinaryIO | None, strokes: Sequence[Any]
) -> Image.Image:
    """The page as an RGB image; stored points are clamped to the op ranges, never trusted."""
    w, h = size
    page = fit_background(size, background)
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
            _text(
                pen, at((stroke["x"], stroke["y"])), stroke["text"], color, SCALE * stroke["size"]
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


def draw_layout(
    size: tuple[int, int], items: Sequence[Any], base: Image.Image | None = None
) -> Image.Image:
    """A page background from a validated layout: text, lines, rectangles and pictures on white
    (or base), in layout order.

    Items are checked by changes.py before they get here (agent ADR 0020); a text anchors at its
    baseline-left, like a mark label; an image item carries its cropped source as `picture`.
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
            case "image":
                _place(page, item["picture"], item, cover=item["fit"] == "cover")
    return page


def _place(page: Image.Image, picture: Image.Image, box: Mapping[str, Any], *, cover: bool) -> None:
    """Fit a picture into the box keeping its aspect ratio: contained and centred, or covering
    the box with the overflow trimmed evenly (agent ADR 0061)."""
    x, y = round(box["x"]), round(box["y"])
    w, h = max(1, round(box["w"])), max(1, round(box["h"]))
    pic = picture.convert("RGB")
    k = (max if cover else min)(w / pic.width, h / pic.height)
    fit = (max(1, round(pic.width * k)), max(1, round(pic.height * k)))
    pic = pic.resize(fit, Image.Resampling.LANCZOS)
    if cover:
        left, top = (fit[0] - w) // 2, (fit[1] - h) // 2
        pic = pic.crop((left, top, left + w, top + h))
    page.paste(pic, (x + (w - pic.width) // 2, y + (h - pic.height) // 2))
