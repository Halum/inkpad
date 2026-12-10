"""Marks written while a sheet is open appear live; Android pen touches never scroll."""

import contextlib
import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Page, WebSocket
from websockets.sync.server import serve

from inkpad.live import LiveServer
from tests.conftest import App
from tests.e2e.conftest import CANVAS_RED_JS, Ink

PEN_JS = """
async ([kind, withPointerDown]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const x = rect.left + 100, y = rect.top + 100;
  const fire = (type) => el.dispatchEvent(new PointerEvent(type, {
    pointerId: 9, pointerType: 'pen', isPrimary: true, clientX: x, clientY: y,
    bubbles: true, cancelable: true, buttons: type === 'pointerup' ? 0 : 1,
  }));
  const touch = (type) => {
    const t = new Touch({ identifier: 1, target: el, clientX: x, clientY: y });
    return !el.dispatchEvent(new TouchEvent(type, {
      touches: type === 'touchend' ? [] : [t], changedTouches: [t], bubbles: true, cancelable: true,
    }));
  };
  const out = {};
  if (withPointerDown) fire('pointerdown');
  out.start = touch('touchstart');
  out.move = touch('touchmove');
  if (withPointerDown) fire('pointerup');
  await new Promise((r) => setTimeout(r, 700)); // past the palm guard window (600 ms)
  out.after = touch('touchstart');
  return out;
}
"""


def _write_marks(app: App, sheet: dict[str, Any], items: list[dict[str, Any]]) -> None:
    folder = app.data / "sheets" / sheet["id"]
    tmp = folder / ".tmp-marks.json"
    tmp.write_text(json.dumps({"pages": {sheet["pages"][0]["id"]: items}}))
    tmp.rename(folder / "marks.json")


def test_marks_written_while_open_appear_and_update_live(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    assert page.evaluate(CANVAS_RED_JS) == 0
    gets: list[str] = []
    page.on("request", lambda r: gets.append(r.url) if "/api/sheets" in r.url else None)
    _write_marks(
        app, sheet, [{"kind": "stroke", "points": [[200, 200], [600, 220], [900, 300]], "width": 8}]
    )
    ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) > 100, timeout=3)
    _write_marks(app, sheet, [])
    ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) == 0, timeout=3)
    assert gets == []  # pushed over the socket, no reload and no polling


def test_a_bengali_mark_label_is_drawn_in_the_served_bengali_font(
    page: Page, app: App, ink: Ink
) -> None:
    """Issue 83: labels keep the system sans-serif for Latin, Noto Sans Bengali for Bengali."""
    page.add_init_script(
        "const fill = CanvasRenderingContext2D.prototype.fillText;"
        "CanvasRenderingContext2D.prototype.fillText = function (t, ...a) {"
        " (window.__labels ??= []).push([t, this.font]); return fill.call(this, t, ...a); };"
    )
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    _write_marks(app, sheet, [{"kind": "label", "x": 300, "y": 500, "text": "খুব ভালো", "size": 32}])
    ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) > 100, timeout=3)
    fonts = page.evaluate("() => (window.__labels ?? []).filter(([t]) => t === 'খুব ভালো')")
    assert fonts
    assert all("Ink Pad Bengali, sans-serif" in f.replace('"', "") for _, f in fonts), fonts
    # the served font loads after the first draw (the page redraws when it lands, issue 96)
    ink.wait_for(
        lambda: page.evaluate("() => document.fonts.check('600 32px \"Ink Pad Bengali\"', 'ক')"),
        timeout=5,
    )


def test_pen_touches_are_prevented_but_finger_touches_scroll(
    page: Page, app: App, ink: Ink
) -> None:
    if page.context.browser is None or page.context.browser.browser_type.name != "chromium":
        pytest.skip("Touch constructors are Chromium only")
    ink.open_sheet(app.new_sheet())
    pen = page.evaluate(PEN_JS, ["pen", True])
    assert pen == {"start": True, "move": True, "after": False}
    finger = page.evaluate(PEN_JS, ["finger", False])
    assert finger == {"start": False, "move": False, "after": False}


POINTER_JS = """
([kind, id, pts, end]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const make = (type, [x, y], buttons) => new PointerEvent(type, {
    pointerId: id, pointerType: kind, isPrimary: true, pressure: 0.5, buttons, button: 0,
    clientX: rect.left + x, clientY: rect.top + y, bubbles: true, cancelable: true,
  });
  el.dispatchEvent(make('pointerdown', pts[0], 1));
  for (const p of pts.slice(1)) el.dispatchEvent(make('pointermove', p, 1));
  el.dispatchEvent(make(end, pts[pts.length - 1], 0));
}
"""


def test_cancelled_pen_stroke_switches_to_pen_mode_and_fingers_scroll(
    page: Page, app: App, ink: Ink
) -> None:
    if page.context.browser is None or page.context.browser.browser_type.name != "chromium":
        pytest.skip("Chromium only")
    sheet = app.new_sheet()
    for _ in range(2):
        app.client.post(f"/api/sheets/{sheet['id']}/pages")
    ink.open_sheet(sheet)
    action = "getComputedStyle(document.querySelector('.page canvas')).touchAction"
    assert page.evaluate(action) != "none"
    page.evaluate(POINTER_JS, ["pen", 7, [[100, 100], [200, 150], [300, 160]], "pointercancel"])
    assert page.evaluate(action) == "none"
    assert page.evaluate("localStorage.getItem('inkpad.penMode')") == "1"
    assert page.evaluate("document.querySelector('.page canvas') !== null")
    ink.wait_strokes(sheet, 1)
    before = page.evaluate("scrollY")
    page.evaluate(POINTER_JS, ["touch", 3, [[100, 400], [100, 300], [100, 200]], "pointerup"])
    assert page.evaluate("scrollY") == before + 200
    assert len(ink.strokes(sheet)) == 1


TOUCH_JS = """
([selector, stylus]) => {
  const el = document.querySelector(selector);
  const rect = el.getBoundingClientRect();
  const x = rect.left + 50, y = rect.top + 50;
  const t = new Touch({ identifier: 1, target: el, clientX: x, clientY: y });
  if (stylus) Object.defineProperty(t, 'touchType', { value: 'stylus' });
  return !el.dispatchEvent(new TouchEvent('touchstart', {
    touches: [t], changedTouches: [t], bubbles: true, cancelable: true,
  }));
}
"""

ACTION_JS = "getComputedStyle(document.querySelector('.page canvas')).touchAction"
PEN_BUTTON = "#bar button:text-is('Pen mode')"


def _chromium_only(page: Page) -> None:
    if page.context.browser is None or page.context.browser.browser_type.name != "chromium":
        pytest.skip("Touch constructors are Chromium only")


def test_cancelled_stylus_stroke_never_enables_pen_mode(page: Page, app: App, ink: Ink) -> None:
    _chromium_only(page)
    ink.open_sheet(app.new_sheet())
    assert page.evaluate(TOUCH_JS, [".page canvas", True]) is True
    page.evaluate(POINTER_JS, ["pen", 7, [[100, 100], [200, 150]], "pointercancel"])
    assert page.evaluate(ACTION_JS) != "none"
    assert page.evaluate("localStorage.getItem('inkpad.penMode')") is None
    assert page.locator(PEN_BUTTON).is_hidden()


def test_pen_mode_toggle_turns_pen_mode_off(page: Page, app: App, ink: Ink) -> None:
    page.add_init_script("localStorage.setItem('inkpad.penMode', '1')")
    ink.open_sheet(app.new_sheet())
    assert page.evaluate(ACTION_JS) == "none"
    button = page.locator(PEN_BUTTON)
    assert button.is_visible()
    assert button.get_attribute("aria-pressed") == "true"
    page.evaluate("localStorage.clear = () => {}")  # only the pen mode key may go
    button.click()
    assert page.evaluate(ACTION_JS) != "none"
    assert page.evaluate("localStorage.getItem('inkpad.penMode')") is None
    assert button.is_hidden()


def test_pen_mode_toggle_appears_when_pen_mode_turns_on(page: Page, app: App, ink: Ink) -> None:
    _chromium_only(page)
    ink.open_sheet(app.new_sheet())
    assert page.locator(PEN_BUTTON).is_hidden()
    page.evaluate(POINTER_JS, ["pen", 7, [[100, 100], [200, 150]], "pointercancel"])
    assert page.locator(PEN_BUTTON).is_visible()


def test_pen_lifted_over_another_element_does_not_block_fingers(
    page: Page, app: App, ink: Ink
) -> None:
    _chromium_only(page)
    ink.open_sheet(app.new_sheet())
    page.evaluate(
        """() => {
      const el = document.querySelector('.page canvas');
      const opts = {
        pointerId: 9, pointerType: 'pen', isPrimary: true, bubbles: true, cancelable: true,
      };
      el.dispatchEvent(new PointerEvent('pointerdown', { ...opts, buttons: 1 }));
      const up = new PointerEvent('pointerup', { ...opts, buttons: 0 });
      document.querySelector('#bar').dispatchEvent(up);
    }"""
    )
    page.wait_for_timeout(700)  # past the palm guard window (600 ms)
    assert page.evaluate(TOUCH_JS, [".page canvas", False]) is False


def test_in_pen_mode_a_finger_does_not_scroll_while_the_pen_writes(
    page: Page, app: App, ink: Ink
) -> None:
    _chromium_only(page)
    page.add_init_script("localStorage.setItem('inkpad.penMode', '1')")
    sheet = app.new_sheet()
    for _ in range(2):
        app.client.post(f"/api/sheets/{sheet['id']}/pages")
    ink.open_sheet(sheet)
    before = page.evaluate("scrollY")
    page.evaluate(
        """() => {
      const el = document.querySelector('.page canvas');
      const r = el.getBoundingClientRect();
      const ev = (type, id, kind, y) => el.dispatchEvent(new PointerEvent(type, {
        pointerId: id, pointerType: kind, isPrimary: kind === 'pen',
        buttons: type === 'pointerup' ? 0 : 1,
        clientX: r.left + 100, clientY: r.top + y, bubbles: true, cancelable: true,
      }));
      ev('pointerdown', 9, 'pen', 100);
      ev('pointerdown', 3, 'touch', 400);
      ev('pointermove', 3, 'touch', 200);
      ev('pointermove', 9, 'pen', 150);
      ev('pointerup', 3, 'touch', 200);
      ev('pointerup', 9, 'pen', 150);
    }"""
    )
    assert page.evaluate("scrollY") == before


HIDE_JS = """() => {
  window.__vis = 'hidden';
  Object.defineProperty(document, 'visibilityState', {
    configurable: true, get: () => window.__vis,
  });
  document.dispatchEvent(new Event('visibilitychange'));
}"""
SHOW_JS = "window.__vis = 'visible'; document.dispatchEvent(new Event('visibilitychange'))"


def _sockets(page: Page) -> list[WebSocket]:
    """Every WebSocket the page opens, in order."""
    sockets: list[WebSocket] = []
    page.on("websocket", lambda ws: sockets.append(ws))  # noqa: PLW0108  # needs a Python callable
    return sockets


def test_a_deleted_sheet_closes_the_socket_and_never_reconnects(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    sockets = _sockets(page)
    ink.open_sheet(sheet)
    ink.wait_for(lambda: len(sockets) == 1, timeout=3)
    assert app.client.delete(f"/api/sheets/{sheet['id']}").status == 200
    ink.wait_for(sockets[0].is_closed, timeout=3)
    page.wait_for_timeout(2500)
    assert len(sockets) == 1


def test_hiding_the_tab_closes_the_socket_and_showing_it_catches_up(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    sockets = _sockets(page)
    ink.open_sheet(sheet)
    ink.wait_for(lambda: len(sockets) == 1, timeout=3)
    page.evaluate(HIDE_JS)
    ink.wait_for(sockets[0].is_closed, timeout=3)
    _write_marks(app, sheet, [{"kind": "stroke", "points": [[200, 200], [900, 300]], "width": 8}])
    page.wait_for_timeout(1500)
    assert len(sockets) == 1
    assert page.evaluate(CANVAS_RED_JS) == 0
    page.evaluate(SHOW_JS)
    ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) > 100, timeout=3)
    assert len(sockets) == 2


def test_leaving_the_sheet_closes_the_socket(page: Page, app: App, ink: Ink) -> None:
    sockets = _sockets(page)
    ink.open_sheet(app.new_sheet())
    ink.wait_for(lambda: len(sockets) == 1, timeout=3)
    page.goto("/#/")
    ink.wait_for(sockets[0].is_closed, timeout=3)


def test_a_dropped_socket_reconnects(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sockets = _sockets(page)
    ink.open_sheet(sheet)
    ink.wait_for(lambda: len(sockets) == 1, timeout=3)
    assert app.live is not None
    app.live.shutdown()  # what a server restart or Wi-Fi blip looks like to the page
    ink.wait_for(sockets[0].is_closed, timeout=3)
    again = LiveServer(
        app.live.spaces,
        "127.0.0.1",
        app.ws_port,
        app.live.allowed,
        http_port=app.port,
        members=app.live.members,
    )
    threading.Thread(target=again.serve_forever, daemon=True).start()
    try:
        ink.wait_for(lambda: len(sockets) == 2 and not sockets[1].is_closed(), timeout=5)
        _write_marks(
            app, sheet, [{"kind": "stroke", "points": [[200, 200], [900, 300]], "width": 8}]
        )
        ink.wait_for(lambda: page.evaluate(CANVAS_RED_JS) > 100, timeout=3)
    finally:
        again.shutdown()


@contextlib.contextmanager
def _closing_server(code: int) -> Iterator[int]:
    """A WebSocket server that accepts and then closes at once with this code."""
    with serve(lambda conn: conn.close(code), "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield int(server.socket.getsockname()[1])


def _point_page_at(page: Page, port: int) -> None:
    page.route(
        "**/api/config",
        lambda route: route.fulfill(content_type="application/json", body=f'{{"wsPort":{port}}}'),
    )


def test_a_socket_closed_right_after_opening_backs_off(page: Page, app: App, ink: Ink) -> None:
    with _closing_server(1011) as port:
        _point_page_at(page, port)
        sockets = _sockets(page)
        page.goto(f"/#/sheet/{app.new_sheet()['id']}")  # no first message: no ink read
        page.wait_for_selector(".page canvas")
        page.wait_for_timeout(4500)
        assert 2 <= len(sockets) <= 3  # at 0, 1 and 3 s; without backoff one every second


def test_a_1008_close_stops_reconnecting(page: Page, app: App, ink: Ink) -> None:
    with _closing_server(1008) as port:
        _point_page_at(page, port)
        sockets = _sockets(page)
        page.goto(f"/#/sheet/{app.new_sheet()['id']}")  # no first message: no ink read
        page.wait_for_selector(".page canvas")
        ink.wait_for(lambda: len(sockets) == 1, timeout=3)
        page.wait_for_timeout(3000)
        assert len(sockets) == 1


def test_a_stylus_touch_turns_pen_mode_off(page: Page, app: App, ink: Ink) -> None:
    _chromium_only(page)
    page.add_init_script("localStorage.setItem('inkpad.penMode', '1')")
    ink.open_sheet(app.new_sheet())
    assert page.locator(PEN_BUTTON).is_visible()
    page.evaluate(TOUCH_JS, [".page canvas", True])
    assert page.evaluate(ACTION_JS) != "none"
    assert page.evaluate("localStorage.getItem('inkpad.penMode')") is None
    assert page.locator(PEN_BUTTON).is_hidden()


@pytest.mark.parametrize("leave", [HIDE_JS, "() => window.dispatchEvent(new Event('pagehide'))"])
def test_leaving_the_page_with_the_pen_down_does_not_block_fingers(
    page: Page, app: App, ink: Ink, leave: str
) -> None:
    _chromium_only(page)
    ink.open_sheet(app.new_sheet())
    page.evaluate(
        """() => document.querySelector('.page canvas').dispatchEvent(new PointerEvent(
      'pointerdown', { pointerId: 9, pointerType: 'pen', isPrimary: true, buttons: 1,
      bubbles: true, cancelable: true }))"""
    )
    assert page.evaluate(TOUCH_JS, [".page canvas", False]) is True  # pen down blocks touches
    page.evaluate(leave)
    assert page.evaluate(TOUCH_JS, [".page canvas", False]) is False
