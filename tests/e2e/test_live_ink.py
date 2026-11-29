"""Two devices on one sheet: strokes, erases, Undo and Redo reach the other device live."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS

STROKE_A = [[100, 300], [400, 320], [700, 300]]
STROKE_B = [[100, 700], [400, 720], [700, 700]]
ERASE_A = [[300, 280], [300, 300], [300, 320], [300, 340]]

INK_AT_JS = """
([x, y]) => {
  const c = document.querySelector('.page canvas');
  const k = c.width / 1240;
  const ctx = c.getContext('2d');
  const d = ctx.getImageData(Math.round(x * k) - 3, Math.round(y * k) - 3, 7, 7).data;
  for (let i = 3; i < d.length; i += 4) if (d[i] > 0) return true;
  return false;
}
"""


@pytest.fixture
def other(browser: Browser, app: App) -> Iterator[Ink]:
    """A second device: its own browser context on the same server."""
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield Ink(page, app)
    context.close()
    assert errors == []


def shows(ink: Ink, at: list[int], want: bool = True) -> None:
    ink.wait_for(lambda: ink.page.evaluate(INK_AT_JS, at) is want, timeout=5)


def open_both(ink: Ink, other: Ink, sheet: dict[str, Any]) -> None:
    ink.open_sheet(sheet)
    other.open_sheet(sheet)
    for device in (ink, other):  # live once the socket's first message arrived
        device.page.wait_for_selector("body[data-live='yes']", state="attached")


def test_a_stroke_written_in_a_appears_in_b(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    ink.draw(STROKE_A)
    shows(other, STROKE_A[0])
    ink.wait_strokes(sheet, 1)
    assert "id" in ink.strokes(sheet)[0]
    ink.wait_for(lambda: ink.status() == "saved")


def test_an_erase_in_b_disappears_in_a_and_undo_in_b_brings_it_back(
    app: App, ink: Ink, other: Ink
) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    ink.draw(STROKE_A)
    shows(other, STROKE_A[0])
    other.page.get_by_role("button", name="Eraser").click()
    other.draw(ERASE_A)
    shows(ink, STROKE_A[0], want=False)
    ink.wait_strokes(sheet, 0)
    other.page.get_by_role("button", name="Undo").click()
    shows(ink, STROKE_A[0])
    shows(other, STROKE_A[0])
    ink.wait_strokes(sheet, 1)


def test_undo_then_redo_in_a_shows_in_b(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    ink.draw(STROKE_A)
    shows(other, STROKE_A[0])
    ink.page.get_by_role("button", name="Undo").click()
    shows(other, STROKE_A[0], want=False)
    ink.page.get_by_role("button", name="Redo").click()
    shows(other, STROKE_A[0])
    ink.wait_strokes(sheet, 1)
    ink.wait_for(lambda: ink.status() == "saved")


def test_undo_in_a_removes_only_a_stroke(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    other.draw(STROKE_B)
    shows(ink, STROKE_B[0])
    ink.draw(STROKE_A)
    shows(other, STROKE_A[0])
    ink.page.get_by_role("button", name="Undo").click()
    shows(other, STROKE_A[0], want=False)
    ink.wait_strokes(sheet, 1)
    assert ink.page.evaluate(INK_AT_JS, STROKE_B[0]) is True
    assert ink.page.get_by_role("button", name="Undo").is_disabled()


def test_an_erase_from_b_drops_a_undo_entry_for_that_stroke(app: App, ink: Ink, other: Ink) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    ink.draw(STROKE_A)
    shows(other, STROKE_A[0])
    other.page.get_by_role("button", name="Eraser").click()
    other.draw(ERASE_A)
    shows(ink, STROKE_A[0], want=False)
    # A's only undo entry was its add of the stroke B erased: Undo then Redo would bring it back.
    ink.wait_for(lambda: ink.page.get_by_role("button", name="Undo").is_disabled(), timeout=5)


def test_b_misses_ops_while_its_socket_is_down_and_matches_a_after(
    app: App, ink: Ink, other: Ink
) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    ink.draw(STROKE_A)
    shows(other, STROKE_A[0])
    other.page.evaluate(HIDE_JS)  # hiding the tab closes its socket
    other.page.wait_for_selector("body[data-live='no']", state="attached")
    ink.page.get_by_role("button", name="Eraser").click()
    ink.draw(ERASE_A)
    ink.page.get_by_role("button", name="Blue pen").click()
    ink.draw(STROKE_B)
    ink.wait_strokes(sheet, 1)
    other.page.wait_for_timeout(300)
    assert other.page.evaluate(INK_AT_JS, STROKE_A[0]) is True  # still the old page
    other.page.evaluate(SHOW_JS)
    shows(other, STROKE_A[0], want=False)
    shows(other, STROKE_B[0])


# The ink GET reaches the server at once; its reply is held, so the own stroke's ack lands first.
HOLD_INK_REPLY_JS = """
(() => {
  const real = window.fetch;
  window.fetch = async (url, opts) => {
    const reply = await real(url, opts);
    const get = !opts || !opts.method || opts.method === 'GET';
    if (window.__holdInk && get && String(url).endsWith('/ink')) {
      window.__heldInk = (window.__heldInk || 0) + 1;
      await new Promise((done) => setTimeout(done, 1500));
    }
    return reply;
  };
})()
"""


def test_an_own_stroke_acked_while_its_page_is_read_again_stays_shown(app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.page.add_init_script(HOLD_INK_REPLY_JS)
    ink.open_sheet(sheet)
    ink.page.wait_for_selector("body[data-live='yes']", state="attached")
    ink.page.evaluate("window.__holdInk = true")
    ink.page.evaluate(HIDE_JS)  # a reconnect reads the page's ink again
    ink.page.wait_for_selector("body[data-live='no']", state="attached")
    ink.page.evaluate(SHOW_JS)
    ink.wait_for(lambda: ink.page.evaluate("window.__heldInk || 0") == 1, timeout=5)
    ink.draw(STROKE_A)  # sent and acked while the GET reply is held
    ink.wait_strokes(sheet, 1)
    ink.page.wait_for_function("document.querySelector('.page').dataset.ink === 'loaded'")
    ink.page.wait_for_timeout(1700)  # the held reply has landed
    assert ink.page.evaluate(INK_AT_JS, STROKE_A[0]) is True


def test_a_stroke_the_server_failed_to_save_is_sent_again_on_the_next_open(
    app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.page.wait_for_selector("body[data-live='yes']", state="attached")
    sheet_json = app.data / "sheets" / sheet["id"] / "sheet.json"
    good = sheet_json.read_bytes()
    sheet_json.write_text("{damaged")  # the server cannot save: not the stroke's fault
    ink.draw(STROKE_A)
    ink.wait_for(lambda: ink.status() == "rejected", timeout=5)
    sheet_json.write_bytes(good)
    ink.page.evaluate(HIDE_JS)
    ink.page.wait_for_selector("body[data-live='no']", state="attached")
    ink.page.evaluate(SHOW_JS)
    ink.wait_strokes(sheet, 1)
    ink.wait_for(lambda: ink.status() == "saved", timeout=5)
    shows(ink, STROKE_A[0])
