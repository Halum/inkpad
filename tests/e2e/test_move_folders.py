"""Seam 2: moving folders and sheets through the tree (#153)."""

from typing import Any

from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.test_drag_order import drag, names
from tests.e2e.test_nested_folders import file_sheet, make_folder


def folder(app: App, name: str) -> dict[str, Any]:
    (found,) = [f for f in app.client.get("/api/folders").json["folders"] if f["name"] == name]
    result: dict[str, Any] = found
    return result


def pick(page: Page, choice: str) -> None:
    dialog = page.get_by_role("dialog", name="Move to folder")
    dialog.get_by_label(choice, exact=True).check()
    dialog.get_by_role("button", name="Move", exact=True).click()


def test_drag_a_folder_into_a_folder_puts_it_first(page: Page, app: App) -> None:
    target = make_folder(app, "Target")
    make_folder(app, "Old", target["id"])
    make_folder(app, "Dragged")
    page.goto("/")
    drag(page, "Dragged", "Target")
    expect(names(page)).to_have_text(["Target"])
    assert folder(app, "Dragged")["parent"] == target["id"]
    page.get_by_role("link", name="Target").click()
    expect(names(page)).to_have_text(["Dragged", "Old"])


def test_move_a_folder_and_a_sheet_deep_into_the_tree(page: Page, app: App) -> None:
    a1 = make_folder(app, "A1")
    unit = make_folder(app, "Unit", a1["id"])
    moving = make_folder(app, "Moving")
    make_folder(app, "Child", moving["id"])
    sheet = app.new_sheet("Alpha")
    page.goto("/")

    page.get_by_role("button", name="Move Moving to a folder").click()
    dialog = page.get_by_role("dialog", name="Move to folder")
    choices = dialog.locator("label.choice")
    expect(choices).to_have_text(["Main list", "Moving", "Child", "A1", "Unit"])
    for name in ("Moving", "Child"):
        expect(dialog.get_by_label(name, exact=True)).to_be_disabled()
    expect(dialog.get_by_label("Main list")).to_be_checked()
    left = [choices.nth(i).locator("span").bounding_box() for i in (3, 4)]
    assert left[0]
    assert left[1]
    assert left[1]["x"] > left[0]["x"]  # the tree is indented
    pick(page, "Unit")
    expect(names(page)).to_have_text(["Alpha", "A1"])
    assert folder(app, "Moving")["parent"] == unit["id"]

    page.get_by_role("button", name="Move Alpha to a folder").click()
    pick(page, "Child")
    expect(names(page)).to_have_text(["A1"])
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["folder"] == folder(app, "Child")["id"]

    page.goto("/#/folder/" + unit["id"])
    page.get_by_role("button", name="Move Moving to a folder").click()
    pick(page, "Main list")
    expect(page.get_by_text("Nothing in this folder yet.")).to_be_visible()
    assert "parent" not in folder(app, "Moving")


def test_a_refused_move_says_why_and_changes_nothing(page: Page, app: App) -> None:
    target = make_folder(app, "Target")
    make_folder(app, "Same", target["id"])
    file_sheet(app, "s", target["id"])
    make_folder(app, "Same")
    alerts: list[str] = []
    page.on("dialog", lambda dialog: alerts.append(dialog.message))
    page.goto("/")
    with page.expect_response(lambda r: r.request.method == "PUT") as refused:
        drag(page, "Same", "Target")
    assert refused.value.status == 409
    page.wait_for_load_state("networkidle")
    assert alerts == ['A folder named "Same" already exists.']
    expect(names(page)).to_have_text(["Same", "Target"])
