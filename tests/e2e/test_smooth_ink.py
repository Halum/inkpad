"""Smooth ink (spec #130, ticket #132): each stroke is one smooth filled outline, drawn the same
for saved ink, the stroke being written and other devices' provisional strokes; a debug switch
brings back the old segment drawing for comparison."""

import base64
import json
import math
from typing import Any

import pytest
from PIL import ImageChops
from playwright.sync_api import Browser, Page

from tests.conftest import App
from tests.e2e.conftest import DRAW_JS, Ink
from tests.e2e.test_sharp_canvas import device, sheet_of
from tests.ink_shape import CASES, alpha_mask, dot_shape, gaps, jumped, spikes, thickness

# 900 CSS px is the widest page: at this ratio its canvas is 1240 x 1754, one pixel per page unit.
UNIT_DPR = 1240 / 900
WIDE = (1100, 1500)

# Everything the writer sees on page nth: its canvases stacked, at the page canvas's size, as a PNG.
SNAP_JS = """
async (nth) => {
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  const cs = [...document.querySelectorAll('.page')[nth].querySelectorAll('canvas')];
  const out = document.createElement('canvas');
  out.width = cs[0].width; out.height = cs[0].height;
  const ctx = out.getContext('2d');
  for (const c of cs) if (c.width) ctx.drawImage(c, 0, 0, out.width, out.height);
  return out.toDataURL('image/png');
}
"""

# A pen stroke in phases, each point [x, y, pressure]; 'move' waits a frame after each point.
PEN_JS = """
async ([pts, phase]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const make = (type, [x, y, p], buttons) => new PointerEvent(type, {
    pointerId: 11, pointerType: 'pen', isPrimary: true, pressure: p, buttons, button: 0,
    clientX: rect.left + (x * rect.width) / 1240, clientY: rect.top + (y * rect.height) / 1754,
    bubbles: true, cancelable: true,
  });
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  if (phase === 'down') el.dispatchEvent(make('pointerdown', pts[0], 1));
  if (phase === 'move') {
    for (const p of pts) {
      el.dispatchEvent(make('pointermove', p, 1));
      await frame();
    }
  }
  if (phase === 'burst') {
    for (const p of pts) el.dispatchEvent(make('pointermove', p, 1));
    await frame();
    await frame();
  }
  if (phase === 'up') el.dispatchEvent(make('pointerup', pts[pts.length - 1], 0));
}
"""

# Count clearRect calls per canvas: a full redraw clears the canvas first.
CLEARS_INIT = """
(() => {
  const clear = CanvasRenderingContext2D.prototype.clearRect;
  CanvasRenderingContext2D.prototype.clearRect = function (...a) {
    this.canvas.clears = (this.canvas.clears || 0) + 1;
    return clear.apply(this, a);
  };
})();
"""
# Count arc calls per canvas: the cost of drawing ink is about one disc per sample.
ARCS_INIT = """
(() => {
  const arc = CanvasRenderingContext2D.prototype.arc;
  CanvasRenderingContext2D.prototype.arc = function (...a) {
    this.canvas.arcs = (this.canvas.arcs || 0) + 1;
    return arc.apply(this, a);
  };
})();
"""
ARCS_JS = "() => document.querySelector('.page canvas.wet').arcs || 0"
CLEARS_JS = """
() => [...document.querySelector('.page').querySelectorAll('canvas')].map((c) => c.clears || 0)
"""
RESET_JS = "() => { for (const c of document.querySelectorAll('canvas')) c.clears = 0; }"
AREA_JS = (
    "() => [...document.querySelectorAll('canvas')].reduce((n, c) => n + c.width * c.height, 0)"
)
WIDTH_JS = "() => document.querySelector('.page canvas').width"


def snap(page: Page, nth: int = 0) -> Any:
    url = str(page.evaluate(SNAP_JS, nth))
    return alpha_mask(base64.b64decode(url.split(",", 1)[1]))


def same(a: Any, b: Any) -> bool:
    """No pixel differs by more than a quarter of full ink. Where a wet stroke's settled start
    meets its tail the two fills share an anti-aliased edge pixel or two (ADR 0047), and the two
    devices settle at different points."""
    return max(ImageChops.difference(a, b).histogram()[65:]) == 0


def seeded(app: App, strokes: list[dict[str, Any]]) -> dict[str, Any]:
    sheet = app.new_sheet()
    path = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    path.write_text(json.dumps({"strokes": strokes}))
    return sheet


def open_unit(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.open_sheet(sheet)
    ink.wait_for(lambda: ink.page.evaluate(WIDTH_JS) == 1240, timeout=5)


def log_text(page: Page) -> str:
    return page.evaluate("document.querySelector('#debug pre').textContent") or ""


@pytest.mark.parametrize("case", sorted(CASES))
def test_saved_fixture_ink_has_no_gaps_or_spikes(browser: Browser, app: App, case: str) -> None:
    strokes = CASES[case]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        open_unit(ink, seeded(app, strokes))
        mask = snap(page)
        assert gaps(mask, strokes) == []
        assert spikes(mask, strokes) == 0
        if case == "dot":
            aspect, share = dot_shape(mask)
            assert 0.9 <= aspect <= 1.1
            assert 0.7 <= share <= 0.85


def test_pressure_is_smoothed_and_raw_zero_reads_half(browser: Browser, app: App) -> None:
    # Pressure 0, 1, 0, 1, ...: averaged over at least 4 points, with 0 read as 0.5, the line is an
    # even 10 x (0.3 + 1.4 x 0.75) = 13.5 thick; drawn per point it jumps between 10 and 17.
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        open_unit(ink, seeded(app, CASES["noisy_pressure"]))
        mask = snap(page)
        widths = [thickness(mask, x) for x in range(300, 900)]
        assert max(widths) - min(widths) <= 3, widths
        assert 12 <= sum(widths) / len(widths) <= 15, widths


def test_mouse_zigzag_and_slow_curve_are_whole(browser: Browser, app: App) -> None:
    zigzag = [[150 + 40 * i, 300 + (120 if i % 2 else 0)] for i in range(20)]
    curve = [
        [620 + 150 * math.cos(i / 75), 1000 + 150 * math.sin(i / 75)] for i in range(0, 400, 2)
    ]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        sheet = app.new_sheet()
        open_unit(ink, sheet)
        page.evaluate(DRAW_JS, [zigzag, "mouse", 0])
        page.evaluate(DRAW_JS, [curve, "mouse", 0])
        ink.wait_strokes(sheet, 2)
        strokes = ink.strokes(sheet)
        mask = snap(page)
        assert gaps(mask, strokes) == []
        assert spikes(mask, strokes) == 0


def test_a_click_draws_a_round_dot(browser: Browser, app: App) -> None:
    # At DPR 3 the dot is about 37 backing pixels wide, so its anti-aliased edge is a small part
    # of the box (at 17 px, Linux WebKit's edge put the share at 0.6975).
    with device(browser, app, *WIDE, 3) as page:
        ink = Ink(page, app)
        sheet = app.new_sheet()
        ink.open_sheet(sheet)
        page.get_by_role("button", name="Thick", exact=True).click()
        page.evaluate(PEN_JS, [[[600, 800, 1]], "down"])  # a firm tap: a dot 17 units wide
        page.evaluate(PEN_JS, [[[600, 800, 1]], "up"])
        ink.wait_strokes(sheet, 1)
        aspect, share = dot_shape(snap(page))
        assert 0.9 <= aspect <= 1.1
        assert 0.7 <= share <= 0.85


def test_the_stroke_does_not_jump_at_pen_up(browser: Browser, app: App) -> None:
    pts = [[200 + 6 * i, 600 + 80 * math.sin(i / 9), 0.2 + 0.7 * (i % 5) / 4] for i in range(80)]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        sheet = app.new_sheet()
        open_unit(ink, sheet)
        page.evaluate(PEN_JS, [pts, "down"])
        page.evaluate(PEN_JS, [pts[1:-2], "move"])
        live = snap(page)  # before the last points arrive: they settle the end at pen-up
        page.evaluate(PEN_JS, [pts[-2:], "move"])
        page.evaluate(PEN_JS, [pts, "up"])
        ink.wait_strokes(sheet, 1)
        final = snap(page)
        assert gaps(final, ink.strokes(sheet)) == []
        assert jumped(live, final, pts) == 0


def test_the_stroke_being_written_is_drawn_on_the_wet_overlay(browser: Browser, app: App) -> None:
    pts = [[200 + 8 * i, 500 + 3 * i, 0.5] for i in range(40)]
    with device(browser, app, 820, 1180, 3) as page:
        page.add_init_script(CLEARS_INIT)
        ink = Ink(page, app)
        sheet = sheet_of(app, 12)
        ink.open_sheet(sheet)
        page.evaluate(PEN_JS, [pts, "down"])
        page.evaluate(PEN_JS, [pts[1:3], "move"])
        page.evaluate(RESET_JS)
        page.evaluate(PEN_JS, [pts[3:], "move"])  # one frame per point
        clears = page.evaluate(CLEARS_JS)
        assert len(clears) == 2  # the page canvas and the wet overlay over it
        assert clears[0] == 0  # the page canvas is never redrawn while writing
        assert clears[1] >= 10  # the overlay is, per frame
        assert page.evaluate(AREA_JS) <= 40_000_000  # the overlay counts in the budget
        page.evaluate(PEN_JS, [pts, "up"])
        ink.wait_strokes(sheet, 1)
        mask = snap(page)
        k = mask.width / 1240
        assert mask.getpixel((round(pts[20][0] * k), round(pts[20][1] * k))) >= 128


def test_a_provisional_stroke_draws_like_the_writer_sees_it(browser: Browser, app: App) -> None:
    pts = [[150 + 7 * i, 900 + 120 * math.sin(i / 11), 0.3 + 0.6 * (i % 3) / 2] for i in range(90)]
    sheet = app.new_sheet()
    with (
        device(browser, app, *WIDE, UNIT_DPR) as writer,
        device(browser, app, *WIDE, UNIT_DPR) as reader,
    ):
        a, b = Ink(writer, app), Ink(reader, app)
        for d in (a, b):
            open_unit(d, sheet)
            d.page.wait_for_selector("body[data-live='yes']", state="attached")
        writer.evaluate(PEN_JS, [pts, "down"])
        writer.evaluate(PEN_JS, [pts[1:], "move"])
        mine = snap(writer)
        b.wait_for(lambda: same(mine, snap(reader)), timeout=5)
        writer.evaluate(PEN_JS, [pts, "up"])
        a.wait_strokes(sheet, 1)
        done = snap(writer)
        b.wait_for(lambda: same(done, snap(reader)), timeout=5)


def test_the_smooth_ink_switch_flips_the_drawing_at_once(browser: Browser, app: App) -> None:
    with device(browser, app, 820, 1180, 2) as page:
        ink = Ink(page, app)
        ink.open_sheet(seeded(app, CASES["noisy_pressure"]))
        sharp = page.evaluate(WIDTH_JS)
        assert sharp > 1240
        page.get_by_role("button", name="Debug", exact=True).click()
        assert "smooth ink on" in log_text(page)
        switch = page.locator("#debug").get_by_role("button", name="Smooth ink on")
        assert switch.get_attribute("aria-pressed") == "true"
        switch.click()
        off = page.locator("#debug").get_by_role("button", name="Smooth ink off")
        assert off.get_attribute("aria-pressed") == "false"
        assert page.evaluate("localStorage.getItem('inkpad.smoothInk')") == "off"
        assert "smooth ink off" in log_text(page)
        ink.wait_for(lambda: page.evaluate(WIDTH_JS) == 1240, timeout=2)  # today's fixed canvas
        mask = snap(page)
        widths = [thickness(mask, x) for x in range(300, 900)]
        assert max(widths) - min(widths) >= 5  # today's segments, one width per point

        page.reload()
        page.wait_for_selector(".page[data-ink='loaded'] canvas")
        assert "smooth ink off" in log_text(page)  # logged on load
        assert page.evaluate(WIDTH_JS) == 1240

        page.get_by_role("button", name="Hide").click()
        page.locator("#debug-bar").get_by_role("button", name="Smooth ink off").click()
        on = page.locator("#debug-bar").get_by_role("button", name="Smooth ink on")
        assert on.get_attribute("aria-pressed") == "true"
        assert page.evaluate("localStorage.getItem('inkpad.smoothInk')") is None
        ink.wait_for(lambda: page.evaluate(WIDTH_JS) == sharp, timeout=2)


def test_smooth_ink_stored_off_acts_only_while_debug_is_on(browser: Browser, app: App) -> None:
    with device(browser, app, 820, 1180, 2) as page:
        ink = Ink(page, app)
        ink.open_sheet(app.new_sheet())
        sharp = page.evaluate(WIDTH_JS)
        page.evaluate("localStorage.setItem('inkpad.smoothInk', 'off')")
        page.reload()
        page.wait_for_selector(".page canvas")
        assert page.evaluate(WIDTH_JS) == sharp
        debug = page.get_by_role("button", name="Debug", exact=True)
        debug.click()
        ink.wait_for(lambda: page.evaluate(WIDTH_JS) == 1240, timeout=2)
        debug.click()
        ink.wait_for(lambda: page.evaluate(WIDTH_JS) == sharp, timeout=2)
        assert page.evaluate("localStorage.getItem('inkpad.smoothInk')") == "off"


def test_a_split_stroke_has_no_step_at_its_seam(browser: Browser, app: App) -> None:
    # The part after the seam starts with the pressure the first part ended with (S5), so the
    # pair draws like one unsplit stroke; starting from its own first pressure would bulge.
    split = CASES["seam_step"]
    # The same line as one stroke, from 60 points before the seam (smoothing looks 2 points ahead).
    whole = [{**split[0], "points": split[0]["points"][-60:] + split[1]["points"][1:]}]
    seam = int(split[1]["points"][0][0])
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        open_unit(ink, seeded(app, split))
        a = snap(page)
        open_unit(ink, seeded(app, whole))
        b = snap(page)
        steps = [thickness(a, x) - thickness(b, x) for x in range(seam - 12, seam + 12)]
        assert max(abs(d) for d in steps) <= 2, steps


def test_a_stroke_split_while_writing_is_whole(browser: Browser, app: App) -> None:
    pts = [
        [150 + (i % 900), 200 + 40 * (i // 900) + 10 * math.sin(i / 20), 0.5] for i in range(5300)
    ]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        sheet = app.new_sheet()
        open_unit(ink, sheet)
        page.evaluate(PEN_JS, [pts, "down"])
        page.evaluate(PEN_JS, [pts[1:], "burst"])
        page.evaluate(PEN_JS, [pts, "up"])
        ink.wait_strokes(sheet, 2)
        strokes = ink.strokes(sheet)
        mask = snap(page)
        assert gaps(mask, strokes) == []
        assert spikes(mask, strokes) == 0


def test_live_drawing_costs_the_same_late_in_a_long_stroke(browser: Browser, app: App) -> None:
    # Only the tail of the stroke being written is redrawn per frame; its settled start moves to
    # the page canvas, so frame 990 costs what frame 50 does.
    pts = [
        [150 + (i % 900), 300 + 40 * (i // 900) + 10 * math.sin(i / 15), 0.5] for i in range(1000)
    ]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        page.add_init_script(ARCS_INIT)
        page.add_init_script(CLEARS_INIT)
        ink = Ink(page, app)
        sheet = app.new_sheet()
        open_unit(ink, sheet)
        page.evaluate(PEN_JS, [pts, "down"])
        page.evaluate(PEN_JS, [pts[1:40], "burst"])
        page.evaluate("() => { document.querySelector('.page canvas.wet').arcs = 0; }")
        page.evaluate(PEN_JS, [pts[40:60], "move"])
        early = page.evaluate(ARCS_JS)
        page.evaluate(PEN_JS, [pts[60:980], "burst"])
        page.evaluate(RESET_JS)
        page.evaluate("() => { document.querySelector('.page canvas.wet').arcs = 0; }")
        page.evaluate(PEN_JS, [pts[980:], "move"])
        late = page.evaluate(ARCS_JS)
        assert page.evaluate(CLEARS_JS)[0] == 0  # the page canvas only gains ink meanwhile
        assert late <= early * 1.5, (early, late)
        page.evaluate(PEN_JS, [pts, "up"])
        ink.wait_strokes(sheet, 1)
        mask = snap(page)
        assert gaps(mask, ink.strokes(sheet)) == []
        assert spikes(mask, ink.strokes(sheet)) == 0
