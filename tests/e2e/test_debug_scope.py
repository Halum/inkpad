"""Debug switches act only while debug is on (issue 71): palm guard and script scroll
keep their stored value but the page uses the defaults with debug off."""

from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.test_palm_guard import finger, pen

PAGE_TOUCH_ACTION_JS = "getComputedStyle(document.querySelector('.page canvas')).touchAction"


def open_with_stored(page: Page, app: App, ink: Ink, **stored: str) -> None:
    ink.open_sheet(app.new_sheet())
    page.evaluate(
        "(kv) => { for (const [k, v] of Object.entries(kv)) localStorage.setItem(k, v); }",
        {"inkpad." + key: value for key, value in stored.items()},
    )
    page.reload()
    page.wait_for_selector(".page canvas")


def debug_button(page: Page) -> None:
    page.get_by_role("button", name="Debug", exact=True).click()


def test_script_scroll_stored_on_is_native_until_debug_is_on(
    page: Page, app: App, ink: Ink
) -> None:
    open_with_stored(page, app, ink, scriptScroll="1")
    assert page.evaluate(PAGE_TOUCH_ACTION_JS) != "none"
    debug_button(page)
    assert page.evaluate(PAGE_TOUCH_ACTION_JS) == "none"
    assert page.locator("#debug").get_by_role("button", name="Script scroll on").count() == 1
    debug_button(page)
    assert page.evaluate(PAGE_TOUCH_ACTION_JS) != "none"
    assert page.evaluate("localStorage.getItem('inkpad.scriptScroll')") == "1"


def test_palm_guard_stored_off_is_active_until_debug_is_on(page: Page, app: App, ink: Ink) -> None:
    open_with_stored(page, app, ink, palmGuard="off")
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page) is True
    debug_button(page)
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page) is False
    debug_button(page)
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page) is True
    assert page.evaluate("localStorage.getItem('inkpad.palmGuard')") == "off"
