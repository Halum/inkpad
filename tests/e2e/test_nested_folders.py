"""Seam 2: folders inside folders on the list screen (#152)."""

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.conftest import App, wait_past
from tests.e2e.test_drag_order import drag, names


def make_folder(app: App, name: str, parent: str | None = None) -> dict[str, Any]:
    reply = app.client.post("/api/folders", {"name": name, "parent": parent})
    assert reply.status == 201, reply.body
    wait_past(reply.json["created"])  # distinct timestamps: unordered rows sort newest first
    folder: dict[str, Any] = reply.json
    return folder


def file_sheet(app: App, name: str, folder: str) -> None:
    sheet = app.new_sheet(name)
    reply = app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder})
    assert reply.status == 200
    wait_past(reply.json["updated"])


def at(folder: dict[str, Any]) -> re.Pattern[str]:
    return re.compile("#/folder/" + folder["id"] + "$")


def test_create_a_subfolder_and_open_it(page: Page, app: App) -> None:
    a1 = make_folder(app, "A1")
    page.goto("/#/folder/" + a1["id"])
    empty = page.get_by_text("Nothing in this folder yet.")
    expect(empty).to_be_visible()
    page.prompt_answer = "Übungen"  # type: ignore[attr-defined]
    page.get_by_role("button", name="New folder").click()
    sub = page.locator("li.folder")
    expect(sub).to_have_count(1)
    expect(sub).to_contain_text("Übungen")
    expect(sub.locator(".meta")).to_have_text("")
    sub.get_by_role("link").click()
    expect(page).to_have_url(re.compile(r"#/folder/[0-9a-f]{12}$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Übungen")
    expect(empty).to_be_visible()
    (made,) = [f for f in app.client.get("/api/folders").json["folders"] if f["id"] != a1["id"]]
    assert made["parent"] == a1["id"]
    page.goto("/")
    expect(page.locator("li.folder")).to_have_count(1)  # only the top folder
    expect(page.locator("li.folder .meta")).to_have_text("1 folder")


def test_path_links_and_back_at_level_three(page: Page, app: App) -> None:
    a1 = make_folder(app, "A1")
    unit = make_folder(app, "Unit 1", a1["id"])
    deep = make_folder(app, "Übungen", unit["id"])
    file_sheet(app, "Alpha", deep["id"])
    page.goto("/#/folder/" + deep["id"])
    path = page.get_by_role("navigation", name="Path")
    expect(path.get_by_role("link")).to_have_text(["Notebook", "A1", "Unit 1"])  # its notebook
    expect(path.get_by_role("heading", name="Übungen")).to_be_in_viewport(ratio=1)
    path.get_by_role("link", name="A1").click()
    expect(page).to_have_url(at(a1))
    expect(page.locator("li.folder .meta")).to_have_text("1 folder")
    page.go_back()
    page.get_by_role("link", name=re.compile("Alpha")).click()
    page.get_by_role("link", name="Back to Übungen").click()
    expect(page).to_have_url(at(deep))
    page.get_by_role("link", name="Back to Unit 1").click()
    expect(page).to_have_url(at(unit))
    expect(page.locator("li.folder .meta")).to_have_text("1 sheet")
    page.get_by_role("link", name="Back to A1").click()
    expect(page).to_have_url(at(a1))
    page.get_by_role("link", name="Back to all sheets").click()
    expect(page).to_have_url(re.compile(r"#/$"))
    expect(page.locator("li.folder")).to_have_count(1)


def test_subfolders_and_sheets_share_one_draggable_order(page: Page, app: App) -> None:
    a1 = make_folder(app, "A1")
    file_sheet(app, "Alpha", a1["id"])
    make_folder(app, "Hören", a1["id"])
    make_folder(app, "Wortschatz", a1["id"])
    page.goto("/#/folder/" + a1["id"])
    expect(names(page)).to_have_text(["Wortschatz", "Hören", "Alpha"])  # newest first
    drag(page, "Alpha", "Wortschatz", "top")
    expect(names(page)).to_have_text(["Alpha", "Wortschatz", "Hören"])
    page.reload()
    expect(names(page)).to_have_text(["Alpha", "Wortschatz", "Hören"])
    drag(page, "Wortschatz", "Hören", "bottom")  # a folder dragged over a folder only reorders
    expect(names(page)).to_have_text(["Alpha", "Hören", "Wortschatz"])
    drag(page, "Alpha", "Hören")  # a sheet dropped on a folder goes into it
    expect(names(page)).to_have_text(["Hören", "Wortschatz"])
    expect(page.locator("li.folder").first.locator(".meta")).to_have_text("1 sheet")


def test_delete_names_what_goes_with_the_folder(page: Page, app: App) -> None:
    a1 = make_folder(app, "A1")
    unit = make_folder(app, "Unit 1", a1["id"])
    make_folder(app, "Unit 2", a1["id"])
    make_folder(app, "Hören", unit["id"])
    file_sheet(app, "Alpha", a1["id"])
    file_sheet(app, "Beta", unit["id"])
    make_folder(app, "Leer")
    page.goto("/")
    for name, message in (
        ("A1", "Delete A1? Its 3 folders and 2 sheets go to the trash."),
        ("Leer", "Delete Leer? It goes to the trash."),
    ):
        with page.expect_event("dialog") as asked:
            page.get_by_role("button", name="Delete folder " + name).click()
        assert asked.value.message == message
    expect(page.locator("li.folder")).to_have_count(0)
    expect(page.locator("li.sheet")).to_have_count(0)
    assert app.client.get("/api/folders").json == {"folders": []}


@pytest.mark.parametrize("how", ["back", "return to the app"])
def test_a_gone_folder_leads_to_the_nearest_one_left(page: Page, app: App, how: str) -> None:
    a1 = make_folder(app, "A1")
    unit = make_folder(app, "Unit 1", a1["id"])
    deep = make_folder(app, "Hören", unit["id"])
    page.goto("/#/folder/" + deep["id"])
    expect(page.get_by_role("heading", level=1)).to_have_text("Hören")
    assert app.client.delete("/api/folders/" + unit["id"]).status == 200
    if how == "back":
        page.get_by_role("link", name="Back to Unit 1").click()
    else:
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page).to_have_url(at(a1))
    expect(page.get_by_role("heading", level=1)).to_have_text("A1")
