"""A page with audio shows a small player in its footer (agent ADR 0027)."""

import shutil
from typing import Any

from playwright.sync_api import Locator, Page, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import Ink

TONE_SECONDS = 12  # tests/fixtures/tone.mp3


def _sheet_with_audio_on_page_two(app: App) -> dict[str, Any]:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    pid = sheet["pages"][1]["id"]
    shutil.copy(FIXTURES / "tone.mp3", app.data / "sheets" / sheet["id"] / f"audio-{pid}.mp3")
    return dict(sheet)


def _time(page: Page, nth: int = 0) -> float:
    return float(
        page.evaluate("(n) => document.querySelectorAll('.slot audio')[n].currentTime", nth)
    )


def _paused(page: Page, nth: int = 0) -> bool:
    return bool(page.evaluate("(n) => document.querySelectorAll('.slot audio')[n].paused", nth))


def _open(page: Page, app: App, ink: Ink) -> Locator:
    ink.open_sheet(_sheet_with_audio_on_page_two(app))
    footer = page.locator(".caption").nth(1)
    expect(footer.get_by_role("button", name="Play audio")).to_be_visible()
    page.wait_for_function("() => document.querySelectorAll('.slot audio')[0]?.readyState >= 1")
    return footer


def test_player_is_only_on_the_page_with_audio(page: Page, app: App, ink: Ink) -> None:
    _open(page, app, ink)
    assert page.locator(".caption").nth(0).get_by_role("button", name="Play audio").count() == 0
    assert page.locator(".slot audio").count() == 1
    assert page.locator("audio").first.get_attribute("preload") == "metadata"
    for name in ["Play audio", "Back 5 seconds", "Forward 5 seconds", "Stop"]:
        box = page.locator(".caption").nth(1).get_by_role("button", name=name).bounding_box()
        assert box is not None
        assert box["width"] >= 44, (name, box)
        assert box["height"] >= 44, (name, box)
    expect(page.locator(".caption .time")).to_have_text(f"0:00 / 0:{TONE_SECONDS:02d}")


def test_play_pause_forward_back_and_stop(page: Page, app: App, ink: Ink) -> None:
    footer = _open(page, app, ink)
    play = footer.get_by_role("button", name="Play audio")
    play.click()
    expect(footer.get_by_role("button", name="Pause audio")).to_be_visible()
    assert not _paused(page)
    footer.get_by_role("button", name="Pause audio").click()
    expect(footer.get_by_role("button", name="Play audio")).to_be_visible()
    assert _paused(page)

    page.evaluate("() => { document.querySelectorAll('.slot audio')[0].currentTime = 0; }")
    forward = footer.get_by_role("button", name="Forward 5 seconds")
    back = footer.get_by_role("button", name="Back 5 seconds")
    forward.click()
    page.wait_for_function("() => document.querySelectorAll('.slot audio')[0].currentTime > 4.9")
    assert 4.9 < _time(page) < 5.2
    forward.click()
    forward.click()
    page.wait_for_function(
        "(d) => document.querySelectorAll('.slot audio')[0].currentTime >= d - 0.5",
        arg=TONE_SECONDS,
    )
    assert _time(page) <= TONE_SECONDS + 0.1  # clamped at the end
    back.click()
    page.wait_for_function(
        "(d) => document.querySelectorAll('.slot audio')[0].currentTime < d - 4", arg=TONE_SECONDS
    )
    page.evaluate("() => { document.querySelectorAll('.slot audio')[0].currentTime = 2; }")
    back.click()
    page.wait_for_function(
        "() => document.querySelectorAll('.slot audio')[0].currentTime === 0"
    )  # clamped at 0

    play.click()
    expect(footer.get_by_role("button", name="Pause audio")).to_be_visible()
    footer.get_by_role("button", name="Stop").click()
    expect(footer.get_by_role("button", name="Play audio")).to_be_visible()
    assert _paused(page)
    assert _time(page) == 0


def test_the_footer_does_not_move_when_the_audio_loads_or_plays(
    page: Page, app: App, ink: Ink
) -> None:
    footer = _open(page, app, ink)

    def doc_box() -> list[float]:  # the click may scroll, so measure in document coordinates
        return list(
            footer.evaluate(
                "(e) => { const r = e.getBoundingClientRect();"
                " return [r.left, r.top + scrollY, r.width, r.height]; }"
            )
        )

    before = doc_box()
    toolbar = page.locator("#bar").bounding_box()
    footer.get_by_role("button", name="Play audio").click()
    page.wait_for_timeout(600)
    assert doc_box() == before
    assert page.locator("#bar").bounding_box() == toolbar


def test_leaving_the_sheet_pauses_and_drops_the_audio(page: Page, app: App, ink: Ink) -> None:
    footer = _open(page, app, ink)
    footer.get_by_role("button", name="Play audio").click()
    expect(footer.get_by_role("button", name="Pause audio")).to_be_visible()
    page.evaluate(
        "() => { window.__a = document.querySelectorAll('.slot audio')[0]; location.hash = '#/'; }"
    )
    page.wait_for_selector(".slot", state="detached")
    assert page.evaluate("() => window.__a.paused && !window.__a.getAttribute('src')")


def test_a_page_without_audio_has_no_player(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    assert page.locator(".player, .slot audio").count() == 0


def test_playing_one_page_pauses_the_other(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    for p in sheet["pages"]:
        shutil.copy(
            FIXTURES / "tone.mp3", app.data / "sheets" / sheet["id"] / f"audio-{p['id']}.mp3"
        )
    ink.open_sheet(sheet)
    first = page.locator(".caption").nth(0)
    second = page.locator(".caption").nth(1)
    first.get_by_role("button", name="Play audio").click()
    expect(first.get_by_role("button", name="Pause audio")).to_be_visible()
    second.get_by_role("button", name="Play audio").click()
    expect(second.get_by_role("button", name="Pause audio")).to_be_visible()
    expect(first.get_by_role("button", name="Play audio")).to_be_visible()
    assert _paused(page, 0)
    assert not _paused(page, 1)


def test_the_end_of_the_track_shows_play_again(page: Page, app: App, ink: Ink) -> None:
    footer = _open(page, app, ink)
    page.evaluate(
        "() => { const a = document.querySelectorAll('.slot audio')[0];"
        " a.currentTime = a.duration - 0.4; }"
    )
    footer.get_by_role("button", name="Play audio").click()
    page.wait_for_function("() => document.querySelectorAll('.slot audio')[0].ended")
    expect(footer.get_by_role("button", name="Play audio")).to_be_visible()
