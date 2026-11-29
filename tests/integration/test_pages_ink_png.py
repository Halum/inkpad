"""Seam 1: pages, reading ink, the removed save endpoints, trash for pages."""

import json
import re

import pytest

from tests.conftest import App, make_png
from tests.integration.test_ops import ack, open_ws, send, stroke


@pytest.mark.parametrize("kind", ["ink", "png"])
def test_the_removed_save_endpoints_answer_405_never_404(app: App, kind: str) -> None:
    # A v1 tab treats 404 as "page deleted" and drops its unsaved copy; 405 keeps it.
    sheet = app.new_sheet()
    path = f"/api/sheets/{sheet['id']}/pages/{sheet['pages'][0]['id']}/{kind}"
    body: dict[str, object] = {"strokes": []} if kind == "ink" else {"png": "data:,"}
    assert app.client.put(path, body).status == 405
    assert not app.page_path(sheet["id"], sheet["pages"][0]["id"], f".{kind}.json").exists()


def test_reading_ink_of_a_blank_page(app: App) -> None:
    sheet = app.new_sheet()
    path = f"/api/sheets/{sheet['id']}/pages/{sheet['pages'][0]['id']}/ink"
    assert app.client.get(path).json == {"strokes": [], "erased": [], "rev": 0}
    assert app.client.get(f"/api/sheets/{sheet['id']}/pages/0123456789ab/ink").status == 404


def test_append_page(app: App) -> None:
    sheet = app.new_sheet()
    reply = app.client.post(f"/api/sheets/{sheet['id']}/pages")
    assert reply.status == 200
    pages = reply.json["pages"]
    assert len(pages) == 2
    assert pages[0] == sheet["pages"][0]
    assert pages[1]["background"] is None
    assert pages[1]["id"] != pages[0]["id"]
    assert app.client.get("/api/sheets").json["sheets"][0]["pageCount"] == 2
    assert app.client.post(f"/api/sheets/{'0123456789ab'}/pages").status == 404


def test_delete_page_goes_to_trash_with_page_json(app: App) -> None:
    sheet = app.new_sheet()
    sid = sheet["id"]
    second = app.client.post(f"/api/sheets/{sid}/pages").json["pages"][1]
    first = sheet["pages"][0]
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, {"type": "add", "page": first["id"], "stroke": stroke()}))
    app.page_path(sid, first["id"], ".png").write_bytes(make_png(1240, 1754))
    mark = {"kind": "label", "x": 5, "y": 6, "text": "Fehler"}
    (app.data / "sheets" / sid / "marks.json").write_text(
        json.dumps({"pages": {first["id"]: [mark]}})
    )
    reply = app.client.delete(f"/api/sheets/{sid}/pages/{first['id']}")
    assert reply.status == 200
    assert [p["id"] for p in reply.json["pages"]] == [second["id"]]
    assert reply.json["marks"] == {}
    (trashed,) = (app.data / "trash").iterdir()
    assert re.fullmatch(rf"\d{{8}}T\d{{12}}Z-{sid}-{first['id']}", trashed.name)
    assert sorted(p.name for p in trashed.iterdir()) == sorted(
        ["page.json", f"{first['id']}.ink.json", f"{first['id']}.png"]
    )
    page_json = json.loads((trashed / "page.json").read_text())
    assert page_json == {
        "sheetId": sid,
        "index": 0,
        "page": {"id": first["id"], "background": None},
        "marks": [mark],
    }
    assert not app.page_path(sid, first["id"], ".ink.json").exists()
    assert not app.page_path(sid, first["id"], ".png").exists()
    assert app.client.get(f"/api/sheets/{sid}/pages/{first['id']}/ink").status == 404
    assert app.client.delete(f"/api/sheets/{sid}/pages/{first['id']}").status == 404


def test_deleting_the_last_page_is_409(app: App) -> None:
    sheet = app.new_sheet()
    reply = app.client.delete(f"/api/sheets/{sheet['id']}/pages/{sheet['pages'][0]['id']}")
    assert reply.status == 409
    assert len(app.client.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 1
