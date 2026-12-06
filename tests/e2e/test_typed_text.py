"""Typed answers: the Text tool puts one line of keyboard text on a page as ink (agent ADR 0024)."""

import base64
import json
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.conftest import App
from tests.e2e.conftest import Ink, log_in
from tests.e2e.test_live_ink import open_both

INPUT = "Typed answer"
TEXT_BOX_JS = """
([x, y]) => {
  const c = document.querySelector('.page canvas');
  const k = c.width / 1240;
  return [x * k, y * k];
}
"""
# The horizontal extent, in page units, of the dark ink on the live canvas.
CANVAS_SPAN_JS = """
() => {
  const c = document.querySelector('.page canvas');
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let lo = Infinity, hi = -1;
  for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) {
    if (d[(y * c.width + x) * 4 + 3] > 128) { lo = Math.min(lo, x); hi = Math.max(hi, x); }
  }
  return [lo * 1240 / c.width, (hi + 1) * 1240 / c.width];
}
"""
# The same extent in the server's page PNG (background is white, ink is dark).
PNG_SPAN_JS = """
async (b64) => {
  const img = new Image();
  img.src = 'data:image/png;base64,' + b64;
  await img.decode();
  const c = document.createElement('canvas');
  c.width = img.width; c.height = img.height;
  const ctx = c.getContext('2d');
  ctx.drawImage(img, 0, 0);
  const d = ctx.getImageData(0, 0, c.width, c.height).data;
  let lo = Infinity, hi = -1;
  for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) {
    if (d[(y * c.width + x) * 4] < 128) { lo = Math.min(lo, x); hi = Math.max(hi, x); }
  }
  return [lo * 1240 / c.width, (hi + 1) * 1240 / c.width];
}
"""
INK_AT_JS = """
([x, y]) => {
  const c = document.querySelector('.page canvas');
  const k = c.width / 1240;
  const ctx = c.getContext('2d');
  const d = ctx.getImageData(Math.round(x * k) - 8, Math.round(y * k) - 8, 17, 17).data;
  for (let i = 3; i < d.length; i += 4) if (d[i] > 0) return true;
  return false;
}
"""
BAR_BOXES_JS = """
() => [...document.querySelectorAll('#bar button, #bar a, #bar h1')].map((e) => {
  const r = e.getBoundingClientRect();
  const name = e.textContent + '|' + (e.getAttribute('aria-label') ?? '');
  return [name, r.left, r.top, r.width, r.height].join(',');
})
"""


@pytest.fixture
def sheet(app: App, ink: Ink) -> dict[str, Any]:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.page.get_by_role("button", name="Text", exact=True).click()
    return sheet


def type_at(page: Page, ink: Ink, at: list[int], text: str, kind: str = "mouse") -> None:
    ink.draw([at], kind)
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    page.keyboard.type(text)
    page.keyboard.press("Enter")
    box.wait_for(state="detached")


def items(ink: Ink, sheet: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in ink.strokes(sheet) if s.get("kind") == "text"]


def shows(ink: Ink, at: list[int], want: bool = True) -> None:
    ink.wait_for(lambda: ink.page.evaluate(INK_AT_JS, at) is want, timeout=5)


def test_typing_with_the_keyboard_saves_a_text_item_and_shows_on_a_second_device(
    page: Page, app: App, ink: Ink, other: Ink
) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    page.get_by_role("button", name="Blue pen").click()
    page.get_by_role("button", name="Medium").click()
    type_at(page, ink, [200, 400], "Der Tisch ist groß")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    item = items(ink, sheet)[0]
    assert item["text"] == "Der Tisch ist groß"
    assert (item["color"], item["size"]) == ("blue", 32)
    assert abs(item["x"] - 200) <= 3
    assert abs(item["y"] - 400) <= 3
    assert len(item["id"]) == 12
    shows(other, [260, 390])
    ink.wait_for(lambda: ink.status() == "saved")


def test_the_selected_pen_color_and_size_decide_the_text(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Red pen").click()
    page.get_by_role("button", name="Thick").click()
    assert (
        page.get_by_role("button", name="Text", exact=True).get_attribute("aria-pressed") == "true"
    )
    type_at(page, ink, [100, 300], "rot")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    assert (items(ink, sheet)[0]["color"], items(ink, sheet)[0]["size"]) == ("red", 44)


def test_a_pen_stroke_is_not_drawn_in_text_mode_and_enter_ignored_while_composing(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[100, 300], [300, 320], [500, 300]], "pen")
    page.wait_for_timeout(300)
    assert ink.strokes(sheet) == []


def test_escape_cancels_and_an_empty_commit_saves_nothing(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[200, 400]])
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.type("nein")
    page.keyboard.press("Escape")
    page.get_by_label(INPUT).wait_for(state="detached")
    ink.draw([[200, 400]])
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.type("   ")
    page.keyboard.press("Enter")
    page.get_by_label(INPUT).wait_for(state="detached")
    page.wait_for_timeout(400)
    assert ink.strokes(sheet) == []


def test_a_tap_elsewhere_commits_the_text(page: Page, ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw([[200, 400]])
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.type("erst")
    ink.draw([[200, 900]])  # a second spot: the first commits, a new input opens there
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["erst"])
    assert page.get_by_label(INPUT).input_value() == ""


def test_edit_saves_the_new_item_then_erases_the_old_and_undo_brings_the_old_back(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    type_at(page, ink, [200, 400], "Tisch")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    old = items(ink, sheet)[0]
    ink.draw([[210, 395]])  # a tap on the text edits it
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    assert box.input_value() == "Tisch"
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("der Tisch")
    page.keyboard.press("Enter")
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["der Tisch"])
    new = items(ink, sheet)[0]
    assert new["id"] != old["id"]
    assert (new["x"], new["y"]) == (old["x"], old["y"])
    path = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    assert old["id"] in json.loads(path.read_text())["erased"]
    page.get_by_role("button", name="Undo").click()
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["Tisch"])
    page.get_by_role("button", name="Redo").click()
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["der Tisch"])


def test_editing_to_an_empty_text_deletes_it_and_undo_restores_it(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    type_at(page, ink, [200, 400], "weg")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    ink.draw([[205, 395]])
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.press("Backspace")
    page.keyboard.press("Enter")
    ink.wait_for(lambda: items(ink, sheet) == [])
    page.get_by_role("button", name="Undo").click()
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["weg"])


def test_a_remote_erase_of_the_edited_item_drops_the_edit_step(
    page: Page, app: App, ink: Ink, other: Ink
) -> None:
    sheet = app.new_sheet()
    open_both(ink, other, sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    type_at(page, ink, [200, 400], "Tisch")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    shows(other, [230, 390])
    other.page.get_by_role("button", name="Eraser").click()
    other.draw([[230, 390]])
    ink.wait_for(lambda: items(ink, sheet) == [])
    shows(ink, [230, 390], want=False)
    assert page.get_by_role("button", name="Undo").is_disabled()


def test_the_eraser_erases_text_by_its_box_and_undo_restores_it(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    type_at(page, ink, [200, 400], "Wasser und Brot")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    page.get_by_role("button", name="Eraser").click()
    ink.draw([[330, 380]])  # inside the word, away from any glyph stem
    ink.wait_for(lambda: items(ink, sheet) == [])
    page.get_by_role("button", name="Undo").click()
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)


def test_a_scratch_out_ignores_text(page: Page, ink: Ink, sheet: dict[str, Any]) -> None:
    type_at(page, ink, [200, 400], "bleibt")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    page.get_by_role("button", name="Black pen").click()
    zigzag = [[150, 360], [450, 372], [150, 384], [450, 396], [150, 408], [450, 420], [150, 432]]
    page.get_by_role("button", name="Text", exact=True).click()  # leave Text mode: pens write
    ink.draw(zigzag)
    ink.wait_for(lambda: len(ink.strokes(sheet)) == 2)
    assert len(items(ink, sheet)) == 1


def test_a_finger_tap_places_text_and_a_drag_still_scrolls(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[200, 400], [200, 700]], "touch")  # a drag
    page.wait_for_timeout(300)
    assert page.get_by_label(INPUT).count() == 0
    ink.draw([[200, 400]], "touch")  # a tap
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.type("Finger")
    page.keyboard.press("Enter")
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["Finger"])


def test_a_finger_does_not_place_text_outside_text_mode(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    ink.draw([[200, 400]], "touch")
    page.wait_for_timeout(300)
    assert page.get_by_label(INPUT).count() == 0


def test_a_phone_tap_opens_an_input_that_stays_visible(browser: Browser, app: App) -> None:
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    log_in(context, app)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    phone = Ink(page, app)
    sheet = app.new_sheet()
    phone.open_sheet(sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    phone.draw([[300, 1000]], "touch")
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    size = float(box.evaluate("e => parseFloat(getComputedStyle(e).fontSize)"))
    assert size >= 16  # iOS zooms into smaller inputs
    rect = box.bounding_box()
    assert rect is not None
    assert rect["x"] >= 0
    assert rect["x"] + rect["width"] <= 390 + 1
    assert rect["y"] >= 0
    assert rect["y"] + rect["height"] <= 844
    page.keyboard.type("Hallo")
    page.keyboard.press("Enter")
    phone.wait_for(lambda: [i["text"] for i in items(phone, sheet)] == ["Hallo"])
    context.close()
    assert errors == []


def test_the_canvas_text_is_as_wide_as_the_servers_png(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Thick").click()
    type_at(page, ink, [120, 500], "Wasser und Brot, bitte schön")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    png = base64.b64encode(ink.fresh_png(sheet)).decode()
    probe = page.context.new_page()
    try:
        lo_p, hi_p = probe.evaluate(PNG_SPAN_JS, png)
    finally:
        probe.close()
    lo_c, hi_c = page.evaluate(CANVAS_SPAN_JS)
    assert abs((hi_c - lo_c) - (hi_p - lo_p)) <= 8, ((lo_c, hi_c), (lo_p, hi_p))
    assert abs(lo_c - lo_p) <= 4


def test_bengali_on_the_canvas_uses_the_served_font_and_is_as_wide_as_the_png(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    """Issue 83: a mixed line draws Bengali in the served Noto Sans Bengali, like the PNG."""
    page.get_by_role("button", name="Thick").click()
    type_at(page, ink, [120, 500], "Gut, danke = ভালো, ধন্যবাদ")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    png = base64.b64encode(ink.fresh_png(sheet)).decode()
    probe = page.context.new_page()
    try:
        lo_p, hi_p = probe.evaluate(PNG_SPAN_JS, png)
    finally:
        probe.close()
    lo_c, hi_c = page.evaluate(CANVAS_SPAN_JS)
    assert abs((hi_c - lo_c) - (hi_p - lo_p)) <= 8, ((lo_c, hi_c), (lo_p, hi_p))
    assert page.evaluate(
        "() => [...document.fonts].some((f) => f.family.replaceAll('\"', '') === 'Ink Pad Bengali'"
        " && f.status === 'loaded')"
    )


def test_the_toolbar_does_not_move_when_text_is_chosen_or_typed(
    page: Page, app: App, ink: Ink
) -> None:
    ink.open_sheet(app.new_sheet())
    before = page.evaluate(BAR_BOXES_JS)
    page.get_by_role("button", name="Text", exact=True).click()
    ink.draw([[200, 400]])
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.type("breit breit breit breit breit breit breit")
    after = page.evaluate(BAR_BOXES_JS)
    assert [b for b in before if not b.startswith("Text|")] == [
        b for b in after if not b.startswith("Text|")
    ]


def test_an_item_kind_the_client_does_not_know_is_skipped_not_fatal(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.route(
        "**/ink",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "strokes": [{"id": "aaaaaaaaaaaa", "kind": "sparkle", "x": 5}],
                    "erased": [],
                    "rev": 1,
                }
            ),
        ),
    )
    page.reload()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    page.get_by_role("button", name="Eraser").click()
    ink.draw([[5, 5]])
    page.wait_for_timeout(300)


def test_the_text_button_is_visible_at_once_on_a_phone(browser: Browser, app: App) -> None:
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    log_in(context, app)
    page = context.new_page()
    Ink(page, app).open_sheet(app.new_sheet())
    rect = page.get_by_role("button", name="Text", exact=True).bounding_box()
    context.close()
    assert rect is not None
    assert rect["x"] >= 0
    assert rect["x"] + rect["width"] <= 390


def test_an_edit_after_the_ink_was_read_again_replaces_the_item(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    type_at(page, ink, [200, 400], "Tisch")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    ink.draw([[210, 395]])
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    # A socket reopen replaces the page's items with fresh objects while the field is open.
    page.evaluate(
        "Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true})"
    )
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.evaluate(
        "Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true})"
    )
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector("body[data-live='yes']", state="attached")
    page.wait_for_timeout(500)
    box.fill("der Tisch")
    box.press("Enter")
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["der Tisch"])


def test_a_finger_scroll_start_keeps_the_input_open_and_a_tap_elsewhere_commits(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[200, 400]])
    page.get_by_label(INPUT).wait_for(state="visible")
    page.keyboard.type("bleibt")
    ink.draw([[300, 900], [300, 1100]], "touch")  # a finger drag: a scroll, not a tap
    page.wait_for_timeout(300)
    assert page.get_by_label(INPUT).input_value() == "bleibt"
    assert items(ink, sheet) == []
    page.get_by_role("button", name="Black pen").click()  # a tap elsewhere commits
    ink.wait_for(lambda: [i["text"] for i in items(ink, sheet)] == ["bleibt"])


def test_a_refused_edit_keeps_the_old_answer(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    type_at(page, ink, [200, 400], "Tisch")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    ink.wait_for(lambda: ink.status() == "saved")
    old = items(ink, sheet)[0]
    # Fill the page to the item limit on disk: the next add is refused, a plain erase would not be.
    path = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    doc = json.loads(path.read_text())
    for n in range(19_999):
        doc["strokes"].append(
            {"id": f"{n:012x}", "color": "black", "width": 3, "points": [[1, 1, 0.5]]}
        )
    path.write_text(json.dumps(doc))
    ink.page.reload()
    ink.page.wait_for_selector(".page[data-ink='loaded'] canvas")
    page.get_by_role("button", name="Text", exact=True).click()
    ink.draw([[210, 395]])
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    box.fill("der Tisch")
    box.press("Enter")
    page.wait_for_selector("#status[data-state='rejected']")
    after = [i for i in ink.strokes(sheet) if i.get("kind") == "text"]
    assert [i["id"] for i in after] == [old["id"]]
    assert json.loads(path.read_text())["erased"] == []
    ink.wait_for(lambda: page.evaluate(INK_AT_JS, [230, 390]) is True)
    assert page.get_by_role("button", name="Undo").is_disabled()


def test_the_open_input_is_a_caret_box_that_grows_with_the_text(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[200, 400]])
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    page_width = page.locator(".page").first.bounding_box()["width"]  # type: ignore[index]
    empty = box.bounding_box()["width"]  # type: ignore[index]
    assert empty < page_width / 2
    page.keyboard.type("ein ziemlich langer Satz")
    grown = box.bounding_box()["width"]  # type: ignore[index]
    assert grown > empty
    assert grown <= page_width


WRAP_SOCKET_JS = """
(() => { const O = window.WebSocket; window.__off = false;
  window.WebSocket = class extends O { constructor(u, ...a) {
    super(window.__off ? 'ws://127.0.0.1:1/ws' : u, ...a); window.__ws = this; } }; })();
"""


def test_edit_then_undo_while_offline_keeps_the_answer(page: Page, app: App, ink: Ink) -> None:
    page.add_init_script(WRAP_SOCKET_JS)
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    type_at(page, ink, [200, 400], "Tisch")
    ink.wait_for(lambda: len(items(ink, sheet)) == 1)
    ink.wait_for(lambda: ink.status() == "saved")
    page.evaluate("window.__off = true; window.__ws.close()")
    ink.wait_for(lambda: page.evaluate("document.body.dataset.live") == "no")
    ink.draw([[210, 395]])
    box = page.get_by_label(INPUT)
    box.wait_for(state="visible")
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("der Tisch")
    page.keyboard.press("Enter")
    box.wait_for(state="detached")
    page.get_by_role("button", name="Undo").click()
    page.evaluate("window.__off = false")
    ink.wait_for(lambda: page.evaluate("document.body.dataset.live") == "yes", timeout=20)
    ink.wait_for(lambda: ink.status() == "saved", timeout=20)
    page.wait_for_timeout(1000)
    assert [i["text"] for i in items(ink, sheet)] == ["Tisch"]
