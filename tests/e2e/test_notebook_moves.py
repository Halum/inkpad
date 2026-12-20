"""Moves across notebooks in the browser (ticket #187): the Move dialog's notebook select, on
WebKit and Chromium."""

from playwright.sync_api import Page, Route, expect

from tests.conftest import App
from tests.e2e.test_drag_order import names
from tests.e2e.test_nested_folders import file_sheet, make_folder
from tests.e2e.test_notebooks import _new


def _ids(app: App, path: str, key: str) -> set[str]:
    return {row["id"] for row in app.client.get(path).json[key]}


def test_move_a_sheet_and_a_folder_tree_to_another_notebook(page: Page, app: App) -> None:
    maths = _new(app, "Maths")["id"]
    proofs = app.client.post("/api/folders", {"name": "Proofs", "notebook": maths}).json["id"]
    unit = make_folder(app, "Unit")
    sub = make_folder(app, "Sub", unit["id"])
    file_sheet(app, "Deep", sub["id"])
    alpha = app.new_sheet("Alpha")
    page.goto("/")
    expect(names(page)).to_have_text(["Alpha", "Unit"])

    page.get_by_role("button", name="Move Alpha to a folder").click()
    dialog = page.get_by_role("dialog", name="Move to folder")
    choices = dialog.locator("label.choice")
    expect(choices).to_have_text(["Main list", "Unit", "Sub"])
    dialog.get_by_label("Notebook").select_option(label="Maths")
    expect(choices).to_have_text(["Main list", "Proofs"])
    expect(dialog.get_by_label("Main list")).to_be_checked()
    dialog.get_by_role("button", name="Move", exact=True).click()
    expect(names(page)).to_have_text(["Unit"])
    assert _ids(app, f"/api/sheets?notebook={maths}", "sheets") == {alpha["id"]}

    page.get_by_role("button", name="Move Unit to a folder").click()
    dialog.get_by_label("Notebook").select_option(label="Maths")
    dialog.get_by_label("Proofs", exact=True).check()
    dialog.get_by_role("button", name="Move", exact=True).click()
    expect(page.get_by_text("No sheets yet.")).to_be_visible()
    assert _ids(app, f"/api/folders?notebook={maths}", "folders") == {proofs, unit["id"], sub["id"]}
    assert len(_ids(app, f"/api/sheets?notebook={maths}", "sheets")) == 2  # Alpha and Deep
    assert _ids(app, f"/api/sheets?notebook={app.open_notebook}", "sheets") == set()
    assert app.client.get(f"/api/folders/{unit['id']}").json["parent"] == proofs


def test_nothing_in_the_dialog_works_while_another_notebook_loads(page: Page, app: App) -> None:
    maths = _new(app, "Maths")["id"]
    app.client.post("/api/folders", {"name": "Proofs", "notebook": maths})
    app.new_sheet("Alpha")
    held: list[Route] = []
    page.goto("/")
    page.route("**/api/folders?notebook=*", lambda route: held.append(route))  # noqa: PLW0108  (a bound builtin cannot be a route handler)
    page.get_by_role("button", name="Move Alpha to a folder").click()
    dialog = page.get_by_role("dialog", name="Move to folder")
    dialog.get_by_label("Notebook").select_option(label="Maths")
    expect(dialog.get_by_label("Notebook")).to_be_disabled()
    expect(dialog.get_by_role("button", name="Move", exact=True)).to_be_disabled()
    expect(dialog.get_by_label("Main list")).to_be_disabled()
    assert held
    held[0].continue_()
    expect(dialog.locator("label.choice")).to_have_text(["Main list", "Proofs"])
    expect(dialog.get_by_role("button", name="Move", exact=True)).to_be_enabled()
    expect(dialog.get_by_label("Notebook")).to_be_enabled()
