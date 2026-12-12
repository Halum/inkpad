"""Each live page canvas has as many backing pixels as the page shows on screen (#130, #131)."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.conftest import App
from tests.e2e.conftest import Ink, log_in

PER_CANVAS = 16_777_216
BUDGET = 40_000_000

# Every .page: its canvas backing store and displayed size, or null when it holds no canvas.
SIZES_JS = """
() => [...document.querySelectorAll('.page')].map((el) => {
  const c = el.querySelector('canvas');
  if (!c) return null;
  const r = c.getBoundingClientRect();
  return { w: c.width, h: c.height, cw: r.width, ch: r.height, dpr: devicePixelRatio };
})
"""

# Alpha of the canvas pixel under a page-unit point.
ALPHA_JS = """
([x, y]) => {
  const c = document.querySelector('.page canvas');
  const k = c.width / 1240;
  return c.getContext('2d').getImageData(Math.round(x * k), Math.round(y * k), 1, 1).data[3];
}
"""

# A mouse stroke in two halves, so the test can resize between them.
HALF_JS = """
([pts, down, up]) => {
  const el = document.querySelector('.page canvas');
  const rect = el.getBoundingClientRect();
  const make = (type, [x, y], buttons) => new PointerEvent(type, {
    pointerId: 9, pointerType: 'mouse', isPrimary: true, pressure: 0.5, buttons, button: 0,
    clientX: rect.left + (x * rect.width) / 1240, clientY: rect.top + (y * rect.height) / 1754,
    bubbles: true, cancelable: true,
  });
  if (down) el.dispatchEvent(make('pointerdown', pts[0], 1));
  for (const p of pts.slice(down ? 1 : 0)) el.dispatchEvent(make('pointermove', p, 1));
  if (up) el.dispatchEvent(make('pointerup', pts[pts.length - 1], 0));
}
"""


@contextmanager
def device(browser: Browser, app: App, width: int, height: int, dpr: float) -> Iterator[Page]:
    context = browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=dpr,
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    log_in(context, app)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield page
    context.close()
    assert errors == []


def sheet_of(app: App, pages: int) -> dict[str, Any]:
    sheet = app.new_sheet()
    for _ in range(pages - 1):
        sheet = dict(app.client.post(f"/api/sheets/{sheet['id']}/pages").json)
    return sheet


def live(page: Page) -> list[dict[str, float]]:
    return [s for s in page.evaluate(SIZES_JS) if s]


def sharp(s: dict[str, float]) -> bool:
    """Backing = displayed x DPR, or capped and scaled down to fit (page aspect kept)."""
    want_w, want_h = s["cw"] * s["dpr"], s["ch"] * s["dpr"]
    if s["w"] * s["h"] > PER_CANVAS or s["w"] > round(want_w) + 1:
        return False
    if abs(s["w"] / s["h"] - 1240 / 1754) > 0.01:
        return False
    if want_w * want_h > 5_000_000:  # capped: still at least 5 million pixels
        return s["w"] * s["h"] >= 5_000_000
    return abs(s["w"] - want_w) <= 1 and abs(s["h"] - want_h) <= 1


def wait_sharp(ink: Ink, page: Page) -> None:
    ink.wait_for(lambda: bool(live(page)) and all(sharp(s) for s in live(page)), timeout=5)


@pytest.mark.parametrize(
    ("width", "height", "dpr"),
    [(820, 1180, 1), (820, 1180, 2), (820, 1180, 3), (390, 844, 3)],
    ids=["dpr1", "dpr2", "dpr3", "phone"],
)
def test_backing_store_is_displayed_size_times_dpr(
    browser: Browser, app: App, width: int, height: int, dpr: float
) -> None:
    with device(browser, app, width, height, dpr) as page:
        ink = Ink(page, app)
        ink.open_sheet(sheet_of(app, 3))
        wait_sharp(ink, page)
        sizes = live(page)
        assert sum(s["w"] * s["h"] for s in sizes) <= BUDGET
        if dpr > 1:
            assert sizes[0]["w"] > sizes[0]["cw"] * 1.5  # sharper than a 1x canvas, not just capped


def test_viewport_resize_resizes_the_canvas(browser: Browser, app: App) -> None:
    with device(browser, app, 820, 1180, 2) as page:
        ink = Ink(page, app)
        ink.open_sheet(app.new_sheet())
        wait_sharp(ink, page)
        before = live(page)[0]["w"]
        page.set_viewport_size({"width": 1180, "height": 820})  # rotation stand-in
        ink.wait_for(lambda: live(page)[0]["w"] != before and sharp(live(page)[0]), timeout=5)


def test_dpr_change_resizes_the_canvas(browser: Browser, app: App) -> None:
    if browser.browser_type.name != "chromium":
        pytest.skip("only Chromium can change devicePixelRatio of a live page (CDP)")
    with device(browser, app, 820, 1180, 1) as page:
        ink = Ink(page, app)
        ink.open_sheet(app.new_sheet())
        wait_sharp(ink, page)
        cdp = page.context.new_cdp_session(page)
        cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 820, "height": 1180, "deviceScaleFactor": 2, "mobile": False},
        )
        ink.wait_for(lambda: live(page)[0]["dpr"] == 2 and sharp(live(page)[0]), timeout=5)


def test_far_pages_hold_no_store_and_come_back_sharp(browser: Browser, app: App) -> None:
    with device(browser, app, 820, 1180, 3) as page:
        ink = Ink(page, app)
        ink.open_sheet(sheet_of(app, 12))
        wait_sharp(ink, page)
        sizes = page.evaluate(SIZES_JS)
        assert sizes[-1] is None
        assert sum(s["w"] * s["h"] for s in sizes if s) <= BUDGET
        page.locator(".page").last.scroll_into_view_if_needed()
        ink.wait_for(lambda: page.evaluate(SIZES_JS)[-1] is not None, timeout=5)
        wait_sharp(ink, page)
        assert page.evaluate(SIZES_JS)[0] is None
        assert sum(s["w"] * s["h"] for s in live(page)) <= BUDGET


def test_resize_during_a_stroke_keeps_it_whole(browser: Browser, app: App) -> None:
    with device(browser, app, 820, 1180, 2) as page:
        ink = Ink(page, app)
        sheet = app.new_sheet()
        ink.open_sheet(sheet)
        wait_sharp(ink, page)
        before = live(page)[0]["w"]
        first = [[100.0, 200.0 + 10 * i] for i in range(20)]
        second = [[100.0 + 10 * i, 400.0] for i in range(1, 20)]
        page.evaluate(HALF_JS, [first, True, False])
        page.set_viewport_size({"width": 600, "height": 1180})
        ink.wait_for(lambda: live(page)[0]["w"] != before and sharp(live(page)[0]), timeout=5)
        page.evaluate(HALF_JS, [second, False, True])
        ink.wait_strokes(sheet, 1)
        assert len(ink.strokes(sheet)[0]["points"]) == len(first) + len(second)
        for pt in (first[0], first[10], second[-1]):  # both halves are on the resized canvas
            assert page.evaluate(ALPHA_JS, pt) > 0
