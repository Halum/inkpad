"""A pen stroke whose pointerup never reaches the page must not swallow the next stroke."""

from tests.conftest import App
from tests.e2e.conftest import Ink

FIRST = [[100, 300], [300, 320], [500, 340]]
SECOND = [[100, 600], [300, 620], [500, 640]]

EVENTS_JS = """
([pts, end]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const make = (type, [x, y], buttons) =>
    new PointerEvent(type, {
      pointerId: 7, pointerType: 'pen', isPrimary: true, pressure: 0.6, buttons, button: 0,
      clientX: rect.left + (x * rect.width) / 1240, clientY: rect.top + (y * rect.height) / 1754,
      bubbles: true, cancelable: true,
    });
  el.dispatchEvent(make('pointerdown', pts[0], 1));
  for (const p of pts.slice(1)) el.dispatchEvent(make('pointermove', p, 1));
  if (end === 'up') el.dispatchEvent(make('pointerup', pts[pts.length - 1], 0));
  if (end === 'lost') el.dispatchEvent(make('lostpointercapture', pts[pts.length - 1], 0));
}
"""


def stroke(ink: Ink, pts: list[list[int]], end: str) -> None:
    ink.page.evaluate(EVENTS_JS, [pts, end])


def test_a_stroke_with_no_pointerup_is_saved_and_the_next_one_too(app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    stroke(ink, FIRST, "none")
    stroke(ink, SECOND, "up")
    ink.wait_strokes(sheet, 2)
    assert [s["points"][0][:2] for s in ink.strokes(sheet)] == [FIRST[0], SECOND[0]]


def test_lostpointercapture_ends_the_stroke(app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    stroke(ink, FIRST, "lost")
    ink.wait_strokes(sheet, 1)  # saved without waiting for the next stroke
    stroke(ink, SECOND, "up")
    ink.wait_strokes(sheet, 2)
