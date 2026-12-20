"""The Ask AI guide box in the notebook menu (ticket #188), on WebKit and Chromium."""

from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.test_notebooks import _menu


def test_write_a_guide_and_read_it_back_after_reload(page: Page, app: App) -> None:
    notebook = app.client.get("/api/notebooks").json["open"]
    page.goto("/")
    menu = _menu(page)
    box = menu.get_by_role("textbox", name="Ask AI guide")
    expect(box).to_have_value("")
    box.fill("Du bist ein Mathe-Tutor.\nSchreibe Brüche als a/b.")
    menu.get_by_role("button", name="Save guide").click()
    expect(menu.get_by_role("status")).to_have_text("Saved.")
    guide = (app.data / "guides" / f"{notebook}.md").read_text("utf-8")
    assert guide == "Du bist ein Mathe-Tutor.\nSchreibe Brüche als a/b."

    page.reload()
    box = _menu(page).get_by_role("textbox", name="Ask AI guide")
    expect(box).to_have_value("Du bist ein Mathe-Tutor.\nSchreibe Brüche als a/b.")
