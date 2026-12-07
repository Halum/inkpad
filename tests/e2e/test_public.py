"""Members 3 in the browser: the admin's Public switch, the members' Public section, the
read-only view of a public sheet and Copy, on WebKit and Chromium."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from inkpad.members import add_member
from tests.conftest import App, make_png
from tests.e2e.conftest import AXE, CANVAS_INK_JS

STROKE = {"id": "5" * 12, "color": "black", "width": 6, "points": [[100, 100, 0.5], [900, 900, 1]]}


@pytest.fixture
def member(browser: Browser, app: App) -> Iterator[Page]:
    """Ann's device, logged in through the login page."""
    key = add_member(app.root, "Ann")
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto("/")
    page.get_by_label("Member key").fill(key)
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    yield page
    context.close()
    assert errors == []


def _worksheet(app: App, name: str) -> dict[str, Any]:
    """An admin sheet with a background and the admin's own ink on it."""
    app.drop(f"{name}.png", make_png(600, 800))
    rows = app.client.get("/api/sheets").json["sheets"]
    sheet_id = next(r["id"] for r in rows if r["name"] == name)
    sheet: dict[str, Any] = app.client.get(f"/api/sheets/{sheet_id}").json
    page = sheet["pages"][0]["id"]
    app.page_path(sheet_id, page, ".ink.json").write_text(
        json.dumps({"strokes": [STROKE], "erased": [], "ops": [], "rev": 1})
    )
    return sheet


def test_the_admin_switches_sheets_and_folders_public_from_the_list(page: Page, app: App) -> None:
    sheet = app.new_sheet("Übung")
    folder = app.client.post("/api/folders", {"name": "Lektion"}).json
    inside = app.new_sheet("Drinnen")
    app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": folder["id"]})
    page.goto("/")
    switch = page.get_by_role("button", name="Public Übung")
    expect(switch).to_have_attribute("aria-pressed", "false")
    switch.click()
    expect(page.get_by_role("button", name="Public Übung")).to_have_attribute(
        "aria-pressed", "true"
    )
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["public"] is True
    page.get_by_role("button", name="Public folder Lektion").click()
    expect(page.get_by_role("button", name="Public folder Lektion")).to_have_attribute(
        "aria-pressed", "true"
    )
    page.get_by_role("link", name="Lektion").click()
    expect(page.get_by_text("Drinnen")).to_be_visible()
    expect(page.get_by_role("button", name="Public Drinnen")).to_have_count(0)  # the folder decides


def test_a_member_opens_a_public_sheet_read_only_and_copies_it(member: Page, app: App) -> None:
    sheet = _worksheet(app, "Arbeitsblatt")
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.reload()
    section = member.get_by_role("region", name="Public")
    expect(section.get_by_role("link", name="Arbeitsblatt")).to_be_visible()
    section.get_by_role("link", name="Arbeitsblatt").click()
    expect(member.get_by_role("heading", name="Arbeitsblatt")).to_be_visible()
    expect(member.locator(".page img")).to_have_count(1)  # the background
    member.locator(".page canvas").first.wait_for(state="attached")
    assert member.evaluate(CANVAS_INK_JS) == 0  # the admin's ink never shows
    for tool in ("Black pen", "Eraser", "Text", "Ask Claude about this sheet", "Undo"):
        expect(member.get_by_role("button", name=tool)).to_have_count(0)
    expect(member.get_by_role("button", name="Ask Claude")).to_have_count(0)
    expect(member.get_by_role("button", name="Delete page")).to_have_count(0)

    member.get_by_role("button", name="Copy to my sheets").click()
    member.wait_for_selector(".page[data-ink='loaded'] canvas")  # their own copy, live
    assert sheet["id"] not in member.url
    expect(member.get_by_role("button", name="Eraser")).to_be_visible()
    expect(member.locator(".page img")).to_have_count(1)
    member.goto("/")
    own = member.locator("ul.sheets.mine")
    expect(own.get_by_role("link", name="Arbeitsblatt")).to_be_visible()


def test_a_member_copies_a_public_folder_from_the_public_section(member: Page, app: App) -> None:
    folder = app.client.post("/api/folders", {"name": "Lektion 3"}).json
    for name in ("Hören", "Lesen"):
        made = app.new_sheet(name)
        app.client.put(f"/api/sheets/{made['id']}/folder", {"folder": folder["id"]})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    member.reload()
    section = member.get_by_role("region", name="Public")
    section.get_by_role("link", name="Lektion 3").click()
    expect(member.get_by_role("link", name="Hören")).to_be_visible()
    expect(member.get_by_role("link", name="Lesen")).to_be_visible()
    member.get_by_role("button", name="Copy folder to my sheets").click()
    expect(member.get_by_role("heading", name="Lektion 3")).to_be_visible()
    expect(member.get_by_role("button", name="New sheet")).to_be_visible()  # their own folder
    expect(member.locator("ul.sheets li")).to_have_count(2)

    # switching public off hides the section at once; the copies stay
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": False})
    member.goto("/")
    expect(member.get_by_role("region", name="Public")).to_have_count(0)
    expect(member.locator("ul.sheets.mine").get_by_role("link", name="Lektion 3")).to_be_visible()


def test_axe_finds_no_serious_violations_in_the_public_views(member: Page, app: App) -> None:
    sheet = _worksheet(app, "Axe")
    folder = app.client.post("/api/folders", {"name": "Set"}).json
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    for url, ready in (
        ("/", "section.public li"),
        (f"/#/sheet/{sheet['id']}", ".page canvas"),
        (f"/#/public/{folder['id']}", "#bar h1"),
    ):
        member.goto(url)
        member.wait_for_selector(ready)
        member.add_script_tag(path=str(AXE))
        result = member.evaluate("axe.run().then(r => r.violations)")
        bad = [v for v in result if v["impact"] in ("serious", "critical")]
        assert bad == [], json.dumps(bad, indent=1)[:2000]


def test_an_open_public_sheet_goes_back_to_the_list_once_it_is_no_longer_public(
    member: Page, app: App
) -> None:
    sheet = _worksheet(app, "Zurückgezogen")
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.goto(f"/#/sheet/{sheet['id']}")
    expect(member.get_by_role("button", name="Copy to my sheets")).to_be_visible()
    member.evaluate("window.dispatchEvent(new Event('focus'))")  # still public: it stays
    member.wait_for_timeout(300)
    expect(member.get_by_role("button", name="Copy to my sheets")).to_be_visible()
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": False})
    member.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # back to the tab
    expect(member.get_by_role("button", name="New sheet")).to_be_visible()
    expect(member.get_by_role("heading", name="Zurückgezogen")).to_have_count(0)
