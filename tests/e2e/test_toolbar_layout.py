"""Sheet toolbar is one row at 820 px; the list's New sheet sits right of the title."""

from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink

CENTERS_JS = """
[...document.querySelectorAll('#bar button, #bar a, #bar #status')]
  .filter((e) => e.offsetParent)
  .map((e) => { const r = e.getBoundingClientRect(); return r.top + r.height / 2; })
"""


def test_sheet_toolbar_is_one_row_at_820px(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet("A fairly long sheet name for the toolbar")
    ink.open_sheet(sheet)
    centers: list[float] = page.evaluate(CENTERS_JS)
    assert len(centers) >= 10
    assert max(centers) - min(centers) < 2, centers


def test_sheet_toolbar_stays_one_row_with_a_much_wider_font(page: Page, app: App, ink: Ink) -> None:
    """The layout must not depend on the installed font (CI has no Avenir Next)."""
    sheet = app.new_sheet("A fairly long sheet name for the toolbar")
    ink.open_sheet(sheet)
    wide = '#bar { font-family: "DejaVu Sans", sans-serif !important; letter-spacing: 0.2em; }'
    page.add_style_tag(content=wide)
    centers: list[float] = page.evaluate(CENTERS_JS)
    assert len(centers) >= 10
    assert max(centers) - min(centers) < 2, centers


def test_new_sheet_is_right_of_the_title(page: Page, app: App) -> None:
    app.new_sheet()
    page.goto("/")
    page.wait_for_selector(".sheet")
    title = page.locator("#bar h1").bounding_box()
    new = page.get_by_role("button", name="New sheet").bounding_box()
    assert title
    assert new
    assert new["x"] >= title["x"] + title["width"]


def test_sheet_name_is_readable_in_portrait(page: Page, app: App, ink: Ink) -> None:
    name = "A fairly long sheet name for the toolbar"
    sheet = app.new_sheet(name)
    ink.open_sheet(sheet)
    title = page.locator("#bar h1")
    box = title.bounding_box()
    assert box
    assert box["width"] >= 140, box
    assert title.get_attribute("title") == name
    centers: list[float] = page.evaluate(CENTERS_JS)
    assert max(centers) - min(centers) < 2, centers




def test_sheet_name_keeps_room_with_a_much_wider_font(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet("A fairly long sheet name for the toolbar"))
    page.add_style_tag(content='#bar { font-family: "DejaVu Sans", sans-serif !important; }')
    box = page.locator("#bar h1").bounding_box()
    assert box
    assert box["width"] >= 140, box
