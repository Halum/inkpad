"""Scratch-out: a zigzag over ink erases it, like Scribble on iPad."""

import json
from typing import Any

import pytest
from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.handwriting import cursive, earlier_ink, scratch, word_ink

WORD = [[200, 500], [260, 480], [320, 520], [380, 480], [440, 520], [500, 500]]
WORD2 = [[200, 600], [260, 580], [320, 620], [380, 580], [440, 620], [500, 600]]
ZIGZAG = [[180, 470], [520, 482], [180, 494], [520, 506], [180, 518], [520, 530], [180, 542]]
ZIGZAG_BOTH = [
    [180, 470],
    [520, 490],
    [180, 510],
    [520, 530],
    [180, 550],
    [520, 570],
    [180, 590],
    [520, 610],
    [180, 630],
]
STAR = [[350, 380], [410, 560], [260, 450], [440, 450], [290, 560], [350, 380]]
STAR_OVER_WORD = [[350, 400], [410, 580], [260, 470], [440, 470], [290, 580], [350, 400]]
TOGGLE = "Scratch out to erase"


@pytest.fixture
def sheet(app: App, ink: Ink) -> dict[str, Any]:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    return sheet


def erased(app: App, sheet: dict[str, Any]) -> list[str]:
    path = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    return list(json.loads(path.read_text()).get("erased", []))


def test_zigzag_over_a_stroke_erases_it_and_is_not_saved(
    page: Page, app: App, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw(WORD)
    ink.wait_strokes(sheet, 1)
    word_id = ink.strokes(sheet)[0]["id"]
    ink.draw(ZIGZAG)
    ink.wait_strokes(sheet, 0)
    ink.wait_for(lambda: erased(app, sheet) == [word_id])
    page.wait_for_timeout(300)
    assert ink.strokes(sheet) == []


def test_zigzag_on_empty_paper_stays_as_ink(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw(ZIGZAG)
    ink.wait_strokes(sheet, 1)


def test_a_star_over_a_stroke_stays_as_ink_and_erases_nothing(
    ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw(WORD)
    ink.wait_strokes(sheet, 1)
    ink.draw(STAR_OVER_WORD)
    ink.wait_strokes(sheet, 2)


def test_one_undo_brings_back_both_strokes_and_redo_erases_both(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw(WORD)
    ink.draw(WORD2)
    ink.wait_strokes(sheet, 2)
    ink.draw(ZIGZAG_BOTH)
    ink.wait_strokes(sheet, 0)
    page.get_by_role("button", name="Undo").click()
    ink.wait_strokes(sheet, 2)
    page.get_by_role("button", name="Redo").click()
    ink.wait_strokes(sheet, 0)


def test_toggle_off_keeps_the_zigzag_as_ink_and_survives_a_reload(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    toggle = page.get_by_role("button", name=TOGGLE)
    assert toggle.get_attribute("aria-pressed") == "true"
    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "false"
    ink.draw(WORD)
    ink.wait_strokes(sheet, 1)
    ink.draw(ZIGZAG)
    ink.wait_strokes(sheet, 2)
    page.reload()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    assert page.get_by_role("button", name=TOGGLE).get_attribute("aria-pressed") == "false"


# Small cursive next to earlier ink (letter height, sideways units per leg). The writer lost "ung"
# to a scratch-out (issue 42); a stroke of short legs is writing, never a scratch.
HANDWRITING = [
    ("ung", 40, 4),
    ("ung", 40, 5),
    ("ung", 30, 3),
    ("m", 40, 8),
    ("w", 40, 8),
    ("m", 30, 5),
    ("w", 30, 6),
    ("wu", 40, 5),
    ("nun", 40, 4),
    ("u", 40, 8),
    ("n", 40, 8),
    ("g", 40, 8),
    ("ung", 20, 11.5),
    ("ung", 40, 15),
]


@pytest.mark.parametrize(("letters", "height", "step"), HANDWRITING)
def test_small_cursive_next_to_earlier_ink_stays_as_ink(
    ink: Ink, sheet: dict[str, Any], letters: str, height: int, step: float
) -> None:
    ink.draw(earlier_ink(300, 500, height))
    ink.wait_strokes(sheet, 1)
    ink.draw(cursive(letters, 295, 500, height, step))
    ink.wait_strokes(sheet, 2)


# A real scratch: legs at least as long as a small word is wide, little sideways travel per leg.
SCRATCHES = [
    (40, 4, 6),
    (40, 6, 9),
    (60, 3, 9),
    (60, 8, 9),
    (100, 6, 9),
    (100, 12, 9),
    (200, 8, 14),
    (340, 12, 9),
]


@pytest.mark.parametrize(("width", "pitch", "legs"), SCRATCHES)
def test_a_fast_back_and_forth_over_a_word_erases_it(
    ink: Ink, sheet: dict[str, Any], width: int, pitch: int, legs: int
) -> None:
    ink.draw(word_ink(300, 500, width))
    ink.wait_strokes(sheet, 1)
    ink.draw(scratch(290, 490, width + 20, legs, pitch))
    ink.wait_strokes(sheet, 0)
