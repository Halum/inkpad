"""Smooth red marks (spec #130, decision B4, ticket #133): a mark's stroke is drawn with the ink's
smooth outline at its fixed width, but only where the turn at a point is under 60 degrees and both
neighbours are within 40 page units; other points stay sharp corners."""

import json
import math
from typing import Any

from PIL import Image
from playwright.sync_api import Browser, Page

from tests.conftest import App
from tests.e2e.conftest import CANVAS_RED_JS, Ink
from tests.e2e.test_sharp_canvas import device
from tests.e2e.test_smooth_ink import UNIT_DPR, WIDE, open_unit, snap
from tests.ink_shape import INK, gaps, spikes

# A 16-point circle, points about 31 page units apart, each turning 22.5 degrees: all smoothed.
CENTRE, RADIUS = (400.0, 400.0), 80.0
CIRCLE = [
    [
        CENTRE[0] + RADIUS * math.cos(2 * math.pi * k / 16),
        CENTRE[1] + RADIUS * math.sin(2 * math.pi * k / 16),
    ]
    for k in range(17)
]
TICK = [[300, 600], [320, 630], [370, 550]]  # turns about 114 degrees at its vertex
LONG_U = [[200, 900], [300, 1000], [600, 1000], [700, 900]]  # 45 degree turns, arms over 40 apart
SHORT_U = [[280, 1180], [300, 1200], [330, 1200], [350, 1180]]  # the same, arms under 40 apart


def marked(app: App, strokes: list[Any], width: int = 4) -> dict[str, Any]:
    sheet = app.new_sheet()
    items = [{"kind": "stroke", "points": pts, "width": width} for pts in strokes]
    folder = app.data / "sheets" / sheet["id"]
    (folder / ".tmp-marks.json").write_text(json.dumps({"pages": {sheet["pages"][0]["id"]: items}}))
    (folder / ".tmp-marks.json").rename(folder / "marks.json")
    return sheet


def shown(page: Page, ink: Ink, sheet: dict[str, Any]) -> Image.Image:
    open_unit(ink, sheet)
    ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) > 0, timeout=3)
    mask: Image.Image = snap(page)
    return mask


def alpha(mask: Image.Image, x: float, y: float) -> int:
    return int(mask.getpixel((math.floor(x), math.floor(y))))  # type: ignore[arg-type]


def bowed(mask: Image.Image) -> list[int]:
    """Ink 1.5 page units outside the circle's radius halfway between its stored points, where its
    chords pass about 1.5 inside it: a curve's edge reaches there, a polygon's does not."""
    out = []
    for k in range(16):
        a = 2 * math.pi * (k + 0.5) / 16
        x = CENTRE[0] + (RADIUS + 1.5) * math.cos(a)
        out.append(alpha(mask, x, CENTRE[1] + (RADIUS + 1.5) * math.sin(a)))
    return out


def test_a_many_point_circle_is_drawn_smooth(browser: Browser, app: App) -> None:
    strokes = [{"points": CIRCLE, "width": 4}]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        mask = shown(page, Ink(page, app), marked(app, [CIRCLE]))
        assert gaps(mask, strokes) == []
        assert spikes(mask, strokes) == 0
        assert min(bowed(mask)) >= INK


def test_a_tick_keeps_ink_at_its_vertex(browser: Browser, app: App) -> None:
    strokes = [{"points": TICK, "width": 6}]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        mask = shown(page, Ink(page, app), marked(app, [TICK], width=6))
        assert alpha(mask, 320, 630) >= INK
        assert gaps(mask, strokes) == []
        assert spikes(mask, strokes) == 0


def test_far_neighbours_keep_a_corner_and_near_ones_smooth_it(browser: Browser, app: App) -> None:
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        mask = shown(page, Ink(page, app), marked(app, [LONG_U, SHORT_U]))
        assert alpha(mask, 450, 1003.5) == 0  # the long U's bottom stays on its chord
        assert alpha(mask, 315, 1203.5) >= INK  # the short U's bottom bows out


def test_smooth_ink_off_draws_marks_as_before(browser: Browser, app: App) -> None:
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        sheet = marked(app, [SHORT_U])
        assert alpha(shown(page, ink, sheet), 315, 1203.5) >= INK
        page.get_by_role("button", name="Debug", exact=True).click()
        page.locator("#debug").get_by_role("button", name="Smooth ink on").click()
        ink.wait_for(lambda: alpha(snap(page), 315, 1203.5) == 0, timeout=3)
