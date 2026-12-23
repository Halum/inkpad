"""Clips the server makes (#209, spec #207) reach an open page by themselves."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import Ink
from tests.e2e.test_hints import tap
from tests.e2e.test_sounds import LOW, LOW_ICON, PLAYERS, WORD, on, place, rest, wait_playing


@pytest.fixture
def hold(tmp_path: Path) -> Path:
    """The fake voice answers only once this file is gone."""
    path = tmp_path / "voice.hold"
    path.touch()
    return path


@pytest.fixture
def app(start: Callable[..., App], hold: Path) -> App:
    fake = [sys.executable, str(FIXTURES / "fake_voice.py"), str(hold.with_suffix(""))]
    return start(speech_command=fake)


def test_new_clips_show_by_themselves_and_disturb_neither_a_playing_sound_nor_the_focus(
    page: Page, app: App, ink: Ink, hold: Path
) -> None:
    page.add_init_script(PLAYERS)
    sheet = app.new_sheet()
    place(app, sheet, {"box": WORD})  # this one has its clip, the voice makes the other two
    path = app.data / "sheets" / sheet["id"] / "sounds.json"
    items = json.loads(path.read_text())["items"]
    for n, box in ((1, LOW), (2, [200, 900, 200, 30])):
        items.append(items[0] | {"id": f"{n:012x}", "box": box, "say": f"clip {n}"})
    path.write_text(json.dumps({"items": items}))
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    rest(page).focus()
    page.keyboard.press("Enter")
    wait_playing(page)
    expect(page.locator("button.sound")).to_have_count(1)
    hold.unlink()
    expect(page.locator("button.sound")).to_have_count(3, timeout=15000)
    expect(on(page)).to_be_focused()
    assert page.evaluate("!window.players[0].paused && window.plays.length === 1")
    tap(page, *LOW_ICON)
    wait_playing(page)
    expect(on(page, 2)).to_be_visible()
