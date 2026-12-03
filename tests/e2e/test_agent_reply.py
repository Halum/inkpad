"""Ask Claude reply panel: the agent's final answer at the bottom of the page (agent ADR 0025)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.test_ask_claude import (
    BAR_BOXES_JS,
    FAKE,
    KEY,
    _bar_ask,
    _footer_ask,
    _send,
    _unlock,
)

SEEN = "inkpad:agent-reply-seen:"
TEXT_JS = "document.querySelector('#agent-reply .text')"
WHITE_SPACE_JS = f"getComputedStyle({TEXT_JS}).whiteSpace"
SCROLLS_JS = f"{TEXT_JS}.scrollHeight > {TEXT_JS}.clientHeight"


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY, agent_command=FAKE)


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "gate"
    monkeypatch.setenv("INKPAD_FAKE_GATE", str(path))
    return path


def _panel(page: Page) -> Locator:
    return page.get_by_role("region", name="Reply from Claude")


def _ask(page: Page, kind: str = "check", unlock: bool = False) -> None:
    # the panel may cover the footer button, so only the first request uses it
    button = _footer_ask(page) if unlock else _bar_ask(page)
    button.click()
    _send(page, kind)
    if unlock:
        _unlock(page)


def _sheet_with_reply(
    page: Page,
    app: App,
    ink: Ink,
    monkeypatch: pytest.MonkeyPatch,
    text: str = "Alles gut.\nZweite Zeile.",
) -> dict[str, Any]:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", text)
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    _ask(page, unlock=True)
    expect(_panel(page)).to_be_visible()
    return sheet


def test_a_reply_shows_the_panel_with_its_text_kind_and_line_breaks(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "<b>Alles</b> gut.\nZweite Zeile.")
    ink.open_sheet(app.new_sheet())
    before = page.evaluate(BAR_BOXES_JS)
    _ask(page, "check", unlock=True)
    panel = _panel(page)
    expect(panel).to_be_visible()
    expect(panel.get_by_role("heading", name="Claude")).to_be_visible()
    expect(panel).to_contain_text("Check")
    expect(panel).to_contain_text("<b>Alles</b> gut.")  # text, not markup
    assert panel.locator("b").count() == 0
    wrap = page.evaluate(WHITE_SPACE_JS)
    assert wrap == "pre-wrap"
    assert page.evaluate(BAR_BOXES_JS) == before  # the toolbar did not shift
    box = panel.bounding_box()
    assert box is not None
    viewport = page.viewport_size
    assert viewport is not None
    assert abs(box["y"] + box["height"] - viewport["height"]) < 2  # at the bottom
    close = panel.get_by_role("button", name="Close").bounding_box()
    assert close is not None
    assert close["height"] >= 44


def test_a_long_reply_stays_within_a_third_of_the_screen_and_scrolls(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sheet_with_reply(page, app, ink, monkeypatch, "\n".join(f"Zeile {i}" for i in range(200)))
    box = _panel(page).bounding_box()
    viewport = page.viewport_size
    assert box is not None
    assert viewport is not None
    assert box["height"] <= viewport["height"] / 3 + 2
    assert page.evaluate(SCROLLS_JS)


def test_close_hides_it_and_a_reload_does_not_bring_it_back_but_a_newer_reply_does(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheet = _sheet_with_reply(page, app, ink, monkeypatch)
    _panel(page).get_by_role("button", name="Close").click()
    expect(_panel(page)).to_be_hidden()
    assert page.evaluate("Object.keys(localStorage)").count(SEEN + sheet["id"]) == 1
    page.reload()
    page.wait_for_selector(".caption")
    expect(page.locator("body")).to_have_attribute("data-agent", "idle")
    expect(_panel(page)).to_be_hidden()
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Zweite Antwort.")
    _ask(page)
    expect(_panel(page)).to_contain_text("Zweite Antwort.")


def test_it_hides_while_claude_works_and_when_leaving_the_sheet(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch, gate: Path
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Antwort.")
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    _ask(page, unlock=True)
    expect(page.locator("#glow")).to_be_visible()
    expect(_panel(page)).to_be_hidden()  # working
    gate.write_text("go")
    expect(_panel(page)).to_be_visible()
    _ask(page)  # a new request: working again
    gate.unlink()
    expect(_panel(page)).to_be_hidden()
    gate.write_text("go")
    expect(_panel(page)).to_be_visible()
    page.evaluate("location.hash = '#/'")
    expect(_panel(page)).to_be_hidden()
    expect(_bar_ask(page)).to_have_count(0)


def test_a_failed_run_with_a_reply_shows_both(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_FAIL", "1")
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Ich habe es nicht geschafft.")
    ink.open_sheet(app.new_sheet())
    _ask(page, unlock=True)
    expect(page.get_by_role("alert")).to_contain_text("could not be processed")
    expect(_panel(page)).to_contain_text("Ich habe es nicht geschafft.")
    note = page.get_by_role("alert").bounding_box()
    box = _panel(page).bounding_box()
    assert note is not None
    assert box is not None
    assert note["y"] + note["height"] <= box["y"] + 1  # the notice sits above the panel
