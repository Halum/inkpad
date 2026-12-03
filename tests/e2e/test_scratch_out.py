"""Scratch-out: a zigzag over ink erases it, like Scribble on iPad."""

import json
from typing import Any

import pytest
from playwright.sync_api import Page

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.handwriting import cursive, dense, earlier_ink, run_on, scratch, word_ink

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
    ink.draw(dense(ZIGZAG))
    ink.wait_strokes(sheet, 0)
    ink.wait_for(lambda: erased(app, sheet) == [word_id])
    page.wait_for_timeout(300)
    assert ink.strokes(sheet) == []


def test_zigzag_on_empty_paper_stays_as_ink(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw(dense(ZIGZAG))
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
    ink.draw(dense(ZIGZAG_BOTH))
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
    ink.draw(dense(ZIGZAG))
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


# Issue 53: "ung" written in one stroke that runs past the last letter. Only its first leg clips
# the letter before it, the rest lies on blank paper, so it is writing, never a scratch-out.
# The shapes (leg, legs, tilt, drift) pass the zigzag rule; the old coverage test erased the "n".
RUN_ON = [(60, 5, 10, 19.8), (60, 6, 20, 16.5), (60, 7, 10, 14.1), (80, 6, 20, 16.5)]


@pytest.mark.parametrize("shape", RUN_ON)
def test_writing_that_runs_past_the_last_letter_stays_as_ink(
    ink: Ink, sheet: dict[str, Any], shape: tuple[int, int, int, float]
) -> None:
    leg, legs, tilt, drift = shape
    ink.draw(cursive("n", 785, 500, 40, 5.5))
    ink.wait_strokes(sheet, 1)
    ink.draw(run_on(823, 500, leg=leg, legs=legs, tilt=tilt, drift=drift))
    ink.wait_strokes(sheet, 2)


def test_a_zigzag_over_a_written_word_still_erases_it(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw(cursive("nun", 540, 500, 40, 11))
    ink.draw(cursive("ung", 650, 500, 40, 11))
    ink.wait_strokes(sheet, 2)
    ink.draw(scratch(530, 480, 230, 9, 8))
    ink.wait_strokes(sheet, 0)


def debug_text(page: Page) -> str:
    return page.locator("#debug pre").text_content() or ""


def scratch_lines(page: Page) -> list[str]:
    return [ln for ln in debug_text(page).splitlines() if "scratch-check" in ln]


def test_a_scratch_out_logs_its_metrics_and_points(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Debug", exact=True).click()
    ink.draw(word_ink(300, 500, 100))
    ink.wait_strokes(sheet, 1)
    ink.draw(scratch(290, 490, 120, 6, 4))
    ink.wait_strokes(sheet, 0)
    (line,) = scratch_lines(page)
    for part in (
        "verdict=scratch-out",
        "legs=6",
        "meanLeg=",
        "onAxis=",
        "ink=1.00",
        "targets=1",
        "pts=[[290,",
    ):
        assert part in line


def test_a_run_on_that_fails_the_ink_check_logs_why(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Debug", exact=True).click()
    ink.draw(cursive("n", 785, 500, 40, 5.5))
    ink.wait_strokes(sheet, 1)
    ink.draw(run_on(823, 500, leg=60, legs=5, tilt=10, drift=19.8))
    ink.wait_strokes(sheet, 2)
    (line,) = scratch_lines(page)
    assert "verdict=ink" in line
    assert "over=" in line
    assert "covered=1" in line
    assert "targets=0" in line
    assert "ink=0." in line  # a share below SCRATCH_INK


def test_a_long_scratch_log_line_stays_under_16_kib(
    page: Page, ink: Ink, sheet: dict[str, Any]
) -> None:
    page.get_by_role("button", name="Debug", exact=True).click()
    ink.draw(word_ink(300, 500, 100))
    ink.wait_strokes(sheet, 1)
    ink.draw(scratch(290, 490, 120, 800, 0.01))
    ink.wait_strokes(sheet, 0)
    (line,) = scratch_lines(page)
    assert 1000 < len(line) < 16 * 1024


# A normal scratch overshoots the word (issue 53 review): 40 units past both ends, or a vertical
# zigzag across it. Drawn with pen-like points, much of it lies off the ink and it still erases.
def test_a_scratch_overshooting_the_word_by_40_units_erases_it(
    ink: Ink, sheet: dict[str, Any]
) -> None:
    ink.draw(word_ink(300, 520, 100, 20))
    ink.wait_strokes(sheet, 1)
    corners = [[260 if i % 2 == 0 else 440, 495 + 50 * i / 7] for i in range(8)]
    ink.draw(dense(corners))
    ink.wait_strokes(sheet, 0)


def test_a_vertical_zigzag_across_a_word_erases_it(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw(word_ink(300, 520, 100, 20))
    ink.wait_strokes(sheet, 1)
    corners = [[300 + 100 * i / 7, 540 + 30 if i % 2 else 500 - 30] for i in range(8)]
    ink.draw(dense(corners))
    ink.wait_strokes(sheet, 0)


# The two real cases of issue 53, by the bounds in the debug logs.
def test_the_logged_run_on_at_823_to_922_stays_ink(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw(cursive("n", 785, 500, 40, 5.5))  # the letter at x 785 to 806
    ink.wait_strokes(sheet, 1)
    ink.draw(run_on(823, 500, leg=60, legs=5, tilt=10, drift=19.8))  # runs on to x 952
    ink.wait_strokes(sheet, 2)


def test_the_logged_run_on_at_626_to_733_stays_ink(ink: Ink, sheet: dict[str, Any]) -> None:
    ink.draw(cursive("n", 585, 500, 40, 5.5))  # the letter at x 585 to 607
    ink.wait_strokes(sheet, 1)
    ink.draw(run_on(626, 500, leg=60, legs=5, tilt=10, drift=5.8))  # runs on to x 733
    ink.wait_strokes(sheet, 2)


@pytest.mark.parametrize(("left", "right"), [(550, 661), (534, 627)])
def test_the_logged_scratches_over_a_written_word_erase_it(
    ink: Ink, sheet: dict[str, Any], left: int, right: int
) -> None:
    for x in range(left - 10, right, 22):  # five letters under the scratch
        ink.draw(cursive("n", x, 1520, 40, 5.5))
    ink.draw(cursive("n", right + 80, 1520, 40, 5.5))  # a letter further right stays
    ink.wait_strokes(sheet, len(range(left - 10, right, 22)) + 1)
    ink.draw(dense([[left if i % 2 == 0 else right, 1549 - 32 * i / 6] for i in range(7)]))
    ink.wait_strokes(sheet, 1)
