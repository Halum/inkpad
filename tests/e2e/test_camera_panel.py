"""The camera panel: pick a picture, the page sends it as a JPEG, its thumbnail shows on every
device of the member on the sheet (spec #164, ticket #165), and the photo viewer (ticket #166)."""

import io
import json
import threading
from typing import Any

import pytest
from PIL import Image
from playwright.sync_api import Page, Route, expect

from inkpad.base import QuotaError
from inkpad.store import Store
from tests.conftest import App
from tests.e2e.conftest import AXE, Ink
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS

C1 = "c00000000001"
FORMAT_TEXT = "This photo's format can't be read in this browser. Pick a JPEG or PNG."
LEAVE_TEXT = "A photo is still uploading and may be lost. Leave anyway?"
FULL_TEXT = "5 photos is the most a camera holds. Delete one to add another."


def _sheet(app: App, items: list[dict[str, Any]]) -> dict[str, Any]:
    """A one page sheet with these cameras on its page."""
    sheet = app.new_sheet()
    folder = app.data / "sheets" / sheet["id"]
    rows = [{"page": sheet["pages"][0]["id"], **item} for item in items]
    (folder / ".tmp-cameras.json").write_text(json.dumps({"items": rows}))
    (folder / ".tmp-cameras.json").replace(folder / "cameras.json")
    return sheet


def _png(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (30, 60, 200)).save(out, "PNG")
    return out.getvalue()


def _pick(page: Page, name: str, data: bytes, mime: str = "image/png") -> None:
    files = [{"name": name, "mimeType": mime, "buffer": data}]
    page.locator(".camera input[type=file]").set_input_files(files=files)  # type: ignore[arg-type]


def test_add_photo_uploads_a_jpeg_and_shows_its_thumbnail_on_both_devices(
    page: Page, app: App, ink: Ink, other: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200, "label": "Aufgabe 2"}])
    other.open_sheet(sheet)
    ink.open_sheet(sheet)
    panel = page.locator(".camera")
    expect(panel.locator(".label")).to_have_text("Aufgabe 2")
    expect(panel.get_by_role("button", name="Add photo")).to_be_visible()
    picker = panel.locator("input[type=file]")
    assert picker.get_attribute("accept") == "image/*"
    assert picker.get_attribute("capture") is None  # iPad and Android offer camera and library
    _pick(page, "answer.png", _png(3000, 1500))
    thumb = panel.get_by_role("button", name="Photo 1 of 1, Aufgabe 2")
    expect(thumb).to_be_visible(timeout=15000)
    theirs = other.page.locator(".camera").get_by_role("button", name="Photo 1 of 1, Aufgabe 2")
    expect(theirs).to_be_visible(timeout=15000)
    page.wait_for_function("() => document.querySelector('.camera .thumb img')?.naturalWidth > 0")
    (stored,) = (app.data / "sheets" / sheet["id"]).glob("photo-*.jpg")
    with Image.open(stored) as im:
        assert (im.format, im.size) == ("JPEG", (2400, 1200))  # the page sent at most 2400 px
    _pick(page, "second.png", _png(400, 300))
    expect(panel.get_by_role("button", name="Photo 2 of 2, Aufgabe 2")).to_be_visible(timeout=15000)
    expect(other.page.locator(".camera .thumb")).to_have_count(2, timeout=15000)


def test_a_file_the_browser_cannot_read_shows_the_format_message(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    _pick(page, "notes.jpg", b"not a picture at all", "image/jpeg")
    expect(page.locator(".camera .note")).to_have_text(FORMAT_TEXT)
    assert not list((app.data / "sheets" / sheet["id"]).glob("photo-*"))


def test_uploading_shows_and_an_error_reply_shows_its_text(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    held: list[Route] = []

    def hold(route: Route) -> None:  # a bound builtin cannot be a Playwright handler
        held.append(route)

    page.route("**/cameras/*/photos", hold)
    _pick(page, "a.png", _png(200, 100))
    note = page.locator(".camera .note")
    expect(note).to_have_text("Uploading…")
    ink.wait_for(lambda: len(held) == 1)
    held[0].fulfill(status=413, json={"error": "Your space is full."})
    expect(note).to_have_text("Not sent: Your space is full.")
    expect(page.locator(".camera .thumb")).to_have_count(0)


@pytest.mark.parametrize("ends", ["saved", "refused"])
def test_leaving_asks_while_a_photo_uploads_and_not_after(
    page: Page, app: App, ink: Ink, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    # The server holds its reply: a request held with page.route can lose its body in WebKit.
    arrived, go = threading.Event(), threading.Event()
    save = Store.save_photo

    def slow(*args: Any, **kwargs: Any) -> Any:
        arrived.set()
        assert go.wait(30)
        if ends == "refused":
            raise QuotaError("Your space is full.")
        return save(*args, **kwargs)

    monkeypatch.setattr(Store, "save_photo", slow)
    page.evaluate(
        "() => { window.asked = [];"
        " window.confirm = (t) => { window.asked.push(t); return false; }; }"
    )
    unload = "window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"
    assert page.evaluate(unload) is True  # nothing to lose yet
    _pick(page, "a.png", _png(200, 100))
    ink.wait_for(arrived.is_set)
    assert page.evaluate(unload) is False  # the browser asks before a reload or close
    page.evaluate("location.hash = '#/'")
    page.wait_for_function("window.asked.length === 1")
    assert page.evaluate("window.asked") == [LEAVE_TEXT]
    assert page.evaluate("location.hash") == f"#/sheet/{sheet['id']}"  # Cancel stays
    go.set()
    if ends == "saved":
        expect(page.locator(".camera .thumb")).to_have_count(1, timeout=15000)
    else:
        expect(page.locator(".camera .note")).to_have_text("Not sent: Your space is full.")
    ink.wait_for(lambda: page.evaluate(unload) is True)  # the socket may show the photo first
    page.evaluate("location.hash = '#/'")
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    assert page.evaluate("window.asked.length") == 1


def test_axe_finds_no_serious_violations_on_the_camera(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200, "label": "Aufgabe 1"}])
    ink.open_sheet(sheet)
    _pick(page, "a.png", _png(200, 100))
    expect(page.locator(".camera .thumb")).to_have_count(1, timeout=15000)
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run(document.querySelector('.camera')).then(r => r.violations)")
    serious = [v["id"] for v in result if v["impact"] in ("serious", "critical")]
    assert serious == []


# -- the viewer and a full camera (ticket #166) --------------------------------------------------


def _upload(app: App, sheet: dict[str, Any], count: int = 1) -> None:
    out = io.BytesIO()
    Image.new("RGB", (1200, 1600), (30, 60, 200)).save(out, "JPEG")
    for _ in range(count):
        path = f"/api/sheets/{sheet['id']}/cameras/{C1}/photos"
        headers: dict[str, str | None] = {"Content-Type": "image/jpeg"}
        assert app.client.request("POST", path, raw=out.getvalue(), headers=headers).status == 201


def test_the_viewer_opens_closes_and_gives_focus_back(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200, "label": "Aufgabe 2"}])
    _upload(app, sheet, 2)
    ink.open_sheet(sheet)
    thumb = page.get_by_role("button", name="Photo 2 of 2, Aufgabe 2")
    viewer = page.get_by_role("dialog", name="Photo 2 of 2, Aufgabe 2")
    thumb.click()
    expect(viewer).to_be_visible()
    assert viewer.get_attribute("aria-modal") == "true"
    page.wait_for_function("() => document.querySelector('.viewer img')?.naturalWidth === 1200")
    box, view = viewer.locator("img").bounding_box(), page.viewport_size
    assert box is not None
    assert view is not None
    assert min(box["x"], box["y"]) >= 0  # the whole photo fits on the screen
    assert box["x"] + box["width"] <= view["width"]
    assert box["y"] + box["height"] <= view["height"]
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run(document.querySelector('.viewer')).then(r => r.violations)")
    assert [v["id"] for v in result if v["impact"] in ("serious", "critical")] == []
    viewer.get_by_role("button", name="Close").click()
    expect(viewer).to_have_count(0)
    expect(thumb).to_be_focused()
    thumb.click()
    expect(viewer).to_be_visible()
    page.keyboard.press("Escape")
    expect(viewer).to_have_count(0)
    expect(thumb).to_be_focused()
    expect(page.locator(".camera .thumb")).to_have_count(2)


def test_deleting_in_the_viewer_removes_the_photo_on_both_devices(
    page: Page, app: App, ink: Ink, other: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet, 2)
    other.open_sheet(sheet)
    ink.open_sheet(sheet)
    other.page.get_by_role("button", name="Photo 1 of 2").click()  # they look at the same photo
    expect(other.page.locator(".viewer")).to_be_visible()
    page.get_by_role("button", name="Photo 1 of 2").click()
    asked: list[str] = []
    page.on("dialog", lambda dialog: asked.append(dialog.message))
    page.get_by_role("button", name="Delete photo").click()
    for device in (page, other.page):
        expect(device.locator(".viewer")).to_have_count(0, timeout=15000)
        expect(device.locator(".camera .thumb")).to_have_count(1, timeout=15000)
        expect(device.get_by_role("button", name="Photo 1 of 1")).to_be_visible()
    assert asked == ["Delete this photo? It moves to the trash folder."]
    expect(page.get_by_role("button", name="Add photo")).to_be_focused()
    assert len(list((app.data / "trash").glob("*-photo-*/photo.json"))) == 1


def test_a_refused_delete_says_why_and_a_cancelled_one_does_nothing(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet)
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Photo 1 of 1").click()
    page.evaluate("() => { window.confirm = () => false; }")
    page.get_by_role("button", name="Delete photo").click()
    expect(page.locator(".viewer")).to_be_visible()
    assert len(list((app.data / "sheets" / sheet["id"]).glob("photo-*.jpg"))) == 1
    page.evaluate("() => { window.confirm = () => true; }")

    def refuse(route: Route) -> None:
        route.fulfill(status=500, json={"error": "internal error"})

    page.route("**/cameras/*/photos/*", refuse)
    page.get_by_role("button", name="Delete photo").click()
    alert = page.locator(".viewer [role=alert]")
    expect(alert).to_have_text("Not deleted: the server answered 500")
    expect(page.get_by_role("button", name="Delete photo")).to_be_enabled()
    expect(page.locator(".camera .thumb")).to_have_count(1)


def test_a_camera_with_5_photos_hides_add_photo_until_one_is_deleted(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet, 4)
    ink.open_sheet(sheet)
    add = page.get_by_role("button", name="Add photo")
    expect(add).to_be_visible()
    _pick(page, "fifth.png", _png(200, 100))
    expect(page.locator(".camera .thumb")).to_have_count(5, timeout=15000)
    expect(add).to_be_hidden()
    expect(page.locator(".camera .note")).to_have_text(FULL_TEXT)
    page.get_by_role("button", name="Photo 5 of 5").click()
    page.get_by_role("button", name="Delete photo").click()
    expect(page.locator(".camera .thumb")).to_have_count(4, timeout=15000)
    expect(add).to_be_visible()
    expect(page.locator(".camera .note")).to_have_text("")


def test_the_viewer_closes_when_the_sheet_is_left(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet)
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Photo 1 of 1").click()
    expect(page.locator(".viewer")).to_be_visible()
    page.evaluate("() => { location.hash = '#/'; }")  # the browser's Back
    expect(page.locator(".camera")).to_have_count(0)
    expect(page.locator(".viewer")).to_have_count(0)


def test_a_thumbnails_picture_stays_inside_its_square(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet, 2)
    ink.open_sheet(sheet)
    thumb = page.locator(".camera .thumb").last
    square, picture = thumb.bounding_box(), thumb.locator("img").bounding_box()
    assert square is not None
    assert picture is not None
    assert (square["width"], square["height"]) == (56, 56)
    assert picture["x"] >= square["x"]  # not over the panel and its Add photo
    assert picture["y"] >= square["y"]
    assert picture["width"] <= 56
    assert picture["height"] <= 56


def _photo_paths(app: App, sheet: dict[str, Any]) -> list[str]:
    (camera,) = app.client.get(f"/api/sheets/{sheet['id']}").json["cameras"]
    return [f"/api/sheets/{sheet['id']}/cameras/{C1}/photos/{p['id']}" for p in camera["photos"]]


def test_a_device_that_was_away_shows_the_photos_as_they_are_now(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet, 5)
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    add = page.get_by_role("button", name="Add photo")
    expect(add).to_be_hidden()
    page.evaluate(HIDE_JS)  # the tab sleeps and its socket closes
    page.wait_for_selector("body[data-live='no']", state="attached")
    assert app.client.delete(_photo_paths(app, sheet)[0]).status == 200
    page.evaluate(SHOW_JS)
    expect(page.locator(".camera .thumb")).to_have_count(4, timeout=15000)
    expect(add).to_be_visible()


def test_the_full_line_replaces_an_old_problem_and_a_delete_clears_it(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    _upload(app, sheet, 4)
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    note = page.locator(".camera .note")
    _pick(page, "notes.jpg", b"not a picture at all", "image/jpeg")
    expect(note).to_have_text(FORMAT_TEXT)
    _upload(app, sheet)  # another device adds the fifth
    expect(note).to_have_text(FULL_TEXT, timeout=15000)
    assert app.client.delete(_photo_paths(app, sheet)[0]).status == 200
    expect(note).to_have_text("", timeout=15000)


def test_a_late_upload_reply_does_not_bring_a_deleted_photo_back(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    page.wait_for_selector("body[data-live='yes']", state="attached")
    page.evaluate(
        """() => {
          const real = window.fetch;
          window.fetch = async (...args) => {
            const reply = await real(...args);
            const held = String(args[0]).endsWith('/photos');
            if (held) await new Promise((go) => { window.__go = go; });
            return reply;
          };
        }"""
    )
    _pick(page, "a.png", _png(200, 100))
    thumbs = page.locator(".camera .thumb")
    expect(thumbs).to_have_count(1, timeout=15000)  # the socket said it first
    assert app.client.delete(_photo_paths(app, sheet)[0]).status == 200
    expect(thumbs).to_have_count(0, timeout=15000)
    page.wait_for_function("() => window.__go")
    page.evaluate("window.__go()")
    expect(page.locator(".camera .note")).to_have_text("")  # the upload is over
    expect(thumbs).to_have_count(0)
