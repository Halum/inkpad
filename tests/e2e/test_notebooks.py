"""Notebooks in the browser (ticket #184): the notebook button and menu, switching, creating, a
second device and a member, on WebKit and Chromium."""

import json
from typing import Any

from playwright.sync_api import Browser, Page, expect

from tests.conftest import App
from tests.e2e.conftest import AXE, log_in
from tests.e2e.test_drag_order import names
from tests.e2e.test_nested_folders import make_folder
from tests.e2e.test_public import member  # noqa: F401  # Ann's device, logged in


def _new(app: App, name: str) -> dict[str, Any]:
    reply = app.client.post("/api/notebooks", {"name": name})
    assert reply.status == 201, reply.body
    notebook: dict[str, Any] = reply.json
    return notebook


def _put_in(app: App, sheet: dict[str, Any], notebook: dict[str, Any]) -> None:
    """File a top-level sheet in a notebook on disk (device actions name it in a later ticket)."""
    path = app.data / "sheets" / sheet["id"] / "sheet.json"
    stored = json.loads(path.read_text())
    path.write_text(json.dumps(stored | {"notebook": notebook["id"]}))


def _button(page: Page) -> Any:
    return page.locator("#bar h1 button")


def _menu(page: Page) -> Any:
    _button(page).click()
    return page.get_by_role("dialog", name="Notebooks")


def test_switch_notebooks_from_the_button(page: Page, app: App) -> None:
    app.new_sheet("Satzbau")
    maths = _new(app, "Maths")
    _put_in(app, app.new_sheet("Algebra"), maths)
    page.goto("/")
    expect(_button(page)).to_have_text("Notebook")
    expect(names(page)).to_have_text(["Satzbau"])
    menu = _menu(page)
    expect(menu.get_by_role("button", name="Notebook", exact=True)).to_have_attribute(
        "aria-current", "true"
    )
    menu.get_by_role("button", name="Maths", exact=True).click()
    expect(menu).to_be_hidden()
    expect(_button(page)).to_have_text("Maths")
    expect(names(page)).to_have_text(["Algebra"])
    assert app.client.get("/api/notebooks").json["open"] == maths["id"]


def test_create_a_notebook_and_land_in_it(page: Page, app: App) -> None:
    app.new_sheet("Satzbau")
    page.goto("/")
    expect(names(page)).to_have_text(["Satzbau"])
    page.prompt_answer = "Music"  # type: ignore[attr-defined]
    _menu(page).get_by_role("button", name="New notebook").click()
    expect(_button(page)).to_have_text("Music")
    expect(page.get_by_text("No sheets yet.")).to_be_visible()
    listed = app.client.get("/api/notebooks").json
    assert [n["name"] for n in listed["notebooks"]] == ["Notebook", "Music"]
    assert listed["open"] == listed["notebooks"][1]["id"]


def test_the_button_is_a_full_touch_target_and_the_bar_does_not_shift(page: Page, app: App) -> None:
    _new(app, "A much longer notebook name that will not fit the bar on any iPad at all")
    page.goto("/")
    expect(_button(page)).to_have_text("Notebook")
    box = _button(page).bounding_box()
    new = page.get_by_role("button", name="New sheet").bounding_box()
    assert box
    assert new
    assert box["height"] >= 44
    menu = _menu(page)
    for item in menu.get_by_role("button").all():
        assert (item.bounding_box() or {"height": 0})["height"] >= 44
    menu.get_by_role("button", name="A much longer", exact=False).click()
    expect(_button(page)).to_contain_text("A much longer")
    assert page.get_by_role("button", name="New sheet").bounding_box() == new
    assert (_button(page).bounding_box() or {"height": 0})["height"] == box["height"]


def test_axe_finds_no_serious_violations_with_the_menu_open(page: Page, app: App) -> None:
    _new(app, "Maths")
    page.goto("/")
    expect(_menu(page)).to_be_visible()
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run().then(r => r.violations)")
    bad = [v for v in result if v["impact"] in ("serious", "critical")]
    assert bad == [], json.dumps(bad, indent=1)[:2000]


def test_a_second_device_sees_the_switch_on_reload(page: Page, browser: Browser, app: App) -> None:
    maths = _new(app, "Maths")
    _put_in(app, app.new_sheet("Algebra"), maths)
    context = browser.new_context(base_url=f"http://127.0.0.1:{app.port}")
    log_in(context, app)
    other = context.new_page()
    other.goto("/")
    expect(_button(other)).to_have_text("Notebook")
    page.goto("/")
    _menu(page).get_by_role("button", name="Maths", exact=True).click()
    expect(_button(page)).to_have_text("Maths")
    expect(_button(other)).to_have_text("Notebook")  # no live push
    other.reload()
    expect(_button(other)).to_have_text("Maths")
    expect(names(other)).to_have_text(["Algebra"])
    context.close()


def test_a_folder_view_shows_its_own_notebook(page: Page, app: App) -> None:
    maths = _new(app, "Maths")
    folder = make_folder(app, "Proofs")
    path = app.data / "folders.json"
    data = json.loads(path.read_text())
    data["folders"][0]["notebook"] = maths["id"]
    path.write_text(json.dumps(data))
    page.goto(f"/#/folder/{folder['id']}")
    trail = page.get_by_role("navigation", name="Path")
    expect(trail.locator("> *").first).to_have_text("Maths")
    # not the open notebook: plain text, since the list link would show another notebook
    expect(trail.get_by_role("link")).to_have_count(0)
    expect(page.locator("#bar h1")).to_have_text("Proofs")
    assert app.client.get("/api/notebooks").json["open"] != maths["id"]


def test_a_member_sees_the_public_section_in_every_notebook(member: Page, app: App) -> None:  # noqa: F811
    ann = member
    shared = app.new_sheet("Geteilt")
    app.client.put(f"/api/sheets/{shared['id']}/public", {"public": True})
    ann.goto("/")
    public = ann.get_by_role("region", name="Public")
    expect(public).to_contain_text("Geteilt")
    ann.once("dialog", lambda d: d.accept("Mathe"))
    _menu(ann).get_by_role("button", name="New notebook").click()
    expect(_button(ann)).to_have_text("Mathe")
    expect(public).to_contain_text("Geteilt")
