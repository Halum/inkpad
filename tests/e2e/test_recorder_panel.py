"""The recorder panel: record a spoken answer, submit it, read its transcript (spec #113, #117)."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from inkpad.members import add_member
from tests.conftest import FIXTURES, App
from tests.e2e.conftest import AXE, Ink
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS
from tests.integration.test_recordings import upload

R1, R2 = "b00000000001", "b00000000002"
OK_TRANSCRIBER = [sys.executable, str(FIXTURES / "fake_transcriber.py"), "ok", "-"]

# A silent fake microphone for both engines: getUserMedia answers with an oscillator's stream
# that goes to the recorder only, never to the speakers (the suite stays silent).
FAKE_MIC = """
(() => {
  if (typeof MediaDevices === "undefined") return;
  MediaDevices.prototype.getUserMedia = async () => {
    window.micAsks = (window.micAsks || 0) + 1;
    if (window.micDelay) await new Promise((r) => setTimeout(r, window.micDelay));
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const dest = ctx.createMediaStreamDestination();
    osc.connect(dest);
    osc.start();
    (window.streams = window.streams || []).push(dest.stream);
    return dest.stream;
  };
})();
"""


@pytest.fixture
def app(start: Callable[..., App], request: pytest.FixtureRequest, tmp_path: Path) -> App:
    mode = getattr(
        request, "param", "ok"
    )  # the fake transcriber's mode, set by indirect parametrize
    return start(transcribe_command=[*OK_TRANSCRIBER[:2], mode, str(tmp_path / "gate")])


def _sheet(app: App, items: list[dict[str, Any]]) -> dict[str, Any]:
    """A one page sheet with these recorders (page index 0 unless given)."""
    sheet = app.new_sheet()
    folder = app.data / "sheets" / sheet["id"]
    rows = [{"page": sheet["pages"][0]["id"], **item} for item in items]
    (folder / ".tmp-recorders.json").write_text(json.dumps({"items": rows}))
    (folder / ".tmp-recorders.json").replace(folder / "recorders.json")
    return sheet


def _open(page: Page, ink: Ink, sheet: dict[str, Any]) -> None:
    page.add_init_script(FAKE_MIC)
    ink.open_sheet(sheet)
    expect(page.locator(".recorder").first).to_be_visible()
    # LEAD's ruling of 2026-12-12 (agent ADR 0044): a browser build without MediaRecorder (CI's
    # Linux Playwright WebKit) cannot record; detected by capability, never by OS name.
    if page.evaluate("typeof MediaRecorder === 'undefined'"):
        pytest.skip("this browser build has no MediaRecorder")


def _record(page: Page, seconds: float = 0.6) -> None:
    panel = page.locator(".recorder")
    panel.get_by_role("button", name="Record").click()
    expect(panel.get_by_role("button", name="Stop recording")).to_be_visible()
    page.wait_for_timeout(int(seconds * 1000))
    panel.get_by_role("button", name="Stop recording").click()
    expect(panel.get_by_role("button", name="Submit")).to_be_visible()


def test_record_pause_resume_stop_toggle_listen_and_submit(
    page: Page, app: App, ink: Ink, other: Ink
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200, "label": "Frage 3", "lang": "de"}])
    other.open_sheet(sheet)
    _open(page, ink, sheet)
    panel = page.locator(".recorder")
    expect(panel.locator(".label")).to_have_text("Frage 3")
    expect(panel.get_by_role("button", name="German")).to_have_attribute("aria-pressed", "true")
    expect(panel.get_by_role("button", name="Submit")).to_have_count(0)  # only once stopped
    assert page.evaluate("window.micAsks || 0") == 0  # permission only at the first press

    panel.get_by_role("button", name="Record").click()
    expect(panel.get_by_role("button", name="Pause recording")).to_be_visible()
    expect(panel.locator(".time")).not_to_have_text("0:00", timeout=3000)
    panel.get_by_role("button", name="Pause recording").click()
    paused = panel.locator(".time").text_content()
    page.wait_for_timeout(1200)
    expect(panel.locator(".time")).to_have_text(paused or "")  # paused time does not count
    panel.get_by_role("button", name="Resume recording").click()
    page.wait_for_timeout(300)
    expect(panel.get_by_role("button", name="Submit")).to_have_count(0)
    panel.get_by_role("button", name="Stop recording").click()

    panel.get_by_role("button", name="English").click()
    expect(panel.get_by_role("button", name="English")).to_have_attribute("aria-pressed", "true")
    expect(panel.get_by_role("button", name="German")).to_have_attribute("aria-pressed", "false")
    panel.get_by_role("button", name="Listen back").click()
    page.wait_for_function(
        "() => [...document.querySelectorAll('.recorder audio')].some((a) => a.currentTime > 0)"
    )
    panel.get_by_role("button", name="Submit").click()

    # the fake transcriber answers " <lang> <size> bytes ": English was spoken
    expect(panel.locator(".transcript")).to_contain_text("en ", timeout=15000)
    expect(panel.locator(".transcript")).to_contain_text("bytes")
    expect(other.page.locator(".recorder .transcript")).to_contain_text("bytes", timeout=15000)
    folder = app.data / "sheets" / sheet["id"]
    assert (folder / f"recording-{R1}.m4a").exists()  # audio/mp4 preferred
    transcript = json.loads((folder / f"transcript-{R1}.json").read_text())
    assert transcript["lang"] == "en"
    assert transcript["state"] == "done"


def test_a_failed_upload_keeps_the_recording_with_retry(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    _record(page)
    route = "**/recorders/*/recording*"
    page.route(route, lambda r: r.abort())
    panel = page.locator(".recorder")
    panel.get_by_role("button", name="Submit").click()
    expect(panel.locator(".transcript")).to_contain_text("Not sent")
    expect(panel.get_by_role("button", name="Listen back")).to_be_visible()  # still on the device
    folder = app.data / "sheets" / sheet["id"]
    assert not list(folder.glob("recording-*"))
    page.unroute(route)
    panel.get_by_role("button", name="Retry").click()
    expect(panel.locator(".transcript")).to_contain_text("bytes", timeout=15000)
    assert (folder / f"recording-{R1}.m4a").exists()


def test_without_https_the_recorder_says_so(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200, "label": "Frage 1"}])
    # plain http on a LAN address has no navigator.mediaDevices
    page.add_init_script(
        "Object.defineProperty(Navigator.prototype, 'mediaDevices', { get: () => undefined })"
    )
    ink.open_sheet(sheet)
    panel = page.locator(".recorder")
    expect(panel).to_contain_text("Recording needs HTTPS")
    expect(panel.get_by_role("button", name="Record")).to_have_count(0)


def test_without_media_recorder_the_recorder_says_so(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    page.add_init_script("window.MediaRecorder = undefined")  # as on a build that lacks it
    ink.open_sheet(sheet)
    panel = page.locator(".recorder")
    expect(panel).to_contain_text("Recording is not supported in this browser")
    expect(panel.get_by_role("button", name="Record")).to_have_count(0)


def test_discard_then_record_again_and_replay_after_a_reload(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200, "lang": "en"}])
    _open(page, ink, sheet)
    panel = page.locator(".recorder")
    expect(panel.get_by_role("button", name="English")).to_have_attribute("aria-pressed", "true")
    _record(page)
    panel.get_by_role("button", name="Discard recording").click()
    expect(panel.get_by_role("button", name="Record")).to_be_visible()
    expect(panel.get_by_role("button", name="Submit")).to_have_count(0)
    _record(page)
    panel.get_by_role("button", name="Submit").click()
    expect(panel.locator(".transcript")).to_contain_text("en ", timeout=15000)
    page.reload()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    expect(panel.locator(".transcript")).to_contain_text("bytes")  # from the sheet reply
    panel.get_by_role("button", name="Play my answer").click()
    page.wait_for_function("() => document.querySelector('.recorder audio').currentTime > 0")


@pytest.mark.parametrize("app", ["fail"], indirect=True)
def test_a_failed_transcription_shows_its_reason(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    _record(page)
    page.locator(".recorder").get_by_role("button", name="Submit").click()
    expect(page.locator(".recorder .transcript")).to_contain_text(
        "Transcription failed", timeout=15000
    )


def test_leaving_with_an_unsent_recording_asks_first(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    _record(page)
    asked: list[str] = []
    page.on("dialog", lambda d: asked.append(d.message))  # the page fixture accepts it: leave
    page.evaluate("location.hash = '#/'")
    expect(page.locator(".recorder")).to_have_count(0)
    assert asked == ["A recording has not been sent and will be lost. Leave anyway?"]


def test_staying_keeps_the_recording(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    _record(page)
    page.evaluate("window.confirm = () => { window.asked = true; return false; }")  # Cancel
    page.evaluate("location.hash = '#/'")
    page.wait_for_function("() => window.asked === true")
    assert page.evaluate("location.hash") == f"#/sheet/{sheet['id']}"
    expect(page.locator(".recorder").get_by_role("button", name="Submit")).to_be_visible()


def test_recording_stops_by_itself_at_ten_minutes(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    page.clock.install()
    _open(page, ink, sheet)
    panel = page.locator(".recorder")
    panel.get_by_role("button", name="Record").click()
    expect(panel.get_by_role("button", name="Stop recording")).to_be_visible()
    page.clock.run_for("09:59")
    expect(panel.get_by_role("button", name="Stop recording")).to_be_visible()
    page.clock.run_for(2000)
    expect(panel.get_by_role("button", name="Submit")).to_be_visible()
    expect(panel.locator(".time")).to_have_text("10:00")


def test_axe_finds_no_serious_violations_on_the_recorder(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200, "label": "Frage 1"}])
    _open(page, ink, sheet)
    _record(page)
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run(document.querySelector('.recorder')).then(r => r.violations)")
    serious = [v["id"] for v in result if v["impact"] in ("serious", "critical")]
    assert serious == []


def test_a_read_only_public_sheet_shows_the_recorder_disabled(browser: Browser, app: App) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200, "label": "Frage 1"}])
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    key = add_member(app.root, "Ann")
    context = browser.new_context(base_url=f"http://127.0.0.1:{app.port}")
    try:
        ann = context.new_page()
        ann.goto("/")
        ann.get_by_label("Member key").fill(key)
        ann.get_by_role("button", name="Log in").click()
        expect(ann.get_by_role("button", name="New sheet")).to_be_visible()
        ann.goto(f"/#/sheet/{sheet['id']}")
        expect(ann.get_by_role("button", name="Copy to my sheets")).to_be_visible()
        expect(ann.locator(".page")).to_have_count(1)
        rec = ann.locator(".recorder")  # read-only since spec #164: label shown, nothing works
        expect(rec.locator(".label")).to_have_text("Frage 1")
        expect(rec.get_by_role("button", name="Record")).to_be_disabled()
        de = rec.get_by_role("button", name="DE, German")
        expect(de).to_have_attribute("aria-pressed", "true")
    finally:
        context.close()


def test_two_record_presses_while_the_microphone_is_asked_leave_it_off_after_stop(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    page.evaluate("window.micDelay = 400")
    # a double tap lands while the browser still answers the microphone ask
    page.evaluate(
        "() => { const b = document.querySelector('.recorder button[aria-label=Record]');"
        " b.click(); b.click(); }"
    )
    panel = page.locator(".recorder")
    expect(panel.get_by_role("button", name="Stop recording")).to_be_visible()
    page.wait_for_timeout(600)
    panel.get_by_role("button", name="Stop recording").click()
    expect(panel.get_by_role("button", name="Submit")).to_be_visible()
    states = page.evaluate("window.streams.flatMap((s) => s.getTracks().map((t) => t.readyState))")
    assert states
    assert set(states) == {"ended"}


# The upload's reply reaches the page only after the socket told the transcript's end.
LATE_REPLY = """
(() => {
  const send = window.fetch;
  window.fetch = async (...args) => {
    const reply = await send(...args);
    if (String(args[0]).includes("/recording?")) {
      await new Promise((r) => setTimeout(r, 2500));
      window.uploadReplied = true;
    }
    return reply;
  };
})();
"""


@pytest.mark.parametrize("app", ["fail"], indirect=True)
def test_a_late_upload_reply_does_not_hide_the_transcripts_end(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    page.add_init_script(LATE_REPLY)
    _open(page, ink, sheet)
    _record(page)
    panel = page.locator(".recorder")
    panel.get_by_role("button", name="Submit").click()
    expect(panel.locator(".transcript")).to_contain_text("Transcription failed", timeout=15000)
    page.wait_for_function("() => window.uploadReplied === true")
    expect(panel.locator(".transcript")).to_contain_text("Transcription failed")


def _state(app: App, sheet: dict[str, Any]) -> str:
    (got,) = app.client.get(f"/api/sheets/{sheet['id']}").json["recorders"]
    return str(got["state"])


@pytest.mark.parametrize("app", ["hold"], indirect=True)
def test_a_device_that_was_away_shows_the_transcript_that_finished_meanwhile(
    page: Page, app: App, ink: Ink, tmp_path: Path
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    assert upload(app.client, sheet["id"], recorder=R1).status == 202  # another device's answer
    transcript = page.locator(".recorder .transcript")
    expect(transcript).to_have_text("Transcribing…", timeout=15000)
    page.evaluate(HIDE_JS)  # the tab sleeps and its socket closes
    page.wait_for_selector("body[data-live='no']", state="attached")
    (tmp_path / "gate").touch()
    ink.wait_for(lambda: _state(app, sheet) == "done")
    page.evaluate(SHOW_JS)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    expect(transcript).to_contain_text("bytes", timeout=5000)


# The next sheet reply is read from the server at once and reaches the page only at __go().
HELD_REPLY = """() => {
  const real = window.fetch;
  let armed = true;
  window.fetch = async (...args) => {
    const reply = await real(...args);
    const get = (args[1]?.method ?? 'GET') === 'GET';
    const read = get && /\\/api\\/sheets\\/[0-9a-f]+$/.test(String(args[0]));
    if (armed && read) {
      armed = false;
      const body = await reply.text();
      await new Promise((go) => { window.__go = go; });
      return new Response(body, { status: reply.status, headers: reply.headers });
    }
    return reply;
  };
}"""


@pytest.mark.parametrize("app", ["hold"], indirect=True)
def test_an_older_sheet_reply_does_not_bring_transcribing_back(
    page: Page, app: App, ink: Ink, tmp_path: Path
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    page.wait_for_load_state("networkidle")
    page.evaluate(HELD_REPLY)
    assert upload(app.client, sheet["id"], recorder=R1).status == 202
    page.wait_for_function("() => window.__go")  # the read for the new recording's file name
    (tmp_path / "gate").touch()
    transcript = page.locator(".recorder .transcript")
    expect(transcript).to_contain_text("bytes", timeout=15000)  # the socket told the end
    page.evaluate("window.__go()")
    page.wait_for_timeout(1000)
    expect(transcript).to_contain_text("bytes")


@pytest.mark.parametrize("app", ["hold"], indirect=True)
def test_a_transcripts_end_wins_over_an_older_reread(
    page: Page, app: App, ink: Ink, tmp_path: Path
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    assert upload(app.client, sheet["id"], recorder=R1).status == 202
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    page.evaluate(HIDE_JS)
    page.wait_for_selector("body[data-live='no']", state="attached")
    page.evaluate(HELD_REPLY)
    page.evaluate(SHOW_JS)
    page.wait_for_function("() => window.__go")  # read while it was transcribing
    (tmp_path / "gate").touch()
    transcript = page.locator(".recorder .transcript")
    expect(transcript).to_contain_text("bytes", timeout=15000)
    page.evaluate("window.__go()")
    page.wait_for_timeout(500)
    expect(transcript).to_contain_text("bytes")


@pytest.mark.parametrize("take", ["recording", "paused", "stopped"])
def test_a_take_survives_a_reread_that_changes_its_recorder(
    page: Page, app: App, ink: Ink, take: str
) -> None:
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    panel = page.locator(".recorder")
    panel.get_by_role("button", name="Record").click()
    expect(panel.locator(".time")).not_to_have_text("0:00", timeout=3000)
    if take == "paused":
        panel.get_by_role("button", name="Pause recording").click()
    if take == "stopped":
        panel.get_by_role("button", name="Stop recording").click()
        expect(panel.get_by_role("button", name="Submit")).to_be_visible()
    page.evaluate(HIDE_JS)
    page.wait_for_selector("body[data-live='no']", state="attached")
    assert upload(app.client, sheet["id"], recorder=R1).status == 202  # another device's answer
    ink.wait_for(lambda: _state(app, sheet) == "done")
    (theirs,) = app.client.get(f"/api/sheets/{sheet['id']}").json["recorders"]
    page.evaluate(SHOW_JS)
    expect(panel.locator(".transcript")).to_contain_text("bytes", timeout=15000)  # the reread is in
    if take == "paused":
        panel.get_by_role("button", name="Resume recording").click()
    if take != "stopped":
        panel.get_by_role("button", name="Stop recording").click()
    panel.get_by_role("button", name="Submit").click()

    def sent() -> bool:
        (mine,) = app.client.get(f"/api/sheets/{sheet['id']}").json["recorders"]
        return bool(mine["recording"]["recorded"] != theirs["recording"]["recorded"])

    ink.wait_for(sent)
    expect(panel.locator(".transcript")).to_contain_text("bytes", timeout=15000)
