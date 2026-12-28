"""Sounds on a page (#208, spec #207): a finger tap or a mouse click on a small speaker plays a
word, the Pencil writes over it."""

import json
import shutil
from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import AXE, Ink
from tests.e2e.test_hints import FAR, click_at, label, press, steps, tap
from tests.e2e.test_hints import place as place_hints
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS
from tests.e2e.test_recorder_panel import FAKE_MIC

WORD = [200, 400, 200, 30]
LOW = [200, 700, 200, 30]
ICON = [413, 401]  # the middle of WORD's speaker, on the right
LOW_ICON = [413, 701]

# The shared player is not in the page: every element that is told to play is kept here.
PLAYERS = """
(() => {
  const play = HTMLMediaElement.prototype.play;
  window.players = [];
  window.plays = [];
  HTMLMediaElement.prototype.play = function () {
    if (!window.players.includes(this)) window.players.push(this);
    window.plays.push(this.getAttribute('src'));
    return play.call(this);
  };
})();
"""


def place(app: App, sheet: dict[str, Any], *sounds: dict[str, Any], nth: int = 0) -> None:
    """Write sounds.json: each sound gets the id of its place, a page and a silent clip."""
    folder = app.data / "sheets" / sheet["id"]
    page = sheet["pages"][nth]["id"]
    items = [{"id": f"{n:012x}", "page": page, "say": "Hund", **s} for n, s in enumerate(sounds)]
    for item in items:
        shutil.copy(FIXTURES / "silence.mp3", folder / f"sound-{item['id']}.mp3")
    (folder / "sounds.json").write_text(json.dumps({"items": items}))


@pytest.fixture
def sheet(page: Page, app: App, ink: Ink) -> dict[str, Any]:
    """An open sheet with a sound on WORD and one on LOW."""
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD}, {"box": LOW})
    ink.open_sheet(sheet)
    return sheet


def rest(page: Page, n: int = 1) -> Locator:
    return page.get_by_role("button", name=f"Play sound {n}", exact=True)


def on(page: Page, n: int = 1) -> Locator:
    return page.get_by_role("button", name=f"Stop sound {n}", exact=True)


def wait_playing(page: Page, rate: float = 1) -> None:
    """The clip runs, and at this speed: read while it plays, since loading resets the rate."""
    page.wait_for_function(
        """(rate) => window.players.some((a) =>
          !a.paused && a.currentTime > 0 && a.playbackRate === rate && a.preservesPitch)""",
        arg=rate,
    )


def plays(page: Page) -> int:
    return int(page.evaluate("window.plays.length"))


# -- playing ------------------------------------------------------------------------------------


def test_a_finger_tap_plays_a_second_stops_and_the_same_sound_alternates_slow_and_normal(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    expect(rest(page)).to_be_visible()
    for rate in (1, 0.65, 1):
        tap(page, *ICON)
        expect(on(page)).to_be_visible()
        wait_playing(page, rate)
        tap(page, *ICON)
        expect(rest(page)).to_be_visible()
        assert page.evaluate("window.players.every((a) => a.paused)")
    tap(page, *LOW_ICON)
    wait_playing(page, 1)  # another sound starts at normal speed
    tap(page, *ICON)  # and goes straight over to this one
    expect(on(page)).to_be_visible()
    expect(rest(page, 2)).to_be_visible()
    wait_playing(page, 1)
    assert page.evaluate("window.players.length") == 1  # one element for all sounds
    assert ink.strokes(sheet) == []


def test_nothing_loads_before_a_tap(page: Page, app: App, ink: Ink) -> None:
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url))
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD}, {"box": LOW})
    ink.open_sheet(sheet)
    expect(rest(page)).to_be_visible()
    page.wait_for_timeout(300)
    assert [u for u in asked if "sound-" in u] == []


def test_the_end_of_the_clip_returns_the_button_and_the_next_play_is_slow(
    page: Page, sheet: dict[str, Any]
) -> None:
    tap(page, *ICON)
    wait_playing(page)
    page.evaluate("() => { const a = window.players[0]; a.currentTime = a.duration - 0.3; }")
    expect(rest(page)).to_be_visible()
    tap(page, *ICON)
    wait_playing(page, 0.65)


def test_only_a_repeat_within_three_seconds_of_the_end_is_slow(
    page: Page, sheet: dict[str, Any]
) -> None:
    def at(ms: int) -> None:
        # only Date.now: page.clock would also freeze the clock that tells a tap from a glide
        page.evaluate("(ms) => { Date.now = () => ms; }", 1_800_000_000_000 + ms)

    at(0)
    tap(page, *ICON)
    wait_playing(page, 1)
    at(60_000)  # a long clip: the time counts from its end
    tap(page, *ICON)
    expect(rest(page)).to_be_visible()
    at(62_900)
    tap(page, *ICON)
    wait_playing(page, 0.65)
    tap(page, *ICON)
    expect(rest(page)).to_be_visible()
    tap(page, *ICON)
    wait_playing(page, 1)
    tap(page, *ICON)
    expect(rest(page)).to_be_visible()
    at(66_000)  # 3.1 s later: a new listen, not a repeat
    tap(page, *ICON)
    wait_playing(page, 1)


def test_a_clip_that_fails_to_load_returns_the_button_and_the_next_play_is_normal(
    page: Page, app: App, sheet: dict[str, Any]
) -> None:
    clip = app.data / "sheets" / sheet["id"] / "sound-000000000000.mp3"
    clip.rename(clip.with_suffix(".gone"))
    tap(page, *ICON)
    page.wait_for_function("window.plays.length === 1")
    expect(rest(page)).to_be_visible()
    clip.with_suffix(".gone").rename(clip)
    tap(page, *ICON)
    wait_playing(page, 1)


def test_a_stop_while_loading_and_a_quick_change_leave_the_right_button_on(
    page: Page, sheet: dict[str, Any]
) -> None:
    tap(page, *ICON)
    steps(page, *press("touch", ICON), *press("touch", LOW_ICON), *press("touch", ICON))
    steps(page, *press("touch", LOW_ICON))
    page.wait_for_timeout(400)  # every late event of the earlier clips has come
    expect(on(page, 2)).to_be_visible()
    expect(rest(page)).to_be_visible()
    wait_playing(page)
    steps(page, *press("touch", LOW_ICON), *press("touch", LOW_ICON), *press("touch", LOW_ICON))
    page.wait_for_timeout(400)
    expect(rest(page, 2)).to_be_visible()
    assert page.evaluate("window.players[0].paused")


# -- the button ---------------------------------------------------------------------------------

SPOTS = """() => {
  const p = document.querySelector('.page').getBoundingClientRect();
  const k = 1240 / p.width;
  return [...document.querySelectorAll('button.sound')].map((b) => {
    const r = b.getBoundingClientRect();
    return { left: (r.left - p.left) * k, right: (r.right - p.left) * k,
      top: (r.top - p.top) * k, bottom: (r.bottom - p.top) * k, px: r.width };
  });
}"""


@pytest.mark.parametrize("width", [1100, 820, 390])
def test_the_speaker_starts_beside_the_words_and_stays_inside_the_page(
    page: Page, app: App, ink: Ink, width: int
) -> None:
    sheet = app.new_sheet()
    place(
        app,
        sheet,
        {"box": WORD},
        {"box": WORD, "side": "left"},
        {"box": [1140, 0, 100, 30]},
        {"box": [0, 1700, 100, 30], "side": "left"},
    )
    page.set_viewport_size({"width": width, "height": 1180})
    ink.open_sheet(sheet)
    right, left, corner, low = page.evaluate(SPOTS)
    size = 24 if width > 390 else 14 * 1240 / (390 - 32)
    for spot in (right, left, corner, low):
        assert spot["px"] >= 13.99
        assert spot["right"] - spot["left"] == pytest.approx(size, abs=0.5)
        assert spot["left"] >= -0.5
        assert spot["right"] <= 1240.5
        assert spot["top"] >= -0.5
    assert right["left"] == pytest.approx(401, abs=0.5)  # 1 unit beside the words, growing outward
    assert left["right"] == pytest.approx(199, abs=0.5)
    for spot in (right, left):
        assert (spot["top"] + spot["bottom"]) / 2 == pytest.approx(401, abs=0.5)


def test_the_keyboard_plays_and_stops_and_no_name_tells_the_words(
    page: Page, sheet: dict[str, Any]
) -> None:
    rest(page).focus()
    page.keyboard.press("Enter")
    wait_playing(page)
    expect(on(page)).to_be_focused()
    page.keyboard.press("Space")
    expect(rest(page)).to_be_focused()
    assert "Hund" not in page.content()


def test_axe_finds_no_serious_violations_with_a_sound_playing(
    page: Page, sheet: dict[str, Any]
) -> None:
    tap(page, *ICON)
    expect(on(page)).to_be_visible()
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run().then(r => r.violations)")
    bad = [v for v in result if v["impact"] in ("serious", "critical")]
    assert bad == [], json.dumps(bad, indent=1)[:2000]


def test_the_ink_is_above_the_speaker_and_the_page_picture_has_no_trace_of_it(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    on_top = "([x, y]) => document.elementsFromPoint(x, y)[0].tagName"
    assert page.evaluate(on_top, list(click_at(page, *ICON))) == "CANVAS"
    order = """() => {
      const [layer, canvas] = ['.hints', '.page canvas'].map((q) => document.querySelector(q));
      return Boolean(layer.compareDocumentPosition(canvas) & Node.DOCUMENT_POSITION_FOLLOWING);
    }"""
    assert page.evaluate(order)
    ink.draw([[800, 1200], [900, 1200]])
    ink.wait_strokes(sheet, 1)
    drawn = ink.pixels(ink.fresh_png(sheet), "nonwhite")
    plain = ink.app.new_sheet()
    ink.open_sheet(plain)
    ink.draw([[800, 1200], [900, 1200]])
    ink.wait_strokes(plain, 1)
    assert drawn == ink.pixels(ink.fresh_png(plain), "nonwhite") > 0


# -- which tap it is ----------------------------------------------------------------------------


def test_the_icon_wins_over_a_hint_then_the_word_opens_it_then_the_nearest_counts(
    page: Page, app: App, ink: Ink
) -> None:
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD})
    place_hints(app, sheet, ([WORD], "the cup"), ([[380, 380, 300, 60]], "around the icon"))
    ink.open_sheet(sheet)
    steps(page, *press("touch", ICON))
    expect(on(page)).to_be_visible()
    expect(page.locator(".hint-text")).to_have_count(0)
    steps(page, *press("touch", ICON))
    expect(rest(page)).to_be_visible()
    steps(page, *press("touch", [300, 415]))  # the word itself, not its sound
    expect(label(page)).to_be_visible()
    assert plays(page) == 1


@pytest.mark.parametrize("kind", ["touch", "mouse"])
def test_a_tap_on_a_speaker_plays_and_closes_the_open_hint(
    page: Page, app: App, ink: Ink, kind: str
) -> None:
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD}, {"box": LOW})
    place_hints(app, sheet, ([WORD], "the cup"))
    ink.open_sheet(sheet)
    for n, icon in ((1, ICON), (2, LOW_ICON)):  # beside the hint's own word, and far from it
        steps(page, *press(kind, [300, 415]))
        expect(label(page)).to_be_visible()
        steps(page, *press(kind, icon))
        expect(on(page, n)).to_be_visible()
        expect(label(page)).to_have_count(0)
    assert plays(page) == 2


def test_a_finger_reaches_22_px_beside_the_icon_and_the_nearer_of_word_and_icon_wins(
    page: Page, app: App, ink: Ink
) -> None:
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD})
    place_hints(app, sheet, ([WORD], "the cup"))
    ink.open_sheet(sheet)
    k = 1240 / page.locator(".page").first.evaluate("e => e.getBoundingClientRect().width")
    steps(page, *press("touch", [425 + 23 * k, 401]))
    page.wait_for_timeout(100)
    assert plays(page) == 0
    steps(page, *press("touch", [425 + 21 * k, 401]))
    expect(on(page)).to_be_visible()
    steps(page, *press("touch", ICON))
    steps(page, *press("touch", [405, 428]))  # under the icon, right beside the word
    expect(label(page)).to_be_visible()
    expect(rest(page)).to_be_visible()


def test_the_nearest_of_two_icons_that_touch_is_played(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD}, {"box": [200, 416, 200, 30]})
    ink.open_sheet(sheet)
    steps(page, *press("touch", [413, 411]))  # in both icons, nearer to the second's middle
    expect(on(page, 2)).to_be_visible()


@pytest.mark.parametrize("kind", ["touch", "mouse"])
def test_in_text_mode_only_the_icon_plays_and_beside_it_one_types(
    page: Page, ink: Ink, sheet: dict[str, Any], kind: str
) -> None:
    page.get_by_role("button", name="Text", exact=True).click()
    field = page.get_by_label("Typed answer")
    steps(page, *press(kind, ICON))
    expect(on(page)).to_be_visible()
    expect(field).to_have_count(0)
    steps(page, *press(kind, [432, 401]))
    field.wait_for(state="visible")
    page.keyboard.type("Tasse")
    page.keyboard.press("Enter")
    ink.wait_strokes(sheet, 1)
    expect(on(page)).to_be_visible()


def test_a_mouse_click_plays_without_a_dot_and_a_drag_from_the_icon_draws(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.mouse.click(*click_at(page, *ICON))
    wait_playing(page)
    page.mouse.click(*click_at(page, *ICON))
    expect(rest(page)).to_be_visible()
    page.wait_for_timeout(300)
    assert ink.strokes(sheet) == []
    expect(page.get_by_role("button", name="Undo")).to_be_disabled()
    ink.draw([ICON, [416, 401], [600, 500]], "mouse")
    ink.wait_strokes(sheet, 1)
    assert ink.strokes(sheet)[0]["points"][0][:2] == [pytest.approx(v, abs=1) for v in ICON]
    ink.draw([[430, 401]], "mouse")  # beside the icon: a dot, a mouse has no reach
    ink.wait_strokes(sheet, 2)
    expect(rest(page)).to_be_visible()


def test_the_pencil_writes_over_a_speaker_and_the_eraser_mouse_erases_there(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw([ICON])
    ink.draw([[405, 395], [420, 405]])
    ink.wait_strokes(sheet, 2)
    page.get_by_role("button", name="Eraser").click()
    ink.draw([ICON], "mouse")
    ink.wait_for(lambda: len(ink.strokes(sheet)) < 2)
    assert plays(page) == 0


def test_a_palm_a_second_finger_a_drag_a_slow_press_and_a_stopped_glide_play_nothing(
    page: Page, sheet: dict[str, Any]
) -> None:
    down, up = press("touch", ICON)
    pen = press("pen", FAR, [840, 1200], pid=5)
    steps(page, *pen[:-1], down, up, pen[-1])  # the pen is down
    steps(page, down, up)  # it has just lifted
    page.wait_for_timeout(650)
    steps(page, down, ["touches", 1], ["touches", 2], up)
    steps(page, down, ["touches", 1], ["wait", 350], up)
    steps(page, *press("touch", ICON, [413, 440], ICON))
    steps(page, down, ["pointercancel", 3, "touch", *ICON], up)
    page.evaluate(
        "() => new Promise((r) => {"
        " addEventListener('scroll', r, { once: true }); scrollTo(0, 60); })"
    )
    steps(page, down, up)
    page.wait_for_timeout(150)
    assert plays(page) == 0
    steps(page, down, up)
    expect(on(page)).to_be_visible()


def test_an_open_label_moves_up_off_the_speakers_and_stays_where_no_place_is_free(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    place(
        app,
        sheet,
        {"box": WORD},
        {"box": [200, 365, 200, 30]},  # right above: the label must clear this one too
        *({"box": [500, y, 100, 20]} for y in range(0, 220, 20)),  # up to the page's top
    )
    long = "a much longer explanation of this word"
    place_hints(app, sheet, ([WORD], long), ([[500, 200, 100, 20]], long))
    ink.open_sheet(sheet)
    steps(page, *press("touch", [300, 415]))
    free = label(page).or_(page.locator(".hint-text")).first.bounding_box()
    assert free
    icons = page.locator("button.sound")
    for n in (0, 1):
        icon = icons.nth(n).bounding_box()
        assert icon
        assert free["x"] + free["width"] > icon["x"]  # it would have covered the icon
        assert free["y"] + free["height"] <= icon["y"] + 0.5
    second = icons.nth(1).bounding_box()
    assert second
    assert second["y"] - (free["y"] + free["height"]) < 3  # just enough
    steps(page, *press("touch", [550, 210]))
    stuck = page.locator(".hint-text").bounding_box()  # the first label has closed
    assert stuck
    assert stuck["y"] + stuck["height"] == pytest.approx(click_at(page, 0, 200)[1], abs=2)


def test_a_label_never_moves_over_its_own_words(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    place(app, sheet, {"box": [200, 75, 40, 30]})  # its icon lies where the label opens
    place_hints(app, sheet, ([[200, 20, 200, 30]], "the cup"))  # no room above: below its words
    ink.open_sheet(sheet)
    steps(page, *press("touch", [300, 35]))
    box = label(page).bounding_box()
    icon = page.locator("button.sound").bounding_box()
    assert box
    assert icon
    assert box["y"] < icon["y"] + icon["height"]  # it covers the icon, moving up would clear it
    assert box["y"] >= click_at(page, 0, 50)[1]


# -- one thing at a time ------------------------------------------------------------------------


def test_an_audio_bar_and_a_sound_pause_each_other(page: Page, app: App, ink: Ink) -> None:
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD})
    folder = app.data / "sheets" / sheet["id"]
    bar = {"id": "a" * 12, "page": sheet["pages"][0]["id"], "x": 100, "y": 900}
    shutil.copy(FIXTURES / "silence.mp3", folder / f"audio-{bar['id']}.mp3")
    (folder / "audio.json").write_text(json.dumps({"items": [bar]}))
    ink.open_sheet(sheet)
    tap(page, *ICON)
    wait_playing(page)
    page.get_by_role("button", name="Play audio").click()
    expect(page.get_by_role("button", name="Pause audio")).to_be_visible()
    expect(rest(page)).to_be_visible()
    tap(page, *ICON)
    expect(on(page)).to_be_visible()
    expect(page.get_by_role("button", name="Play audio")).to_be_visible()
    wait_playing(page, 0.65)


@pytest.fixture
def mic_sheet(page: Page, app: App, ink: Ink) -> dict[str, Any]:
    page.add_init_script(PLAYERS)
    page.add_init_script(FAKE_MIC)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD})
    recorder = {"id": "b" * 12, "page": sheet["pages"][0]["id"], "x": 100, "y": 900}
    folder = app.data / "sheets" / sheet["id"]
    (folder / "recorders.json").write_text(json.dumps({"items": [recorder]}))
    ink.open_sheet(sheet)
    if page.evaluate("typeof MediaRecorder === 'undefined'"):  # agent ADR 0044
        pytest.skip("this browser build has no MediaRecorder")
    return sheet


def test_nothing_plays_from_record_to_the_end_of_stopping_and_a_replay_pauses_a_sound(
    page: Page, mic_sheet: dict[str, Any]
) -> None:
    tap(page, *ICON)
    wait_playing(page)
    page.evaluate("window.micDelay = 500")
    page.get_by_role("button", name="Record", exact=True).click()
    expect(rest(page)).to_be_visible()  # stopped before the microphone is there
    steps(page, *press("touch", ICON))  # while it is asked for
    page.get_by_role("button", name="Pause recording").wait_for()
    steps(page, *press("touch", ICON))
    page.get_by_role("button", name="Pause recording").click()
    page.get_by_role("button", name="Resume recording").wait_for()
    steps(page, *press("touch", ICON))  # a paused recording still counts
    expect(rest(page)).to_be_visible()
    assert plays(page) == 1
    page.get_by_role("button", name="Stop recording").click()
    page.get_by_role("button", name="Listen back").wait_for()
    tap(page, *ICON)
    expect(on(page)).to_be_visible()
    page.get_by_role("button", name="Listen back").click()
    expect(rest(page)).to_be_visible()
    tap(page, *ICON)
    expect(page.get_by_role("button", name="Listen back")).to_be_visible()  # the replay paused


def test_a_refused_microphone_and_a_sheet_left_while_it_is_asked_free_the_sounds(
    page: Page, mic_sheet: dict[str, Any], ink: Ink
) -> None:
    page.evaluate(
        "() => { window.real = MediaDevices.prototype.getUserMedia;"
        " MediaDevices.prototype.getUserMedia = async () => {"
        " throw new DOMException('no', 'NotAllowedError'); }; }"
    )
    page.get_by_role("button", name="Record", exact=True).click()
    expect(page.locator(".recorder .transcript")).to_contain_text("NotAllowedError")
    tap(page, *ICON)
    expect(on(page)).to_be_visible()
    page.evaluate("() => { MediaDevices.prototype.getUserMedia = window.real; }")
    page.evaluate("window.micDelay = 60000")  # the answer never comes before the sheet is left
    page.get_by_role("button", name="Record", exact=True).click()
    expect(page.locator(".recorder")).to_contain_text("Asking for the microphone")
    page.evaluate("() => { location.hash = '#/'; }")
    page.wait_for_selector("li.sheet")
    ink.open_sheet(mic_sheet)
    tap(page, *ICON)
    expect(on(page)).to_be_visible()


@pytest.mark.parametrize("fails", ["constructor", "start"])
def test_a_media_recorder_that_throws_is_like_a_refused_microphone(
    page: Page, mic_sheet: dict[str, Any], fails: str
) -> None:
    page.evaluate(
        """(fails) => {
          const fail = () => { throw new DOMException('no', 'NotSupportedError'); };
          if (fails === 'start') MediaRecorder.prototype.start = fail;
          else window.MediaRecorder = class { static isTypeSupported() { return true; }
            constructor() { fail(); } };
        }""",
        fails,
    )
    panel = page.locator(".recorder")
    panel.get_by_role("button", name="Record").click()
    expect(panel.locator(".transcript")).to_have_text(
        "The microphone is not available (NotSupportedError)."
    )
    expect(panel.get_by_role("button", name="Record")).to_be_visible()
    live = "window.streams.flatMap((s) => s.getTracks()).filter((t) => t.readyState === 'live')"
    assert page.evaluate(live + ".length") == 0
    steps(page, *press("touch", ICON))
    wait_playing(page)  # the sounds are free again


def test_leaving_the_sheet_stops_the_sound_and_forgets_the_slow_turn(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    tap(page, *ICON)
    wait_playing(page)
    page.evaluate("() => { location.hash = '#/'; }")
    page.wait_for_selector("li.sheet")
    assert page.evaluate("window.players[0].paused && !window.players[0].getAttribute('src')")
    page.evaluate("(id) => { location.hash = '#/sheet/' + id; }", sheet["id"])
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    tap(page, *ICON)
    wait_playing(page, 1)


def test_deleting_the_page_stops_its_sound(page: Page, app: App, ink: Ink) -> None:
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    app.client.post(f"/api/sheets/{sheet['id']}/pages")
    place(app, sheet, {"box": WORD})
    ink.open_sheet(sheet)
    tap(page, *ICON)
    wait_playing(page)
    page.get_by_role("button", name="Delete page 1").click()
    expect(page.locator(".page")).to_have_count(1)
    assert page.evaluate("window.players[0].paused")


# -- a changed list, and a public sheet ---------------------------------------------------------


def away_and_back(page: Page, change: Callable[[], None]) -> None:
    """The tab sleeps, its socket closes, the sheet changes, the tab wakes up."""
    page.wait_for_selector("body[data-live='yes']", state="attached")
    page.evaluate(HIDE_JS)
    page.wait_for_selector("body[data-live='no']", state="attached")
    change()
    page.evaluate(SHOW_JS)


def test_a_new_list_keeps_a_sound_that_is_still_there_playing_and_the_keyboard_on_it(
    page: Page, app: App, sheet: dict[str, Any]
) -> None:
    rest(page, 2).focus()
    page.keyboard.press("Enter")
    wait_playing(page)
    low = {"box": LOW, "id": f"{1:012x}"}
    away_and_back(page, lambda: place(app, sheet, low, {"box": WORD, "id": "c" * 12}, low))
    expect(on(page, 1)).to_be_focused(timeout=15000)  # the same sound, now the first
    expect(rest(page, 2)).to_be_visible()
    assert page.evaluate("!window.players[0].paused && window.plays.length === 1")
    away_and_back(page, lambda: place(app, sheet, {"box": WORD, "id": "c" * 12}))
    expect(page.locator("button.sound")).to_have_count(1, timeout=15000)
    expect(rest(page)).to_be_visible()
    assert page.evaluate("window.players[0].paused")


def test_a_sheet_without_sounds_shows_them_after_the_socket_opens_again(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    away_and_back(page, lambda: place(app, sheet, {"box": WORD}))
    expect(rest(page)).to_be_visible(timeout=15000)
    tap(page, *ICON)
    expect(on(page)).to_be_visible()
