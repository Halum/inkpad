"""Apple Pencil pressure comes from Touch.force; pen sizes are per stroke and remembered."""

import pytest
from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.conftest import Ink

# iPad WebKit reports PointerEvent.pressure 0.12 for every Pencil point, but the stylus
# Touch carries the real force. Plain Events stand in for TouchEvents (WebKit has no Touch
# constructor); the page only reads `touches`. forces null: no touches (an Android pen).
# offset: CSS px the touch lies off its pointer sample.
PENCIL_JS = """
([pts, forces, pointerFirst, offset = 0, pressure = 0.12]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const at = ([x, y]) => ({
    clientX: rect.left + (x * rect.width) / 1240, clientY: rect.top + (y * rect.height) / 1754,
  });
  const touch = (type, i) => {
    if (!forces) return;
    const e = new Event(type, { bubbles: true, cancelable: true });
    const t = { identifier: 1, touchType: 'stylus', force: forces[i], ...at(pts[i]) };
    t.clientX += offset;
    t.clientY += offset;
    const touches = type === 'touchend' ? [] : [t];
    Object.defineProperty(e, 'touches', { value: touches });
    el.dispatchEvent(e);
  };
  const pointer = (type, i, buttons) => el.dispatchEvent(new PointerEvent(type, {
    pointerId: 11, pointerType: 'pen', isPrimary: true, pressure, buttons, button: 0,
    bubbles: true, cancelable: true, ...at(pts[i]),
  }));
  const both = (t, p, i) => {
    if (pointerFirst) { pointer(p, i, 1); touch(t, i); } else { touch(t, i); pointer(p, i, 1); }
  };
  both('touchstart', 'pointerdown', 0);
  for (let i = 1; i < pts.length; i++) both('touchmove', 'pointermove', i);
  pointer('pointerup', pts.length - 1, 0);
  touch('touchend', pts.length - 1);
}
"""


@pytest.mark.parametrize("pointer_first", [False, True], ids=["touch-first", "pointer-first"])
def test_pencil_points_carry_the_stylus_touch_force(
    page: Page, app: App, ink: Ink, pointer_first: bool
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    pts = [[100, 300], [300, 310], [500, 320], [700, 330], [900, 340]]
    page.evaluate(PENCIL_JS, [pts, [0.3, 0.5, 0.9, 1.7, 0.004], pointer_first])
    ink.wait_strokes(sheet, 1)
    # Clamped to 0.01..1: a saved 0 would mean "no pressure" and render at 0.5.
    assert [p[2] for p in ink.strokes(sheet)[0]["points"]] == [0.3, 0.5, 0.9, 1.0, 0.01]
    page.evaluate(PENCIL_JS, [[[600, 500]], [0.6], pointer_first])  # the dot of an i or an umlaut
    ink.wait_strokes(sheet, 2)
    assert [p[2] for p in ink.strokes(sheet)[1]["points"]] == [0.6]
    # After the stylus lifts, a pen without touches (Android, tests) keeps PointerEvent.pressure.
    ink.draw([[100, 700], [400, 720]])
    ink.wait_strokes(sheet, 3)
    assert [p[2] for p in ink.strokes(sheet)[2]["points"]] == [0.6, 0.6]


def test_dot_gets_the_force_of_a_touch_off_its_pointer_sample(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.evaluate(PENCIL_JS, [[[600, 500]], [0.6], True, 3])
    ink.wait_strokes(sheet, 1)
    assert [p[2] for p in ink.strokes(sheet)[0]["points"]] == [0.6]


def test_light_pen_pressure_is_not_saved_as_zero(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.evaluate(PENCIL_JS, [[[100, 300], [400, 320]], None, False, 0, 0.004])
    ink.wait_strokes(sheet, 1)
    assert [p[2] for p in ink.strokes(sheet)[0]["points"]] == [0.01, 0.01]


BAR_JS = """
() => {
  const bar = document.getElementById('bar').getBoundingClientRect();
  const page = document.querySelector('.page').getBoundingClientRect();
  return { barBottom: bar.bottom, barHeight: bar.height, pageTop: page.top };
}
"""


@pytest.mark.parametrize("size", [(1180, 820), (820, 1180)], ids=["landscape", "portrait"])
@pytest.mark.parametrize(
    "name",
    ["Deutsch Übung 12", "Deutsch Übung 12: Präpositionen mit Dativ und Akkusativ, Teil 2"],
    ids=["short-name", "long-name"],
)
def test_toolbar_never_covers_the_first_page(
    page: Page, app: App, ink: Ink, size: tuple[int, int], name: str
) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    ink.open_sheet(app.new_sheet(name))
    box = page.evaluate(BAR_JS)
    assert box["pageTop"] >= box["barBottom"], box
    if size[0] > size[1]:
        assert box["barHeight"] < 2 * 52, box  # one row in landscape


def test_pen_size_is_per_stroke_and_remembered(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    thin = page.get_by_role("button", name="Thin", exact=True)
    thick = page.get_by_role("button", name="Thick", exact=True)
    expect(thin).to_have_attribute("aria-pressed", "true")  # the default
    ink.draw([[100, 300], [400, 320]])
    ink.wait_strokes(sheet, 1)
    thick.click()
    expect(thick).to_have_attribute("aria-pressed", "true")
    expect(thin).to_have_attribute("aria-pressed", "false")
    ink.draw([[100, 700], [400, 720]])
    ink.wait_strokes(sheet, 2)
    assert [s["width"] for s in ink.strokes(sheet)] == [3, 10]
    page.reload()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    expect(page.get_by_role("button", name="Thick", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    page.get_by_role("button", name="Medium", exact=True).click()
    ink.draw([[100, 1100], [400, 1120]])
    ink.wait_strokes(sheet, 3)
    assert [s["width"] for s in ink.strokes(sheet)] == [3, 10, 6]
