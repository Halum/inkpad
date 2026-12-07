"""Members 2 in the browser: two members on two devices each see only their own list."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from inkpad.members import add_member
from tests.conftest import App, Client


def _device(browser: Browser, app: App) -> Page:
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    return context.new_page()


def _client(app: App, key: str) -> Client:
    reply = app.anon.post("/api/login", {"key": key})
    assert reply.status == 200
    return Client(app.port, reply.headers["set-cookie"].split(";")[0])


@pytest.fixture
def devices(browser: Browser, app: App) -> Iterator[tuple[Page, Page]]:
    pages = (_device(browser, app), _device(browser, app))
    errors: list[str] = []
    for page in pages:
        page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield pages
    for page in pages:
        page.context.close()
    assert errors == []


def test_two_members_on_two_devices_see_only_their_own_lists(
    devices: tuple[Page, Page], app: App
) -> None:
    app.new_sheet("Admin's sheet")
    keys = {name: add_member(app.root, name) for name in ("Ann", "Ben")}
    for name, key in keys.items():
        mine = _client(app, key)
        assert mine.post("/api/sheets", {"name": f"{name}'s sheet"}).status == 201
        assert mine.post("/api/folders", {"name": f"{name}'s folder"}).status == 201
    for page, (name, key) in zip(devices, keys.items(), strict=True):
        page.goto("/")
        page.get_by_label("Member key").fill(key)
        page.get_by_role("button", name="Log in").click()
        expect(page.get_by_role("button", name="New sheet")).to_be_visible()
        expect(page.locator("#bar .who")).to_have_text(name)  # who is logged in
    for page, name in zip(devices, keys, strict=True):
        other = "Ben" if name == "Ann" else "Ann"
        expect(page.get_by_text(f"{name}'s sheet")).to_be_visible()
        expect(page.get_by_text(f"{name}'s folder")).to_be_visible()
        for hidden in (f"{other}'s sheet", f"{other}'s folder", "Admin's sheet"):
            expect(page.get_by_text(hidden)).to_have_count(0)
    ann = devices[0]
    ann.get_by_role("button", name="New sheet").click()
    ann.wait_for_selector(".page[data-ink='loaded'] canvas")
    devices[1].reload()
    expect(devices[1].get_by_text("Ben's sheet")).to_be_visible()
    expect(devices[1].locator(".sheets li")).to_have_count(2)  # Ben's folder and sheet only
