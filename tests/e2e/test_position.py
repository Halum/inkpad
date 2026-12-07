"""The last position in a sheet comes back on any device (agent ADR 0029)."""

from typing import Any

import pytest
from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink

TOP_JS = """
() => {
  const pages = [...document.querySelectorAll('.page')];
  for (const [i, el] of pages.entries()) {
    const r = el.getBoundingClientRect();
    if (r.bottom > 0) return { i, y: Math.max(0, -r.top / r.height) };
  }
  return null;
}
"""

SCROLL_TO_JS = """
([nth, frac]) => {
  const r = document.querySelectorAll('.page')[nth].getBoundingClientRect();
  window.scrollTo(0, window.scrollY + r.top + frac * r.height);
}
"""


@pytest.fixture(params=["off", "on"])
def script_scroll(request: pytest.FixtureRequest, page: Page) -> str:
    """Restore must work with the Script scroll switch off and on."""
    if request.param == "on":
        page.add_init_script("localStorage.setItem('inkpad.scriptScroll', '1')")
    return str(request.param)


def five_pages(app: App) -> dict[str, Any]:
    sheet = app.new_sheet()
    for _ in range(4):
        sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    assert len(sheet["pages"]) == 5
    return sheet


def saved(app: App, sheet: dict[str, Any]) -> Any:
    return app.client.get(f"/api/sheets/{sheet['id']}").json["position"]


def wait_saved(ink: Ink, sheet: dict[str, Any]) -> Any:
    ink.wait_for(lambda: saved(ink.app, sheet) is not None, timeout=5)
    return saved(ink.app, sheet)


def at(page: Page, index: int, frac: float, tol: float = 0.01) -> None:
    top = page.evaluate(TOP_JS)
    assert top["i"] == index, top
    assert abs(top["y"] - frac) <= tol, top


def test_reload_opens_where_the_writer_left_off(
    page: Page, app: App, ink: Ink, script_scroll: str
) -> None:
    sheet = five_pages(app)
    ink.open_sheet(sheet)
    page.evaluate(SCROLL_TO_JS, [2, 0.5])
    got = wait_saved(ink, sheet)
    assert got["page"] == sheet["pages"][2]["id"]
    assert abs(got["y"] - 0.5) < 0.01
    page.reload()
    page.wait_for_selector(".page canvas")
    at(page, 2, 0.5)


def test_opening_at_a_position_does_not_overwrite_it(page: Page, app: App, ink: Ink) -> None:
    sheet = five_pages(app)
    pos = {"page": sheet["pages"][3]["id"], "y": 0.25}
    assert app.client.put(f"/api/sheets/{sheet['id']}/position", pos).status == 200
    ink.open_sheet(sheet)
    at(page, 3, 0.25)
    page.wait_for_timeout(1500)
    assert saved(app, sheet) == pos


def test_another_device_at_another_width_lands_on_the_same_spot(
    page: Page, app: App, ink: Ink, other: Ink, script_scroll: str
) -> None:
    sheet = five_pages(app)
    ink.open_sheet(sheet)
    page.evaluate(SCROLL_TO_JS, [1, 0.4])
    wait_saved(ink, sheet)
    other.page.set_viewport_size({"width": 600, "height": 900})
    other.open_sheet(sheet)
    at(other.page, 1, 0.4)


def test_an_open_device_does_not_move_when_another_saves(
    page: Page, app: App, ink: Ink, other: Ink
) -> None:
    sheet = five_pages(app)
    ink.open_sheet(sheet)
    page.evaluate(SCROLL_TO_JS, [1, 0.5])
    ink.wait_for(lambda: page.evaluate(TOP_JS)["i"] == 1, timeout=3)
    before = page.evaluate("window.scrollY")
    other.open_sheet(sheet)
    other.page.evaluate(SCROLL_TO_JS, [4, 0.5])
    ink.wait_for(
        lambda: (saved(app, sheet) or {}).get("page") == sheet["pages"][4]["id"], timeout=5
    )
    page.wait_for_timeout(1500)
    assert page.evaluate("window.scrollY") == before


def test_no_position_opens_at_the_top(page: Page, app: App, ink: Ink) -> None:
    sheet = five_pages(app)
    ink.open_sheet(sheet)
    assert page.evaluate("window.scrollY") == 0
    page.wait_for_timeout(1500)
    assert saved(app, sheet) is None  # nothing scrolled, nothing sent


def test_leaving_the_sheet_saves_at_once(page: Page, app: App, ink: Ink) -> None:
    sheet = five_pages(app)
    ink.open_sheet(sheet)
    page.evaluate(SCROLL_TO_JS, [3, 0.5])
    page.wait_for_timeout(100)  # well under the 1 s pause
    page.evaluate("location.hash = '#/'")
    got = wait_saved(ink, sheet)
    assert got["page"] == sheet["pages"][3]["id"]
    assert abs(got["y"] - 0.5) < 0.01


def test_the_list_still_opens_at_the_top(page: Page, app: App, ink: Ink) -> None:
    sheet = five_pages(app)
    ink.open_sheet(sheet)
    page.evaluate(SCROLL_TO_JS, [3, 0.5])
    wait_saved(ink, sheet)
    page.goto("/#/")
    page.wait_for_selector("ul.sheets")
    assert page.evaluate("window.scrollY") == 0
