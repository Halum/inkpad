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


def test_save_waits_for_the_guide_and_a_failed_load_says_so(page: Page, app: App) -> None:
    page.route("**/guide", lambda route: route.abort())
    page.goto("/")
    menu = _menu(page)
    expect(menu.get_by_role("status")).to_have_text("Could not load the guide: try again.")
    expect(menu.get_by_role("button", name="Save guide")).to_be_disabled()
    expect(menu.get_by_role("textbox", name="Ask AI guide")).to_be_disabled()


def test_a_guide_over_100_kib_is_refused_with_the_limit(page: Page, app: App) -> None:
    page.goto("/")
    menu = _menu(page)
    box = menu.get_by_role("textbox", name="Ask AI guide")
    save = menu.get_by_role("button", name="Save guide")
    expect(save).to_be_enabled()
    box.fill("ä" * (50 * 1024) + "a")
    save.click()
    expect(menu.get_by_role("status")).to_have_text("A guide is at most 100 KiB.")
