"""Debug flags: quiet debug view, the Flag button and the log window saved around a flag."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.test_agent_reply import _ask, _panel
from tests.e2e.test_ask_claude import FAKE
from tests.e2e.test_debug_mode import BOXES_JS

STROKE = [[100, 300], [300, 320], [500, 340]]

STUB_BEACON_JS = """
(failFirst) => {
  window.__beacons = [];
  let first = true;
  navigator.sendBeacon = (url, blob) => {
    window.__beacons.push(blob);
    const ok = !(failFirst && first);
    first = false;
    return ok;
  };
}
"""
HIDE_JS = """
() => {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
  document.dispatchEvent(new Event('visibilitychange'));
}
"""
# Counts the uploads that failed in the page: its retry timer starts only then.
COUNT_FAILED_JS = """
() => {
  window.__failed = 0;
  const real = window.fetch.bind(window);
  window.fetch = (url, init) => {
    const reply = real(url, init);
    if (String(url).includes('debug-log')) reply.catch(() => window.__failed++);
    return reply;
  };
}
"""
BEACONS_JS = """
async () => Promise.all(window.__beacons.map(async (b) => (
  { size: b.size, type: b.type, body: JSON.parse(await b.text()) }
)))
"""
FLOOD_JS = """
(n) => {
  const el = document.querySelector('.page');
  for (let i = 0; i < n; i++)
    el.dispatchEvent(new PointerEvent('pointerdown', { pointerType: 'touch', pointerId: 1 }));
}
"""
TOGGLE_JS = """
(n) => {
  const b = document.querySelector('button[aria-label=Debug]');
  for (let i = 0; i < n; i++) { b.click(); b.click(); }
}
"""
FLAG_JS = """
(n) => {
  const b = [...document.querySelectorAll('#debug button')].find((x) => x.textContent === 'Flag');
  for (let i = 0; i < n; i++) b.click();
}
"""


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    # the fake agent, so a Claude reply panel can be shown in the same app
    return start(agent_command=FAKE)


def flag_files(app: App) -> list[Any]:
    folder = app.debug / "flags"
    return sorted(folder.glob("*.json")) if folder.exists() else []


def wait_files(ink: Ink, app: App, count: int, timeout: float = 5.0) -> list[Any]:
    ink.wait_for(lambda: len(flag_files(app)) >= count, timeout)
    return flag_files(app)


def debug_on(page: Page, app: App, ink: Ink, clock: bool = True) -> None:
    if clock:
        page.clock.install()
    ink.open_sheet(app.new_sheet())
    page.get_by_role("button", name="Debug", exact=True).click()


def test_hide_gives_a_quiet_bar_and_logging_goes_on(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink, clock=False)
    before = page.evaluate(BOXES_JS)
    button = page.get_by_role("button", name="Debug", exact=True)
    panel, bar = page.locator("#debug"), page.locator("#debug-bar")
    expect(panel.get_by_role("button", name="Flag")).to_be_visible()
    expect(bar).to_be_hidden()

    panel.get_by_role("button", name="Hide").click()
    expect(panel).to_be_hidden()
    expect(bar).to_be_visible()
    assert page.evaluate("localStorage.getItem('inkpad.debug')") == "quiet"
    assert button.get_attribute("aria-pressed") == "true"
    page.get_by_role("button", name="Show").click()
    for name in ("Copy", "Save", "Clear", "Flag", "Hide"):
        box = panel.get_by_role("button", name=name, exact=True).bounding_box()
        assert box is not None
        assert box["width"] >= 44
        assert round(box["height"]) == 44
    panel.get_by_role("button", name="Hide").click()
    for name in ("Flag", "Show"):
        box = bar.get_by_role("button", name=name).bounding_box()
        assert box is not None
        assert box["width"] >= 44
        assert round(box["height"]) == 44
    events = page.evaluate("getComputedStyle(document.querySelector('#debug-bar')).pointerEvents")
    assert events == "none"

    ink.draw(STROKE, kind="mouse")
    page.wait_for_timeout(300)
    assert "committed" not in (bar.text_content() or "")  # no log lines in quiet
    assert page.evaluate(BOXES_JS) == before

    bar.get_by_role("button", name="Show").click()
    expect(panel).to_be_visible()
    assert "committed" in (panel.locator("pre").text_content() or "")  # logged while quiet
    assert page.evaluate("localStorage.getItem('inkpad.debug')") == "1"


def test_quiet_survives_a_reload_and_off_clears_it(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink, clock=False)
    page.locator("#debug").get_by_role("button", name="Hide").click()
    page.reload()
    page.wait_for_selector(".page canvas")
    expect(page.locator("#debug-bar")).to_be_visible()
    expect(page.locator("#debug")).to_be_hidden()
    button = page.get_by_role("button", name="Debug", exact=True)
    assert button.get_attribute("aria-pressed") == "true"
    button.click()  # off
    expect(page.locator("#debug-bar")).to_be_hidden()
    assert page.evaluate("localStorage.getItem('inkpad.debug')") is None


def test_a_flag_uploads_its_window_after_10_seconds(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink)
    ink.draw(STROKE, kind="mouse")
    page.wait_for_function("document.querySelector('#debug pre').textContent.includes('committed')")
    page.get_by_role("button", name="Flag", exact=True).click()
    assert "flag 1" in (page.locator("#debug pre").text_content() or "")
    ink.draw(STROKE, kind="mouse")
    page.clock.run_for(5000)
    assert flag_files(app) == []  # not before 10 s
    page.clock.run_for(5100)
    (path,) = wait_files(ink, app, 1)
    saved = json.loads(path.read_text("utf-8"))
    msgs = [e["msg"] for e in saved["log"]]
    at = msgs.index("flag 1")
    assert any("committed" in m for m in msgs[:at]), msgs
    assert any("committed" in m for m in msgs[at:]), msgs
    (flag,) = saved["flags"]
    assert flag["n"] == 1
    assert flag["t"] == saved["log"][at]["t"]
    assert isinstance(flag["at"], str)
    assert isinstance(saved["started"], str)
    assert saved["viewport"] == {"w": 820, "h": 1180}
    assert all(flag["t"] - 30000 <= e["t"] <= flag["t"] + 10000 for e in saved["log"])
    expect(page.locator("#debug")).to_contain_text("Flag 1 saved")
    assert list((app.debug).glob("*.json")) == []  # nothing in the plain folder


def test_three_waiting_flags_leave_in_one_file_when_the_page_goes_away(
    page: Page, app: App, ink: Ink
) -> None:
    debug_on(page, app, ink)
    for _ in range(3):
        page.get_by_role("button", name="Flag", exact=True).click()
    page.goto("about:blank")
    (path,) = wait_files(ink, app, 1)
    page.wait_for_timeout(500)
    assert flag_files(app) == [path]
    saved = json.loads(path.read_text("utf-8"))
    assert [f["n"] for f in saved["flags"]] == [1, 2, 3]
    assert {"flag 1", "flag 2", "flag 3"} <= {e["msg"] for e in saved["log"]}


def test_a_flag_still_uploads_when_debug_is_turned_off_or_cleared(
    page: Page, app: App, ink: Ink
) -> None:
    debug_on(page, app, ink)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.get_by_role("button", name="Clear", exact=True).click()
    page.get_by_role("button", name="Debug", exact=True).click()  # off
    page.clock.run_for(10100)
    (path,) = wait_files(ink, app, 1)
    saved = json.loads(path.read_text("utf-8"))
    assert [e["msg"] for e in saved["log"]].count("flag 1") == 1  # Clear kept what the flag needs


def test_a_failed_upload_is_retried_twice_and_a_4xx_is_not(page: Page, app: App, ink: Ink) -> None:
    calls: list[int] = []

    def flaky(route: Route) -> None:
        calls.append(1)
        if len(calls) < 3:
            route.abort()
        else:
            route.continue_()

    page.route("**/api/debug-log", flaky)
    debug_on(page, app, ink)
    page.evaluate(COUNT_FAILED_JS)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.clock.run_for(10100)
    page.wait_for_function("window.__failed === 1", timeout=5000)
    assert len(calls) == 1
    page.clock.run_for(10100)
    page.wait_for_function("window.__failed === 2", timeout=5000)
    assert len(calls) == 2
    page.clock.run_for(10100)
    wait_files(ink, app, 1)
    assert len(calls) == 3
    expect(page.locator("#debug")).to_contain_text("Flag 1 saved")

    page.unroute("**/api/debug-log")
    refused: list[int] = []

    def refuse(route: Route) -> None:
        refused.append(1)
        route.fulfill(status=400, body="{}")

    page.route("**/api/debug-log", refuse)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.clock.run_for(10100)
    expect(page.locator("#debug")).to_contain_text("Flag 2 not saved")
    page.clock.run_for(30000)
    assert len(refused) == 1


def test_flag_stays_clickable_above_a_claude_reply(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Alles gut.\n" * 40)
    ink.open_sheet(app.new_sheet())
    _ask(page, footer=True)
    reply = _panel(page)
    expect(reply).to_be_visible()
    page.get_by_role("button", name="Debug", exact=True).click()
    top = reply.bounding_box()
    assert top is not None
    for view in ("panel", "quiet"):
        flag = page.get_by_role("button", name="Flag", exact=True).locator("visible=true")
        box = flag.bounding_box()
        assert box is not None
        assert box["y"] + box["height"] <= top["y"] + 1
        flag.click()  # fails if the reply panel covers it
        if view == "panel":
            page.locator("#debug").get_by_role("button", name="Hide").click()


def test_beacon_halves_the_entries_when_send_beacon_fails(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink)
    ink.draw(STROKE, kind="mouse")
    ink.draw(STROKE, kind="mouse")
    page.get_by_role("button", name="Flag", exact=True).click()
    page.evaluate(STUB_BEACON_JS, True)
    page.evaluate(HIDE_JS)  # visibilitychange alone, no pagehide
    first, second = page.evaluate(BEACONS_JS)
    assert first["type"] == "application/json"
    log = first["body"]["log"]
    assert len(log) > 3
    assert second["body"]["log"] == log[(len(log) + 1) // 2 :]  # newest half
    assert [f["n"] for f in second["body"]["flags"]] == [1]
    page.evaluate(HIDE_JS)  # the flag is marked sent: nothing more goes out
    assert len(page.evaluate(BEACONS_JS)) == 2


def test_the_memory_log_keeps_5000_entries(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink)
    page.evaluate(TOGGLE_JS, 2600)  # 2600 "debug on" lines
    page.evaluate(TOGGLE_JS, 2600)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.clock.run_for(10100)
    (path,) = wait_files(ink, app, 1)
    log = json.loads(path.read_text("utf-8"))["log"]
    assert len(log) == 5000
    assert "flag 1" in [e["msg"] for e in log[-5:]]  # the newest entries survive


def test_an_upload_is_trimmed_to_240_kib_keeping_the_newest(page: Page, app: App, ink: Ink) -> None:
    sizes: list[int] = []

    def watch(route: Route) -> None:
        sizes.append(len(route.request.post_data_buffer or b""))  # what the page sent
        route.continue_()

    page.route("**/api/debug-log", watch)
    debug_on(page, app, ink)
    page.evaluate(FLOOD_JS, 5100)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.clock.run_for(10100)
    (path,) = wait_files(ink, app, 1)
    assert sizes
    assert sizes[0] <= 240 * 1024
    log = json.loads(path.read_text("utf-8"))["log"]
    assert 0 < len(log) < 5000
    assert "flag 1" in [e["msg"] for e in log[-5:]]  # the newest entries survive


def test_a_beacon_is_trimmed_to_60_kib_keeping_the_newest(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink)
    page.evaluate(FLOOD_JS, 5100)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.evaluate(STUB_BEACON_JS, False)
    page.evaluate(HIDE_JS)
    (beacon,) = page.evaluate(BEACONS_JS)
    assert beacon["size"] <= 60 * 1024
    assert 0 < len(beacon["body"]["log"]) < 5000
    assert "flag 1" in [e["msg"] for e in beacon["body"]["log"][-5:]]


def test_more_than_50_flags_in_a_window_send_the_newest_50(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink)
    page.evaluate(FLAG_JS, 51)
    for _ in range(3):  # a browser may refuse many keepalive uploads at once: the retry covers it
        page.clock.run_for(10100)
        page.wait_for_timeout(1500)
    files = wait_files(ink, app, 51, timeout=10.0)
    assert len(files) == 51  # none answered 400
    counts = {len(json.loads(p.read_text("utf-8"))["flags"]) for p in files}
    assert counts == {50}


def test_an_upload_in_flight_is_not_beaconed_again(page: Page, app: App, ink: Ink) -> None:
    debug_on(page, app, ink)
    page.evaluate(
        "window.__init = null; const real = window.fetch.bind(window); "
        "window.fetch = (url, init) => String(url).includes('debug-log') "
        "? (window.__init = init, new Promise(() => {})) : real(url, init);"
    )
    page.get_by_role("button", name="Flag", exact=True).click()
    page.clock.run_for(10100)
    assert page.evaluate("window.__init.keepalive") is True  # a small upload survives unload
    page.evaluate(STUB_BEACON_JS, False)
    page.evaluate(HIDE_JS)
    assert page.evaluate(BEACONS_JS) == []


def test_the_beacon_fits_the_keepalive_budget_left_by_an_upload_in_flight(
    page: Page, app: App, ink: Ink
) -> None:
    # Browsers share one 64 KiB budget between sendBeacon and keepalive fetches in flight.
    debug_on(page, app, ink)
    page.evaluate(
        "window.__init = null; const real = window.fetch.bind(window); "
        "window.fetch = (url, init) => String(url).includes('debug-log') "
        "? (window.__init = init, new Promise(() => {})) : real(url, init);"
    )
    page.evaluate(FLOOD_JS, 300)
    page.get_by_role("button", name="Flag", exact=True).click()
    page.clock.run_for(10100)  # flag 1 uploads and hangs, with keepalive
    assert page.evaluate("window.__init.keepalive") is True
    in_flight = page.evaluate("new TextEncoder().encode(window.__init.body).length")
    assert 40 * 1024 < in_flight < 60 * 1024
    room = 64 * 1024 - in_flight
    page.get_by_role("button", name="Flag", exact=True).click()  # flag 2 is still waiting
    page.evaluate(
        "(room) => { window.__beacons = []; navigator.sendBeacon = (url, blob) => "
        "(window.__beacons.push(blob), blob.size <= room); }",
        room,
    )
    page.evaluate(HIDE_JS)
    beacons = page.evaluate(BEACONS_JS)
    accepted = [b for b in beacons if b["size"] <= room]
    assert len(accepted) == 1  # the browser would have refused the others
    assert [f["n"] for f in accepted[0]["body"]["flags"]] == [2]
