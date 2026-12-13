"""Seam 2: folders on the list screen, in a real browser on WebKit and Chromium."""

import re

from playwright.sync_api import Page, expect

from tests.conftest import App


def test_folder_create_move_open_back_and_delete(page: Page, app: App) -> None:
    app.new_sheet("Alpha")
    app.new_sheet("Beta")
    page.goto("/")
    rows = page.locator("li.sheet:not(.folder)")
    expect(rows).to_have_count(2)

    page.prompt_answer = "Deutsch"  # type: ignore[attr-defined]
    page.get_by_role("button", name="New folder").click()
    folders = page.locator("li.folder")
    expect(folders).to_have_count(1)
    expect(folders).to_contain_text("Deutsch")
    assert page.locator("#screen ul").first.locator("li.folder").count() == 1  # folders come first

    page.get_by_role("button", name="Move Alpha to a folder").click()
    page.get_by_role("dialog").get_by_label("Deutsch").check()
    page.get_by_role("button", name="Move", exact=True).click()
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Beta")
    expect(folders).to_contain_text("1 sheet")

    page.get_by_role("link", name=re.compile("Deutsch")).click()
    expect(page).to_have_url(re.compile(r"#/folder/[0-9a-f]{12}$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Deutsch")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Alpha")

    page.reload()  # its own route: a reload stays in the folder
    expect(page.get_by_role("heading", level=1)).to_have_text("Deutsch")
    expect(rows).to_have_count(1)

    page.get_by_role("link", name="Back").click()
    expect(page).to_have_url(re.compile(r"#/$"))
    expect(folders).to_have_count(1)
    expect(rows).to_have_count(1)

    page.prompt_answer = "Kapitel"  # type: ignore[attr-defined]
    page.get_by_role("button", name="Rename folder Deutsch").click()
    expect(folders).to_contain_text("Kapitel")

    page.get_by_role("button", name="Delete folder Kapitel").click()
    expect(folders).to_have_count(0)
    expect(rows).to_have_count(2)  # Alpha is back in the main list, nothing was deleted
    assert len(list((app.data / "trash").glob("*.folder.json"))) == 1


def test_folder_rename_and_new_sheet_inside(page: Page, app: App) -> None:
    folder = app.client.post("/api/folders", {"name": "Eins"}).json
    page.goto("/")
    page.prompt_answer = "Zwei"  # type: ignore[attr-defined]
    page.get_by_role("button", name="Rename folder Eins").click()
    expect(page.locator("li.folder")).to_contain_text("Zwei")
    page.goto("/#/folder/" + folder["id"])
    page.get_by_role("button", name="New sheet").click()
    expect(page).to_have_url(re.compile(r"#/sheet/[0-9a-f]{12}$"))
    sheets = app.client.get("/api/sheets").json["sheets"]
    assert [s["folder"] for s in sheets] == [folder["id"]]


def test_a_deleted_folder_url_goes_back_to_the_list(page: Page, app: App) -> None:
    page.goto("/#/folder/0123456789ab")
    expect(page).to_have_url(re.compile(r"#/$"))


def test_back_from_a_sheet_in_a_folder_lands_in_that_folder(page: Page, app: App) -> None:
    folder = app.client.post("/api/folders", {"name": "Deutsch"}).json
    inside = app.new_sheet("Alpha")
    app.new_sheet("Beta")
    moved = app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": folder["id"]})
    assert moved.status == 200

    page.goto("/#/folder/" + folder["id"])
    page.get_by_role("link", name=re.compile("Alpha")).click()
    expect(page).to_have_url(re.compile(r"#/sheet/"))
    page.get_by_role("link", name="Back to Deutsch").click()
    expect(page).to_have_url(re.compile(r"#/folder/" + folder["id"] + "$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Deutsch")


def test_back_from_a_sheet_in_no_folder_lands_in_the_main_list(page: Page, app: App) -> None:
    sheet = app.new_sheet("Beta")
    page.goto("/#/sheet/" + sheet["id"])
    page.get_by_role("link", name="Sheets").click()
    expect(page).to_have_url(re.compile(r"#/$"))


def test_back_from_a_sheet_whose_folder_was_deleted_lands_in_the_main_list(
    page: Page, app: App
) -> None:
    folder = app.client.post("/api/folders", {"name": "Weg"}).json
    sheet = app.new_sheet("Gamma")
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    app.client.delete("/api/folders/" + folder["id"])
    page.goto("/#/sheet/" + sheet["id"])
    page.get_by_role("link", name="Sheets").click()
    expect(page).to_have_url(re.compile(r"#/$"))


def test_a_used_folder_name_shows_the_servers_error_and_changes_nothing(
    page: Page, app: App
) -> None:
    app.client.post("/api/folders", {"name": "Deutsch"})
    app.client.post("/api/folders", {"name": "Englisch"})
    page.goto("/")
    folders = page.locator("li.folder")
    expect(folders).to_have_count(2)
    page.prompt_answer = "deutsch"  # type: ignore[attr-defined]
    for button in ("New folder", "Rename folder Englisch"):
        with page.expect_event("dialog", lambda d: d.type == "alert") as alert:
            page.get_by_role("button", name=button).click()
        assert alert.value.message == 'A folder named "deutsch" already exists.'
    expect(folders).to_have_count(2)
    for name in ("Deutsch", "Englisch"):  # by name: two folders made in one second may tie in order
        expect(folders.filter(has=page.get_by_role("link", name=f"{name} 0 sheets"))).to_have_count(
            1
        )
    names = sorted(f["name"] for f in app.client.get("/api/folders").json["folders"])
    assert names == ["Deutsch", "Englisch"]
