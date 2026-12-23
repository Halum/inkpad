"""Regressions for review round 1 (stale saves, local copy, stroke limit, 404, errors)."""

import json
from typing import Any

from playwright.sync_api import Page, Route, WebSocketRoute, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import Ink

STROKE_A = [[100, 300], [400, 320], [700, 300]]
STROKE_B = [[100, 700], [400, 720], [700, 700]]


def _count(route: Route) -> int:
    body = json.loads(route.request.post_data or "{}")
    return len(body.get("strokes", []))


def _hold_back_pages(ws: WebSocketRoute) -> None:
    """Pass the socket through except the live `pages` list, so a page deleted over HTTP stays on
    screen until the test has drawn on it (otherwise the 0.5 s watch can remove it mid-draw)."""
    server = ws.connect_to_server()

    def from_server(message: str | bytes) -> None:
        if json.loads(message)["type"] != "pages":
            ws.send(message)

    ws.on_message(server.send)
    server.on_message(from_server)


def test_stroke_is_split_at_5000_points(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    pts = [[100 + (i % 100) * 10, 100 + (i // 100) * 25] for i in range(5200)]
    ink.draw(pts)
    ink.wait_for(lambda: ink.status() == "saved", timeout=30)
    strokes = ink.strokes(sheet)
    assert len(strokes) == 2
    assert all(len(s["points"]) <= 5000 for s in strokes)
    assert strokes[1]["points"][0] == strokes[0]["points"][-1]
    assert sum(len(s["points"]) for s in strokes) == 5201


def test_a_refused_stroke_is_not_retried_and_says_so(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    tiny = {"color": "black", "width": 1, "points": [[1, 2, 0.5]]}
    full = {"strokes": [{**tiny, "id": f"{i:012x}"} for i in range(20000)]}
    app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json").write_text(json.dumps(full))
    ink.open_sheet(sheet)
    ink.draw(STROKE_A)
    ink.wait_for(lambda: ink.status() == "rejected")
    assert "page is full" in str(page.get_by_role("status").get_attribute("aria-label"))
    page.wait_for_timeout(1000)
    assert len(ink.strokes(sheet)) == 20000


def test_a_stroke_on_a_page_deleted_elsewhere_goes_to_its_trash(
    page: Page, app: App, ink: Ink
) -> None:
    page.route_web_socket("**/ws**", _hold_back_pages)
    sheet = app.new_sheet()
    two = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    ink.open_sheet(two)
    gone = two["pages"][0]["id"]
    app.client.delete(f"/api/sheets/{sheet['id']}/pages/{gone}")
    ink.draw(STROKE_A)
    ink.wait_for(lambda: ink.status() == "saved")
    (folder,) = (app.data / "trash").glob(f"*-{gone}")
    (late,) = json.loads((folder / "late-ops.json").read_text())
    assert late["type"] == "add"
    assert late["stroke"]["points"][0][:2] == [100, 300]


def test_page_deleted_before_its_ink_loads_is_removed(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    two = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    first = two["pages"][0]["id"]

    def handler(route: Route) -> None:
        reply = route.fetch()  # the page list still holds the page when this is served
        app.client.delete(f"/api/sheets/{sheet['id']}/pages/{first}")
        route.fulfill(response=reply)

    # Only the first read: the page reads the sheet again when its socket opens (agent ADR 0071).
    page.route(f"**/api/sheets/{sheet['id']}", handler, times=1)
    page.goto(f"/#/sheet/{sheet['id']}")
    # The pages list sent on join removes it, or its ink GET answering 404; either way it goes.
    expect(page.locator(".page")).to_have_count(1)


def test_failed_ink_load_is_retried(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    failures = [1]

    def handler(route: Route) -> None:
        if route.request.method == "GET" and failures:
            failures.pop()
            route.abort()
        else:
            route.continue_()

    page.route("**/api/sheets/*/pages/*/ink", handler)
    page.goto(f"/#/sheet/{sheet['id']}")
    expect(page.locator(".page")).to_have_attribute("data-ink", "error")
    expect(page.locator(".page")).to_have_attribute("data-ink", "loaded", timeout=15000)


def test_saved_png_contains_the_background(page: Page, app: App, ink: Ink) -> None:
    app.drop("photo.jpg", (FIXTURES / "photo.jpg").read_bytes())
    listed: dict[str, Any] = app.client.get("/api/sheets").json
    sheet = app.client.get(f"/api/sheets/{listed['sheets'][0]['id']}").json
    ink.open_sheet(sheet)
    ink.draw([[10, 10], [20, 10]])
    ink.wait_for(lambda: ink.status() == "saved")
    assert ink.pixels(ink.fresh_png(sheet), "nonwhite") > 20000


def test_new_ink_stays_under_marks(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    marks = {"pages": {sheet["pages"][0]["id"]: [
        {"kind": "stroke", "points": [[200, 200], [600, 220], [900, 300]], "width": 8}
    ]}}  # fmt: skip
    (app.data / "sheets" / sheet["id"] / "marks.json").write_text(json.dumps(marks))
    ink.open_sheet(sheet)
    ink.draw([[400, 150], [400, 190], [400, 230], [400, 270]])
    r, g, _b, _a = page.evaluate(
        """() => {
          const c = document.querySelector('.page canvas');
          const k = c.width / 1240;
          return [...c.getContext('2d').getImageData(Math.round(400 * k), 210, 1, 1).data];
        }"""
    )
    assert r > 200
    assert g < 80
