"""Marks never hide under a camera or recorder panel: the reply moves them (agent ADR 0063)."""

import json
from typing import Any

from tests.conftest import App
from tests.integration.test_live import _connect, _next
from tests.integration.test_marks import marks_of, write_marks

CAM = "c1c2c3c4c5c6"
REC = "a1a2a3a4a5a6"


def place(app: App, sheet_id: str, name: str, items: list[dict[str, Any]]) -> None:
    (app.data / "sheets" / sheet_id / name).write_text(json.dumps({"items": items}))


def label(x: float, y: float, text: str = "Nr. 11: 3 / 3", size: float = 30) -> dict[str, Any]:
    return {"kind": "label", "x": x, "y": y, "text": text, "size": size}


def test_marks_under_a_camera_move_below_it_together(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": pid, "x": 105, "y": 915}])
    tick = {"kind": "stroke", "points": [[540, 978], [552, 992], [578, 962]], "width": 4}
    write_marks(app, sheet["id"], {"pages": {pid: [label(130, 990), tick, label(130, 1040)]}})
    first, moved_tick, second = marks_of(app, sheet["id"])[pid]
    top = min(first["y"] - 30, min(p[1] for p in moved_tick["points"]) - 2)
    assert top >= 915 + 220  # below the camera's 560 x 220 footprint
    dy = first["y"] - 990
    assert second["y"] == 1040 + dy  # moved as one group, layout kept
    assert [p[1] for p in moved_tick["points"]] == [978 + dy, 992 + dy, 962 + dy]
    assert [p[0] for p in moved_tick["points"]] == [540, 552, 578]


def test_marks_beside_a_panel_stay_where_they_are(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": pid, "x": 105, "y": 915}])
    beside = label(700, 990)
    write_marks(app, sheet["id"], {"pages": {pid: [beside]}})
    assert marks_of(app, sheet["id"])[pid] == [beside]


def test_marks_under_a_recorder_near_the_bottom_move_above_it(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "recorders.json", [{"id": REC, "page": pid, "x": 80, "y": 1400}])
    write_marks(app, sheet["id"], {"pages": {pid: [label(100, 1600)]}})
    (moved,) = marks_of(app, sheet["id"])[pid]
    assert moved["y"] <= 1400  # its baseline above the panel's 560 x 340 footprint
    assert moved["y"] - 30 >= 0


def test_a_panel_on_another_page_moves_nothing(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    other = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json["pages"][1]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": other, "x": 105, "y": 915}])
    write_marks(app, sheet["id"], {"pages": {pid: [label(130, 990)]}})
    assert marks_of(app, sheet["id"])[pid] == [label(130, 990)]


def test_the_file_keeps_what_was_written(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": pid, "x": 105, "y": 915}])
    write_marks(app, sheet["id"], {"pages": {pid: [label(130, 990)]}})
    marks_of(app, sheet["id"])
    saved = json.loads((app.data / "sheets" / sheet["id"] / "marks.json").read_text())
    assert saved["pages"][pid] == [label(130, 990)]


def test_marks_without_size_or_width_are_moved_too(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": pid, "x": 105, "y": 915}])
    bare = {"kind": "label", "x": 130, "y": 990, "text": "ok"}
    line = {"kind": "stroke", "points": [[130, 1000], [140, 1010]]}
    write_marks(app, sheet["id"], {"pages": {pid: [bare, line]}})
    moved_label, moved_line = marks_of(app, sheet["id"])[pid]
    assert moved_label["y"] - 32 >= 915 + 220
    assert min(p[1] for p in moved_line["points"]) >= 915 + 220


def test_a_panel_past_the_page_edge_is_moved_in_first(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": pid, "x": 1000, "y": 1600}])
    # shown at x 680..1240, y 1534..1754, so this label under it moves up
    write_marks(app, sheet["id"], {"pages": {pid: [label(700, 1600, "ok")]}})
    (moved,) = marks_of(app, sheet["id"])[pid]
    assert moved["y"] < 1534


def test_marks_with_no_room_on_either_side_stay(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "recorders.json", [{"id": REC, "page": pid, "x": 80, "y": 700}])
    tall = {"kind": "stroke", "points": [[100, 20], [100, 1740]], "width": 4}
    write_marks(app, sheet["id"], {"pages": {pid: [tall]}})
    assert marks_of(app, sheet["id"])[pid] == [tall]


def test_the_socket_pushes_the_moved_marks(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    place(app, sheet["id"], "cameras.json", [{"id": CAM, "page": pid, "x": 105, "y": 915}])
    write_marks(app, sheet["id"], {"pages": {pid: [label(130, 990)]}})
    with _connect(app, f"/ws?sheet={sheet['id']}") as ws:
        (pushed,) = _next(ws)["marks"][pid]
    assert pushed == marks_of(app, sheet["id"])[pid][0]
    assert pushed["y"] != 990
