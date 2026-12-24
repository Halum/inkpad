"""Each page and its footer read as one card, with a clear gap to the next page."""

from playwright.sync_api import Locator, Page, expect

from tests.conftest import App
from tests.e2e.conftest import Ink

BOXES_JS = """
[...document.querySelectorAll('.slot')].map((s) => {
  const rect = (e) => {
    const r = e.getBoundingClientRect();
    return { top: r.top, bottom: r.bottom, left: r.left, width: r.width };
  };
  const page = rect(s.querySelector('.page'));
  return { slot: rect(s), page, footer: rect(s.querySelector('.caption')) };
})
"""


def _two_pages(app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    ink.open_sheet(sheet)


def _says(button: Locator, text: str) -> None:
    expect(button).to_have_text(text)


def test_footer_is_joined_to_its_page_and_far_from_the_next(page: Page, app: App, ink: Ink) -> None:
    _two_pages(app, ink)
    first, second = page.evaluate(BOXES_JS)
    assert abs(first["footer"]["top"] - first["page"]["bottom"]) < 0.5, first
    assert abs(first["footer"]["width"] - first["page"]["width"]) < 0.5, first
    assert abs(first["footer"]["left"] - first["page"]["left"]) < 0.5, first
    assert first["slot"]["top"] <= first["page"]["top"] + 0.5
    assert first["slot"]["bottom"] >= first["footer"]["bottom"] - 0.5
    page_footer_gap = first["footer"]["top"] - first["page"]["bottom"]
    next_gap = second["page"]["top"] - first["footer"]["bottom"]
    assert next_gap >= 24, next_gap
    assert next_gap >= 3 * page_footer_gap, (next_gap, page_footer_gap)


def test_footer_buttons_say_which_page_they_act_on(page: Page, app: App, ink: Ink) -> None:
    _two_pages(app, ink)
    footers = page.locator(".caption")
    _says(footers.nth(0).locator("button").nth(0), "Add page below")
    _says(footers.nth(0).locator("button").nth(1), "Delete page 1")
    _says(footers.nth(1).locator("button").nth(1), "Delete page 2")
    page.get_by_role("button", name="Add page below page 1").click()
    expect(footers).to_have_count(3)
    _says(footers.nth(2).locator("button").nth(1), "Delete page 3")


def test_the_buttons_are_on_the_left_and_the_page_label_on_the_right(
    page: Page, app: App, ink: Ink
) -> None:
    _two_pages(app, ink)
    footer = page.locator(".caption").first
    card = footer.bounding_box()
    add = footer.get_by_role("button", name="Add page below").bounding_box()
    label = footer.get_by_text("Page 1 of 2", exact=True).bounding_box()
    assert card
    assert add
    assert label
    assert add["x"] - card["x"] < 20, (add, card)
    assert card["x"] + card["width"] - label["x"] - label["width"] < 20, (label, card)


def test_narrow_footer_keeps_the_full_words_inside_the_card(page: Page, app: App, ink: Ink) -> None:
    page.set_viewport_size({"width": 400, "height": 800})
    _two_pages(app, ink)
    footer = page.locator(".caption").nth(1)
    _says(footer.locator("button").nth(0), "Add page below")
    _says(footer.locator("button").nth(1), "Delete page 2")
    fits = "[...document.querySelectorAll('.caption')].every((c) => c.scrollWidth <= c.clientWidth)"
    assert page.evaluate(fits)
    card = footer.bounding_box()
    label = footer.get_by_text("Page 2 of 2", exact=True).bounding_box()
    assert card
    assert label
    assert card["x"] + card["width"] - label["x"] - label["width"] < 20, (label, card)
