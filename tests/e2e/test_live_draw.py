"""Live while writing: a stroke shows on the other device before pen up, the device count, pages."""

from typing import Any

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.test_live_ink import open_both, shows

STROKE = [[100, 300], [300, 320], [500, 340], [700, 300]]

PHASE_JS = """
([pts, phase]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const make = (type, [x, y], buttons) =>
    new PointerEvent(type, {
      pointerId: 7, pointerType: 'pen', isPrimary: true, pressure: 0.6, buttons, button: 0,
      clientX: rect.left + (x * rect.width) / 1240, clientY: rect.top + (y * rect.height) / 1754,
      bubbles: true, cancelable: true,
    });
  if (phase === 'down') {
    el.dispatchEvent(make('pointerdown', pts[0], 1));
    for (const p of pts.slice(1)) el.dispatchEvent(make('pointermove', p, 1));
  } else {
    el.dispatchEvent(make('pointerup', pts[pts.length - 1], 0));
  }
}
"""


def pen(ink: Ink, phase: str, pts: list[list[int]] = STROKE) -> None:
    ink.page.evaluate(PHASE_JS, [pts, phase])


def test_a_stroke_in_a_shows_in_b_before_pen_up(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    pen(ink, "down")
    shows(other, STROKE[0])
    shows(other, STROKE[3])
    assert ink.strokes(sheet) == []  # nothing saved while the pen is down
    pen(ink, "up")
    ink.wait_strokes(sheet, 1)
    shows(other, STROKE[3])  # the add replaced the provisional stroke
    ink.wait_for(lambda: other.page.evaluate("document.querySelectorAll('.page').length") == 1)


def test_the_eraser_ignores_a_provisional_stroke(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    pen(ink, "down")
    shows(other, STROKE[0])
    other.page.get_by_role("button", name="Eraser").click()
    other.draw([[300, 300], [300, 320], [300, 340], [300, 360]])
    pen(ink, "up")
    ink.wait_strokes(sheet, 1)
    shows(other, STROKE[0])


def test_the_indicator_shows_one_device_then_two(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.page.wait_for_selector("body[data-live='yes']", state="attached")
    here = ink.page.locator("#here")
    assert here.is_visible()
    assert "1 device" in str(here.text_content())
    assert here.get_attribute("data-live") == "yes"
    other.open_sheet(sheet)
    ink.page.wait_for_function("document.querySelector('#here').textContent === '2 devices'")
    other.page.wait_for_function("document.querySelector('#here').textContent === '2 devices'")
    other.page.close()
    ink.page.wait_for_function("document.querySelector('#here').textContent === '1 device'")


def test_each_toolbar_row_stays_one_line_with_the_count_shown(
    app: App, ink: Ink, other: Ink
) -> None:
    sheet = app.new_sheet("A fairly long sheet name for the toolbar")
    open_both(ink, other, sheet)
    ink.page.wait_for_function("document.querySelector('#here').textContent === '2 devices'")
    ink.page.add_style_tag(content='#bar { font-family: "DejaVu Sans", sans-serif !important; }')
    box: Any = ink.page.locator("#bar h1").bounding_box()
    assert box
    assert box["width"] >= 140, box
    ink.page.add_style_tag(content="#bar { letter-spacing: 0.2em; }")
    rows: list[list[float]] = ink.page.evaluate(
        "[...document.querySelectorAll('#bar .row')].map((row) =>"
        " [...row.querySelectorAll('button, a, #status, #here')]"
        ".filter((e) => e.offsetParent).map((e) => { const r = e.getBoundingClientRect();"
        " return r.top + r.height / 2; }))"
    )
    for centers in rows:
        assert max(centers) - min(centers) < 2, rows


def test_a_page_added_and_deleted_in_a_follows_in_b(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    ink.page.get_by_role("button", name="Add page below page 1").click()
    other.page.wait_for_function("document.querySelectorAll('.page').length === 2")
    ink.page.get_by_role("button", name="Delete page 2").click()  # the fixture accepts the dialog
    other.page.wait_for_function("document.querySelectorAll('.page').length === 1")
    assert other.page.locator(".caption span").inner_text() == "Page 1 of 1"
