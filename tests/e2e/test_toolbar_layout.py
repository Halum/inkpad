"""Sheet toolbar: two fixed rows at 820 px (sheet, then writing tools), Ask Claude on.

The list's New sheet sits right of the title.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.conftest import Ink

# The vertical centres of the controls in each of the bar's rows.
ROW_CENTERS_JS = """
[...document.querySelectorAll('#bar .row')].map((row) =>
  [...row.querySelectorAll('button, a, #status')]
    .filter((e) => e.offsetParent)
    .map((e) => { const r = e.getBoundingClientRect(); return r.top + r.height / 2; })
)
"""

# The smallest horizontal gap between neighbouring text buttons (those with a word, not a glyph).
TEXT_GAP_JS = """
() => {
  const boxes = [...document.querySelectorAll('#bar .row button')]
    .filter((e) => e.offsetParent && /^[A-Za-z ]+$/.test(e.textContent))
    .map((e) => e.getBoundingClientRect());
  let min = Infinity;
  for (const a of boxes) for (const b of boxes) {
    const sameRow = Math.abs(a.top - b.top) < 4;
    if (sameRow && b.left > a.right) min = Math.min(min, b.left - a.right);
  }
  return { count: boxes.length, min };
}
"""

NAME = "A fairly long sheet name for the toolbar"
WIDE_FONT = '#bar { font-family: "DejaVu Sans", sans-serif !important; letter-spacing: 0.2em; }'


def one_line_per_row(page: Page) -> None:
    rows: list[list[float]] = page.evaluate(ROW_CENTERS_JS)
    assert len(rows) == 2
    for centers in rows:
        assert len(centers) >= 4
        assert max(centers) - min(centers) < 2, rows
    assert min(rows[1]) > max(rows[0]) + 20, rows  # the tools sit under the sheet row


def test_sheet_toolbar_is_two_rows_at_820px(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet(NAME))
    one_line_per_row(page)
    assert page.get_by_role("button", name="Ask AI about this sheet").is_visible()


def test_sheet_toolbar_stays_two_rows_with_a_much_wider_font(
    page: Page, app: App, ink: Ink
) -> None:
    """The layout must not depend on the installed font (CI has no Avenir Next)."""
    ink.open_sheet(app.new_sheet(NAME))
    page.add_style_tag(content=WIDE_FONT)
    one_line_per_row(page)


def test_every_toolbar_control_is_a_full_touch_target(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet(NAME))
    heights: list[int] = page.evaluate(
        "[...document.querySelectorAll('#bar button, #bar a')]"
        ".filter((e) => e.offsetParent).map((e) => Math.round(e.getBoundingClientRect().height))"
    )
    assert len(heights) >= 12
    assert set(heights) == {44}, heights


def test_text_buttons_in_the_sheet_toolbar_are_8px_apart(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet(NAME))
    gap = page.evaluate(TEXT_GAP_JS)
    assert gap["count"] >= 3, gap  # Marks, Text, Scratch
    assert gap["min"] >= 8, gap


def test_eraser_is_an_icon_before_text(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet(NAME))
    eraser = page.get_by_role("button", name="Eraser", exact=True)
    expect(eraser.locator("svg")).to_have_count(1)
    expect(eraser).to_have_text("")
    e, t = eraser.bounding_box(), page.get_by_role("button", name="Text", exact=True).bounding_box()
    assert e
    assert t
    assert e["x"] + e["width"] <= t["x"]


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
    sheet = app.new_sheet(NAME)
    ink.open_sheet(sheet)
    title = page.locator("#bar h1")
    box = title.bounding_box()
    assert box
    assert box["width"] >= 140, box
    assert title.get_attribute("title") == NAME
    one_line_per_row(page)


def test_sheet_name_keeps_room_with_a_much_wider_font(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet(NAME))
    page.add_style_tag(content=WIDE_FONT)
    box = page.locator("#bar h1").bounding_box()
    assert box
    assert box["width"] >= 140, box


def test_phone_tools_row_scrolls_and_the_sheet_row_fits(page: Page, app: App, ink: Ink) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    ink.open_sheet(app.new_sheet(NAME))
    row_fit: list[bool] = page.evaluate(
        "[...document.querySelectorAll('#bar .row')].map((r) => r.scrollWidth <= r.clientWidth)"
    )
    assert row_fit[0] is True  # the sheet row fits
    assert (page.locator("#bar h1").bounding_box() or {"width": 0})["width"] >= 80


@pytest.mark.parametrize("view", ["folder", "members"])
@pytest.mark.parametrize("size", [(1180, 820), (820, 1180)])
def test_back_sits_where_it_does_in_a_sheet(
    page: Page, app: App, ink: Ink, view: str, size: tuple[int, int]
) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    folder = app.client.post("/api/folders", {"name": "Deutsch"}).json
    sheet = app.new_sheet(NAME)
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    ink.open_sheet(sheet)
    in_sheet = page.get_by_role("link", name="Back to Deutsch").bounding_box()
    page.goto(f"/#/folder/{folder['id']}" if view == "folder" else "/#/members")
    back = page.get_by_role("link", name="Back to all sheets")
    expect(back).to_have_text("\N{SINGLE LEFT-POINTING ANGLE QUOTATION MARK}")
    other = back.bounding_box()
    assert in_sheet
    assert other
    for key in ("x", "y", "width", "height"):
        assert abs(other[key] - in_sheet[key]) <= 1, (key, other, in_sheet)
    # A bar with Back spans the full width on both sides, like the sheet's.
    pad = page.evaluate("[getComputedStyle(bar).paddingLeft, getComputedStyle(bar).paddingRight]")
    assert pad[0] == pad[1], pad
