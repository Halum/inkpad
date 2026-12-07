"""Debug mode: the toolbar button, the input log panel and saving the log to the server."""

import json

from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink

BOXES_JS = """
() => [...document.querySelectorAll('#bar button, #bar a, #bar #status')]
  .filter((e) => e.offsetParent)
  .map((e) => {
    const r = e.getBoundingClientRect();
    return [e.id || e.getAttribute('aria-label'), r.left, r.top, r.width, r.height];
  })
"""


def test_debug_log_records_a_stroke_and_saves_to_the_server(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    button = page.get_by_role("button", name="Debug", exact=True)
    assert button.get_attribute("aria-pressed") == "false"
    assert page.locator("#debug").count() == 0 or not page.locator("#debug").is_visible()
    before = page.evaluate(BOXES_JS)
    box = button.bounding_box()
    assert box is not None
    assert (round(box["width"]), round(box["height"])) == (44, 44)

    button.click()
    assert button.get_attribute("aria-pressed") == "true"
    panel = page.locator("#debug")
    assert panel.is_visible()
    assert page.evaluate("localStorage.getItem('inkpad.debug')") == "1"
    events = page.evaluate("getComputedStyle(document.querySelector('#debug pre')).pointerEvents")
    assert events == "none"
    assert page.evaluate(BOXES_JS) == before  # the toolbar does not move

    ink.draw([[100, 300], [300, 320], [500, 340]], kind="mouse")
    text = panel.locator("pre")
    page.wait_for_function("document.querySelector('#debug pre').textContent.includes('committed')")
    shown = text.text_content() or ""
    for word in ("pointerdown", "pointerup", "stroke start", "committed"):
        assert word in shown, shown
    assert "moves=2" in shown, shown

    panel.get_by_role("button", name="Save").click()
    page.wait_for_function("document.querySelector('#debug').textContent.includes('Saved ')")
    files = list((app.root / "debug").glob("*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text("utf-8"))
    assert any("pointerdown" in e["msg"] for e in saved["log"])
    assert any("committed" in e["msg"] for e in saved["log"])
    assert saved["viewport"] == {"w": 820, "h": 1180}
    assert isinstance(saved["ua"], str)
    assert saved["ua"]
    assert files[0].name in (panel.text_content() or "")

    panel.get_by_role("button", name="Clear").click()
    assert "committed" not in (text.text_content() or "")

    button.click()  # off again: panel gone, setting forgotten
    assert not panel.is_visible()
    assert page.evaluate("localStorage.getItem('inkpad.debug')") is None
    assert page.evaluate(BOXES_JS) == before


def test_debug_mode_stays_on_after_a_reload(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()
    page.reload()
    page.wait_for_selector(".page canvas")
    assert page.locator("#debug").is_visible()
    button = page.get_by_role("button", name="Debug", exact=True)
    assert button.get_attribute("aria-pressed") == "true"
