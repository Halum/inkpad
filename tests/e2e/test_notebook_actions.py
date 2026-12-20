"""Device actions name their notebook in the browser (ticket #185): a new sheet or folder lands
in the notebook the device shows, on WebKit and Chromium."""

import re

from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.test_drag_order import names
from tests.e2e.test_notebooks import _button, _menu, _new
from tests.integration.test_folder_drops import wait_for


def _ids(app: App, path: str, key: str) -> set[str]:
    return {row["id"] for row in app.client.get(path).json[key]}


def test_a_new_sheet_and_folder_land_in_the_shown_notebook_only(page: Page, app: App) -> None:
    first = app.open_notebook
    maths = _new(app, "Maths")
    page.goto("/")
    _menu(page).get_by_role("button", name="Maths", exact=True).click()
    expect(_button(page)).to_have_text("Maths")
    # another device switches back meanwhile: this one still shows Maths, so it lands there
    app.client.put("/api/notebooks/open", {"notebook": first})
    page.prompt_answer = "Proofs"  # type: ignore[attr-defined]
    page.get_by_role("button", name="New folder").click()
    in_maths = f"/api/folders?notebook={maths['id']}"
    wait_for(lambda: app.client.get(in_maths).json["folders"])
    assert [f["name"] for f in app.client.get(in_maths).json["folders"]] == ["Proofs"]
    assert app.client.get(f"/api/folders?notebook={first}").json["folders"] == []
    _menu(page).get_by_role("button", name="Maths", exact=True).click()
    expect(_button(page)).to_have_text("Maths")
    app.client.put("/api/notebooks/open", {"notebook": first})
    page.get_by_role("button", name="New sheet").click()
    expect(page).to_have_url(re.compile(r"#/sheet/[0-9a-f]{12}$"))
    made = page.url.rsplit("/", 1)[1]
    page.wait_for_selector("#here[data-live='yes']")  # leave only once the socket's fetch is done
    assert _ids(app, f"/api/sheets?notebook={maths['id']}", "sheets") == {made}
    page.goto("/")
    _menu(page).get_by_role("button", name="Maths", exact=True).click()
    expect(names(page)).to_have_count(2)
    _menu(page).get_by_role("button", name="Notebook", exact=True).click()
    expect(_button(page)).to_have_text("Notebook")
    expect(page.get_by_text("No sheets yet.")).to_be_visible()
