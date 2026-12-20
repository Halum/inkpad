"""Debug is the admin's: a member has no Debug button and debug stays off on their device,
whatever its localStorage holds (agent ADR 0064)."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from inkpad.members import add_member
from tests.conftest import App, Client
from tests.e2e.conftest import Ink
from tests.e2e.test_palm_guard import finger, pen

PRESET_JS = """
localStorage.setItem('inkpad.debug', '%s');
localStorage.setItem('inkpad.palmGuard', 'off');
localStorage.setItem('inkpad.scriptScroll', '1');
"""


@pytest.fixture
def member(browser: Browser, app: App) -> Iterator[tuple[Page, dict[str, Any]]]:
    """Ann's logged-in device and a sheet of hers."""
    reply = app.anon.post("/api/login", {"key": add_member(app.root, "Ann")})
    name, value = reply.headers["set-cookie"].split(";")[0].split("=", 1)
    sheet = Client(app.port, f"{name}={value}").post("/api/sheets", {"name": "Ann's"}).json
    url = f"http://127.0.0.1:{app.port}"
    context = browser.new_context(
        viewport={"width": 820, "height": 1180}, has_touch=True, base_url=url
    )
    context.add_cookies([{"name": name, "value": value, "url": url}])
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield page, sheet
    context.close()
    assert errors == []


def hold_me(page: Page) -> list[Route]:
    """Keep GET /api/me unanswered, as on a slow network, until the test continues it."""
    held: list[Route] = []
    # Playwright sets an attribute on the handler, which a bare held.append refuses.
    page.route("**/api/me", lambda route: held.append(route))  # noqa: PLW0108
    return held


def open_held(page: Page, sheet: dict[str, Any]) -> Route:
    """Open the sheet with its own data answered and GET /api/me still waiting."""
    held = hold_me(page)
    with page.expect_response(f"**/api/sheets/{sheet['id']}"):
        page.goto(f"/#/sheet/{sheet['id']}")
    page.wait_for_timeout(300)  # time to draw whatever it would draw without the answer
    expect_no_debug(page)
    return held[0]


def expect_no_debug(page: Page) -> None:
    expect(page.get_by_role("button", name="Debug", exact=True)).to_have_count(0)
    expect(page.locator("#debug")).to_be_hidden()
    expect(page.locator("#debug-bar")).to_be_hidden()


@pytest.mark.parametrize("view", ["1", "quiet"])
def test_a_member_has_no_debug_whatever_the_device_stored(
    member: tuple[Page, dict[str, Any]], view: str
) -> None:
    page, sheet = member
    page.add_init_script(PRESET_JS % view)
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if "debug-log" in r.url else None)
    open_held(page, sheet).continue_()  # no Debug even before the server says who this is
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    expect(page.get_by_role("button", name="Eraser")).to_be_visible()
    expect_no_debug(page)

    touch = page.evaluate("getComputedStyle(document.querySelector('.page canvas')).touchAction")
    assert touch != "none"  # native scroll
    pen(page, "pointerdown")
    pen(page, "pointerup")
    assert finger(page) is True  # palm guard on
    assert page.locator("#debug pre").text_content() == ""  # nothing logged
    page.unroute("**/api/me")
    page.reload()  # a page going away sends the flags still waiting, if any
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    assert posts == []


def test_the_admins_debug_comes_back_with_the_toolbar(page: Page, app: App, ink: Ink) -> None:
    page.add_init_script("localStorage.setItem('inkpad.debug', '1')")
    sheet = app.new_sheet()
    waiting = open_held(page, sheet)
    expect(page.locator("#bar .tools")).to_have_count(0)  # no toolbar yet that could shift later
    waiting.continue_()
    button = page.get_by_role("button", name="Debug", exact=True)
    expect(button).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#debug")).to_be_visible()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    ink.draw([[100, 300], [300, 320]], kind="mouse")
    expect(page.locator("#debug pre")).to_contain_text("stroke start")
    button.click()
    expect(page.locator("#debug")).to_be_hidden()


def test_a_sheet_opens_without_debug_when_who_is_logged_in_is_unknown(
    page: Page, app: App, ink: Ink
) -> None:
    page.add_init_script("localStorage.setItem('inkpad.debug', '1')")
    page.route("**/api/me", lambda route: route.abort())
    ink.open_sheet(app.new_sheet())
    expect(page.get_by_role("button", name="Eraser")).to_be_visible()
    expect_no_debug(page)
    page.unroute("**/api/me")
    page.get_by_role("link", name="Sheets").click()  # the next screen asks again
    expect(page.locator("#debug")).to_be_visible()
