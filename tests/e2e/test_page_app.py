"""Seam 2: what a user sees and does in the browser, on WebKit and Chromium."""

import json
import os
import re
import shutil
import threading
from typing import Any

from playwright.sync_api import Dialog, Page, expect

from inkpad.live import LiveServer
from tests.conftest import FIXTURES, PAGE_H, PAGE_W, App, png_size, wait_past
from tests.e2e.conftest import AXE, CANVAS_INK_JS, CANVAS_RED_JS, Ink

STROKE_A = [[100, 300], [400, 320], [700, 300]]
STROKE_B = [[100, 700], [400, 720], [700, 700]]


def test_list_screen_creates_renames_and_deletes(page: Page, app: App) -> None:
    older = app.new_sheet("Older")
    wait_past(app.client.patch(f"/api/sheets/{older['id']}", {"name": "Older"}).json["updated"])
    app.new_sheet("Newer")
    page.goto("/")
    rows = page.locator("li.sheet")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Newer")
    expect(rows.first).to_contain_text("1 page")
    page.get_by_role("button", name="New sheet").click()
    expect(page).to_have_url(re.compile(r"#/sheet/[0-9a-f]{12}$"))
    expect(page.get_by_role("heading", level=1)).to_have_text(re.compile(r"^\d{4}-\d{2}-\d{2}$"))
    page.goto("/#/")
    expect(rows).to_have_count(3)
    page.prompt_answer = "Renamed"  # type: ignore[attr-defined]
    page.get_by_role("button", name="Rename Older").click()
    expect(page.locator(".sheet .name", has_text="Renamed")).to_have_count(1)
    page.get_by_role("button", name="Delete Renamed").click()
    expect(rows).to_have_count(2)
    assert len(list((app.data / "trash").iterdir())) == 1


def test_list_screen_imports_inbox_pdf(page: Page, app: App) -> None:
    app.drop("worksheet.pdf", (FIXTURES / "two-page.pdf").read_bytes())
    page.goto("/")
    expect(page.locator("li.sheet")).to_contain_text("worksheet")
    expect(page.locator("li.sheet")).to_contain_text("2 pages")


def test_pen_stroke_is_saved_and_the_server_draws_the_png(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.draw(STROKE_A)
    ink.wait_strokes(sheet, 1)
    ink.wait_for(lambda: ink.status() == "saved")
    stroke = ink.strokes(sheet)[0]
    assert stroke["color"] == "black"
    assert stroke["points"][0][:2] == [100, 300]
    png = ink.fresh_png(sheet)
    assert png_size(png) == (PAGE_W, PAGE_H)
    assert ink.pixels(png, "black") > 100


def test_reload_shows_the_stroke(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.draw(STROKE_A)
    ink.wait_for(lambda: ink.status() == "saved")
    page.reload()
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    assert page.evaluate(CANVAS_INK_JS) > 100


def test_touch_pointer_draws_nothing(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.draw(STROKE_A, kind="touch")
    assert page.evaluate(CANVAS_INK_JS) == 0
    assert ink.status() == "saved"
    ink.draw(STROKE_A, kind="mouse")
    assert page.evaluate(CANVAS_INK_JS) > 100


def test_clicking_the_eraser_again_returns_to_the_previous_pen(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Blue pen").click()
    eraser = page.get_by_role("button", name="Eraser")
    eraser.click()
    expect(eraser).to_have_attribute("aria-pressed", "true")
    eraser.click()
    expect(eraser).to_have_attribute("aria-pressed", "false")
    expect(page.get_by_role("button", name="Blue pen")).to_have_attribute("aria-pressed", "true")
    ink.draw(STROKE_A)
    ink.wait_strokes(sheet, 1)
    assert ink.strokes(sheet)[0]["color"] == "blue"
    eraser.click()
    page.get_by_role("button", name="Red pen").click()  # picking a pen leaves the eraser
    expect(eraser).to_have_attribute("aria-pressed", "false")


def test_undo_redo_and_eraser_change_saved_ink(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.draw(STROKE_A)
    page.get_by_role("button", name="Blue pen").click()
    ink.draw(STROKE_B)
    ink.wait_strokes(sheet, 2)
    assert [s["color"] for s in ink.strokes(sheet)] == ["black", "blue"]
    page.get_by_role("button", name="Eraser").click()
    ink.draw([[300, 280], [300, 300], [300, 320], [300, 340]])
    ink.wait_strokes(sheet, 1)
    assert ink.strokes(sheet)[0]["color"] == "blue"
    page.get_by_role("button", name="Undo").click()
    ink.wait_strokes(sheet, 2)
    page.get_by_role("button", name="Redo").click()
    ink.wait_strokes(sheet, 1)
    page.get_by_role("button", name="Undo").click()
    page.get_by_role("button", name="Undo").click()
    ink.wait_for(lambda: [s["color"] for s in ink.strokes(sheet)] == ["black"])


def test_draw_then_leave_immediately_saves(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    ink.draw(STROKE_A)
    page.evaluate("location.hash = '#/'")
    ink.wait_strokes(sheet, 1, nth=0)
    assert ink.pixels(ink.fresh_png(sheet), "black") > 100


def test_strokes_written_while_the_socket_is_down_are_sent_when_it_is_back(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    assert app.live is not None
    app.live.shutdown()  # a server restart or Wi-Fi blip
    page.wait_for_selector("body[data-live='no']", state="attached")
    ink.draw(STROKE_A)
    ink.draw(STROKE_B)
    expect(page.get_by_role("status")).to_have_attribute("data-state", "offline")
    page.wait_for_timeout(500)
    assert ink.strokes(sheet) == []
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
        ink.wait_strokes(sheet, 2)
        ink.wait_for(lambda: ink.status() == "saved")
        assert page.evaluate(CANVAS_INK_JS) > 200
    finally:
        again.shutdown()


def _write_marks(app: App, sheet: dict[str, Any], page_ids: list[str]) -> None:
    items = [
        {"kind": "stroke", "points": [[200, 200], [600, 220], [900, 300]], "width": 8},
        {"kind": "label", "x": 300, "y": 500, "text": "der Tisch", "size": 48},
    ]
    marks = {"pages": dict.fromkeys(page_ids, items)}
    (app.data / "sheets" / sheet["id"] / "marks.json").write_text(json.dumps(marks))


def test_marks_toggle_and_absent_from_png(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    _write_marks(app, sheet, [sheet["pages"][0]["id"]])
    ink.open_sheet(sheet)
    toggle = page.get_by_role("button", name="Marks")
    expect(toggle).to_have_attribute("aria-pressed", "true")
    assert page.evaluate(CANVAS_RED_JS) > 100
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "false")
    assert page.evaluate(CANVAS_RED_JS) == 0
    toggle.click()
    assert page.evaluate(CANVAS_RED_JS) > 100
    ink.draw(STROKE_A)
    ink.wait_for(lambda: ink.status() == "saved")
    png = ink.fresh_png(sheet)
    assert ink.pixels(png, "black") > 100
    assert ink.pixels(png, "red") == 0


def test_deleting_a_page_removes_its_marks(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    added = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    first, second = (p["id"] for p in added["pages"])
    _write_marks(app, added, [first, second])
    ink.open_sheet(added)
    page.get_by_role("button", name="Delete page 1").click()
    expect(page.locator(".page")).to_have_count(1)
    marks = app.client.get(f"/api/sheets/{sheet['id']}").json["marks"]
    assert list(marks) == [second]
    assert page.evaluate(CANVAS_RED_JS) > 100
    expect(page.get_by_role("button", name="Delete page 1")).to_be_disabled()


def test_add_page_under_a_page_inserts_a_blank_page_after(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    old_ids = [p["id"] for p in sheet["pages"]]
    ink.open_sheet(sheet)
    expect(page.get_by_role("button", name="+ Page")).to_have_count(0)
    ink.draw(STROKE_B, nth=1)
    ink.wait_strokes(sheet, 1, nth=1)
    page.get_by_role("button", name="Add page below page 1").click()
    expect(page.locator(".page")).to_have_count(3)
    expect(page.locator(".caption span").nth(2)).to_have_text("Page 3 of 3")
    expect(page.get_by_role("button", name="Add page below page 3")).to_be_visible()
    after = app.client.get(f"/api/sheets/{sheet['id']}").json
    assert [after["pages"][0]["id"], after["pages"][2]["id"]] == old_ids
    assert ink.strokes(after, nth=1) == []
    assert len(ink.strokes(after, nth=2)) == 1
    ink.draw(STROKE_A, nth=1)  # the new blank page takes ink like any page
    ink.wait_strokes(after, 1, nth=1)


def test_add_page_asks_first_and_cancel_adds_nothing(app: App, other: Ink) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    other.open_sheet(sheet)  # `other` answers no dialog by itself
    asked: list[str] = []

    def refuse(dialog: Dialog) -> None:
        asked.append(dialog.message)
        dialog.dismiss()

    other.page.once("dialog", refuse)
    other.page.get_by_role("button", name="Add page below page 2").click()
    assert asked == ["Add a blank page below page 2?"]
    expect(other.page.get_by_role("button", name="Delete page 2")).to_be_visible()
    expect(other.page.locator(".page")).to_have_count(2)
    assert len(app.client.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 2
    other.page.once("dialog", lambda dialog: dialog.accept())
    other.page.get_by_role("button", name="Add page below page 2").click()
    expect(other.page.locator(".page")).to_have_count(3)
    assert len(app.client.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 3


def test_add_page_lands_after_its_page_when_another_device_deleted_a_page(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    first, second = (p["id"] for p in sheet["pages"])
    ink.open_sheet(sheet)
    app.client.delete(f"/api/sheets/{sheet['id']}/pages/{first}")
    expect(page.locator(".page")).to_have_count(1)  # the delete reaches this device live
    page.get_by_role("button", name="Add page below page 1").click()
    expect(page.locator(".page")).to_have_count(2)
    after = app.client.get(f"/api/sheets/{sheet['id']}").json
    assert after["pages"][0]["id"] == second
    ink.draw(STROKE_A, nth=1)  # the new page is last on screen, as on the server
    ink.wait_strokes(after, 1, nth=1)


def test_long_sheet_keeps_live_canvases_at_most_six(page: Page, app: App) -> None:
    shutil.copy(FIXTURES / "forty-one-page.pdf", app.data / "inbox" / "long.pdf")
    stamp = 1_000_000_000
    os.utime(app.data / "inbox" / "long.pdf", (stamp, stamp))
    sheet_id = app.client.get("/api/sheets").json["sheets"][0]["id"]
    page.goto(f"/#/sheet/{sheet_id}")
    page.wait_for_selector(".page canvas")
    expect(page.locator(".page")).to_have_count(41)
    seen = set()
    for y in range(0, 41 * 1200, 900):
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(120)
        live = page.evaluate("[...document.querySelectorAll('canvas')].filter(c => c.width).length")
        assert live <= 6
        seen.add(live)
    assert max(seen) >= 2
    assert live >= 1


def test_axe_finds_no_serious_violations(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet("Axe check")
    _write_marks(app, sheet, [sheet["pages"][0]["id"]])
    for url in ("/", f"/#/sheet/{sheet['id']}"):
        page.goto(url)
        page.wait_for_selector("li.sheet, .page canvas")
        page.add_script_tag(path=str(AXE))
        result = page.evaluate("axe.run().then(r => r.violations)")
        bad = [v for v in result if v["impact"] in ("serious", "critical")]
        assert bad == [], json.dumps(bad, indent=1)[:2000]
