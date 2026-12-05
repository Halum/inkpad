"""Palm guard (issue 54): a finger landing while the Pencil is down or just after it
lifts must not scroll."""

from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink

PEN_JS = """
([type, pid]) => {
  const el = document.querySelector('.page canvas');
  const r = el.getBoundingClientRect();
  el.dispatchEvent(new PointerEvent(type, {
    pointerId: pid, pointerType: 'pen', isPrimary: true, pressure: 0.5,
    buttons: type === 'pointerup' ? 0 : 1, button: 0,
    clientX: r.left + 100, clientY: r.top + 100, bubbles: true, cancelable: true,
  }));
}
"""

# A synthetic touchstart: WebKit and Chromium differ on the Touch constructor,
# so the touch list is defined by hand.
FINGER_JS = """
([selector, touchType]) => {
  const el = document.querySelector(selector);
  const r = el.getBoundingClientRect();
  const e = new Event('touchstart', { bubbles: true, cancelable: true });
  const t = {
    touchType, radiusX: 30, radiusY: 28, force: 0.25,
    clientX: r.left + 20, clientY: r.top + 20, target: el,
  };
  Object.defineProperty(e, 'changedTouches', { value: [t] });
  Object.defineProperty(e, 'touches', { value: [t] });
  el.dispatchEvent(e);
  return e.defaultPrevented;
}
"""


def pen(page: Page, kind: str, pid: int = 5) -> None:
    page.evaluate(PEN_JS, [kind, pid])


def finger(page: Page, selector: str = ".page canvas", touch_type: str = "direct") -> bool:
    return bool(page.evaluate(FINGER_JS, [selector, touch_type]))


def log_text(page: Page) -> str:
    return page.evaluate("document.querySelector('#debug pre').textContent") or ""


def test_finger_while_the_pen_is_down_does_not_scroll(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    pen(page, "pointerdown")
    assert finger(page) is True
    pen(page, "pointerup")


def test_finger_just_after_the_pen_lifts_does_not_scroll_even_between_pages(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page) is True
    assert finger(page, "main, .pages") is True  # a margin, not only the canvas


def test_a_finger_tap_on_a_control_works_right_after_the_pen_lifts(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page, "#bar button") is False
    button = page.get_by_role("button", name="Debug", exact=True)
    box = button.bounding_box()
    assert box is not None
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    assert button.get_attribute("aria-pressed") == "true"


def test_a_later_finger_still_scrolls(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    assert finger(page) is False  # no pen was used
    pen(page, "pointerdown")
    pen(page, "pointerup")
    page.wait_for_timeout(700)
    assert finger(page) is False


def test_a_stuck_pen_does_not_block_fingers_for_ever(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    pen(page, "pointerdown")  # its pointerup never arrives
    assert finger(page) is True
    page.wait_for_timeout(5200)
    assert finger(page) is False


def test_the_guard_leaves_a_stylus_touch_to_the_page_handler(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()
    pen(page, "pointerdown")
    assert finger(page, ".pages", touch_type="direct") is True  # a palm is guarded
    assert "palm guard" in log_text(page)
    page.get_by_role("button", name="Clear").click()
    assert finger(page, ".pages", touch_type="stylus") is False  # the pen's own touch is not
    assert "palm guard" not in log_text(page)


def test_debug_log_shows_the_palm_guard_touch_details_scroll_and_outside_events(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()
    pen(page, "pointerdown")
    pen(page, "pointerup")
    finger(page, "body")
    page.evaluate("window.scrollTo(0, 300)")
    page.wait_for_function(
        "document.querySelector('#debug pre').textContent.includes('scroll top=')"
    )
    page.mouse.click(5, 5)  # on the toolbar, outside a page
    page.wait_for_function(
        "document.querySelector('#debug pre').textContent.includes('outside-page')"
    )
    shown = log_text(page)
    for word in (
        "palm guard",
        "touchstart touches=1 types=direct",
        "r=30x28",
        "force=0.25",
        "scroll top=",
        "outside-page",
        "preventDefault pointerdown",
    ):
        assert word in shown, shown


def test_the_palm_guard_switch_turns_the_guard_off_and_is_kept(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()
    panel = page.locator("#debug")
    switch = panel.get_by_role("button", name="Palm guard on")
    assert switch.get_attribute("aria-pressed") == "true"
    box = switch.bounding_box()
    assert box is not None
    assert box["height"] >= 44
    switch.click()
    off = panel.get_by_role("button", name="Palm guard off")
    assert off.get_attribute("aria-pressed") == "false"
    assert page.evaluate("localStorage.getItem('inkpad.palmGuard')") == "off"
    assert "palm guard off" in log_text(page)
    pen(page, "pointerdown")
    # no guard: a finger in a margin is left to the browser (the canvas's own
    # "pen is down" block predates the guard and stays)
    assert finger(page, "main, .pages") is False
    pen(page, "pointerup")
    assert finger(page) is False
    assert "palm guard:" not in log_text(page)

    page.reload()
    page.wait_for_selector(".page canvas")
    assert "palm guard off" in log_text(page)  # logged on load
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page) is False

    page.get_by_role("button", name="Hide").click()
    bar = page.locator("#debug-bar")
    bar.get_by_role("button", name="Palm guard off").click()  # the quiet bar has it too
    assert bar.get_by_role("button", name="Palm guard on").get_attribute("aria-pressed") == "true"
    assert page.evaluate("localStorage.getItem('inkpad.palmGuard')") is None
    pen(page, "pointerdown")
    assert finger(page) is True
    pen(page, "pointerup")


MORE_JS = """
() => {
  const el = document.querySelector('.page canvas');
  const r = el.getBoundingClientRect();
  const move = new Event('touchmove', { bubbles: true, cancelable: true });
  const t = { touchType: 'direct', radiusX: 30, radiusY: 28, force: 0.25,
    clientX: r.left + 20, clientY: r.top + 20, target: el };
  Object.defineProperty(move, 'changedTouches', { value: [t] });
  Object.defineProperty(move, 'touches', { value: [t] });
  el.dispatchEvent(move);
  el.dispatchEvent(new PointerEvent('pointermove', { pointerId: 8, pointerType: 'pen',
    pressure: 0, buttons: 0, clientX: r.left + 50, clientY: r.top + 50, bubbles: true }));  // hover
  el.dispatchEvent(new PointerEvent('pointermove', { pointerId: 9, pointerType: 'pen',
    pressure: 0.3, buttons: 1, clientX: r.left + 50, clientY: r.top + 50, bubbles: true }));
  document.dispatchEvent(new Event('gesturestart'));
  document.dispatchEvent(new Event('gesturechange'));
  document.dispatchEvent(new Event('gestureend'));
  window.visualViewport.dispatchEvent(new Event('resize'));
  document.dispatchEvent(new Event('selectionchange'));
}
"""


def test_debug_log_shows_touchmove_stray_pen_moves_gestures_viewport_and_selection(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()
    page.evaluate(MORE_JS)
    shown = log_text(page)
    for word in (
        "touchmove touches=1 types=direct",
        "stray pointermove pen",
        "gesturestart",
        "gesturechange",
        "gestureend",
        "viewport resize scale=",
        "selectionchange",
    ):
        assert word in shown, shown
    assert "id=8" not in shown  # pen hover (no buttons) is not logged


TWO_MOVES_JS = """
() => {
  const el = document.querySelector('.page canvas');
  const r = el.getBoundingClientRect();
  for (const [id, type] of [[1, 'direct'], [2, 'stylus']]) {
    const move = new Event('touchmove', { bubbles: true, cancelable: true });
    const t = { identifier: id, touchType: type, radiusX: 0, radiusY: 0, force: 0.5,
      clientX: r.left + 20, clientY: r.top + 20, target: el };
    Object.defineProperty(move, 'changedTouches', { value: [t] });
    Object.defineProperty(move, 'touches', { value: [t] });
    el.dispatchEvent(move);
  }
}
"""


def test_touchmove_is_throttled_per_touch_so_a_palm_does_not_hide_the_pencil(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()
    page.evaluate(TWO_MOVES_JS)
    shown = log_text(page)
    assert "touchmove touches=1 types=direct" in shown, shown
    assert "touchmove touches=1 types=stylus" in shown, shown
