"""An open sheet follows an inbox update with no reload (agent ADR 0031)."""

import json
import os
import time

from playwright.sync_api import Page

from tests.conftest import App, make_png
from tests.e2e.conftest import Ink

TAG_JS = "() => document.querySelectorAll('.page').forEach((el, i) => { el.__keep = i; })"
KEPT_JS = "() => [...document.querySelectorAll('.page')].map((el) => el.__keep ?? null)"


def drop(app: App, sheet_id: str, ops: list[dict[str, object]], png: bytes) -> None:
    hidden = app.data / "inbox" / f".update-{sheet_id}-e2e"
    hidden.mkdir()
    (hidden / "update.json").write_text(json.dumps({"ops": ops}))
    (hidden / "n.png").write_bytes(png)
    final = app.data / "inbox" / f"update-{sheet_id}-e2e"
    hidden.rename(final)
    os.utime(final, (time.time() - 10, time.time() - 10))


def test_a_replaced_page_swaps_and_an_added_page_appears_without_reload(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    for _ in range(2):
        sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    ids = [p["id"] for p in sheet["pages"]]
    ink.open_sheet(sheet)
    page.evaluate(TAG_JS)
    drop(
        app,
        sheet["id"],
        [{"op": "replace", "page": ids[1], "file": "n.png"}, {"op": "add", "file": "n.png"}],
        make_png(100, 100),
    )
    ink.wait_for(lambda: page.locator(".page").count() == 4, timeout=15)
    # Only the touched pages changed: pages 0 and 2 are the same DOM nodes as before.
    kept = page.evaluate(KEPT_JS)
    assert kept[0] == 0
    assert kept[1] is None
    assert kept[2] == 2
    assert kept[3] is None
