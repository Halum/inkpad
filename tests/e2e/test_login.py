"""Members 1 in the browser: the login page, staying logged in, and logging out."""

import time
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Dialog, Page, Route, expect

from tests.conftest import App


@pytest.fixture
def stranger(browser: Browser, app: App) -> Iterator[Page]:
    """A device that has never logged in."""
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield page
    context.close()
    assert errors == []


def _log_in(page: Page, key: str) -> None:
    page.get_by_label("Member key").fill(key)
    page.get_by_role("button", name="Log in").click()


def test_a_stranger_sees_only_the_login_page_and_a_wrong_key_says_so(
    stranger: Page, app: App
) -> None:
    app.new_sheet("Private work")
    stranger.goto("/")
    expect(stranger.get_by_role("heading", name="Ink Pad")).to_be_visible()
    expect(stranger.get_by_text("Private work")).to_have_count(0)
    _log_in(stranger, "abcdefghjkmnpqrstuvwxyz2")
    expect(stranger.get_by_role("alert")).to_have_text("That key is not right.")
    expect(stranger.get_by_role("button", name="New sheet")).to_have_count(0)


def test_the_right_key_opens_the_page_asked_for_and_stays_logged_in(
    stranger: Page, app: App
) -> None:
    sheet = app.new_sheet("Kept")
    stranger.goto(f"/#/sheet/{sheet['id']}")
    _log_in(stranger, app.key)
    stranger.wait_for_selector(".page[data-ink='loaded'] canvas")
    expect(stranger.locator("#bar h1")).to_have_text("Kept")
    stranger.goto("/")
    stranger.reload()
    expect(stranger.get_by_role("button", name="New sheet")).to_be_visible()
    cookie = next(c for c in stranger.context.cookies() if c["name"] == "inkpad_session")
    assert cookie["httpOnly"]
    assert cookie["sameSite"] == "Strict"
    assert cookie["expires"] > 0  # Max-Age: kept across restarts, not a session cookie


def test_a_launch_from_outside_the_site_still_opens_the_app(stranger: Page, app: App) -> None:
    """Bug #121: Android starts an installed web app from the launcher as a navigation from
    outside the site, so the browser holds back the SameSite=Strict cookie on that first load
    and the server answers the login page. The page must see the live session and go on."""
    stranger.goto("/")
    _log_in(stranger, app.key)
    expect(stranger.get_by_role("button", name="New sheet")).to_be_visible()
    stranger.route(
        "http://launcher.test/",
        lambda route: route.fulfill(
            content_type="text/html", body=f'<a href="http://127.0.0.1:{app.port}/">Ink Pad</a>'
        ),
    )
    held: list[Route] = []

    def hold(route: Route) -> None:  # a bound list.append has no signature Playwright can read
        held.append(route)

    stranger.route("**/api/me", hold, times=1)
    stranger.goto("http://launcher.test/")
    stranger.get_by_role("link", name="Ink Pad").click()
    for _ in range(100):
        if held:
            break
        stranger.wait_for_timeout(50)
    assert held, "the login page never asked /api/me"
    expect(stranger.get_by_label("Member key")).to_be_hidden()  # no flash of the key field
    held[0].continue_()
    expect(stranger.get_by_role("button", name="New sheet")).to_be_visible()


def test_logging_in_at_a_sheet_opens_it_where_the_writer_left_off(stranger: Page, app: App) -> None:
    """Bug #128: the login page reloads at the sheet address, and the browser's own scroll
    restoration put back the login page's 0 after the app had restored the saved position."""
    sheet = app.new_sheet("Long")
    for _ in range(4):
        sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    pos = {"page": sheet["pages"][2]["id"], "y": 0.5}
    assert app.client.put(f"/api/sheets/{sheet['id']}/position", pos).status == 200

    # Slow fonts keep the document loading past restorePosition, so the browser's own restore at
    # the end of loading lands after it; with fast fonts it can land before, and the bug hides.
    def slow(route: Route) -> None:
        time.sleep(1.0)
        route.continue_()

    stranger.route("**/fonts/**", slow)
    stranger.goto(f"/#/sheet/{sheet['id']}")
    _log_in(stranger, app.key)
    stranger.wait_for_selector(".page[data-ink='loaded'] canvas")
    stranger.wait_for_timeout(500)  # past any late scroll restoration
    top = stranger.evaluate(
        """() => {
          for (const [i, el] of [...document.querySelectorAll('.page')].entries()) {
            const r = el.getBoundingClientRect();
            if (r.bottom > 0) return { i, y: Math.max(0, -r.top / r.height) };
          }
          return null;
        }"""
    )
    assert top["i"] == 2, top
    assert abs(top["y"] - 0.5) <= 0.01, top


def test_logout_warns_while_ink_waits_then_clears_the_device(stranger: Page, app: App) -> None:
    stranger.goto("/")
    _log_in(stranger, app.key)
    logout = stranger.get_by_role("button", name="Log out")
    expect(logout).to_be_visible()
    stranger.evaluate("localStorage.setItem('inkpad:op:aaaaaaaaaaaa:bbbbbbbbbbbb', '{}')")
    stranger.evaluate("localStorage.setItem('inkpad.penSize', 'thick')")
    asked: list[str] = []

    def refuse(dialog: Dialog) -> None:
        asked.append(dialog.message)
        dialog.dismiss()

    stranger.once("dialog", refuse)
    logout.click()
    expect(stranger.get_by_role("button", name="New sheet")).to_be_visible()
    assert len(asked) == 1
    assert "not reached the server" in asked[0]
    stranger.once("dialog", lambda dialog: dialog.accept())
    logout.click()
    expect(stranger.get_by_label("Member key")).to_be_visible()
    assert stranger.evaluate("Object.keys(localStorage)") == []
    assert app.client.get("/api/sheets").status == 200  # other devices stay logged in
    stranger.reload()
    expect(stranger.get_by_label("Member key")).to_be_visible()
