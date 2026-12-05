"""Script scroll switch (issue 67): with it on, WebKit never starts a native pan on the
pages; one-finger drags scroll the window from script."""

from typing import Any

from playwright.sync_api import CDPSession, Page

from tests.conftest import App
from tests.e2e.conftest import CANVAS_INK_JS, Ink

TOUCH_ACTION_JS = """
() => Object.fromEntries(['.page', '.page canvas', '.caption', '#bar'].map(
  (s) => [s, getComputedStyle(document.querySelector(s)).touchAction]))
"""

PEN_JS = """
(type) => {
  const el = document.querySelector('.page canvas');
  const r = el.getBoundingClientRect();
  el.dispatchEvent(new PointerEvent(type, {
    pointerId: 5, pointerType: 'pen', isPrimary: true, pressure: 0.5,
    buttons: type === 'pointerup' ? 0 : 1, button: 0,
    clientX: r.left + 100, clientY: r.top + 100, bubbles: true, cancelable: true,
  }));
}
"""


def chromium(page: Page) -> bool:
    return page.context.browser.browser_type.name == "chromium"  # type: ignore[union-attr]


def tall_sheet(page: Page, app: App) -> dict[str, Any]:
    sheet = app.new_sheet()
    for _ in range(2):
        page.request.post(
            f"/api/sheets/{sheet['id']}/pages",
            data="{}",
            headers={"Content-Type": "application/json"},
        )
    return sheet


def log_text(page: Page) -> str:
    return page.evaluate("document.querySelector('#debug pre').textContent") or ""


def turn_on(page: Page) -> None:
    page.get_by_role("button", name="Debug", exact=True).click()
    page.locator("#debug").get_by_role("button", name="Script scroll off").click()


def drag(
    cdp: CDPSession, x: float, y: float, dy: float, *, fingers: int = 1, steps: int = 8
) -> None:
    def touch(kind: str, yy: float) -> None:
        points = [{"x": x + 60 * i, "y": yy, "id": i + 1} for i in range(fingers)]
        if kind == "touchEnd":
            points = []
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", y)
    for step in range(1, steps + 1):
        touch("touchMove", y - dy * step / steps)
    touch("touchEnd", y - dy)


def canvas_point(page: Page) -> tuple[float, float]:
    box = page.locator(".page canvas").first.bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + 300


def test_the_switch_is_kept_and_sets_touch_action_none_on_the_pages_only(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    before = page.evaluate(TOUCH_ACTION_JS)
    assert before[".page"] != "none"
    turn_on(page)
    switch = page.locator("#debug").get_by_role("button", name="Script scroll on")
    assert switch.get_attribute("aria-pressed") == "true"
    box = switch.bounding_box()
    assert box is not None
    assert box["height"] >= 44
    assert page.evaluate("localStorage.getItem('inkpad.scriptScroll')") == "1"
    assert "script scroll on" in log_text(page)
    on = page.evaluate(TOUCH_ACTION_JS)
    assert on[".page"] == "none"
    assert on[".page canvas"] == "none"
    assert on[".caption"] == before[".caption"]
    assert on["#bar"] == before["#bar"]

    page.reload()
    page.wait_for_selector(".page canvas")
    assert "script scroll on" in log_text(page)  # logged on load
    assert page.evaluate(TOUCH_ACTION_JS)[".page"] == "none"

    page.get_by_role("button", name="Hide").click()
    bar = page.locator("#debug-bar")
    bar.get_by_role("button", name="Script scroll on").click()  # the quiet bar has it too
    off = bar.get_by_role("button", name="Script scroll off")
    assert off.get_attribute("aria-pressed") == "false"
    assert page.evaluate("localStorage.getItem('inkpad.scriptScroll')") is None
    assert page.evaluate(TOUCH_ACTION_JS) == before


def test_a_finger_drag_scrolls_from_script_and_draws_nothing(
    page: Page, app: App, ink: Ink
) -> None:
    if not chromium(page):
        return  # WebKit cannot synthesise touch input
    sheet = tall_sheet(page, app)
    ink.open_sheet(sheet)
    turn_on(page)
    cdp = page.context.new_cdp_session(page)
    x, y = canvas_point(page)
    drag(cdp, x, y, 200)
    # read before glide scroll lines push it out of the panel
    assert "script scroll drag" in log_text(page)
    page.wait_for_timeout(600)  # any glide ends
    assert page.evaluate("window.scrollY") >= 200
    assert page.evaluate(CANVAS_INK_JS) == 0
    page.evaluate("window.scrollTo(0, 0)")
    ink.draw([[200, 200], [400, 300]])  # the pen (mouse here) still draws
    ink.wait_strokes(sheet, 1)


def test_a_fast_flick_glides_on_after_release(page: Page, app: App, ink: Ink) -> None:
    if not chromium(page):
        return
    ink.open_sheet(tall_sheet(page, app))
    turn_on(page)
    cdp = page.context.new_cdp_session(page)
    x, y = canvas_point(page)
    drag(cdp, x, y, 150, steps=3)
    released = page.evaluate("window.scrollY")
    assert "glide=yes" in log_text(page)
    page.wait_for_timeout(500)
    assert page.evaluate("window.scrollY") > released + 20


def test_a_palm_just_after_the_pen_and_two_fingers_do_not_scroll(
    page: Page, app: App, ink: Ink
) -> None:
    if not chromium(page):
        return
    ink.open_sheet(tall_sheet(page, app))
    turn_on(page)
    cdp = page.context.new_cdp_session(page)
    x, y = canvas_point(page)
    page.evaluate(PEN_JS, "pointerdown")
    page.evaluate(PEN_JS, "pointerup")
    drag(cdp, x, y, 200)  # within 600 ms of the lift: a palm
    assert page.evaluate("window.scrollY") == 0
    page.wait_for_timeout(700)
    drag(cdp, x, y, 200, fingers=2)
    page.wait_for_timeout(300)
    assert page.evaluate("window.scrollY") == 0


def test_a_resting_palm_does_not_nudge_the_page_just_after_the_pen_lifts(
    page: Page, app: App, ink: Ink
) -> None:
    if not chromium(page):
        return
    ink.open_sheet(tall_sheet(page, app))
    turn_on(page)
    cdp = page.context.new_cdp_session(page)
    x, y = canvas_point(page)

    def touch(kind: str, yy: float) -> None:
        points = [] if kind == "touchEnd" else [{"x": x, "y": yy, "id": 1}]
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", y)  # lands before the pen: it may scroll
    touch("touchMove", y - 30)
    page.evaluate(PEN_JS, "pointerdown")
    page.evaluate(PEN_JS, "pointerup")
    before = page.evaluate("window.scrollY")
    touch("touchMove", y - 130)  # drifts within 600 ms of the lift
    page.wait_for_timeout(100)  # Chromium delivers pointermove on the next frame
    assert page.evaluate("window.scrollY") == before
    page.wait_for_timeout(700)  # the palm window is over
    touch("touchMove", y - 132)  # 2 px more: scrolls 2 px, not the whole drift
    page.wait_for_timeout(100)
    assert page.evaluate("window.scrollY") - before <= 10
    touch("touchEnd", y - 132)


STALE_TOUCH_JS = """
() => {
  const el = document.querySelector('.page canvas');
  el.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 99, pointerType: 'touch',
    isPrimary: true, bubbles: true }));  // its pointerup never comes (the page went away)
  const end = new Event('touchend', { bubbles: true });
  Object.defineProperty(end, 'touches', { value: [] });
  Object.defineProperty(end, 'changedTouches', { value: [] });
  document.dispatchEvent(end);
}
"""


def test_a_lost_pointerup_does_not_block_script_scroll_after_all_fingers_lift(
    page: Page, app: App, ink: Ink
) -> None:
    if not chromium(page):
        return
    ink.open_sheet(tall_sheet(page, app))
    turn_on(page)
    page.evaluate(STALE_TOUCH_JS)
    cdp = page.context.new_cdp_session(page)
    x, y = canvas_point(page)
    drag(cdp, x, y, 200)
    page.wait_for_timeout(600)
    assert page.evaluate("window.scrollY") >= 200
