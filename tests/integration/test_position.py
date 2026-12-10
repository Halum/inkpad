"""Seam 4: the last position in a sheet (agent ADR 0029): position.json and its endpoint."""

import json
import logging
from typing import Any

import pytest

from tests.conftest import App, wait_past

MISSING = "0123456789ab"


def put_position(app: App, sheet_id: str, body: object) -> Any:
    return app.client.put(f"/api/sheets/{sheet_id}/position", body)


def position(app: App, sheet_id: str) -> Any:
    return app.client.get(f"/api/sheets/{sheet_id}").json["position"]


def test_no_saved_position_reads_as_null(app: App) -> None:
    sheet = app.new_sheet()
    assert sheet["position"] is None
    assert position(app, sheet["id"]) is None
    assert not (app.data / "sheets" / sheet["id"] / "position.json").exists()


def test_position_round_trip(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    reply = put_position(app, sheet["id"], {"page": page, "y": 0.25})
    assert reply.status == 200
    assert reply.json == {"ok": True}
    assert position(app, sheet["id"]) == {"page": page, "y": 0.25}
    stored = json.loads((app.data / "sheets" / sheet["id"] / "position.json").read_text("utf-8"))
    assert stored["page"] == page
    assert stored["y"] == 0.25
    assert isinstance(stored["updated"], str)
    assert not list((app.data / "sheets" / sheet["id"]).glob(".tmp-*"))  # temp file, then rename


def test_last_write_wins_and_the_ends_are_allowed(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    for y in (0, 1, 0.5):
        assert put_position(app, sheet["id"], {"page": page, "y": y}).status == 200
    assert position(app, sheet["id"]) == {"page": page, "y": 0.5}


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"y": 0.5},
        {"page": "PAGE"},
        {"page": "PAGE", "y": -0.1},
        {"page": "PAGE", "y": 1.1},
        {"page": "PAGE", "y": "0.5"},
        {"page": "PAGE", "y": True},
        {"page": "PAGE", "y": None},
        {"page": 5, "y": 0.5},
        {"page": "ABCDEF012345", "y": 0.5},
        {"page": "short", "y": 0.5},
        [],
    ],
)
def test_bad_bodies_answer_400(app: App, bad: Any) -> None:
    sheet = app.new_sheet()
    if isinstance(bad, dict) and bad.get("page") == "PAGE":
        bad = {**bad, "page": sheet["pages"][0]["id"]}
    reply = put_position(app, sheet["id"], bad)
    assert reply.status == 400, reply.body
    assert not (app.data / "sheets" / sheet["id"] / "position.json").exists()


def test_unknown_sheet_and_unknown_page_answer_404(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    assert put_position(app, MISSING, {"page": page, "y": 0.5}).status == 404
    assert put_position(app, sheet["id"], {"page": MISSING, "y": 0.5}).status == 404
    assert not (app.data / "sheets" / sheet["id"] / "position.json").exists()


def test_a_write_needs_a_json_content_type(app: App) -> None:
    sheet = app.new_sheet()
    status, _ = app.raw(
        f"PUT /api/sheets/{sheet['id']}/position HTTP/1.0\r\nContent-Type: text/plain\r\n"
        "Content-Length: 2\r\n\r\n{}".encode()
    )
    assert status == 415


def test_saving_a_position_leaves_updated_and_list_order_alone(app: App) -> None:
    a = app.new_sheet("A")
    wait_past(a["updated"])  # a tie on updated and created would fall to the random ids
    b = app.new_sheet("B")
    before = app.client.get("/api/sheets").json
    assert put_position(app, a["id"], {"page": a["pages"][0]["id"], "y": 0.4}).status == 200
    after = app.client.get("/api/sheets").json
    assert after == before
    assert [r["id"] for r in after["sheets"]] == [b["id"], a["id"]]
    assert app.client.get(f"/api/sheets/{a['id']}").json["updated"] == a["updated"]


def test_a_deleted_page_reads_as_null(app: App) -> None:
    sheet = app.new_sheet()
    second = app.client.post(f"/api/sheets/{sheet['id']}/pages").json["pages"][1]["id"]
    assert put_position(app, sheet["id"], {"page": second, "y": 0.5}).status == 200
    assert app.client.delete(f"/api/sheets/{sheet['id']}/pages/{second}").status == 200
    assert position(app, sheet["id"]) is None


def test_a_page_added_above_keeps_the_position(app: App) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    assert put_position(app, sheet["id"], {"page": first, "y": 0.3}).status == 200
    app.client.post(f"/api/sheets/{sheet['id']}/pages", {"after": first})
    assert position(app, sheet["id"]) == {"page": first, "y": 0.3}


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        "{}",
        '{"page": 5, "y": 0.5}',
        '{"page": "PAGE", "y": 2}',
        '{"page": "PAGE", "y": true}',
        "\xff",
    ],
)
def test_a_malformed_file_reads_as_null(
    app: App, caplog: pytest.LogCaptureFixture, content: str
) -> None:
    sheet = app.new_sheet()
    text = content.replace("PAGE", sheet["pages"][0]["id"])
    (app.data / "sheets" / sheet["id"] / "position.json").write_bytes(text.encode("latin-1"))
    with caplog.at_level(logging.WARNING, logger="inkpad"):
        reply = app.client.get(f"/api/sheets/{sheet['id']}")
    assert reply.status == 200
    assert reply.json["position"] is None
    assert "position.json" in caplog.text


def test_a_save_over_a_malformed_file_replaces_it(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    (app.data / "sheets" / sheet["id"] / "position.json").write_text("{", "utf-8")
    assert put_position(app, sheet["id"], {"page": page, "y": 0.6}).status == 200
    assert position(app, sheet["id"]) == {"page": page, "y": 0.6}
