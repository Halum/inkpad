"""Install files load in a real browser, and the standalone safe areas keep the bars clear."""

from collections.abc import Callable

import pytest
from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink

KEY = "an agent key for the install tests"
TOP, BOTTOM, SIDE = 47, 34, 20  # an iPhone with a notch in portrait, landscape sides rounded up

# What env(safe-area-inset-*) would report; the page reads them through these custom properties.
INSETS_JS = """
([top, bottom, side]) => {
  const s = document.documentElement.style;
  s.setProperty('--sat', top + 'px'); s.setProperty('--sab', bottom + 'px');
  s.setProperty('--sal', side + 'px'); s.setProperty('--sar', side + 'px');
}
"""
ICON_LOADS_JS = """
async (href) => {
  const img = new Image();
  img.src = href;
  await img.decode();
  return [img.naturalWidth, img.naturalHeight];
}
"""
BOX_JS = """
(sel) => {
  const r = document.querySelector(sel).getBoundingClientRect();
  return { top: r.top, left: r.left, right: r.right, bottom: r.bottom, height: r.height };
}
"""


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY)


def test_manifest_parses_and_its_icons_load_in_the_browser(page: Page, app: App) -> None:
    page.goto("/")
    href = page.locator('link[rel="manifest"]').get_attribute("href")
    assert href
    manifest = page.evaluate("(h) => fetch(h).then((r) => r.json())", href)
    assert manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        side = int(icon["sizes"].split("x")[0])
        assert page.evaluate(ICON_LOADS_JS, icon["src"]) == [side, side]
    touch = page.locator('link[rel="apple-touch-icon"]').get_attribute("href")
    assert touch
    assert page.evaluate(ICON_LOADS_JS, touch) == [180, 180]


def test_without_insets_the_sheet_bar_sits_at_the_top_edge(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    assert page.evaluate(BOX_JS, "#bar")["top"] == 0


def test_sheet_bar_clears_the_status_bar_and_never_shifts(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    before = page.evaluate(BOX_JS, "#bar .row")
    page.evaluate(INSETS_JS, [TOP, BOTTOM, SIDE])
    bar = page.evaluate(BOX_JS, "#bar")
    row = page.evaluate(BOX_JS, "#bar .row")
    assert bar["top"] == 0  # still glued to the top, behind the status bar
    assert row["top"] >= TOP
    assert row["height"] == before["height"]  # the rows keep their 60 px
    page.evaluate("window.scrollTo(0, 400)")
    assert page.evaluate(BOX_JS, "#bar")["top"] == 0


def test_list_bar_and_cards_clear_the_insets(page: Page, app: App) -> None:
    app.new_sheet()
    page.goto("/")
    page.wait_for_selector(".sheet")
    page.evaluate(INSETS_JS, [TOP, BOTTOM, SIDE])
    assert page.evaluate(BOX_JS, "#bar h1")["top"] >= TOP
    page.set_viewport_size({"width": 400, "height": 800})  # narrower than the 720 px cards
    assert page.evaluate(BOX_JS, ".sheet")["left"] >= SIDE
    assert page.evaluate(BOX_JS, ".sheet")["right"] <= 400 - SIDE


def test_last_page_scrolls_clear_of_the_home_indicator(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    page.evaluate(INSETS_JS, [TOP, BOTTOM, SIDE])
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    slot = page.evaluate(BOX_JS, ".slot:last-child")
    assert slot["bottom"] <= page.evaluate("window.innerHeight") - BOTTOM


def test_dialog_stays_between_the_insets_on_a_short_screen(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    page.set_viewport_size({"width": 820, "height": 260})
    page.evaluate(INSETS_JS, [TOP, BOTTOM, SIDE])
    page.locator("#bar").get_by_role("button", name="Ask Claude about this sheet").click()
    page.get_by_role("dialog").wait_for()
    box = page.evaluate(BOX_JS, "dialog[open]")
    assert box["top"] >= TOP
    assert box["bottom"] <= 260 - BOTTOM
