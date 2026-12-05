"""Native iPad shell bridge (issue 69, agent ADR 0030).

window.inkpadNative.pen feeds the Pencil stroke code. The browser stands in for the WKWebView
shell: a stub message handler is the only thing the real app adds.
"""

import json
import shutil
from typing import Any

import pytest
from playwright.sync_api import Page

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import Ink

HANDLER = """
window.__posted = [];
window.webkit = { messageHandlers: { inkpad: { postMessage: (m) => window.__posted.push(m) } } };
"""
RECT_JS = """
() => {
  const r = document.querySelector('.page').getBoundingClientRect();
  return [r.left, r.top, r.width, r.height];
}
"""
PEN = "window.inkpadNative.pen"


@pytest.fixture
def sheet(app: App) -> dict[str, Any]:
    return app.new_sheet()


def native_sheet(page: Page, ink: Ink, sheet: dict[str, Any]) -> list[float]:
    page.add_init_script(HANDLER)
    ink.open_sheet(sheet)
    page.locator(".page").first.scroll_into_view_if_needed()
    return [float(v) for v in page.evaluate(RECT_JS)]


def test_without_the_message_handler_the_native_path_is_off(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.open_sheet(sheet)
    assert page.evaluate("typeof window.inkpadNative") == "undefined"


def test_a_native_down_moves_and_up_commit_one_stroke_with_those_points(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    left, top, width, height = native_sheet(page, ink, sheet)
    pts = [[left + 100, top + 200, 0.5], [left + 200, top + 220, 0.6], [left + 300, top + 200, 0.4]]
    page.evaluate(f"({PEN})('down', {[pts[0]]})")
    page.evaluate(f"({PEN})('move', {pts[1:]})")
    page.evaluate(f"({PEN})('up', [])")
    ink.wait_strokes(sheet, 1)
    stroke = ink.strokes(sheet)[0]
    got = [[round(x, 1), round(y, 1)] for x, y, _ in stroke["points"]]
    want = [
        [round((x - left) * 1240 / width, 1), round((y - top) * 1754 / height, 1)]
        for x, y, _ in pts
    ]
    assert got == want
    assert [p[2] for p in stroke["points"]] == [0.5, 0.6, 0.4]
    ink.wait_for(lambda: ink.status() == "saved")


def test_a_pointer_stroke_still_works_with_the_handler_present(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    native_sheet(page, ink, sheet)
    ink.draw([[100, 300], [300, 320], [500, 300]], "pen")
    ink.wait_strokes(sheet, 1)


def test_a_native_tap_in_text_mode_opens_the_typed_answer(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    left, top, _, _ = native_sheet(page, ink, sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    page.evaluate(f"({PEN})('down', {[[left + 150, top + 250, 0.3]]})")
    page.evaluate(f"({PEN})('up', [])")
    page.get_by_label("Typed answer").wait_for()
    assert ink.strokes(sheet) == []


def test_the_page_sends_the_native_side_the_page_rectangles(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    left, top, width, height = native_sheet(page, ink, sheet)
    want = [round(left), round(top), round(width), round(height)]

    def last() -> list[int]:
        msgs = [
            m for m in page.evaluate("window.__posted") if m.get("type") == "pages" and m["rects"]
        ]
        return [round(msgs[-1]["rects"][0][k]) for k in ("x", "y", "w", "h")] if msgs else []

    ink.wait_for(lambda: last() == want)
    page.mouse.wheel(0, 200)  # scrolling reports again
    ink.wait_for(
        lambda: any(
            round(m["rects"][0]["y"]) != round(top)
            for m in page.evaluate("window.__posted")
            if m.get("type") == "pages" and m["rects"]
        )
    )


def test_native_log_lines_reach_the_debug_log(page: Page, ink: Ink, sheet: dict[str, Any]) -> None:
    native_sheet(page, ink, sheet)
    page.get_by_role("button", name="Debug").click()
    page.evaluate("window.inkpadNative.log('native pencil began')")
    page.get_by_text("native pencil began").wait_for()


def _contains(r: dict[str, float], x: float, y: float) -> bool:
    return bool(r["x"] <= x < r["x"] + r["w"] and r["y"] <= y < r["y"] + r["h"])


def _pages_msg(page: Page) -> dict[str, Any]:
    msgs = [m for m in page.evaluate("window.__posted") if m.get("type") == "pages"]
    return dict(msgs[-1]) if msgs else {"rects": [], "holes": []}


def _claimed(page: Page, x: float, y: float) -> bool:
    """What the native recognizer decides from the last report: in a page and in no control."""
    msg = _pages_msg(page)
    in_page = any(_contains(r, x, y) for r in msg["rects"])
    return in_page and not any(_contains(h, x, y) for h in msg.get("holes", []))


def _in_page(page: Page, x: float, y: float) -> bool:
    return any(_contains(r, x, y) for r in _pages_msg(page)["rects"])


def _audio_sheet(app: App) -> dict[str, Any]:
    sheet = app.new_sheet()
    folder = app.data / "sheets" / sheet["id"]
    shutil.copy(FIXTURES / "tone.mp3", folder / "audio-a00000000001.mp3")
    row = {"id": "a00000000001", "page": sheet["pages"][0]["id"], "x": 300, "y": 400}
    (folder / ".tmp-audio.json").write_text(json.dumps({"items": [row]}))
    (folder / ".tmp-audio.json").replace(folder / "audio.json")
    return sheet


def _show(page: Page, selector: str) -> None:
    if selector in ("#agent-reply", "#agent-note"):
        page.evaluate(
            "(s) => document.querySelector(s).classList.remove('hidden')",
            selector,
        )
    elif selector == "#debug":
        page.get_by_role("button", name="Debug").click()
    elif selector == "#debug-bar":
        page.get_by_role("button", name="Debug").click()
        page.get_by_role("button", name="Hide").click()


@pytest.mark.parametrize(
    "selector", ["#bar", ".audio-bar", "#debug", "#debug-bar", "#agent-reply", "#agent-note"]
)
def test_a_native_pencil_touch_on_a_control_over_a_page_is_left_to_webkit(
    page: Page, ink: Ink, app: App, selector: str
) -> None:
    sheet = _audio_sheet(app) if selector == ".audio-bar" else app.new_sheet()
    page.set_viewport_size(
        {"width": 820, "height": 800}
    )  # fixed panels at the bottom lie over a page
    page.add_init_script(HANDLER)
    ink.open_sheet(sheet)
    page.evaluate("window.scrollTo(0, 100)")  # the toolbar lies over a page too
    _show(page, selector)
    box = page.locator(selector).first.bounding_box()
    assert box is not None
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    ink.wait_for(lambda: _in_page(page, x, y))  # a page lies under the control
    ink.wait_for(lambda: not _claimed(page, x, y))  # and the report keeps native off it
    # The page's own backstop: even a touch that reaches pen() draws nothing there.
    page.evaluate(f"({PEN})('down', {[[x, y, 0.5]]})")
    page.evaluate(f"({PEN})('up', [])")
    page.wait_for_timeout(300)
    assert ink.strokes(sheet) == []


def test_while_a_dialog_is_open_no_page_is_claimed(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    left, top, _, _ = native_sheet(page, ink, sheet)
    ink.wait_for(lambda: _claimed(page, left + 100, top + 100))
    page.evaluate("document.body.append(document.createElement('dialog'))")
    page.evaluate("document.querySelector('dialog').showModal()")
    ink.wait_for(lambda: not _claimed(page, left + 100, top + 100))
    page.evaluate(f"({PEN})('down', {[[left + 100, top + 100, 0.5]]})")
    page.evaluate(f"({PEN})('up', [])")
    page.wait_for_timeout(300)
    assert ink.strokes(sheet) == []
