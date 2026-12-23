"""Audio items sit anywhere on a page, several per page (agent ADR 0027)."""

import json
import shutil
from typing import Any

from playwright.sync_api import FloatRect, Locator, Page, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import AXE, Ink

CLIP_SECONDS = 12  # tests/fixtures/silence.mp3
A, B, C = "a00000000001", "a00000000002", "a00000000003"
PAGE_W, PAGE_H = 1240, 1754
BAR_W = 300

AUDIO = "document.querySelectorAll('.audio-bar audio')"


def _sheet(app: App, items: list[tuple[str, int, float, float, str | None]]) -> dict[str, Any]:
    """A two page sheet; each item is (id, page index, x, y, label) with silence.mp3 as its file."""
    sheet = app.new_sheet()
    sheet = dict(app.client.post(f"/api/sheets/{sheet['id']}/pages").json)
    folder = app.data / "sheets" / sheet["id"]
    rows = []
    for item_id, page_no, x, y, label in items:
        shutil.copy(FIXTURES / "silence.mp3", folder / f"audio-{item_id}.mp3")
        row: dict[str, Any] = {"id": item_id, "page": sheet["pages"][page_no]["id"], "x": x, "y": y}
        if label:
            row["label"] = label
        rows.append(row)
    (folder / ".tmp-audio.json").write_text(json.dumps({"items": rows}))
    (folder / ".tmp-audio.json").replace(folder / "audio.json")
    return sheet


def _open(
    page: Page, app: App, ink: Ink, items: list[tuple[str, int, float, float, str | None]]
) -> dict[str, Any]:
    sheet = _sheet(app, items)
    ink.open_sheet(sheet)
    expect(page.locator(".audio-bar").first).to_be_visible()
    page.wait_for_function(f"() => {AUDIO}[0]?.readyState >= 1")
    return sheet


def _bar(page: Page, nth: int = 0) -> Locator:
    return page.locator(".audio-bar").nth(nth)


def _time(page: Page, nth: int = 0) -> float:
    return float(page.evaluate(f"(n) => {AUDIO}[n].currentTime", nth))


def _paused(page: Page, nth: int = 0) -> bool:
    return bool(page.evaluate(f"(n) => {AUDIO}[n].paused", nth))


def _offset(page: Page, bar: Locator, page_no: int) -> tuple[float, float, float, float]:
    """The bar's left and top inside its page, and the page's width and height, in CSS px."""
    box = bar.bounding_box()
    pbox = page.locator(".page").nth(page_no).bounding_box()
    assert box is not None
    assert pbox is not None
    return box["x"] - pbox["x"], box["y"] - pbox["y"], pbox["width"], pbox["height"]


BARS = [(0, 0, 100, 200), (1, 0, 600, 1000), (2, 1, 300, 300)]


def _placed(page: Page, bars: list[tuple[int, int, int, int]]) -> bool:
    for nth, page_no, x, y in bars:
        left, top, width, height = _offset(page, _bar(page, nth), page_no)
        if abs(left - x / PAGE_W * width) >= 1.5 or abs(top - y / PAGE_H * height) >= 1.5:
            return False
    return True


def test_items_sit_where_the_file_says_and_follow_a_resize(page: Page, app: App, ink: Ink) -> None:
    _open(
        page,
        app,
        ink,
        [(A, 0, 100, 200, "Hörtext 1"), (B, 0, 600, 1000, None), (C, 1, 300, 300, None)],
    )
    assert page.locator(".audio-bar").count() == 3
    for size in [(1100, 1000), (700, 900)]:
        page.set_viewport_size({"width": size[0], "height": size[1]})
        ink.wait_for(lambda: _placed(page, BARS), timeout=3)  # the page lays the bars out again
        for nth, page_no, x, y in BARS:
            _bar(page, nth).scroll_into_view_if_needed()
            left, top, width, height = _offset(page, _bar(page, nth), page_no)
            assert abs(left - x / PAGE_W * width) < 1.5, (size, nth, left)
            assert abs(top - y / PAGE_H * height) < 1.5, (size, nth, top)


def test_a_bar_near_the_edge_stays_inside_its_page(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 1240, 1754, None), (B, 0, 0, 0, "Corner")])
    for nth in (0, 1):
        _bar(page, nth).scroll_into_view_if_needed()
        left, top, width, height = _offset(page, _bar(page, nth), 0)
        box = _bar(page, nth).bounding_box()
        assert box is not None
        assert left >= -0.5
        assert top >= -0.5
        assert left + box["width"] <= width + 0.5
        assert top + box["height"] <= height + 0.5


def test_bar_has_labels_44px_buttons_and_about_300px(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, "Hörtext 1"), (B, 0, 100, 600, None)])
    labelled = _bar(page, 0)
    plain = _bar(page, 1)
    expect(labelled.locator(".label")).to_have_text("Hörtext 1")
    assert plain.locator(".label").count() == 0
    labelled.get_by_role("button", name="Play Hörtext 1").wait_for()
    plain.get_by_role("button", name="Play audio").wait_for()
    for bar, play in [(labelled, "Play Hörtext 1"), (plain, "Play audio")]:
        for name in [play, "Back 5 seconds", "Forward 5 seconds", "Stop"]:
            box = bar.get_by_role("button", name=name).bounding_box()
            assert box is not None
            assert box["width"] >= 44, name
            assert box["height"] >= 44, name
        bbox = bar.bounding_box()
        assert bbox is not None
        assert 280 <= bbox["width"] <= 320
    expect(plain.locator(".time span")).to_have_text(["0:00", f"0:{CLIP_SECONDS:02d}"])
    assert page.locator("audio").first.get_attribute("preload") == "metadata"


def test_play_pause_forward_back_and_stop(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    bar = _bar(page)
    bar.get_by_role("button", name="Play audio").click()
    expect(bar.get_by_role("button", name="Pause audio")).to_be_visible()
    assert not _paused(page)
    bar.get_by_role("button", name="Pause audio").click()
    expect(bar.get_by_role("button", name="Play audio")).to_be_visible()
    assert _paused(page)

    page.evaluate(f"() => {{ {AUDIO}[0].currentTime = 0; }}")
    forward = bar.get_by_role("button", name="Forward 5 seconds")
    back = bar.get_by_role("button", name="Back 5 seconds")
    forward.click()
    page.wait_for_function(f"() => {AUDIO}[0].currentTime > 4.9")
    assert 4.9 < _time(page) < 5.2
    forward.click()
    forward.click()
    page.wait_for_function(f"(d) => {AUDIO}[0].currentTime >= d - 0.5", arg=CLIP_SECONDS)
    assert _time(page) <= CLIP_SECONDS + 0.1  # clamped at the end
    back.click()
    page.wait_for_function(f"(d) => {AUDIO}[0].currentTime < d - 4", arg=CLIP_SECONDS)
    page.evaluate(f"() => {{ {AUDIO}[0].currentTime = 2; }}")
    back.click()
    page.wait_for_function(f"() => {AUDIO}[0].currentTime === 0")  # clamped at 0

    page.evaluate(f"() => {{ {AUDIO}[0].currentTime = 3; }}")  # so a Stop that keeps the time shows
    bar.get_by_role("button", name="Play audio").click()
    expect(bar.get_by_role("button", name="Pause audio")).to_be_visible()
    bar.get_by_role("button", name="Stop").click()
    expect(bar.get_by_role("button", name="Play audio")).to_be_visible()
    assert _paused(page)
    # Play above can start while a seek is still pending (currentTime reads a seek's
    # target). WebKit then reads back an old position for a moment after Stop's seek and lands
    # near, not on, 0, so wait for the reset instead of reading it once (#127).
    expect(bar.locator(".time span")).to_have_text(["0:00", f"0:{CLIP_SECONDS:02d}"])
    page.wait_for_function(f"() => {AUDIO}[0].currentTime < 0.1")
    assert _paused(page)


def test_playing_one_pauses_the_other(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, "One"), (B, 0, 100, 700, "Two")])
    first, second = _bar(page, 0), _bar(page, 1)
    first.get_by_role("button", name="Play One").click()
    expect(first.get_by_role("button", name="Pause One")).to_be_visible()
    second.get_by_role("button", name="Play Two").click()
    expect(second.get_by_role("button", name="Pause Two")).to_be_visible()
    expect(first.get_by_role("button", name="Play One")).to_be_visible()
    assert _paused(page, 0)
    assert not _paused(page, 1)


def test_the_end_of_the_track_shows_play_again(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    page.evaluate(f"() => {{ const a = {AUDIO}[0]; a.currentTime = a.duration - 0.4; }}")
    _bar(page).get_by_role("button", name="Play audio").click()
    page.wait_for_function(f"() => {AUDIO}[0].ended")
    expect(_bar(page).get_by_role("button", name="Play audio")).to_be_visible()


def test_playing_does_not_move_the_footer_or_toolbar(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    footer = page.locator(".caption").first
    before = footer.bounding_box()
    toolbar = page.locator("#bar").bounding_box()
    _bar(page).get_by_role("button", name="Play audio").click()
    page.wait_for_timeout(600)
    assert footer.bounding_box() == before
    assert page.locator("#bar").bounding_box() == toolbar


def test_the_footer_has_no_player_and_a_page_without_items_no_bar(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    assert page.locator(".audio-bar, .player, audio").count() == 0
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    assert page.locator(".caption .player, .caption audio, .caption .audio-bar").count() == 0
    assert page.locator(".audio-bar").count() == 1


def test_leaving_the_sheet_pauses_and_drops_the_audio(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    _bar(page).get_by_role("button", name="Play audio").click()
    expect(_bar(page).get_by_role("button", name="Pause audio")).to_be_visible()
    page.evaluate(f"() => {{ window.__a = {AUDIO}[0]; location.hash = '#/'; }}")
    page.wait_for_selector(".slot", state="detached")
    assert page.evaluate("() => window.__a.paused && !window.__a.getAttribute('src')")


def _center(box: FloatRect) -> tuple[float, float]:
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_a_mouse_stroke_started_on_the_bar_draws_nothing(page: Page, app: App, ink: Ink) -> None:
    sheet = _open(page, app, ink, [(A, 0, 100, 200, "Hörtext 1")])
    box = _bar(page).locator(".time").bounding_box()
    assert box is not None
    x, y = _center(box)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 60, y + 120, steps=6)
    page.mouse.move(x + 120, y + 240, steps=6)
    page.mouse.up()
    page.wait_for_timeout(500)
    assert ink.strokes(sheet) == []
    # Ink elsewhere on the page is untouched: the same gesture off the bar writes a stroke.
    pbox = page.locator(".page").first.bounding_box()
    assert pbox is not None
    sx, sy = pbox["x"] + pbox["width"] * 0.6, pbox["y"] + pbox["height"] * 0.5
    page.mouse.move(sx, sy)
    page.mouse.down()
    page.mouse.move(sx + 60, sy + 40, steps=6)
    page.mouse.up()
    ink.wait_strokes(sheet, 1)


def test_the_eraser_started_on_the_bar_hits_no_ink_under_it(page: Page, app: App, ink: Ink) -> None:
    sheet = _open(page, app, ink, [(A, 0, 100, 200, None)])
    box = _bar(page).locator(".time").bounding_box()
    pbox = page.locator(".page").first.bounding_box()
    assert box is not None
    assert pbox is not None
    cx, cy = _center(box)
    ux = (cx - pbox["x"]) / pbox["width"] * PAGE_W
    uy = (cy - pbox["y"]) / pbox["height"] * PAGE_H
    ink.draw([[ux - 3, uy - 3], [ux, uy], [ux + 3, uy + 3]])  # ink right under the time text
    ink.wait_strokes(sheet, 1)
    page.get_by_role("button", name="Eraser").click()
    box = _bar(page).locator(".time").bounding_box()  # the click may have scrolled
    assert box is not None
    cx, cy = _center(box)
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.up()
    page.wait_for_timeout(500)
    path = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    assert json.loads(path.read_text())["erased"] == []


# A synthetic Pencil press and finger touchstart: Playwright cannot make iPad's touchType "stylus".
PEN_DOWN = """
([sel, nth]) => {
  const el = document.querySelectorAll(sel)[nth];
  const r = el.getBoundingClientRect();
  el.dispatchEvent(new PointerEvent('pointerdown', {
    pointerId: 9, pointerType: 'pen', isPrimary: true, pressure: 0.5, buttons: 1, button: 0,
    clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, bubbles: true, cancelable: true,
  }));
}
"""
PEN_UP = """
([sel, nth]) => {
  const el = document.querySelectorAll(sel)[nth];
  el.dispatchEvent(new PointerEvent('pointerup', {
    pointerId: 9, pointerType: 'pen', isPrimary: true, buttons: 0, button: 0,
    bubbles: true, cancelable: true,
  }));
}
"""
FINGER_TOUCH = """
([sel, nth]) => {
  const ev = new Event('touchstart', { bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'changedTouches', { value: [{}] });
  Object.defineProperty(ev, 'touches', { value: [{}] });
  document.querySelectorAll(sel)[nth].dispatchEvent(ev);
  return ev.defaultPrevented;
}
"""


def test_a_pencil_press_on_the_bar_is_not_writing(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    button = ".audio-bar button"
    # Control: a Pencil down on the page makes a finger touch elsewhere a palm (palm guard).
    page.evaluate(PEN_DOWN, [".page canvas", 0])
    assert page.evaluate(FINGER_TOUCH, [".page canvas", 0]) is True
    page.evaluate(PEN_UP, [".page canvas", 0])
    page.wait_for_timeout(700)  # let the palm window pass
    # A Pencil down on a bar button does not start it.
    page.evaluate(PEN_DOWN, [button, 0])
    assert page.evaluate(FINGER_TOUCH, [".page canvas", 0]) is False
    page.evaluate(PEN_UP, [button, 0])


def test_the_palm_guard_leaves_the_bar_buttons_alone(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    page.evaluate(PEN_DOWN, [".page canvas", 0])
    assert page.evaluate(FINGER_TOUCH, [".page canvas", 0]) is True
    assert page.evaluate(FINGER_TOUCH, [".audio-bar button", 0]) is False
    assert page.evaluate(FINGER_TOUCH, [".audio-bar .time", 0]) is False
    page.evaluate(PEN_UP, [".page canvas", 0])


def test_a_pencil_press_on_the_bar_keeps_the_typed_answer_open(
    page: Page, app: App, ink: Ink
) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    page.get_by_role("button", name="Text").click()
    pbox = page.locator(".page").first.bounding_box()
    assert pbox is not None
    page.mouse.click(pbox["x"] + pbox["width"] * 0.6, pbox["y"] + pbox["height"] * 0.5)
    typed = page.get_by_label("Typed answer")
    typed.fill("Haus")
    page.evaluate(PEN_DOWN, [".audio-bar button", 0])
    page.evaluate(PEN_UP, [".audio-bar button", 0])
    expect(typed).to_be_visible()


def test_a_press_held_while_the_time_moves_on_still_counts(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    toggle = _bar(page).get_by_role("button", name="Play audio")
    toggle.click()
    page.wait_for_function(f"() => {AUDIO}[0].currentTime > 0")
    box = _bar(page).get_by_role("button", name="Pause audio").bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.evaluate(  # the bar is refreshed while the button is held
        f"""() => new Promise((done) => {{
          let left = 2;
          {AUDIO}[0].addEventListener('timeupdate', () => {{ if (--left === 0) done(); }});
        }})"""
    )
    page.mouse.up()
    expect(toggle).to_be_visible()
    assert _paused(page)


# -- playback speed (#212) ----------------------------------------------------------------------


def _speed(page: Page, nth: int = 0) -> Locator:
    return _bar(page, nth).get_by_role("combobox", name="Playback speed")


def _wait_rate(page: Page, rate: float, nth: int = 0) -> None:
    """The track runs at this speed: read while it plays, since loading a file resets the rate."""
    page.wait_for_function(
        f"""([n, rate]) => {{
          const a = {AUDIO}[n];
          return !a.paused && a.currentTime > 0 && a.playbackRate === rate && a.preservesPitch;
        }}""",
        arg=[nth, rate],
    )


def test_the_speed_slows_a_playing_track_and_every_player_until_the_sheet_is_left(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _open(
        page, app, ink, [(A, 0, 100, 200, "One"), (B, 0, 100, 700, None), (C, 1, 100, 200, None)]
    )
    expect(_speed(page)).to_have_value("1")
    names = [n + "\N{MULTIPLICATION SIGN}" for n in ("1", "0.9", "0.8", "0.7", "0.6", "0.5")]
    expect(_speed(page).locator("option")).to_have_text(names)
    _bar(page).get_by_role("button", name="Play One").click()
    _wait_rate(page, 1)
    page.evaluate(f"() => {{ {AUDIO}[0].currentTime = 4; }}")
    page.wait_for_function(f"() => {AUDIO}[0].currentTime > 4")
    _speed(page).select_option("0.6")
    _wait_rate(page, 0.6)
    assert 4 < _time(page) < 7  # it went on from its place
    for nth in (1, 2):
        expect(_speed(page, nth)).to_have_value("0.6")
    _bar(page, 1).get_by_role("button", name="Play audio").click()
    _wait_rate(page, 0.6, 1)

    page.evaluate(f"() => {{ {AUDIO}[1].load(); }}")  # a load resets the rate
    _bar(page, 1).get_by_role("button", name="Play audio").click()
    _wait_rate(page, 0.6, 1)
    _bar(page, 1).get_by_role("button", name="Pause audio").click()
    page.evaluate(f"() => {{ {AUDIO}[1].currentTime = 0; }}")
    _bar(page, 1).get_by_role("button", name="Forward 5 seconds").click()
    page.wait_for_function(f"() => {AUDIO}[1].currentTime > 4.9")
    assert _time(page, 1) < 5.2  # 5 seconds of the track, not of the clock

    page.goto("/#/")
    page.wait_for_selector("li.sheet")
    ink.open_sheet(sheet)
    expect(_speed(page)).to_have_value("1")
    _bar(page).get_by_role("button", name="Play One").click()
    _wait_rate(page, 1)


def test_the_speed_and_a_long_time_fit_in_the_bar_of_before(page: Page, app: App, ink: Ink) -> None:
    page.set_viewport_size({"width": 744, "height": 1133})  # the narrowest iPad
    _open(page, app, ink, [(A, 0, 100, 200, "Hörtext 1"), (B, 0, 100, 600, None)])
    page.evaluate(
        f"""() => {{
          for (const a of {AUDIO}) {{
            Object.defineProperty(a, 'duration', {{ value: 6005 }});
            Object.defineProperty(a, 'currentTime', {{ value: 754 }});
            a.dispatchEvent(new Event('durationchange'));
          }}
        }}"""
    )
    for nth, height in ((0, 82), (1, 60)):
        box = _bar(page, nth).bounding_box()
        assert box is not None
        assert (box["width"], box["height"]) == (300, height)
        times = _bar(page, nth).locator(".time span")
        expect(times).to_have_text(["12:34", "100:05"])
        parts = [*_bar(page, nth).get_by_role("button").all(), _speed(page, nth), times.nth(1)]
        end = box["x"]
        for part in parts:  # in a row, none over the next, all inside the bar
            inner = part.bounding_box()
            assert inner is not None
            assert inner["x"] >= end
            assert inner["y"] >= box["y"]
            assert inner["y"] + inner["height"] <= box["y"] + box["height"]
            end = inner["x"] + inner["width"]
        assert end <= box["x"] + box["width"]
        fits = "e => e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight"
        assert _bar(page, nth).locator(".time").evaluate(fits)
        speed = _speed(page, nth).bounding_box()
        assert speed is not None
        assert speed["width"] >= 44
        assert speed["height"] >= 44


def test_the_keyboard_changes_the_speed_and_axe_finds_nothing(
    page: Page, app: App, ink: Ink
) -> None:
    _open(page, app, ink, [(A, 0, 100, 200, None)])
    _speed(page).focus()
    page.keyboard.type("0.7")
    expect(_speed(page)).to_have_value("0.7")
    assert page.evaluate(f"() => {AUDIO}[0].playbackRate") == 0.7
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run(document.querySelector('.audio-bar')).then(r => r.violations)")
    assert [v["id"] for v in result if v["impact"] in ("serious", "critical")] == []


def test_a_press_on_the_speed_draws_and_types_nothing(page: Page, app: App, ink: Ink) -> None:
    sheet = _open(page, app, ink, [(A, 0, 100, 200, None)])
    page.evaluate(PEN_DOWN, [".audio-bar select", 0])
    assert page.evaluate(FINGER_TOUCH, [".page canvas", 0]) is False  # the Pencil is not writing
    page.evaluate(PEN_UP, [".audio-bar select", 0])
    page.get_by_role("button", name="Text").click()
    page.evaluate(PEN_DOWN, [".audio-bar select", 0])
    page.evaluate(PEN_UP, [".audio-bar select", 0])
    page.wait_for_timeout(300)
    expect(page.get_by_label("Typed answer")).to_have_count(0)
    assert ink.strokes(sheet) == []


def test_the_suite_plays_no_sound(page: Page) -> None:
    """Media in a test browser is muted when it plays, so a run never sounds on the speakers."""
    page.goto("/")
    script = "() => { const a = new Audio(); a.play().catch(() => {}); return a.muted }"
    muted = page.evaluate(script)
    assert muted is True
