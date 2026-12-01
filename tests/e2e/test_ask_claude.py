"""Ask Claude from the page: key dialog, both controls, the working glow on every device."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.conftest import App
from tests.e2e.conftest import CANVAS_RED_JS, Ink

KEY = "an agent key for the browser tests"
FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
STORED = "inkpad:agent-token"
BAR_BOXES_JS = """
[...document.querySelectorAll('#bar .row > *')].map((e) => {
  const r = e.getBoundingClientRect();
  const tenths = [r.left, r.top, r.width, r.height].map((v) => Math.round(v * 10));
  return tenths;
})
"""
GLOW_ANIMATION_JS = "getComputedStyle(document.getElementById('glow')).animationName"


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY, agent_command=FAKE)


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The fake agent holds each run until this file exists."""
    path = tmp_path / "gate"
    monkeypatch.setenv("INKPAD_FAKE_GATE", str(path))
    return path


def _footer_ask(page: Page, nth: int = 0) -> Any:
    return page.locator(".caption").nth(nth).get_by_role("button", name="Ask Claude")


def _bar_ask(page: Page) -> Any:
    return page.locator("#bar").get_by_role("button", name="Ask Claude about this sheet")


def _unlock(page: Page, key: str = KEY) -> None:
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Agent key").fill(key)
    dialog.get_by_role("button", name="Unlock").click()


def _send(page: Page, kind: str = "check", note: str = "") -> None:
    """Fill in the request dialog (check, make or update, optional note) and send it."""
    dialog = page.get_by_role("dialog", name="Request to Claude")
    expect(dialog).to_be_visible()
    dialog.get_by_role("radio", name=kind.capitalize()).check()
    if note:
        dialog.get_by_label("Note").fill(note)
    dialog.get_by_role("button", name="Send").click()


def _two_pages(app: App, ink: Ink) -> dict[str, Any]:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    ink.open_sheet(sheet)
    return dict(sheet)


def _requests(app: App, sheet: dict[str, Any]) -> list[dict[str, Any]]:
    folder = app.data / "sheets" / sheet["id"] / "requests"
    files = sorted(p for p in folder.glob("*.json") if "result" not in p.name)
    return [json.loads(p.read_text()) for p in files]


def test_first_press_asks_for_the_key_and_a_wrong_key_says_so(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    ink.open_sheet(app.new_sheet())
    _footer_ask(page).click()
    _send(page)
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    _unlock(page, "not the key")
    expect(dialog.get_by_role("alert")).to_have_text("That key is not right.")
    expect(dialog).to_be_visible()
    assert page.evaluate(f"localStorage.getItem('{STORED}')") is None


def test_the_right_key_stores_a_token_and_starts_the_check(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    _footer_ask(page).click()
    _send(page)
    _unlock(page)
    expect(page.get_by_role("dialog")).to_be_hidden()
    assert len(page.evaluate(f"localStorage.getItem('{STORED}')")) == 64
    expect(_footer_ask(page)).to_be_disabled()
    gate.write_text("go")
    expect(_footer_ask(page)).to_be_enabled()
    assert [r["kind"] for r in _requests(app, sheet)] == ["check"]
    # The next press needs no key: the stored token is enough.
    gate.unlink()
    _footer_ask(page).click()
    _send(page)
    expect(page.get_by_role("dialog")).to_be_hidden()
    expect(_footer_ask(page)).to_be_disabled()
    gate.write_text("go")
    expect(_footer_ask(page)).to_be_enabled()
    assert len(_requests(app, sheet)) == 2


def test_a_token_the_server_does_not_know_asks_for_the_key_again(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    ink.open_sheet(app.new_sheet())
    page.evaluate(f"localStorage.setItem('{STORED}', '{'0' * 64}')")
    _footer_ask(page).click()
    _send(page)
    expect(page.get_by_role("dialog")).to_be_visible()
    assert page.evaluate(f"localStorage.getItem('{STORED}')") is None


def test_the_page_control_names_its_page_and_the_toolbar_control_the_sheet(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    sheet = _two_pages(app, ink)
    expect(_footer_ask(page, 1)).to_have_accessible_name("Ask Claude about page 2")
    _footer_ask(page, 1).click()
    _send(page)
    _unlock(page)
    expect(_footer_ask(page, 1)).to_be_disabled()
    gate.write_text("go")
    expect(_footer_ask(page, 1)).to_be_enabled()
    gate.unlink()
    _bar_ask(page).click()
    _send(page)
    expect(_bar_ask(page)).to_be_disabled()
    gate.write_text("go")
    expect(_bar_ask(page)).to_be_enabled()
    first, second = _requests(app, sheet)
    assert first["page"] == sheet["pages"][1]["id"]
    assert "page" not in second


def test_while_working_every_control_on_every_device_is_off_and_the_glow_shows(
    page: Page, other: Ink, app: App, ink: Ink, gate: Path
) -> None:
    sheet = _two_pages(app, ink)
    other.open_sheet(sheet)
    expect(page.locator("#glow")).to_be_hidden()
    before = page.evaluate(BAR_BOXES_JS)
    _footer_ask(page).click()
    _send(page)
    _unlock(page)
    for device in (page, other.page):
        expect(device.locator("#glow")).to_be_visible()
        expect(_bar_ask(device)).to_be_disabled()
        expect(_footer_ask(device, 0)).to_be_disabled()
        expect(_footer_ask(device, 1)).to_be_disabled()
        assert device.evaluate(GLOW_ANIMATION_JS) != "none"
    assert page.evaluate(BAR_BOXES_JS) == before  # the toolbar did not shift
    late = other.page.context.new_page()  # a device that opens mid-run is told at once
    late.goto(f"/#/sheet/{sheet['id']}")
    expect(late.locator("#glow")).to_be_visible()
    expect(_bar_ask(late)).to_be_disabled()
    gate.write_text("go")
    for device in (page, other.page, late):
        expect(device.locator("#glow")).to_be_hidden()
        expect(_bar_ask(device)).to_be_enabled()
        expect(_footer_ask(device, 1)).to_be_enabled()
    assert page.evaluate(BAR_BOXES_JS) == before
    ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) > 0)  # the marks arrived as the red layer


LAYOUT_JS = """
[...document.querySelectorAll('#bar .row > *, .caption, .caption button, .caption span')]
  .filter((e) => e.getClientRects().length)
  .map((e) => {
    const r = e.getBoundingClientRect();
    return [e.tagName, ...[r.left, r.top, r.width, r.height].map((v) => Math.round(v * 10))];
  })
"""
NO_SOCKET_JS = "window.WebSocket = class { close() {} send() {} }"


def test_nothing_moves_when_the_socket_reports_the_agent_state(
    browser: Browser, page: Page, app: App
) -> None:
    """The controls are in place from the first render, before any socket message."""
    sheet = app.new_sheet("Same name")
    app.client.post(f"/api/sheets/{sheet['id']}/pages")
    deaf = browser.new_context(
        viewport={"width": 820, "height": 1180}, base_url=f"http://127.0.0.1:{app.port}"
    )
    try:
        silent = deaf.new_page()
        silent.add_init_script(NO_SOCKET_JS)  # never connects, so no agent message ever arrives
        silent.goto(f"/#/sheet/{sheet['id']}")
        silent.wait_for_selector(".caption")
        expect(_bar_ask(silent)).to_be_visible()
        expect(_footer_ask(silent, 1)).to_be_visible()
        page.goto(f"/#/sheet/{sheet['id']}")
        page.wait_for_selector(".caption")
        expect(page.locator("body")).to_have_attribute("data-agent", "idle")  # message arrived
        assert page.evaluate(LAYOUT_JS) == silent.evaluate(LAYOUT_JS)
    finally:
        deaf.close()


def test_reduced_motion_gets_a_static_glow(
    browser: Browser, app: App, ink: Ink, gate: Path
) -> None:
    sheet = app.new_sheet()
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        base_url=f"http://127.0.0.1:{app.port}",
        reduced_motion="reduce",
    )
    quiet = context.new_page()
    quiet.goto(f"/#/sheet/{sheet['id']}")
    ink.open_sheet(sheet)
    _footer_ask(ink.page).click()
    _send(ink.page)
    _unlock(ink.page)
    expect(quiet.locator("#glow")).to_be_visible()
    assert quiet.evaluate(GLOW_ANIMATION_JS) == "none"
    assert ink.page.evaluate(GLOW_ANIMATION_JS) != "none"
    gate.write_text("go")
    context.close()


def test_a_failed_run_says_so_and_the_button_works_again(
    page: Page, other: Ink, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_FAIL", "1")
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    other.open_sheet(sheet)
    _footer_ask(page).click()
    _send(page)
    _unlock(page)
    for device in (page, other.page):
        expect(device.get_by_role("alert")).to_contain_text("could not be processed")
        expect(device.locator("#glow")).to_be_hidden()
        expect(_footer_ask(device)).to_be_enabled()
        expect(_bar_ask(device)).to_be_enabled()
    monkeypatch.delenv("INKPAD_FAKE_FAIL")
    _footer_ask(page).click()  # works again, and the notice goes away
    _send(page)
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(_footer_ask(page)).to_be_enabled()
    assert len(_requests(app, sheet)) == 2


def test_the_dialog_offers_check_make_and_update_and_sends_the_choice_with_the_note(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    sheet = _two_pages(app, ink)
    second = sheet["pages"][1]["id"]
    _footer_ask(page, 1).click()
    dialog = page.get_by_role("dialog", name="Request to Claude")
    expect(dialog.get_by_role("radio")).to_have_count(3)
    expect(dialog.get_by_role("radio", name="Check")).to_be_checked()
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    assert not (app.data / "sheets" / sheet["id"] / "requests").exists()  # cancelled: nothing sent
    for first, (kind, note) in enumerate(
        (("update", "make page 2 a vocabulary list"), ("make", "ten pages of verbs"))
    ):
        _footer_ask(page, 1).click()
        _send(page, kind, note)
        if first == 0:  # no token yet: the key comes after the request
            _unlock(page)
        expect(_footer_ask(page, 1)).to_be_disabled()  # the run holds at the gate
        gate.write_text("go")
        expect(_footer_ask(page, 1)).to_be_enabled()
        gate.unlink()
    update, make = _requests(app, sheet)
    assert (update["kind"], update["note"], update["page"]) == (
        "update",
        "make page 2 a vocabulary list",
        second,
    )
    assert (make["kind"], make["note"]) == ("make", "ten pages of verbs")
    assert "page" not in make  # a make is about the whole sheet


def test_a_make_adds_pages_that_show_up_without_a_reload(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    changes = app.data / "changes.json"
    layout = [{"kind": "text", "x": 100, "y": 200, "text": "Übung", "size": 48}]
    changes.write_text(json.dumps({"ops": [{"op": "add_page", "layout": layout}]}))
    expect(page.locator(".caption")).to_have_count(1)
    _footer_ask(page).click()
    _send(page, "make", "changes:" + str(changes))
    _unlock(page)
    gate.write_text("go")
    expect(page.locator(".caption")).to_have_count(2, timeout=10000)


def test_a_replaced_background_shows_on_an_open_page_without_a_reload(
    page: Page, app: App, ink: Ink, gate: Path
) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    ink.open_sheet(sheet)
    changes = app.data / "changes.json"
    shown: list[str | None] = []
    for text in ("eins", "zwei"):
        item = [{"kind": "text", "x": 100, "y": 200, "text": text, "size": 48}]
        changes.write_text(
            json.dumps({"ops": [{"op": "set_background", "page": first, "layout": item}]})
        )
        _footer_ask(page).click()
        _send(page, "update", "changes:" + str(changes))
        if not shown:
            _unlock(page)
        expect(_footer_ask(page)).to_be_disabled()
        gate.write_text("go")
        expect(_footer_ask(page)).to_be_enabled()
        gate.unlink()
        img = page.locator(".page img").first
        if shown:
            expect(img).not_to_have_attribute("src", shown[0] or "", timeout=10000)
        else:
            expect(img).to_be_visible(timeout=10000)
        shown.append(img.get_attribute("src"))
