"""Seam 1: marks written by Claude are served, tolerated when broken."""

import json
import logging
import os
from typing import Any

import pytest

from tests.conftest import App

STROKE_MARK = {"kind": "stroke", "points": [[1, 2], [30.5, 40]], "width": 6}
LABEL_MARK = {"kind": "label", "x": 100, "y": 200, "text": "der Tisch", "size": 40}


def write_marks(app: App, sheet_id: str, content: object) -> None:
    raw = content if isinstance(content, bytes) else json.dumps(content).encode()
    (app.data / "sheets" / sheet_id / "marks.json").write_bytes(raw)


def marks_of(app: App, sheet_id: str) -> Any:
    reply = app.client.get(f"/api/sheets/{sheet_id}")
    assert reply.status == 200
    return reply.json["marks"]


def test_marks_are_served_with_the_sheet(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    write_marks(app, sheet["id"], {"pages": {pid: [STROKE_MARK, LABEL_MARK]}})
    assert marks_of(app, sheet["id"]) == {pid: [STROKE_MARK, LABEL_MARK]}


def test_width_and_size_are_optional(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    plain = [
        {"kind": "stroke", "points": [[1, 2]]},
        {"kind": "label", "x": 1, "y": 2, "text": "x"},
    ]
    write_marks(app, sheet["id"], {"pages": {pid: plain}})
    assert marks_of(app, sheet["id"]) == {pid: plain}


BAD_MARKS: list[object] = [
    5,
    "x",
    {"kind": "circle", "x": 1, "y": 2},
    {"kind": "stroke"},
    {"kind": "stroke", "points": []},
    {"kind": "stroke", "points": "x"},
    {"kind": "stroke", "points": [[1, 2, 3]]},
    {"kind": "stroke", "points": [[1, "2"]]},
    {"kind": "stroke", "points": [[True, 2]]},
    {"kind": "stroke", "points": [[1, 2]], "width": 0},
    {"kind": "stroke", "points": [[1, 2]], "width": 21},
    {"kind": "stroke", "points": [[1, 2]], "width": True},
    {"kind": "stroke", "points": [[1, 2]] * 5001},
    {"kind": "label", "x": 1, "y": 2},
    {"kind": "label", "x": 1, "y": 2, "text": ""},
    {"kind": "label", "x": 1, "y": 2, "text": 5},
    {"kind": "label", "x": 1, "y": 2, "text": "a" * 201},
    {"kind": "label", "y": 2, "text": "a"},
    {"kind": "label", "x": "1", "y": 2, "text": "a"},
    {"kind": "label", "x": 1, "y": 2, "text": "a", "size": 0},
    {"kind": "label", "x": 1, "y": 2, "text": "a", "size": True},
]


def test_invalid_marks_are_dropped_one_by_one(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    items = [BAD_MARKS[0], STROKE_MARK, *BAD_MARKS[1:], LABEL_MARK]
    write_marks(app, sheet["id"], {"pages": {pid: items}})
    assert marks_of(app, sheet["id"]) == {pid: [STROKE_MARK, LABEL_MARK]}


def test_a_label_of_exactly_200_chars_is_kept(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    label = {"kind": "label", "x": 1, "y": 2, "text": "a" * 200}
    write_marks(app, sheet["id"], {"pages": {pid: [label]}})
    assert marks_of(app, sheet["id"]) == {pid: [label]}


def test_marks_for_unknown_pages_and_non_lists_are_dropped(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    write_marks(
        app,
        sheet["id"],
        {"pages": {pid: [LABEL_MARK], "0123456789ab": [LABEL_MARK], "ghost": [LABEL_MARK]}},
    )
    assert marks_of(app, sheet["id"]) == {pid: [LABEL_MARK]}
    write_marks(app, sheet["id"], {"pages": {pid: "nope"}})
    assert marks_of(app, sheet["id"]) == {}


@pytest.mark.parametrize(
    "raw", [b"", b"{", b"[]", b'"x"', b'{"pages": []}', b'{"pages": NaN}', b"{}", b"\xff\xfe"]
)
def test_malformed_marks_file_means_no_marks_and_no_crash(app: App, raw: bytes) -> None:
    sheet = app.new_sheet()
    write_marks(app, sheet["id"], raw)
    assert marks_of(app, sheet["id"]) == {}
    assert app.client.get("/api/sheets").status == 200


def test_marks_of_a_deleted_page_disappear_with_it(app: App) -> None:
    sheet = app.new_sheet()
    sid = sheet["id"]
    first = sheet["pages"][0]["id"]
    second = app.client.post(f"/api/sheets/{sid}/pages").json["pages"][1]["id"]
    write_marks(app, sid, {"pages": {first: [LABEL_MARK], second: [STROKE_MARK]}})
    app.client.delete(f"/api/sheets/{sid}/pages/{first}")
    assert marks_of(app, sid) == {second: [STROKE_MARK]}


def test_a_malformed_marks_file_is_logged_once_until_it_changes(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = app.new_sheet()
    path = app.data / "sheets" / sheet["id"] / "marks.json"
    write_marks(app, sheet["id"], b"{not json")
    with caplog.at_level(logging.WARNING, logger="inkpad"):
        for _ in range(3):
            assert marks_of(app, sheet["id"]) == {}
        assert sum("marks" in r.getMessage() for r in caplog.records) == 1
        write_marks(app, sheet["id"], b"[1, 2]")
        os.utime(path, ns=(path.stat().st_mtime_ns + 10**9,) * 2)
        for _ in range(2):
            assert marks_of(app, sheet["id"]) == {}
        assert sum("marks" in r.getMessage() for r in caplog.records) == 2
