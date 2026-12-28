"""Members 3 in the browser: the admin's Public switch, the members' Public section, the
read-only view of a public sheet and Copy, on WebKit and Chromium."""

import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from inkpad.members import add_member
from tests.conftest import FIXTURES, App, make_png
from tests.e2e import test_sounds
from tests.e2e.conftest import AXE, CANVAS_INK_JS
from tests.e2e.test_hints import LOW, WORD, click_at, label, place, press, steps, tap

CAM = "c1c2c3c4c5c6"
STROKE = {"id": "5" * 12, "color": "black", "width": 6, "points": [[100, 100, 0.5], [900, 900, 1]]}


@pytest.fixture
def member(browser: Browser, app: App) -> Iterator[Page]:
    """Ann's device, logged in through the login page."""
    key = add_member(app.root, "Ann")
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto("/")
    page.get_by_label("Member key").fill(key)
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    yield page
    context.close()
    assert errors == []


def _worksheet(app: App, name: str) -> dict[str, Any]:
    """An admin sheet with a background and the admin's own ink on it."""
    app.drop(f"{name}.png", make_png(600, 800))
    rows = app.client.get("/api/sheets").json["sheets"]
    sheet_id = next(r["id"] for r in rows if r["name"] == name)
    sheet: dict[str, Any] = app.client.get(f"/api/sheets/{sheet_id}").json
    page = sheet["pages"][0]["id"]
    app.page_path(sheet_id, page, ".ink.json").write_text(
        json.dumps({"strokes": [STROKE], "erased": [], "ops": [], "rev": 1})
    )
    return sheet


WHITE = "rgb(255, 255, 255)"


def _row(page: Page, name: str) -> Locator:
    return page.locator("ul.sheets li").filter(
        has=page.locator(".name").get_by_text(name, exact=True)
    )


def _tint(page: Page, name: str) -> str:
    color: str = _row(page, name).evaluate("li => getComputedStyle(li).backgroundColor")
    return color


def _filled(page: Page, label: str) -> str:
    color: str = page.get_by_role("button", name=label, exact=True).evaluate(
        "b => getComputedStyle(b).backgroundColor"
    )
    return color


def test_the_admin_switches_sheets_and_folders_public_from_the_list(
    page: Page, app: App, tmp_path: Path
) -> None:
    sheet = app.new_sheet("Übung")
    folder = app.client.post("/api/folders", {"name": "Lektion"}).json
    inside = app.new_sheet("Drinnen")
    app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": folder["id"]})
    app.client.post("/api/folders", {"name": "Privat"})
    page.goto("/")
    switch = page.get_by_role("button", name="Public Übung", exact=True)
    expect(switch).to_have_attribute("aria-pressed", "false")
    assert _tint(page, "Übung") == WHITE
    plain = _filled(page, "Public Übung")

    switch.click()
    expect(page.get_by_role("button", name="Public Übung", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["public"] is True
    assert _tint(page, "Übung") != WHITE  # the whole row is tinted
    assert _filled(page, "Public Übung") not in (plain, WHITE)  # the switch is filled
    note = page.get_by_text("Übung is now public", exact=True)
    expect(note).to_be_visible()
    expect(note).to_have_attribute("aria-live", "polite")
    box, bar = note.bounding_box(), page.locator("#bar").bounding_box()
    assert box is not None
    assert bar is not None
    assert box["y"] >= bar["y"] + bar["height"]  # clear of the toolbar
    assert note.evaluate("n => getComputedStyle(n).pointerEvents") == "none"
    expect(note).to_be_hidden(timeout=4500)  # gone after about 3 s

    page.get_by_role("button", name="Public folder Lektion", exact=True).click()
    expect(page.get_by_role("button", name="Public folder Lektion", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.get_by_text("Lektion is now public", exact=True)).to_be_visible()
    assert _tint(page, "Lektion") != WHITE
    assert _tint(page, "Privat") == WHITE
    page.screenshot(path=str(tmp_path / "public-cues-list.png"))

    page.reload()  # the cues come from the server's flags
    expect(page.get_by_role("button", name="Public Übung", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    assert _tint(page, "Übung") != WHITE
    assert _tint(page, "Lektion") != WHITE
    page.get_by_role("link", name="Lektion").click()
    expect(page.get_by_text("Drinnen")).to_be_visible()
    expect(page.get_by_role("button", name="Public Drinnen")).to_have_count(0)  # the folder decides
    assert _tint(page, "Drinnen") != WHITE  # public through its folder

    page.go_back()
    page.get_by_role("button", name="Public Übung", exact=True).click()
    expect(page.get_by_role("button", name="Public Übung", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    expect(page.get_by_text("Übung is private again", exact=True)).to_be_visible()
    assert _tint(page, "Übung") == WHITE
    page.mouse.move(1, 1100)  # off the switch, so its hover colour does not count
    assert _filled(page, "Public Übung") == plain
    page.get_by_role("button", name="Public folder Lektion", exact=True).click()
    expect(page.get_by_role("button", name="Public folder Lektion", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    expect(page.get_by_text("Lektion is private again", exact=True)).to_be_visible()
    assert _tint(page, "Lektion") == WHITE


def test_a_failed_public_switch_shows_no_notification(page: Page, app: App) -> None:
    app.new_sheet("Fehler")
    page.goto("/")
    page.route("**/public", lambda route: route.fulfill(status=500, body="{}"))
    with page.expect_event("dialog") as alert:  # the page fixture accepts it
        page.get_by_role("button", name="Public Fehler", exact=True).click()
    assert "failed: 500" in alert.value.message  # the existing error path
    # checked at once: a retrying expect would outlast the fade
    assert page.get_by_text("Fehler is now public").count() == 0
    expect(page.get_by_role("button", name="Public Fehler", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )


def test_a_member_opens_a_public_sheet_read_only_and_copies_it(member: Page, app: App) -> None:
    sheet = _worksheet(app, "Arbeitsblatt")
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.reload()
    section = member.get_by_role("region", name="Public")
    expect(section.get_by_role("link", name="Arbeitsblatt")).to_be_visible()
    section.get_by_role("link", name="Arbeitsblatt").click()
    expect(member.get_by_role("heading", name="Arbeitsblatt")).to_be_visible()
    expect(member.locator(".page img")).to_have_count(1)  # the background
    member.locator(".page canvas").first.wait_for(state="attached")
    assert member.evaluate(CANVAS_INK_JS) == 0  # the admin's ink never shows
    for tool in ("Black pen", "Eraser", "Text", "Ask AI about this sheet", "Undo"):
        expect(member.get_by_role("button", name=tool)).to_have_count(0)
    expect(member.get_by_role("button", name="Ask AI")).to_have_count(0)
    expect(member.get_by_role("button", name="Delete page")).to_have_count(0)

    member.get_by_role("button", name="Copy to my sheets").click()
    member.wait_for_selector(".page[data-ink='loaded'] canvas")  # their own copy, live
    assert sheet["id"] not in member.url
    expect(member.get_by_role("button", name="Eraser")).to_be_visible()
    expect(member.locator(".page img")).to_have_count(1)
    member.goto("/")
    own = member.locator("ul.sheets.mine")
    expect(own.get_by_role("link", name="Arbeitsblatt")).to_be_visible()


def test_a_member_sees_cameras_and_recorders_read_only_and_the_copy_works(
    member: Page, app: App
) -> None:
    sheet = _worksheet(app, "Heftaufgaben")
    folder, page = app.data / "sheets" / sheet["id"], sheet["pages"][0]["id"]
    camera = {"id": CAM, "page": page, "x": 100, "y": 200, "label": "Aufgabe 2"}
    recorder = {"id": "b" * 12, "page": page, "x": 100, "y": 600, "label": "Frage 1"}
    (folder / "cameras.json").write_text(json.dumps({"items": [camera]}))
    (folder / "recorders.json").write_text(json.dumps({"items": [recorder]}))
    (folder / "transcript-bbbbbbbbbbbb.json").write_text(
        json.dumps({"lang": "de", "state": "done", "text": "Ich heiße Ann"})
    )
    shot = app.client.request(  # the admin's own photo answer
        "POST",
        f"/api/sheets/{sheet['id']}/cameras/{CAM}/photos",
        raw=make_png(200, 100),
        headers={"Content-Type": "image/png"},
    )
    assert shot.status == 201, shot.body
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.goto(f"/#/sheet/{sheet['id']}")
    cam, rec = member.locator(".camera"), member.locator(".recorder")
    expect(cam.locator(".label")).to_have_text("Aufgabe 2")
    expect(rec.locator(".label")).to_have_text("Frage 1")
    expect(cam.get_by_role("button", name="Add photo")).to_be_disabled()
    expect(cam.locator(".thumb")).to_have_count(0)  # never the admin's photos
    expect(rec.get_by_role("button")).not_to_have_count(0)
    for button in cam.get_by_role("button").all() + rec.get_by_role("button").all():
        expect(button).to_be_disabled()
    expect(rec).not_to_contain_text("Ich heiße")  # nor his transcripts
    member.add_script_tag(path=str(AXE))
    result = member.evaluate("axe.run(document.querySelector('.page')).then(r => r.violations)")
    assert [v["id"] for v in result if v["impact"] in ("serious", "critical")] == []

    member.get_by_role("button", name="Copy to my sheets").click()
    member.wait_for_selector(".page[data-ink='loaded'] canvas")
    add = member.locator(".camera").get_by_role("button", name="Add photo")
    expect(add).to_be_enabled()
    expect(member.locator(".camera .thumb")).to_have_count(0)  # empty
    files = [{"name": "heft.png", "mimeType": "image/png", "buffer": make_png(400, 300)}]
    member.locator(".camera input[type=file]").set_input_files(files=files)  # type: ignore[arg-type]
    expect(member.locator(".camera .thumb")).to_have_count(1, timeout=15000)
    # the copy's recorder is a live panel, not the read-only one (whose buttons are all disabled);
    # what it offers depends on the browser (CI's WebKit has no MediaRecorder, agent ADR 0044)
    expect(member.locator(".recorder .label")).to_have_text("Frage 1")
    expect(member.locator(".recorder button[disabled]")).to_have_count(0)


def test_a_member_opens_the_hints_of_a_public_sheet_and_of_the_copy(member: Page, app: App) -> None:
    sheet = app.new_sheet("Lesen")
    place(app, sheet, ([WORD], "the cup"), ([LOW], "the plate"))
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.goto(f"/#/sheet/{sheet['id']}")
    member.wait_for_selector(".page canvas")
    tap(member, 300, 715)
    expect(label(member, "the plate")).to_be_visible()
    tap(member, 300, 415)
    expect(member.locator(".hint-text")).to_have_text(["the cup"])  # one open at a time
    member.mouse.click(*click_at(member, 300, 415))
    expect(label(member)).to_have_count(0)
    tap(member, 300, 415)
    expect(label(member)).to_be_visible()
    tap(member, 800, 1000)  # nowhere near a hint
    expect(label(member)).to_have_count(0)
    steps(member, *press("pen", [300, 415]))
    expect(label(member)).to_have_count(0)
    member.wait_for_timeout(650)  # the pen is no longer busy

    member.get_by_role("button", name="Copy to my sheets").click()
    member.wait_for_selector(".page[data-ink='loaded'] canvas")
    expect(member).not_to_have_url(re.compile(sheet["id"]))
    tap(member, 300, 415)
    expect(label(member)).to_be_visible()


def test_a_member_plays_the_sounds_of_a_public_sheet_and_of_the_copy(
    member: Page, app: App
) -> None:
    sheet = app.new_sheet("Hören")
    test_sounds.place(app, sheet, {"box": WORD})
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.goto(f"/#/sheet/{sheet['id']}")
    member.wait_for_selector(".page canvas")
    steps(member, *press("pen", test_sounds.ICON))
    member.wait_for_timeout(650)  # the pen is no longer busy
    expect(test_sounds.rest(member)).to_be_visible()
    tap(member, *test_sounds.ICON)
    expect(test_sounds.on(member)).to_be_visible()
    member.mouse.click(*click_at(member, *test_sounds.ICON))
    expect(test_sounds.rest(member)).to_be_visible()

    member.get_by_role("button", name="Copy to my sheets").click()
    member.wait_for_selector(".page[data-ink='loaded'] canvas")
    expect(member).not_to_have_url(re.compile(sheet["id"]))
    tap(member, *test_sounds.ICON)
    expect(test_sounds.on(member)).to_be_visible()


def test_a_member_slows_the_audio_of_a_public_sheet(member: Page, app: App) -> None:
    sheet = app.new_sheet("Hören")
    folder = app.data / "sheets" / sheet["id"]
    item = {"id": "a" * 12, "page": sheet["pages"][0]["id"], "x": 100, "y": 200}
    shutil.copy(FIXTURES / "silence.mp3", folder / f"audio-{item['id']}.mp3")
    (folder / "audio.json").write_text(json.dumps({"items": [item]}))
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.goto(f"/#/sheet/{sheet['id']}")
    member.get_by_role("combobox", name="Playback speed").select_option("0.5")
    member.get_by_role("button", name="Play audio").click()
    member.wait_for_function(
        "() => { const a = document.querySelector('.audio-bar audio');"
        " return !a.paused && a.currentTime > 0 && a.playbackRate === 0.5; }"
    )


def test_a_member_copies_a_public_folder_from_the_public_section(member: Page, app: App) -> None:
    folder = app.client.post("/api/folders", {"name": "Lektion 3"}).json
    for name in ("Hören", "Lesen"):
        made = app.new_sheet(name)
        app.client.put(f"/api/sheets/{made['id']}/folder", {"folder": folder["id"]})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    member.reload()
    section = member.get_by_role("region", name="Public")
    section.get_by_role("link", name="Lektion 3").click()
    expect(member.get_by_role("link", name="Hören")).to_be_visible()
    expect(member.get_by_role("link", name="Lesen")).to_be_visible()
    member.get_by_role("button", name="Copy folder to my sheets").click()
    expect(member.get_by_role("heading", name="Lektion 3")).to_be_visible()
    expect(member.get_by_role("button", name="New sheet")).to_be_visible()  # their own folder
    expect(member.locator("ul.sheets li")).to_have_count(2)

    # switching public off hides the section at once; the copies stay
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": False})
    member.goto("/")
    expect(member.get_by_role("region", name="Public")).to_have_count(0)
    expect(member.locator("ul.sheets.mine").get_by_role("link", name="Lektion 3")).to_be_visible()


def test_axe_finds_no_serious_violations_in_the_public_views(member: Page, app: App) -> None:
    sheet = _worksheet(app, "Axe")
    folder = app.client.post("/api/folders", {"name": "Set"}).json
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    for url, ready in (
        ("/", "section.public li"),
        (f"/#/sheet/{sheet['id']}", ".page canvas"),
        (f"/#/public/{folder['id']}", "#bar h1"),
    ):
        member.goto(url)
        member.wait_for_selector(ready)
        member.add_script_tag(path=str(AXE))
        result = member.evaluate("axe.run().then(r => r.violations)")
        bad = [v for v in result if v["impact"] in ("serious", "critical")]
        assert bad == [], json.dumps(bad, indent=1)[:2000]


def test_an_open_public_sheet_goes_back_to_the_list_once_it_is_no_longer_public(
    member: Page, app: App
) -> None:
    sheet = _worksheet(app, "Zurückgezogen")
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    member.goto(f"/#/sheet/{sheet['id']}")
    expect(member.get_by_role("button", name="Copy to my sheets")).to_be_visible()
    member.evaluate("window.dispatchEvent(new Event('focus'))")  # still public: it stays
    member.wait_for_timeout(300)
    expect(member.get_by_role("button", name="Copy to my sheets")).to_be_visible()
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": False})
    member.evaluate("document.dispatchEvent(new Event('visibilitychange'))")  # back to the tab
    expect(member.get_by_role("button", name="New sheet")).to_be_visible()
    expect(member.get_by_role("heading", name="Zurückgezogen")).to_have_count(0)
