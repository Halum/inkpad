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
