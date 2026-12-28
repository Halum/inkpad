"""An open sheet keeps its placed items in step with the server, whatever order the sheet replies
and the socket's messages come in (agent ADR 0079)."""

import json
import shutil
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import Ink
from tests.e2e.test_camera_panel import _photo_paths, _pick, _png, _upload
from tests.e2e.test_hints import change, set_hints, tap
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS
from tests.e2e.test_recorder_panel import HELD_REPLY
from tests.e2e.test_sounds import LOW, WORD
from tests.e2e.test_sounds import place as place_sounds

A1, R1, C1 = "a00000000001", "b00000000001", "c00000000001"


def _place(app: App, sheet_id: str, name: str, items: list[dict[str, Any]]) -> None:
    folder = app.data / "sheets" / sheet_id
    (folder / ".tmp-placed.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-placed.json").replace(folder / f"{name}.json")


def _sleep(page: Page) -> None:
    page.evaluate(HIDE_JS)  # the tab sleeps and its socket closes
    page.wait_for_selector("body[data-live='no']", state="attached")


def _wake(page: Page) -> None:
    page.evaluate(SHOW_JS)
    page.wait_for_selector("body[data-live='yes']", state="attached")


def test_a_page_added_while_a_device_was_away_shows_all_its_panels(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    _sleep(page)
    reply = app.client.post(f"/api/sheets/{sheet['id']}/pages", {"after": sheet["pages"][0]["id"]})
    new = reply.json["pages"][1]["id"]
    shutil.copy(FIXTURES / "silence.mp3", app.data / "sheets" / sheet["id"] / f"audio-{A1}.mp3")
    _place(app, sheet["id"], "audio", [{"id": A1, "page": new, "x": 100, "y": 100}])
    _place(app, sheet["id"], "recorders", [{"id": R1, "page": new, "x": 100, "y": 400}])
    _place(app, sheet["id"], "cameras", [{"id": C1, "page": new, "x": 100, "y": 900}])
    _wake(page)
    added = page.locator(".page").nth(1)
    for kind in ("player", "recorder", "camera"):
        expect(added.locator(f".audio-bar.{kind}")).to_have_count(1, timeout=5000)
    _sleep(page)
    with page.expect_response(f"**/api/sheets/{sheet['id']}") as read:
        _wake(page)
    read.value.finished()
    page.wait_for_timeout(300)  # the page has taken it in
    expect(page.locator(".audio-bar")).to_have_count(3)  # none twice


# The page never hears the camera messages, as if they were still on their way.
NO_CAMERA_NEWS = """
(() => {
  const own = Object.getOwnPropertyDescriptor(WebSocket.prototype, 'onmessage');
  Object.defineProperty(WebSocket.prototype, 'onmessage', {
    configurable: true,
    get() { return own.get.call(this); },
    set(take) {
      own.set.call(this, (e) => { if (JSON.parse(e.data).type !== 'camera') take(e); });
    },
  });
})();
"""


def _wake_with_a_held_reply(page: Page) -> None:
    """The reply of the read this starts is taken from the server now and waits for __go()."""
    page.evaluate(HELD_REPLY)
    _wake(page)
    page.wait_for_function("() => window.__go")


def _release(page: Page) -> None:
    page.evaluate("() => { window.__go(); window.__go = undefined; }")
    page.wait_for_timeout(500)


def test_an_older_reply_undoes_neither_an_upload_nor_a_delete_made_here(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    _place(
        app, sheet["id"], "cameras", [{"id": C1, "page": sheet["pages"][0]["id"], "x": 9, "y": 9}]
    )
    page.add_init_script(NO_CAMERA_NEWS)
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    thumbs = page.locator(".camera .thumb")
    _sleep(page)
    _wake_with_a_held_reply(page)
    _pick(page, "a.png", _png(200, 100))
    expect(thumbs).to_have_count(1, timeout=15000)
    _release(page)
    expect(thumbs).to_have_count(1)
    _sleep(page)
    _wake_with_a_held_reply(page)
    page.get_by_role("button", name="Photo 1 of 1").click()
    page.get_by_role("button", name="Delete photo").click()
    expect(thumbs).to_have_count(0, timeout=15000)
    _release(page)
    expect(thumbs).to_have_count(0)


@pytest.mark.parametrize("kind", ["camera", "sounds"])  # one message only: any other hides its rule
def test_a_message_wins_over_an_older_reply(page: Page, app: App, ink: Ink, kind: str) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    _place(app, sheet["id"], "cameras", [{"id": C1, "page": first, "x": 100, "y": 900}])
    _upload(app, sheet)
    place_sounds(app, sheet, {"box": WORD}, {"box": LOW})
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    _sleep(page)
    _wake_with_a_held_reply(page)
    if kind == "camera":
        assert app.client.delete(_photo_paths(app, sheet)[0]).status == 200
        shown, left = page.locator(".camera .thumb"), 0
    else:
        kept = {"box": WORD, "say": "Hund"}
        change(app, sheet, {"op": "set_sounds", "page": first, "sounds": [kept]})
        shown, left = page.locator("button.sound"), 1
    expect(shown).to_have_count(left, timeout=15000)
    _release(page)
    expect(shown).to_have_count(left)


def test_an_older_reply_never_replaces_a_later_one(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    _sleep(page)
    _wake_with_a_held_reply(page)  # read while there were no sounds
    _sleep(page)
    place_sounds(app, sheet, {"box": WORD})
    _wake(page)
    expect(page.locator("button.sound")).to_have_count(1, timeout=15000)
    _release(page)
    expect(page.locator("button.sound")).to_have_count(1)


def test_a_reply_counts_when_the_read_after_it_failed(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    _sleep(page)
    place_sounds(app, sheet, {"box": WORD})
    _wake_with_a_held_reply(page)
    _sleep(page)
    page.route(f"**/api/sheets/{sheet['id']}", lambda route: route.abort())
    with page.expect_event("requestfailed"):
        _wake(page)
    expect(page.locator("button.sound")).to_have_count(0)
    _release(page)
    expect(page.locator("button.sound")).to_have_count(1)


# A photo's upload starts only at __send() (a Playwright route loses a Blob body in WebKit).
HELD_UPLOAD = """() => {
  const real = window.fetch;
  window.fetch = async (...args) => {
    if (String(args[0]).endsWith('/photos')) await new Promise((go) => { window.__send = go; });
    return real(...args);
  };
}"""


def test_an_open_viewer_and_hint_and_an_upload_under_way_survive_a_reread(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    _place(app, sheet["id"], "cameras", [{"id": C1, "page": first, "x": 100, "y": 900}])
    change(app, sheet, set_hints(sheet, (WORD, "the cup")))
    _upload(app, sheet, 2)
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    tap(page, 300, 415)
    page.evaluate(HELD_UPLOAD)
    _pick(page, "a.png", _png(200, 100))
    page.wait_for_function("() => window.__send")
    page.get_by_role("button", name="Photo 1 of 2").press("Enter")  # a click would close the hint
    _sleep(page)
    assert app.client.delete(_photo_paths(app, sheet)[1]).status == 200
    _wake(page)
    thumbs = page.locator(".camera .thumb")
    expect(thumbs).to_have_count(1, timeout=15000)  # the reread is in
    expect(page.locator(".viewer")).to_be_visible()
    expect(page.locator(".hint-text")).to_have_count(1)
    expect(page.locator(".camera .note")).to_have_text("Uploading…")
    page.evaluate("window.__send()")
    expect(thumbs).to_have_count(2, timeout=15000)
    expect(page.locator(".viewer")).to_be_visible()
