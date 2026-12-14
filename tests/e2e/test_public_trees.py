"""Nested folders 4 in the browser (ticket #155): a member browses and copies a nested public
folder; the admin's Public switch follows inheritance."""

from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.test_public import WHITE, _row, _tint, member

__all__ = ["member"]  # the fixture, imported for these tests


def _folder(app: App, name: str, parent: str | None = None) -> str:
    folder_id: str = app.client.post("/api/folders", {"name": name, "parent": parent}).json["id"]
    return folder_id


def _sheet_in(app: App, name: str, folder: str) -> None:
    sheet = app.new_sheet(name)
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder})


def test_a_member_browses_and_copies_a_nested_public_folder(member: Page, app: App) -> None:
    course = _folder(app, "Geheimkurs")
    unit = _folder(app, "Einheit", course)
    drills = _folder(app, "Übungen", unit)
    _sheet_in(app, "Lesen", unit)
    _sheet_in(app, "Hören", drills)
    app.client.put(f"/api/folders/{unit}/public", {"public": True})
    member.reload()

    section = member.get_by_role("region", name="Public")
    expect(section.get_by_role("link", name="Einheit")).to_be_visible()
    expect(member.get_by_text("Geheimkurs")).to_have_count(0)
    expect(_row(member, "Einheit").locator(".meta")).to_have_text("1 folder, 1 sheet")
    section.get_by_role("link", name="Einheit").click()
    expect(member.get_by_role("heading", name="Einheit")).to_be_visible()
    member.get_by_role("link", name="Übungen").click()
    expect(member.get_by_role("heading", name="Übungen")).to_be_visible()
    path = member.get_by_role("navigation", name="Path")
    expect(path.get_by_role("link")).to_have_text(["Main", "Einheit"])
    expect(member.get_by_role("link", name="Hören")).to_be_visible()
    member.get_by_role("link", name="Back to Einheit").click()
    expect(member.get_by_role("heading", name="Einheit")).to_be_visible()
    expect(member.get_by_role("link", name="Lesen")).to_be_visible()
    member.get_by_role("link", name="Back to all sheets").click()
    expect(member.get_by_role("region", name="Public")).to_be_visible()

    member.goto(f"/#/public/{drills}")  # a reload deep in the tree keeps the place
    expect(member.get_by_role("heading", name="Übungen")).to_be_visible()
    member.goto(f"/#/public/{course}")  # a private folder is not in the tree
    expect(member.get_by_role("region", name="Public")).to_be_visible()

    member.goto(f"/#/public/{unit}")
    member.get_by_role("button", name="Copy folder to my sheets").click()
    expect(member.get_by_role("button", name="New folder")).to_be_visible()  # their own folder
    expect(member.get_by_role("heading", name="Einheit")).to_be_visible()
    expect(member.locator("ul.sheets li")).to_have_count(2)
    member.get_by_role("link", name="Übungen").click()
    expect(member.get_by_role("link", name="Hören")).to_be_visible()


def test_a_gone_public_folder_sends_the_member_to_its_nearest_public_ancestor(
    member: Page, app: App
) -> None:
    unit = _folder(app, "Einheit")
    drills = _folder(app, "Übungen", unit)
    deep = _folder(app, "Tief", drills)
    _sheet_in(app, "Lesen", unit)
    app.client.put(f"/api/folders/{unit}/public", {"public": True})
    member.goto(f"/#/public/{unit}")
    member.get_by_role("link", name="Übungen").click()
    member.get_by_role("link", name="Tief").click()
    expect(member.get_by_role("heading", name="Tief")).to_be_visible()

    assert app.client.delete(f"/api/folders/{drills}").status == 200  # Tief leaves the tree too
    member.evaluate("window.dispatchEvent(new HashChangeEvent('hashchange'))")
    expect(member.get_by_role("heading", name="Einheit")).to_be_visible()
    assert member.url.endswith(f"#/public/{unit}")
    assert deep not in member.url


def test_rows_public_through_an_ancestor_show_the_tint_without_a_switch(
    page: Page, app: App
) -> None:
    top = _folder(app, "Kurs")
    sub = _folder(app, "Teil", top)
    _folder(app, "Tief", sub)
    _sheet_in(app, "Blatt", sub)
    app.client.put(f"/api/folders/{top}/public", {"public": True})
    page.goto(f"/#/folder/{sub}")
    expect(page.get_by_role("heading", name="Teil")).to_be_visible()
    for name in ("Tief", "Blatt"):
        expect(_row(page, name)).to_be_visible()
        assert _tint(page, name) != WHITE
    expect(page.get_by_role("button", name="Public folder Tief")).to_have_count(0)
    expect(page.get_by_role("button", name="Public Blatt")).to_have_count(0)

    app.client.put(f"/api/folders/{top}/public", {"public": False})
    page.reload()
    expect(page.get_by_role("button", name="Public folder Tief")).to_be_visible()
    expect(page.get_by_role("button", name="Public Blatt")).to_be_visible()
    assert _tint(page, "Blatt") == WHITE
