"""The offline queue and the status pill: unacked ops survive a reload, v1 local ink is migrated."""

import json
import re
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from inkpad.store import stroke_id
from tests.conftest import App
from tests.e2e.conftest import Ink, log_in
from tests.e2e.test_live_ink import INK_AT_JS, shows

STROKE_A = [[100, 300], [400, 320], [700, 300]]
V1_KEYS_JS = (
    "Object.keys(localStorage).filter((k) => /^inkpad:[0-9a-f]{12}:[0-9a-f]{12}$/.test(k)).length"
)
OP_KEYS_JS = "Object.keys(localStorage).filter((k) => k.startsWith('inkpad:op:')).length"


class Socket:
    """Routes the page's WebSocket through Playwright so a test can cut it or hold back acks."""

    def __init__(self, page: Page) -> None:
        self.allow = True
        self.hold_acks = False
        self.open: list[Any] = []
        page.route_web_socket(re.compile(r"/ws\?sheet="), self._route)

    def _route(self, ws: Any) -> None:
        if not self.allow:
            ws.close()
            return
        server = ws.connect_to_server()
        server.on_message(lambda m: None if self.hold_acks and '"ack"' in str(m) else ws.send(m))
        self.open.append(ws)

    def cut(self) -> None:
        self.allow = False
        for ws in self.open:
            ws.close()
        self.open = []


@pytest.fixture
def sock(page: Page) -> Socket:
    return Socket(page)


def pill(page: Page) -> str:
    return str(page.get_by_role("status").get_attribute("aria-label"))


def wait_pill(ink: Ink, text: str) -> None:
    ink.wait_for(lambda: pill(ink.page) == text, timeout=8)


def test_the_pill_says_saved_n_waiting_and_offline(
    page: Page, app: App, ink: Ink, sock: Socket
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    assert pill(page) == "Saved"
    sock.hold_acks = True
    ink.draw(STROKE_A)
    wait_pill(ink, "1 waiting")
    sock.cut()
    wait_pill(ink, "Offline (1 waiting)")
    sock.allow = True
    sock.hold_acks = False
    wait_pill(ink, "Saved")
    ink.wait_strokes(sheet, 1)


def test_the_indicator_dot_goes_grey_offline_and_keeps_the_count(
    page: Page, app: App, ink: Ink, sock: Socket
) -> None:
    ink.open_sheet(app.new_sheet())
    here = page.locator("#here")
    ink.wait_for(lambda: here.get_attribute("data-live") == "yes", timeout=8)
    assert "1 device" in str(here.text_content())
    sock.cut()
    wait_pill(ink, "Offline")
    assert here.get_attribute("data-live") == "no"
    assert "1 device" in str(here.text_content())  # last known count
    sock.allow = True
    wait_pill(ink, "Saved")
    assert here.get_attribute("data-live") == "yes"


def test_the_pill_says_offline_with_nothing_waiting(
    page: Page, app: App, ink: Ink, sock: Socket
) -> None:
    ink.open_sheet(app.new_sheet())
    sock.cut()
    wait_pill(ink, "Offline")
    sock.allow = True
    wait_pill(ink, "Saved")


def test_a_stroke_written_offline_survives_a_reload_and_reaches_b_once(
    page: Page, app: App, ink: Ink, sock: Socket, browser: Browser
) -> None:
    sheet = app.new_sheet()
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    log_in(context, app)
    other = Ink(context.new_page(), app)
    ink.open_sheet(sheet)
    other.open_sheet(sheet)
    sock.cut()
    ink.draw(STROKE_A)
    wait_pill(ink, "Offline (1 waiting)")
    page.reload()
    page.wait_for_selector(".page canvas")
    wait_pill(ink, "Offline (1 waiting)")
    assert page.evaluate(OP_KEYS_JS) == 1
    sock.allow = True
    wait_pill(ink, "Saved")
    shows(other, STROKE_A[0])
    ink.wait_strokes(sheet, 1)
    page.wait_for_timeout(1500)  # a second delivery would show up as a second stroke
    assert len(ink.strokes(sheet)) == 1
    assert page.evaluate(OP_KEYS_JS) == 0
    context.close()


def test_the_sheet_list_flushes_queued_ops(page: Page, app: App, ink: Ink, sock: Socket) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    sock.cut()
    ink.draw(STROKE_A)
    wait_pill(ink, "Offline (1 waiting)")
    sock.allow = True
    page.goto("/")  # any app load, even the list, sends what is queued
    ink.wait_strokes(sheet, 1)
    ink.wait_for(lambda: page.evaluate(OP_KEYS_JS) == 0)


def test_a_v1_local_copy_is_uploaded_once_and_removed(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sid, pid = sheet["id"], sheet["pages"][0]["id"]
    known = {"color": "black", "width": 3, "points": [[10, 10, 0.5], [50, 60, 0.5]]}
    fresh = {"color": "blue", "width": 5, "points": [[200, 200, 0.5], [260, 240, 0.5]]}
    app.page_path(sid, pid, ".ink.json").write_text(json.dumps({"strokes": [known]}))
    page.goto("/")
    page.wait_for_selector(".sheet")  # let the list finish loading before leaving it
    page.evaluate(
        "([k, v]) => localStorage.setItem(k, v)",
        [f"inkpad:{sid}:{pid}", json.dumps([known, fresh])],
    )
    page.goto(f"/#/sheet/{sid}")
    # Reload only once the socket is live: the page looks up the socket's port with a fetch first,
    # and a reload that cancels it is logged by WebKit as a page error ("access control checks").
    page.wait_for_selector("#here[data-live='yes']")
    page.reload()
    ink.wait_strokes(sheet, 2)
    ink.wait_for(lambda: page.evaluate(V1_KEYS_JS) == 0)
    page.wait_for_timeout(1000)
    strokes = ink.strokes(sheet)
    assert len(strokes) == 2
    assert {s["id"] for s in strokes} == {stroke_id(known, 0), stroke_id(fresh, 0)}


def test_a_failing_storage_shows_not_saved_on_this_device(
    page: Page, app: App, ink: Ink, sock: Socket
) -> None:
    page.add_init_script(
        "const set = Storage.prototype.setItem;"
        "Storage.prototype.setItem = function (k, v) {"
        "  if (k.startsWith('inkpad:op:')) throw new Error('quota');"
        "  return set.call(this, k, v);"
        "};"
    )
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    sock.cut()
    ink.draw(STROKE_A)
    wait_pill(ink, "Not saved on this device")
    assert page.evaluate(INK_AT_JS, STROKE_A[0]) is True


BAR_WIDTHS_JS = """
[...document.querySelectorAll('#bar .row > *')]
  .map((e) => Math.round(e.getBoundingClientRect().width * 10) / 10)
"""


def test_no_toolbar_item_changes_width_when_the_status_changes(
    page: Page, app: App, ink: Ink, sock: Socket
) -> None:
    ink.open_sheet(app.new_sheet("A fairly long sheet name for the toolbar"))
    saved: list[float] = page.evaluate(BAR_WIDTHS_JS)
    sock.hold_acks = True
    ink.draw(STROKE_A)
    wait_pill(ink, "1 waiting")
    assert page.evaluate(BAR_WIDTHS_JS) == saved
    sock.cut()
    wait_pill(ink, "Offline (1 waiting)")
    assert page.evaluate(BAR_WIDTHS_JS) == saved
    status = page.get_by_role("status")
    assert status.get_attribute("title") == "Offline (1 waiting)"
    assert status.inner_text() == ""  # an icon, no text
    sock.allow = True
    sock.hold_acks = False
    wait_pill(ink, "Saved")
    assert page.evaluate(BAR_WIDTHS_JS) == saved


def test_the_pill_stays_compact(page: Page, app: App, ink: Ink, sock: Socket) -> None:
    sheet = app.new_sheet("A fairly long sheet name for the toolbar")
    ink.open_sheet(sheet)
    sock.cut()
    ink.draw(STROKE_A)
    wait_pill(ink, "Offline (1 waiting)")
    top: list[float] = page.evaluate(
        "[...document.querySelectorAll('#bar .row:first-child button, #bar .row:first-child a,"
        " #bar #status')].filter((e) => e.offsetParent)"
        ".map((e) => { const r = e.getBoundingClientRect(); return r.top + r.height / 2; })"
    )
    assert max(top) - min(top) < 2, top
