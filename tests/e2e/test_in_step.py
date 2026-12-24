"""An open sheet keeps its placed items in step with the server, whatever order the sheet replies
and the socket's messages come in (agent ADR 0079)."""

import json
import shutil
from typing import Any

from playwright.sync_api import Page, expect

from tests.conftest import FIXTURES, App
from tests.e2e.conftest import Ink
from tests.e2e.test_live_marks_and_android_pen import HIDE_JS, SHOW_JS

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
    _wake(page)
    page.wait_for_load_state("networkidle")
    expect(page.locator(".audio-bar")).to_have_count(3)  # none twice
