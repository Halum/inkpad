"""The camera panel: pick a picture, the page sends it as a JPEG, its thumbnail shows on every
device of the member on the sheet (spec #164, ticket #165)."""

import io
import json
from typing import Any

from PIL import Image
from playwright.sync_api import Page, Route, expect

from tests.conftest import App
from tests.e2e.conftest import AXE, Ink

C1 = "c00000000001"
FORMAT_TEXT = "This photo's format can't be read in this browser. Pick a JPEG or PNG."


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
    _pick(page, "notebook.png", _png(3000, 1500))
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


def test_axe_finds_no_serious_violations_on_the_camera(page: Page, app: App, ink: Ink) -> None:
    sheet = _sheet(app, [{"id": C1, "x": 100, "y": 200, "label": "Aufgabe 1"}])
    ink.open_sheet(sheet)
    _pick(page, "a.png", _png(200, 100))
    expect(page.locator(".camera .thumb")).to_have_count(1, timeout=15000)
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run(document.querySelector('.camera')).then(r => r.violations)")
    serious = [v["id"] for v in result if v["impact"] in ("serious", "critical")]
    assert serious == []
