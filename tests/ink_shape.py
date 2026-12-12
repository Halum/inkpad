"""Shape checks of drawn ink (spec #130, decisions B3 and S8) on a 1240 x 1754 mask.

Shared by the page app's e2e tests and render.py's tests: a mask is a PIL "L" image in page units
where 255 is ink. tests/fixtures/strokes.json holds the shared test strokes.
"""

import io
import itertools
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw

from inkpad.render import COLORS, draw_page

W, H = 1240, 1754
INK = 128  # a pixel at least half covered counts as ink
CASES: dict[str, list[dict[str, Any]]] = json.loads(
    (Path(__file__).parent / "fixtures" / "strokes.json").read_text()
)["cases"]


def alpha_mask(png: bytes) -> Image.Image:
    """The ink of a transparent canvas PNG: its alpha channel."""
    with Image.open(io.BytesIO(png)) as im:
        return im.convert("RGBA").getchannel("A")


def _ink(mask: Image.Image, x: int, y: int) -> bool:
    return 0 <= x < mask.width and 0 <= y < mask.height and int(mask.getpixel((x, y))) >= INK  # type: ignore[arg-type]


def gaps(mask: Image.Image, strokes: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """(a) Points sampled each 1 page unit along a stored polyline with no ink within 1.5 units."""
    out = []
    for stroke in strokes:
        pts = stroke["points"]
        samples = [(float(pts[0][0]), float(pts[0][1]))]
        for (ax, ay, *_), (bx, by, *_) in itertools.pairwise(pts):
            n = max(1, math.ceil(math.hypot(bx - ax, by - ay)))
            samples += [(ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(1, n + 1)]
        for x, y in samples:
            near = (
                (i, j)
                for i in range(math.floor(x - 2), math.ceil(x + 2))
                for j in range(math.floor(y - 2), math.ceil(y + 2))
                if math.hypot(i + 0.5 - x, j + 0.5 - y) <= 1.5
            )
            if not any(_ink(mask, i, j) for i, j in near):
                out.append((x, y))
    return out


def _allowed(polylines: list[tuple[list[list[float]], float]]) -> Image.Image:
    """Pixels within each polyline's distance of it."""
    area = Image.new("L", (W, H), 0)
    draw = ImageDraw.Draw(area)
    for pts, reach in polylines:
        xy = [(float(p[0]), float(p[1])) for p in pts]
        if len(xy) > 1:
            draw.line(xy, fill=255, width=round(2 * reach))
        for x, y in xy:
            draw.ellipse((x - reach, y - reach, x + reach, y + reach), fill=255)
    return area


def _count(img: Image.Image) -> int:
    """Non-zero pixels."""
    return sum(img.histogram()[1:])


def _beyond(ink: Image.Image, polylines: list[tuple[list[list[float]], float]]) -> int:
    """Non-zero pixels of a 0/255 image whose centre lies farther than reach from every polyline.

    The drawn area finds the candidates fast; its raster edge is off by up to a pixel, so each
    candidate is measured exactly.
    """
    left = ImageChops.subtract(ink, _allowed(polylines))
    box = left.getbbox()
    if not box:
        return 0
    x0, y0, x1, y1 = box
    hits = [
        (x + 0.5, y + 0.5) for y in range(y0, y1) for x in range(x0, x1) if left.getpixel((x, y))
    ]
    return sum(1 for x, y in hits if not any(_near(x, y, pts, r) for pts, r in polylines))


def _near(x: float, y: float, pts: list[list[float]], reach: float) -> bool:
    for (ax, ay, *_), (bx, by, *_) in itertools.pairwise(pts + pts[-1:]):
        dx, dy = bx - ax, by - ay
        len2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / len2)) if len2 else 0.0
        if math.hypot(x - ax - t * dx, y - ay - t * dy) <= reach:
            return True
    return False


def spikes(mask: Image.Image, strokes: list[dict[str, Any]]) -> int:
    """(b) Ink pixels farther than width x 1.7 / 2 + 2 page units from every stored polyline."""
    ink = mask.point(lambda v: 255 if v >= INK else 0)
    return _beyond(ink, [(s["points"], s["width"] * 1.7 / 2 + 2) for s in strokes])


def dot_shape(mask: Image.Image) -> tuple[float, float]:
    """(c) The ink's bounding box (pixels at least half ink) aspect, width / height, and the ink's
    share of that box, summed by alpha."""
    ink = mask.point(lambda v: 255 if v >= INK else 0)
    box = ink.getbbox()
    assert box, "no ink"
    x0, y0, x1, y1 = box
    # Alpha-weighted, so an anti-aliased edge pixel counts for the part it covers.
    covered = sum(v * n for v, n in enumerate(mask.crop(box).histogram())) / 255
    return (x1 - x0) / (y1 - y0), covered / ((x1 - x0) * (y1 - y0))


def jumped(live: Image.Image, final: Image.Image, points: list[list[float]]) -> int:
    """(d) Pixels whose ink differs between the live and the final drawing farther than 3 page
    units from the stroke's last 8 points."""
    a = live.point(lambda v: 255 if v >= INK else 0)
    b = final.point(lambda v: 255 if v >= INK else 0)
    diff = ImageChops.difference(a, b)
    return _beyond(diff, [(points[-8:], 3)])


def thickness(mask: Image.Image, x: int) -> int:
    """Ink pixels in one column."""
    return _count(mask.crop((x, 0, x + 1, mask.height)).point(lambda v: 255 if v >= INK else 0))


def png_mask(strokes: list[dict[str, Any]]) -> Image.Image:
    """The strokes drawn alone by render.py into the page PNG, as a mask: how far each pixel went
    from white toward the strokes' colour (each fixture case has one colour)."""
    page = draw_page((W, H), None, strokes).convert("L")
    r, g, b, _ = COLORS[strokes[0]["color"]]
    full = 255 - (299 * r + 587 * g + 114 * b) / 1000
    return page.point(lambda v: min(255, round((255 - v) * 255 / full)))


def parity(a: Image.Image, b: Image.Image) -> tuple[float, int]:
    """(B2) Two drawings of the same ink: the IoU of their ink, and the ink pixels of either
    farther than 2 page units from the other's ink."""
    ia = a.point(lambda v: 255 if v >= INK else 0)
    ib = b.point(lambda v: 255 if v >= INK else 0)
    inter = _count(ImageChops.multiply(ia, ib))
    union = _count(ImageChops.lighter(ia, ib))

    def grown(img: Image.Image) -> Image.Image:
        out = img
        for dx in range(-2, 3):
            for dy in range(-2, 3):
                if dx * dx + dy * dy <= 4:
                    out = ImageChops.lighter(out, ImageChops.offset(img, dx, dy))
        return out

    far = _count(ImageChops.subtract(ia, grown(ib))) + _count(ImageChops.subtract(ib, grown(ia)))
    return inter / union, far
