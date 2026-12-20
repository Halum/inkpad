"""Renaming and deleting notebooks in the browser (ticket #186), on WebKit and Chromium."""

from typing import Any

from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.test_drag_order import names
from tests.e2e.test_notebooks import _button, _menu, _new, _put_in


def _open(app: App, notebook: dict[str, Any]) -> None:
    assert app.client.put("/api/notebooks/open", {"notebook": notebook["id"]}).status == 200


def test_rename_the_open_notebook(page: Page, app: App) -> None:
    page.goto("/")
    expect(_button(page)).to_have_text("Notebook")
    page.prompt_answer = "Deutsch"  # type: ignore[attr-defined]
    _menu(page).get_by_role("button", name="Rename notebook").click()
    expect(_button(page)).to_have_text("Deutsch")
    assert [n["name"] for n in app.client.get("/api/notebooks").json["notebooks"]] == ["Deutsch"]


def test_deleting_a_notebook_with_sheets_is_refused_with_the_count(page: Page, app: App) -> None:
    maths = _new(app, "Maths")
    for name in ("Algebra", "Geometry"):
        _put_in(app, app.new_sheet(name), maths)
    _open(app, maths)
    page.goto("/")
    expect(names(page)).to_have_text(["Geometry", "Algebra"])
    asked: list[str] = []
    page.on("dialog", lambda dialog: asked.append(dialog.message))
    menu = _menu(page)
    with page.expect_event("dialog", lambda d: d.type == "alert") as alert:
        menu.get_by_role("button", name="Delete notebook").click()
    assert asked[0] == 'Delete "Maths"? It goes to the trash.'
    assert alert.value.message == '"Maths" still holds 2 sheets: move or delete them first.'
    assert len(app.client.get("/api/notebooks").json["notebooks"]) == 2
    expect(names(page)).to_have_text(["Geometry", "Algebra"])


def test_delete_an_empty_notebook(page: Page, app: App) -> None:
    app.new_sheet("Satzbau")
    music = _new(app, "Music")
    _open(app, music)
    page.goto("/")
    expect(_button(page)).to_have_text("Music")
    expect(page.get_by_text("No sheets yet.")).to_be_visible()
    _menu(page).get_by_role("button", name="Delete notebook").click()
    expect(_button(page)).to_have_text("Notebook")
    expect(names(page)).to_have_text(["Satzbau"])
    listed = app.client.get("/api/notebooks").json
    assert [n["name"] for n in listed["notebooks"]] == ["Notebook"]
    assert list((app.data / "trash").glob(f"*-{music['id']}.notebook.json"))


def test_the_last_notebook_offers_no_delete(page: Page, app: App) -> None:
    page.goto("/")
    menu = _menu(page)
    expect(menu.get_by_role("button", name="Rename notebook")).to_be_visible()
    expect(menu.get_by_role("button", name="Delete notebook")).to_have_count(0)
