"""Seam 1: sheet list, create, rename, delete, ids."""

import json
import re
from datetime import UTC, datetime

import pytest

from tests.conftest import App, wait_past

HEX12 = re.compile(r"[0-9a-f]{12}")
ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")


def test_list_is_empty_at_first(app: App) -> None:
    reply = app.client.get("/api/sheets")
    assert reply.status == 200
    assert reply.json == {
        "sheets": [],
        "order": {"main": [], "folders": {}},
        "public": {"folders": [], "sheets": []},
        "notebook": app.client.get("/api/notebooks").json["open"],
    }


def test_create_blank_sheet(app: App) -> None:
    reply = app.client.post("/api/sheets", {"name": "Übung 1"})
    assert reply.status == 201
    sheet = reply.json
    assert HEX12.fullmatch(sheet["id"])
    assert sheet["name"] == "Übung 1"
    assert ISO.fullmatch(sheet["created"])
    assert sheet["updated"] == sheet["created"]
    (page,) = sheet["pages"]
    assert HEX12.fullmatch(page["id"])
    assert page["background"] is None
    assert "pngStale" not in page  # the server draws the PNG; the flag is gone
    listed = app.client.get("/api/sheets").json["sheets"]
    assert listed == [
        {
            "id": sheet["id"],
            "name": "Übung 1",
            "created": sheet["created"],
            "updated": sheet["updated"],
            "pageCount": 1,
            "folder": None,
            "public": False,
            "state": "fresh",
            "answeredPages": 0,
        }
    ]


def test_blank_sheet_without_name_is_named_after_the_utc_date(app: App) -> None:
    before = datetime.now(UTC).date().isoformat()
    sheet = app.client.post("/api/sheets", {}).json
    after = datetime.now(UTC).date().isoformat()
    assert sheet["name"] in {before, after}


def test_rename_trims_the_name(app: App) -> None:
    sheet = app.new_sheet()
    reply = app.client.patch(f"/api/sheets/{sheet['id']}", {"name": "  Kapitel 2  "})
    assert reply.status == 200
    assert reply.json["name"] == "Kapitel 2"
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["name"] == "Kapitel 2"


@pytest.mark.parametrize("bad", ["", "   ", "x" * 121, 5, None])
def test_rename_rejects_bad_names(app: App, bad: object) -> None:
    sheet = app.new_sheet()
    reply = app.client.patch(f"/api/sheets/{sheet['id']}", {"name": bad})
    assert reply.status == 400
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["name"] == "Test"


def test_create_rejects_bad_name(app: App) -> None:
    assert app.client.post("/api/sheets", {"name": ""}).status == 400
    assert app.client.post("/api/sheets", {"name": "x" * 121}).status == 400


def test_list_is_newest_change_first_and_rename_counts_as_a_change(app: App) -> None:
    first = app.new_sheet("first")
    wait_past(first["updated"])
    second = app.new_sheet("second")
    names = [s["name"] for s in app.client.get("/api/sheets").json["sheets"]]
    assert names == ["second", "first"]
    wait_past(second["updated"])
    app.client.patch(f"/api/sheets/{first['id']}", {"name": "first again"})
    names = [s["name"] for s in app.client.get("/api/sheets").json["sheets"]]
    assert names == ["first again", "second"]
    assert second["id"] != first["id"]


def test_get_sheet_returns_pages_and_marks(app: App) -> None:
    sheet = app.new_sheet()
    got = app.client.get(f"/api/sheets/{sheet['id']}").json
    assert got["pages"] == sheet["pages"]
    assert got["marks"] == {}


def test_delete_sheet_moves_it_to_trash(app: App) -> None:
    sheet = app.new_sheet()
    reply = app.client.delete(f"/api/sheets/{sheet['id']}")
    assert reply.status == 200
    assert app.client.get("/api/sheets").json["sheets"] == []
    assert app.client.get(f"/api/sheets/{sheet['id']}").status == 404
    assert app.client.delete(f"/api/sheets/{sheet['id']}").status == 404
    (trashed,) = (app.data / "trash").iterdir()
    assert re.fullmatch(r"\d{8}T\d{12}Z-" + sheet["id"], trashed.name)
    assert (trashed / "sheet.json").is_file()


@pytest.mark.parametrize(
    "ident", ["XYZ", "ABCDEF123456", "abc", "%2e%2e", "0123456789abcdef", "0123456789ab/x"]
)
def test_malformed_ids_are_404(app: App, ident: str) -> None:
    assert app.client.get(f"/api/sheets/{ident}").status == 404
    assert app.client.patch(f"/api/sheets/{ident}", {"name": "x"}).status == 404
    assert app.client.delete(f"/api/sheets/{ident}").status == 404
    assert app.client.post(f"/api/sheets/{ident}/pages").status == 404
    good = "0123456789ab"
    assert app.client.get(f"/api/sheets/{good}/pages/{ident}/ink").status == 404


def test_unknown_sheet_is_404(app: App) -> None:
    assert app.client.get("/api/sheets/0123456789ab").status == 404


def test_wrong_method_is_405(app: App) -> None:
    assert app.client.patch("/api/sheets", {"name": "x"}).status == 405


def _three_pages(app: App) -> tuple[str, list[str]]:
    sheet = app.new_sheet()
    sid = sheet["id"]
    app.client.post(f"/api/sheets/{sid}/pages")
    reply = app.client.post(f"/api/sheets/{sid}/pages")
    return sid, [p["id"] for p in reply.json["pages"]]


def test_add_page_after_inserts_right_after_that_page(app: App) -> None:
    sid, ids = _three_pages(app)
    reply = app.client.post(f"/api/sheets/{sid}/pages", {"after": ids[0]})
    assert reply.status == 200
    order = [p["id"] for p in reply.json["pages"]]
    assert order[0] == ids[0]
    assert order[2:] == ids[1:]
    saved = json.loads((app.data / "sheets" / sid / "sheet.json").read_text())
    assert [p["id"] for p in saved["pages"]] == order


def test_add_page_without_after_appends(app: App) -> None:
    sid, ids = _three_pages(app)
    bodies: list[dict[str, str] | None] = [None, {}]
    for body in bodies:
        order = [p["id"] for p in app.client.post(f"/api/sheets/{sid}/pages", body).json["pages"]]
        assert order[: len(ids)] == ids
        ids = order


@pytest.mark.parametrize("after", ["0" * 12, "NOT-AN-ID", "ABCDEF123456", 5, None])
def test_add_page_after_unknown_page_is_404(app: App, after: object) -> None:
    sid, ids = _three_pages(app)
    status = app.client.post(f"/api/sheets/{sid}/pages", {"after": after}).status
    assert status == (200 if after is None else 404)
    if after is not None:
        assert len(app.client.get(f"/api/sheets/{sid}").json["pages"]) == len(ids)
