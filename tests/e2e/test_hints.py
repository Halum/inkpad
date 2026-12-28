"""Hints on a page (#201, spec #200): a finger tap or a mouse click opens the hidden text of a word,
the Pencil writes over it."""

import json
from collections.abc import Sequence
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.conftest import App
from tests.e2e.conftest import AXE, Ink
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS

WORD = [200, 400, 200, 30]
LOW = [200, 700, 200, 30]
FAR = [800, 1200]  # nowhere near a hint

# Real pointer and touch events in the order a browser sends them, built by hand: WebKit and
# Chromium differ on the Touch constructor. Steps: [type, id, kind, x, y] in page units,
# ["wait", ms] or ["touches", n] for a touchstart with n fingers on the screen.
STEPS_JS = """
async (steps) => {
  const el = document.querySelector('.page canvas') ?? document.querySelector('.page');
  for (const [type, id, kind, x, y] of steps) {
    if (type === 'wait') { await new Promise((r) => setTimeout(r, id)); continue; }
    if (type === 'touches') {
      const e = new Event('touchstart', { bubbles: true, cancelable: true });
      const finger = { touchType: 'direct', target: el, clientX: 0, clientY: 0 };
      const all = Array.from({ length: id }, (_, identifier) => ({ ...finger, identifier }));
      Object.defineProperty(e, 'touches', { value: all });
      Object.defineProperty(e, 'changedTouches', { value: all.slice(-1) });
      el.dispatchEvent(e);
      continue;
    }
    const r = el.getBoundingClientRect();
    el.dispatchEvent(new PointerEvent(type, {
      pointerId: id, pointerType: kind, isPrimary: true, pressure: 0.5, button: 0,
      buttons: type === 'pointerup' || type === 'pointercancel' ? 0 : 1,
      clientX: r.left + (x * r.width) / 1240, clientY: r.top + (y * r.height) / 1754,
      bubbles: true, cancelable: true,
    }));
  }
}
"""


def place(
    app: App, sheet: dict[str, Any], *hints: tuple[list[list[int]], str], spread: bool = False
) -> None:
    """Write hints.json: all hints on the first page, or spread over the pages, one on each."""
    items = [
        {"id": f"{n:012x}", "page": sheet["pages"][n if spread else 0]["id"], "boxes": b, "text": t}
        for n, (b, t) in enumerate(hints)
    ]
    path = app.data / "sheets" / sheet["id"] / "hints.json"
    path.write_text(json.dumps({"items": items}))


@pytest.fixture
def sheet(app: App, ink: Ink) -> dict[str, Any]:
    """An open sheet with one hint on WORD."""
    sheet = app.new_sheet()
    place(app, sheet, ([WORD], "the cup"))
    ink.open_sheet(sheet)
    return sheet


def label(page: Page, text: str = "the cup") -> Locator:
    return page.locator(".hint-text", has_text=text)


def steps(page: Page, *items: Sequence[object]) -> None:
    page.evaluate(STEPS_JS, list(items))


def press(kind: str, *pts: Sequence[float], pid: int = 3) -> list[list[object]]:
    """Down at the first point, moves over the rest, up at the last."""
    rows: list[list[object]] = [["pointerdown", pid, kind, *pts[0]]]
    rows += [["pointermove", pid, kind, *pt] for pt in pts[1:]]
    return [*rows, ["pointerup", pid, kind, *pts[-1]]]


def tap(page: Page, x: float, y: float) -> None:
    """A real finger tap at a spot in page units."""
    page.wait_for_timeout(150)  # no scroll just before, or the tap would only stop it
    box = page.locator(".page").first.bounding_box()
    assert box
    page.touchscreen.tap(box["x"] + x * box["width"] / 1240, box["y"] + y * box["height"] / 1754)


def click_at(page: Page, x: float, y: float) -> tuple[float, float]:
    box = page.locator(".page").first.bounding_box()
    assert box
    return box["x"] + x * box["width"] / 1240, box["y"] + y * box["height"] / 1754


# -- fingers ------------------------------------------------------------------------------------


def test_a_finger_tap_opens_and_closes_a_hint_and_reopening_the_sheet_closes_it(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    expect(label(page)).to_have_count(0)
    tap(page, 300, 415)
    expect(label(page)).to_be_visible()
    tap(page, 300, 415)
    expect(label(page)).to_have_count(0)
    tap(page, 300, 415)
    expect(label(page)).to_be_visible()
    page.goto("/#/")
    page.wait_for_selector("li.sheet")
    ink.open_sheet(sheet)
    expect(page.get_by_role("button", name="Hint 1")).to_have_attribute("aria-expanded", "false")
    expect(label(page)).to_have_count(0)
    assert ink.strokes(sheet) == []


def test_opening_a_hint_closes_the_open_one_and_a_tap_on_a_label_only_closes(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    place(app, sheet, ([WORD], "one"), ([[200, 445, 200, 30]], "two"))
    ink.open_sheet(sheet)
    labels = page.locator(".hint-text")
    tap(page, 300, 415)
    expect(labels).to_have_text(["one"])
    tap(page, 390, 465)
    expect(labels).to_have_text(["two"])
    box, (x, y) = labels.bounding_box(), click_at(page, 210, 425)
    assert box
    assert box["x"] < x < box["x"] + box["width"]  # the label lies over the words of "one"
    assert box["y"] < y < box["y"] + box["height"]
    tap(page, 210, 425)
    expect(labels).to_have_count(0)


def test_opening_a_hint_closes_the_one_open_on_another_page(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json
    place(app, sheet, ([WORD], "one"), ([WORD], "two"), spread=True)
    ink.open_sheet(sheet)
    first, second = (
        page.locator(".page").nth(n).get_by_role("button", name="Hint 1") for n in (0, 1)
    )
    tap(page, 300, 415)
    expect(first).to_have_attribute("aria-expanded", "true")
    second.scroll_into_view_if_needed()
    page.wait_for_timeout(150)  # as in tap()
    box = second.bounding_box()
    assert box
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(page.locator(".hint-text")).to_have_text(["two"])
    expect(second).to_have_attribute("aria-expanded", "true")
    expect(first).to_have_attribute("aria-expanded", "false")
    expect(first).to_have_accessible_description("")
    first.scroll_into_view_if_needed()
    page.mouse.click(*click_at(page, 300, 415))
    expect(page.locator(".hint-text")).to_have_text(["one"])
    expect(second).to_have_attribute("aria-expanded", "false")


def test_a_finger_reaches_a_near_hint_and_the_nearest_and_smallest_win(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    place(
        app,
        sheet,
        ([[100, 800, 600, 40]], "sentence"),
        ([[200, 805, 80, 30]], "word"),
        ([[100, 880, 600, 30]], "below"),
        ([[100, 1200, 300, 30], [60, 1240, 200, 30]], "wrapped"),
    )
    ink.open_sheet(sheet)
    k = 1240 / page.locator(".page").first.evaluate("e => e.getBoundingClientRect().width")
    steps(page, *press("touch", [240, 820]))  # in both: the smaller box
    expect(page.locator(".hint-text")).to_have_text(["word"])
    steps(page, *press("touch", [650, 845]))  # between two lines, nearer to the sentence
    expect(page.locator(".hint-text")).to_have_text(["sentence"])
    steps(page, *press("touch", [650, 870]))
    expect(page.locator(".hint-text")).to_have_text(["below"])
    steps(page, *press("touch", [400 + 23 * k, 1215]))  # past the reach of 22 px
    expect(page.locator(".hint-text")).to_have_count(0)
    steps(page, *press("touch", [260 + 21 * k, 1260]))  # near the second line of a wrapped one
    expect(page.locator(".hint-text")).to_have_text(["wrapped"])


def test_a_slow_press_a_drag_a_cancel_and_a_second_finger_open_nothing(
    page: Page, sheet: dict[str, Any]
) -> None:
    down, up = press("touch", [300, 415])
    steps(page, down, ["wait", 350], up)
    steps(page, *press("touch", [300, 415], [300, 445]))
    steps(page, *press("touch", [300, 415], [300, 445], [300, 415]))  # out and back
    steps(page, down, ["pointercancel", 3, "touch", 300, 415], up)
    steps(page, down, ["touches", 1], ["touches", 2], up)  # another finger lands during it
    second = press("touch", [300, 415], pid=4)
    steps(page, second[0], ["touches", 2], second[1])  # it is the second finger itself
    expect(label(page)).to_have_count(0)
    steps(page, down, ["touches", 1], up)
    expect(label(page)).to_be_visible()


@pytest.mark.parametrize("guard", ["on", "off"])
def test_a_finger_while_the_pen_is_busy_opens_nothing(
    page: Page, app: App, ink: Ink, guard: str
) -> None:
    sheet = app.new_sheet()
    place(app, sheet, ([WORD], "the cup"))
    ink.open_sheet(sheet)
    if guard == "off":
        page.get_by_role("button", name="Debug", exact=True).click()
        page.get_by_role("button", name="Palm guard on").first.click()
    palm = press("touch", [300, 415])
    pen = press("pen", FAR, [840, 1200], pid=5)
    steps(page, *pen[:-1], *palm, pen[-1])  # the pen is down
    steps(page, *palm)  # it has just lifted
    page.wait_for_timeout(650)
    steps(page, palm[0], *pen, palm[1])  # it wrote while the palm lay there
    expect(label(page)).to_have_count(0)
    page.wait_for_timeout(650)
    steps(page, *palm)
    expect(label(page)).to_be_visible()


def test_a_tap_that_stops_a_scroll_opens_nothing(page: Page, sheet: dict[str, Any]) -> None:
    page.evaluate(
        "() => new Promise((r) => {"
        " addEventListener('scroll', r, { once: true }); scrollTo(0, 60); })"
    )
    steps(page, *press("touch", [300, 415]))
    expect(label(page)).to_have_count(0)
    page.wait_for_timeout(150)
    steps(page, *press("touch", [300, 415]))
    expect(label(page)).to_be_visible()


# -- the Pencil ---------------------------------------------------------------------------------


@pytest.mark.parametrize("opened", [False, True])
def test_the_pencil_writes_over_a_hint_and_never_toggles_it(
    page: Page, ink: Ink, sheet: dict[str, Any], opened: bool
) -> None:
    if opened:
        tap(page, 300, 415)
        expect(label(page)).to_be_visible()
    ink.draw([[210, 385], [300, 390], [390, 420]])
    ink.draw([[300, 415]])  # a dot on the word
    ink.wait_strokes(sheet, 2)
    assert len(ink.strokes(sheet)[0]["points"]) == 3
    expect(label(page)).to_have_count(1 if opened else 0)
    page.get_by_role("button", name="Eraser").press("Enter")  # a click would close it (#249)
    ink.draw([[300, 415]])
    ink.wait_strokes(sheet, 1)
    expect(label(page)).to_have_count(1 if opened else 0)


def test_the_ink_is_above_the_label_and_hints_take_no_pointer(
    page: Page, sheet: dict[str, Any]
) -> None:
    tap(page, 300, 415)
    box = label(page).bounding_box()
    assert box
    on_top = "([x, y]) => document.elementsFromPoint(x, y)[0].tagName"
    assert page.evaluate(on_top, [box["x"] + 5, box["y"] + 5]) == "CANVAS"
    order = """() => {
      const [hints, canvas] = ['.hints', '.page canvas'].map((q) => document.querySelector(q));
      const z = [hints, canvas].map((e) => getComputedStyle(e).zIndex);
      return [z, Boolean(hints.compareDocumentPosition(canvas) & Node.DOCUMENT_POSITION_FOLLOWING)];
    }"""
    assert page.evaluate(order) == [["auto", "auto"], True]


# -- the mouse ----------------------------------------------------------------------------------


def test_a_mouse_click_toggles_and_leaves_no_stroke_draw_message_or_undo_step(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    sent: list[str] = []
    page.on("websocket", lambda ws: ws.on("framesent", lambda data: sent.append(str(data))))
    page.reload()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    ink.wait_for(lambda: ink.status() == "saved")
    x, y = click_at(page, 300, 415)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 4, y + 3)
    page.wait_for_timeout(100)  # a frame would have sent the live draw message
    page.mouse.up()
    expect(label(page)).to_be_visible()
    page.mouse.click(x, y)
    expect(label(page)).to_have_count(0)
    page.wait_for_timeout(300)
    assert [m for m in sent if '"draw"' in m or '"add"' in m] == []
    assert ink.strokes(sheet) == []
    expect(page.get_by_role("button", name="Undo")).to_be_disabled()


def test_a_mouse_drag_from_a_hint_draws_the_whole_stroke(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[300, 415], [303, 415], [306, 415], [500, 415], [600, 500]], "mouse")
    ink.wait_strokes(sheet, 1)
    assert [p[:2] for p in ink.strokes(sheet)[0]["points"]] == [
        pytest.approx(at, abs=1)
        for at in ([300, 415], [303, 415], [306, 415], [500, 415], [600, 500])
    ]
    expect(label(page)).to_have_count(0)
    page.get_by_role("button", name="Undo").click()
    ink.wait_strokes(sheet, 0)


def test_a_finger_during_a_mouse_press_on_a_hint_never_loses_the_stroke(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    down, *rest = press("mouse", [300, 415], [500, 415], [600, 500], pid=1)
    steps(page, down, *press("touch", FAR), *rest)
    ink.wait_strokes(sheet, 1)
    assert len(ink.strokes(sheet)[0]["points"]) == 3


def test_a_mouse_beside_a_hint_draws_a_dot_and_the_eraser_only_erases(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([[410, 415]], "mouse")  # within a finger's reach, not in the box
    ink.wait_strokes(sheet, 1)
    ink.draw([[390, 415], [410, 415]], "pen")
    ink.wait_strokes(sheet, 2)
    page.get_by_role("button", name="Eraser").click()
    ink.draw([[398, 415]], "mouse")  # on the word, over both strokes
    ink.wait_strokes(sheet, 0)
    expect(label(page)).to_have_count(0)


# -- Text mode ----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["touch", "mouse"])
def test_in_text_mode_a_tap_on_a_hint_toggles_and_one_beside_it_types(
    page: Page, ink: Ink, sheet: dict[str, Any], kind: str
) -> None:
    page.get_by_role("button", name="Text", exact=True).click()
    field = page.get_by_label("Typed answer")
    steps(page, *press(kind, FAR))
    field.wait_for(state="visible")
    page.keyboard.type("meine Antwort")
    steps(page, *press(kind, [300, 415]))
    expect(label(page)).to_be_visible()
    expect(field).to_have_count(0)  # the open answer was committed
    ink.wait_strokes(sheet, 1)
    steps(page, *press(kind, [410, 415]))  # the answer line right beside the word
    field.wait_for(state="visible")
    page.keyboard.type("Tasse")
    page.keyboard.press("Enter")
    ink.wait_strokes(sheet, 2)
    expect(label(page)).to_have_count(0)


def test_in_text_mode_a_refused_tap_on_a_hint_types_nothing_and_the_pencil_types(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Text", exact=True).click()
    field = page.get_by_label("Typed answer")
    down, up = press("touch", [300, 415])
    steps(page, down, ["touches", 2], up)
    expect(field).to_have_count(0)
    expect(label(page)).to_have_count(0)
    steps(page, *press("pen", [300, 415]))
    field.wait_for(state="visible")
    expect(label(page)).to_have_count(0)


def test_in_text_mode_a_typed_answer_on_a_hint_is_edited_and_a_label_over_it_closes_first(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    place(app, sheet, ([WORD], "the cup"), ([[200, 445, 200, 30]], "lower"))
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Text", exact=True).click()
    field = page.get_by_label("Typed answer")
    steps(page, *press("pen", [210, 425]))
    field.wait_for(state="visible")
    page.keyboard.type("Tasse")
    page.keyboard.press("Enter")
    ink.wait_strokes(sheet, 1)
    steps(page, *press("mouse", [230, 415]))
    expect(field).to_have_value("Tasse")
    page.keyboard.press("Escape")
    steps(page, *press("mouse", [390, 465]))  # opens the lower hint, its label over the answer
    expect(label(page, "lower")).to_be_visible()
    steps(page, *press("mouse", [230, 425]))
    expect(label(page, "lower")).to_have_count(0)
    expect(field).to_have_count(0)


# -- display ------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [820, 390])
def test_labels_stay_inside_the_page_at_every_edge(
    page: Page, app: App, ink: Ink, width: int
) -> None:
    long = "a long explanation of this word, " * 8
    sheet = app.new_sheet()
    corners = [[0, 0], [1140, 0], [0, 1724], [1140, 1724], [560, 860]]
    place(
        app,
        sheet,
        *[([[x, y, 100, 30]], long.strip()) for x, y in corners],
        ([[500, 0, 100, 900], [500, 900, 100, 854]], long.strip()),  # no room above or below
    )
    page.set_viewport_size({"width": width, "height": 1180})
    ink.open_sheet(sheet)
    inside = """() => {
      const p = document.querySelector('.page').getBoundingClientRect();
      return [...document.querySelectorAll('.hint-text')].map((l) => {
        const r = l.getBoundingClientRect();
        return [r.left >= p.left - 0.5 && r.right <= p.right + 0.5 && r.top >= p.top - 0.5
          && r.bottom <= p.bottom + 0.5, r.width <= p.width * 0.6 + 1,
          parseFloat(getComputedStyle(l).fontSize) >= 13];
      });
    }"""
    for n in range(6):
        page.set_viewport_size({"width": width, "height": 1180})
        page.get_by_role("button", name=f"Hint {n + 1}", exact=True).press("Enter")
        page.set_viewport_size({"width": width - 40, "height": 1180})  # it follows a resize
        page.wait_for_timeout(200)
        assert page.evaluate(inside) == [[True, True, True]], f"hint {n + 1}"


def test_the_label_hangs_above_the_first_box_and_shows_text_as_text(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    place(app, sheet, ([WORD, [100, 440, 90, 30]], "<b>কাপ</b>\nzwei"), ([[600, 5, 90, 30]], "top"))
    ink.open_sheet(sheet)
    tap(page, 300, 415)
    expect(label(page, "zwei")).to_have_text("<b>কাপ</b>\nzwei")
    x, y = click_at(page, 200, 400)
    box = label(page, "zwei").bounding_box()
    assert box
    assert box["x"] == pytest.approx(x, abs=1)
    assert -4 <= box["y"] + box["height"] - y <= 0  # just above the words
    tap(page, 640, 20)
    top = label(page, "top").bounding_box()
    assert top
    assert top["y"] >= click_at(page, 0, 35)[1]  # no room above: below the words


def test_a_closed_hint_covers_no_print(page: Page, sheet: dict[str, Any]) -> None:
    style = page.get_by_role("button", name="Hint 1").evaluate(
        "b => { const c = getComputedStyle(b); return [c.backgroundColor, c.borderTopWidth, "
        "c.boxShadow, c.borderBottomStyle, b.getBoundingClientRect().height]; }"
    )
    assert style[:4] == ["rgba(0, 0, 0, 0)", "0px", "none", "dotted"]
    assert style[4] < 30  # the word's own size, not the 44 px of other buttons


def test_the_keyboard_and_a_screen_reader_reach_a_hint(page: Page, sheet: dict[str, Any]) -> None:
    button = page.get_by_role("button", name="Hint 1")
    expect(button).to_have_attribute("aria-expanded", "false")
    button.focus()
    page.keyboard.press("Enter")
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(button).to_have_accessible_description("the cup")
    page.keyboard.press("Space")
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(label(page)).to_have_count(0)


@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_a_key_that_opens_a_hint_closes_the_open_one(
    page: Page, app: App, ink: Ink, key: str
) -> None:
    sheet = app.new_sheet()
    place(app, sheet, ([WORD], "one"), ([LOW], "two"))
    ink.open_sheet(sheet)
    first, second = (page.get_by_role("button", name=f"Hint {n}") for n in (1, 2))
    first.press(key)
    expect(first).to_have_accessible_description("one")
    second.press(key)
    expect(page.locator(".hint-text")).to_have_text(["two"])
    expect(first).to_have_attribute("aria-expanded", "false")
    expect(first).to_have_accessible_description("")
    expect(second).to_be_focused()


def test_axe_finds_no_serious_violations_with_a_hint_open(
    page: Page, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Hint 1").press("Enter")
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run().then(r => r.violations)")
    bad = [v for v in result if v["impact"] in ("serious", "critical")]
    assert bad == [], json.dumps(bad, indent=1)[:2000]


def test_the_page_picture_has_no_trace_of_an_open_hint(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    tap(page, 300, 415)
    expect(label(page)).to_be_visible()
    ink.draw([[800, 1200], [900, 1200]])
    ink.wait_strokes(sheet, 1)
    drawn = ink.pixels(ink.fresh_png(sheet), "nonwhite")
    plain = ink.app.new_sheet()
    ink.open_sheet(plain)
    ink.draw([[800, 1200], [900, 1200]])
    ink.wait_strokes(plain, 1)
    assert drawn == ink.pixels(ink.fresh_png(plain), "nonwhite") > 0


# -- a tap elsewhere closes the open hint (#249) ------------------------------------------------


@pytest.fixture
def two_pages(page: Page, app: App, ink: Ink) -> dict[str, Any]:
    """An open sheet of two pages with a camera, its hint on WORD open."""
    sheet = app.new_sheet()
    sheet = dict(app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json)
    place(app, sheet, ([WORD], "the cup"))
    camera = {"id": "c" * 12, "page": sheet["pages"][0]["id"], "x": 700, "y": 600}
    path = app.data / "sheets" / sheet["id"] / "cameras.json"
    path.write_text(json.dumps({"items": [camera]}))
    ink.open_sheet(sheet)
    tap(page, 300, 415)
    expect(label(page)).to_be_visible()
    return sheet


def press_on(page: Page, spot: Locator, kind: str, x: float = 0.5, y: float = 0.5) -> None:
    """A real finger tap or mouse click at a share of an element's box, enabled or not."""
    spot.scroll_into_view_if_needed()
    page.wait_for_timeout(150)  # as in tap()
    box = spot.bounding_box()
    assert box
    at = box["x"] + box["width"] * x, box["y"] + box["height"] * y
    if kind == "touch":
        page.touchscreen.tap(*at)
    else:
        page.mouse.click(*at)


@pytest.mark.parametrize("kind", ["touch", "mouse"])
@pytest.mark.parametrize(
    "where", ["page", "other page", "margin", "caption", "toolbar", "disabled button", "panel"]
)
def test_a_tap_anywhere_else_closes_the_open_hint(
    page: Page, two_pages: dict[str, Any], where: str, kind: str
) -> None:
    pages = page.locator(".page")
    spots: dict[str, tuple[Locator, float, float]] = {
        "page": (pages.first, 0.8, 0.2),
        "other page": (pages.nth(1), 0.5, 0.1),
        "margin": (pages.first, -0.01, 0.2),
        "caption": (page.locator(".caption span").first, 0.5, 0.5),
        "toolbar": (page.locator("#bar h1"), 0.5, 0.5),
        "disabled button": (page.get_by_role("button", name="Undo"), 0.5, 0.5),
        "panel": (page.locator(".camera"), 0.02, 0.1),
    }
    spot, x, y = spots[where]
    press_on(page, spot, kind, x, y)
    expect(label(page)).to_have_count(0)
    expect(page.get_by_role("button", name="Hint 1")).to_have_attribute("aria-expanded", "false")


@pytest.mark.parametrize("kind", ["touch", "mouse"])
def test_the_tap_that_closes_a_hint_keeps_its_effect(
    page: Page, ink: Ink, two_pages: dict[str, Any], kind: str
) -> None:
    text = page.get_by_role("button", name="Text", exact=True)
    press_on(page, text, kind)
    expect(text).to_have_attribute("aria-pressed", "true")
    expect(label(page)).to_have_count(0)
    steps(page, *press(kind, [300, 415]))
    expect(label(page)).to_be_visible()
    steps(page, *press(kind, FAR))
    expect(label(page)).to_have_count(0)
    page.get_by_label("Typed answer").wait_for(state="visible")
    page.keyboard.type("Tasse")
    page.keyboard.press("Enter")
    ink.wait_strokes(two_pages, 1)


def test_a_mouse_click_elsewhere_closes_a_hint_and_draws_its_dot_but_a_drag_leaves_it_open(
    page: Page, ink: Ink, two_pages: dict[str, Any]
) -> None:
    ink.draw([FAR, [900, 1200], [900, 1300]], "mouse")
    ink.wait_strokes(two_pages, 1)
    expect(label(page)).to_be_visible()
    ink.draw([FAR], "mouse")
    ink.wait_strokes(two_pages, 2)
    expect(label(page)).to_have_count(0)


def test_a_refused_tap_elsewhere_leaves_the_hint_open(
    page: Page, two_pages: dict[str, Any]
) -> None:
    down, up = press("touch", FAR)
    steps(page, down, ["wait", 350], up)  # slow
    steps(page, *press("touch", FAR, [800, 1260], FAR))  # out and back
    steps(page, down, ["pointercancel", 3, "touch", *FAR], up)  # the browser took it for a scroll
    steps(page, down, ["touches", 1], ["touches", 2], up)  # a second finger
    steps(page, ["touches", 1])
    pen = press("pen", [800, 900], [840, 900], pid=5)
    steps(page, *pen[:-1], down, up, pen[-1])  # a palm while the Pencil writes
    steps(page, down, up)  # and just after
    page.wait_for_timeout(650)
    page.evaluate(
        "() => new Promise((r) => {"
        " addEventListener('scroll', r, { once: true }); scrollBy(0, 60); })"
    )
    steps(page, down, up)  # it stops the glide
    page.wait_for_timeout(150)
    expect(label(page)).to_be_visible()
    steps(page, down, up)
    expect(label(page)).to_have_count(0)


def test_the_pencil_elsewhere_leaves_the_hint_open(
    page: Page, ink: Ink, two_pages: dict[str, Any]
) -> None:
    ink.draw([FAR, [900, 1200]])
    ink.draw([FAR])
    ink.wait_strokes(two_pages, 2)
    page.locator("#bar h1").evaluate(
        """(el) => {
          const pen = { pointerId: 5, pointerType: 'pen', bubbles: true };
          for (const t of ['pointerdown', 'pointerup']) el.dispatchEvent(new PointerEvent(t, pen));
        }"""
    )
    expect(label(page)).to_be_visible()


# -- panels ------------------------------------------------------------------------------------


def test_a_panel_over_a_hint_keeps_its_taps(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    place(app, sheet, ([WORD], "the cup"))
    camera = {"id": "c" * 12, "page": sheet["pages"][0]["id"], "x": 190, "y": 380}
    path = app.data / "sheets" / sheet["id"] / "cameras.json"
    path.write_text(json.dumps({"items": [camera]}))
    ink.open_sheet(sheet)
    tap(page, 300, 415)
    page.wait_for_timeout(200)
    expect(label(page)).to_have_count(0)


# -- live changes by Ask AI (#202) --------------------------------------------------------------


def change(app: App, sheet: dict[str, Any], *ops: dict[str, Any]) -> None:
    """What the server does with the changes file of an Ask AI update."""
    assert app.live
    store = app.live.spaces.store(app.data.name)
    store.apply_changes(sheet["id"], json.dumps({"ops": ops}).encode())


def set_hints(sheet: dict[str, Any], *hints: tuple[list[int], str]) -> dict[str, Any]:
    given = [{"boxes": [box], "text": text} for box, text in hints]
    return {"op": "set_hints", "page": sheet["pages"][0]["id"], "hints": given}


def wait_live(page: Page) -> None:
    page.wait_for_selector("body[data-live='yes']", state="attached")


def test_new_hints_show_on_an_open_device_and_an_unchanged_one_stays_open(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    wait_live(page)
    tap(page, 300, 415)
    expect(label(page)).to_be_visible()
    change(app, sheet, set_hints(sheet, (LOW, "the saucer"), (WORD, "the cup")))
    expect(page.locator("button.hint")).to_have_count(2)
    expect(label(page)).to_be_visible()
    expect(page.get_by_role("button", name="Hint 2")).to_have_attribute("aria-expanded", "true")
    change(app, sheet, set_hints(sheet, (LOW, "the saucer")))  # the open one is gone
    expect(page.locator("button.hint")).to_have_count(1)
    expect(page.locator(".hint-text")).to_have_count(0)
    tap(page, 300, 715)
    expect(label(page, "the saucer")).to_be_visible()
    change(app, sheet, set_hints(sheet))
    expect(page.locator(".hints")).to_have_count(0)
    assert ink.strokes(sheet) == []


def test_a_sheet_without_hints_gets_them_live_on_a_new_background_and_a_new_page(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    wait_live(page)
    words = {"kind": "text", "x": 200, "y": 430, "size": 40}
    first = words | {"text": "die Tasse", "hints": [{"on": "Tasse", "text": "the cup"}]}
    second = words | {"text": "der Teller", "hints": [{"on": "Teller", "text": "the plate"}]}
    page_id = sheet["pages"][0]["id"]
    change(
        app,
        sheet,
        {"op": "set_background", "page": page_id, "layout": [first]},
        {"op": "add_page", "layout": [second]},
    )
    expect(page.locator(".page")).to_have_count(2)
    expect(page.locator(".page").nth(1).locator("button.hint")).to_have_count(1)
    expect(page.locator(".page").first.locator("img")).to_have_count(1)
    order = page.locator(".page").first.evaluate("(el) => [...el.children].map((c) => c.localName)")
    assert order == ["img", "div", "canvas"]
    tap(page, 340, 420)
    expect(label(page)).to_be_visible()


def test_a_device_that_was_away_shows_the_hints_as_they_are_now(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    wait_live(page)
    page.evaluate(HIDE_JS)  # the tab sleeps and its socket closes
    page.wait_for_selector("body[data-live='no']", state="attached")
    change(app, sheet, set_hints(sheet, (WORD, "the cup")))
    page.evaluate(SHOW_JS)
    expect(page.locator("button.hint")).to_have_count(1, timeout=15000)


def test_a_hints_message_during_the_reread_wins_over_its_older_reply(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    wait_live(page)
    page.evaluate(HIDE_JS)
    page.wait_for_selector("body[data-live='no']", state="attached")
    page.evaluate(
        """(id) => {
          const real = window.fetch;
          let first = true;
          window.fetch = async (...args) => {
            const reply = await real(...args);
            if (first && String(args[0]) === '/api/sheets/' + id) {
              first = false;
              await new Promise((go) => { window.__go = go; });
            }
            return reply;
          };
        }""",
        sheet["id"],
    )
    page.evaluate(SHOW_JS)
    page.wait_for_function("() => window.__go")  # the older reply is here, held
    change(app, sheet, set_hints(sheet, (LOW, "the saucer"), (WORD, "the cup")))
    expect(page.locator("button.hint")).to_have_count(2)
    page.evaluate("() => window.__go()")
    page.wait_for_timeout(500)
    expect(page.locator("button.hint")).to_have_count(2)


def test_the_keyboard_stays_on_a_hint_when_the_list_changes(
    page: Page, app: App, sheet: dict[str, Any]
) -> None:
    wait_live(page)
    page.get_by_role("button", name="Hint 1").focus()
    change(app, sheet, set_hints(sheet, (LOW, "the saucer"), (WORD, "the cup")))
    expect(page.get_by_role("button", name="Hint 2")).to_be_focused()
