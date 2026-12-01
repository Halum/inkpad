"""Spacing regressions at iPad portrait: gaps, button sizes and overflow on every main screen.

A pixel golden would differ per OS and font, so these tests take a real screenshot of each screen
(proving it renders) and measure the layout from the DOM instead: the same facts a person sees.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink

# Smallest horizontal gap between neighbouring controls on one row, per selector.
GAPS_JS = """
(sel) => {
  const items = [...document.querySelectorAll(sel)].filter((e) => e.offsetParent);
  const boxes = items.map((e) => e.getBoundingClientRect());
  let min = Infinity;
  for (let i = 0; i < boxes.length; i++) {
    for (let j = 0; j < boxes.length; j++) {
      const a = boxes[i], b = boxes[j];
      const sameRow = Math.abs(a.top + a.height / 2 - (b.top + b.height / 2)) < 4;
      if (i !== j && sameRow && b.left >= a.right - 0.5) min = Math.min(min, b.left - a.right);
    }
  }
  return { count: items.length, min };
}
"""

BUTTON_HEIGHTS_JS = """
(sel) => [...document.querySelectorAll(sel)].filter((e) => e.offsetParent)
  .map((e) => Math.round(e.getBoundingClientRect().height))
"""

OVERFLOW_JS = """
() => [...document.querySelectorAll('#screen *, dialog *')]
  .filter((e) => e.offsetParent && e.closest('.page') === null)
  .filter((e) => {
    const p = e.parentElement.getBoundingClientRect();
    const r = e.getBoundingClientRect();
    return r.right > p.right + 1 || r.left < p.left - 1;
  })
  .map((e) => e.tagName + '.' + e.className)
"""


VIEWPORT_W = 820  # the e2e page fixture's width
EDGE = 16  # a dialog keeps at least this much from the screen edge


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    """Sajjad always runs with an agent key, so every screen shows its Ask Claude controls."""
    return start(agent_key="an agent key for the visual tests")


def gaps(page: Page, selector: str) -> dict[str, Any]:
    return dict(page.evaluate(GAPS_JS, selector))


def snap(page: Page, tmp_path: Path, name: str) -> None:
    """Smoke check only: the screen renders to a picture. The layout asserts do the guarding."""
    shot = tmp_path / f"{name}.png"
    page.screenshot(path=str(shot))
    assert shot.stat().st_size > 2000


def open_list(page: Page) -> None:
    page.goto("/")
    page.wait_for_selector(".sheet")


def seed(app: App) -> dict[str, Any]:
    folder = app.client.post("/api/folders", {"name": "German A1"}).json
    app.new_sheet("2026-11-30")
    inside = app.new_sheet("Artikel und Plural")
    moved = app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": folder["id"]})
    assert moved.status == 200
    return dict(folder)


def test_list_buttons_have_room(page: Page, app: App, tmp_path: Path) -> None:
    seed(app)
    open_list(page)
    snap(page, tmp_path, "list")
    bar = gaps(page, "#bar button")
    assert bar["count"] == 2
    assert bar["min"] >= 8, bar
    rows = gaps(page, ".sheet .actions button")
    assert rows["count"] >= 4
    assert rows["min"] >= 8, rows
    assert page.evaluate(OVERFLOW_JS) == []


def test_buttons_share_one_height(page: Page, app: App) -> None:
    seed(app)
    open_list(page)
    heights = page.evaluate(BUTTON_HEIGHTS_JS, "#bar button, .sheet .actions button")
    assert set(heights) == {44}, heights


def test_primary_and_secondary_look_different(page: Page, app: App) -> None:
    app.new_sheet()
    open_list(page)
    colors = page.evaluate(
        """(names) => names.map((t) => {
          const b = [...document.querySelectorAll('#bar button')].find((x) => x.textContent === t);
          return getComputedStyle(b).backgroundColor;
        })""",
        ["New sheet", "New folder"],
    )
    assert colors[0] != colors[1], colors


def test_folder_view_has_room(page: Page, app: App, tmp_path: Path) -> None:
    folder = seed(app)
    page.goto(f"/#/folder/{folder['id']}")
    page.wait_for_selector(".sheet")
    snap(page, tmp_path, "folder")
    bar = gaps(page, "#bar button, #bar a")
    assert bar["min"] >= 8, bar
    assert page.evaluate(OVERFLOW_JS) == []


def test_sheet_view_has_room(page: Page, app: App, ink: Ink, tmp_path: Path) -> None:
    sheet = app.new_sheet("2026-11-30")
    ink.open_sheet(sheet)
    snap(page, tmp_path, "sheet")
    bar = gaps(page, "#bar button, #bar a")
    assert bar["count"] >= 12
    assert bar["min"] >= 8, bar
    footer = gaps(page, ".caption button")
    assert footer["count"] >= 2
    assert footer["min"] >= 8, footer


def test_move_dialog_has_room(page: Page, app: App, tmp_path: Path) -> None:
    seed(app)
    open_list(page)
    page.get_by_role("button", name="Move 2026-11-30 to a folder").click()
    page.wait_for_selector("dialog[open]")
    snap(page, tmp_path, "dialog")
    actions = gaps(page, "dialog .actions button")
    assert actions["count"] == 2
    assert actions["min"] >= 8, actions
    box = page.locator("dialog").bounding_box()
    assert box
    assert box["x"] >= EDGE
    assert box["x"] + box["width"] <= VIEWPORT_W - EDGE
    assert page.evaluate(OVERFLOW_JS) == []


@pytest.mark.parametrize("width", [390, 1180])
def test_list_rows_do_not_overflow_other_widths(page: Page, app: App, width: int) -> None:
    seed(app)
    app.new_sheet("A very long sheet name that keeps going and going until it has to wrap")
    page.set_viewport_size({"width": width, "height": 900})
    open_list(page)
    assert page.evaluate(OVERFLOW_JS) == []
    assert gaps(page, ".sheet .actions button")["min"] >= 8
