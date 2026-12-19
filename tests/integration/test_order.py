"""Seam 3: custom list order (agent ADR 0028): order.json, PUT /api/order, GET /api/sheets order."""

import json
import logging
from typing import Any

import pytest

from tests.conftest import App

MISSING = "0123456789ab"


def new_folder(app: App, name: str = "German") -> dict[str, Any]:
    reply = app.client.post("/api/folders", {"name": name})
    assert reply.status == 201, reply.body
    folder: dict[str, Any] = reply.json
    return folder


def put_order(app: App, list_id: str, ids: object) -> Any:
    return app.client.put("/api/order", {"list": list_id, "ids": ids})


def open_notebook(app: App) -> str:
    notebook: str = app.client.get("/api/notebooks").json["open"]
    return notebook


def order(app: App) -> dict[str, Any]:
    saved: dict[str, Any] = app.client.get("/api/sheets").json["order"]
    return saved


def test_no_saved_order_reads_as_empty_lists(app: App) -> None:
    app.new_sheet("A")
    assert order(app) == {"main": [], "folders": {}}
    assert not (app.data / "order.json").exists()


def test_main_order_round_trip_mixes_folders_and_sheets(app: App) -> None:
    a, b = app.new_sheet("A"), app.new_sheet("B")
    folder = new_folder(app)
    ids = [b["id"], folder["id"], a["id"]]
    reply = put_order(app, "main", ids)
    assert reply.status == 200
    assert reply.json == {"ok": True}
    assert order(app) == {"main": ids, "folders": {}}
    stored = json.loads((app.data / "order.json").read_text("utf-8"))
    assert stored == {"notebooks": {open_notebook(app): ids}, "folders": {}}
    assert not list(app.data.glob(".tmp-*"))  # written as a temp file and renamed


def test_folder_order_round_trip(app: App) -> None:
    folder = new_folder(app)
    a, b = app.new_sheet("A"), app.new_sheet("B")
    for sheet in (a, b):
        app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    ids = [a["id"], b["id"]]
    assert put_order(app, folder["id"], ids).status == 200
    assert order(app) == {"main": [], "folders": {folder["id"]: ids}}


@pytest.mark.parametrize(
    "body",
    [
        {"ids": []},
        {"list": "main"},
        {"list": "main", "ids": "x"},
        {"list": "main", "ids": [1]},
        {"list": "main", "ids": ["not-an-id"]},
        {"list": "main", "ids": ["0123456789ab", "0123456789ab"]},
        {"list": "main", "ids": [f"{n:012x}" for n in range(2001)]},
        {"list": 5, "ids": []},
        {"list": "nope", "ids": []},
        [],
    ],
)
def test_bad_bodies_answer_400(app: App, body: object) -> None:
    reply = app.client.put("/api/order", body)
    assert reply.status == 400, reply.body
    assert not (app.data / "order.json").exists()


def test_unknown_folder_answers_404(app: App) -> None:
    assert put_order(app, MISSING, []).status == 404


def test_ids_that_do_not_belong_to_the_list_are_dropped(app: App) -> None:
    folder = new_folder(app)
    inside, outside = app.new_sheet("In"), app.new_sheet("Out")
    app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": folder["id"]})
    # a sheet in a folder is not in the main list; an unknown id belongs nowhere
    reply = put_order(app, "main", [inside["id"], MISSING, outside["id"], folder["id"]])
    assert reply.status == 200
    assert order(app)["main"] == [outside["id"], folder["id"]]
    assert put_order(app, folder["id"], [outside["id"], inside["id"]]).status == 200
    assert order(app)["folders"] == {folder["id"]: [inside["id"]]}


def test_saving_one_list_keeps_the_others(app: App) -> None:
    folder = new_folder(app)
    a, b = app.new_sheet("A"), app.new_sheet("B")
    app.client.put(f"/api/sheets/{b['id']}/folder", {"folder": folder["id"]})
    put_order(app, "main", [folder["id"], a["id"]])
    put_order(app, folder["id"], [b["id"]])
    assert order(app) == {"main": [folder["id"], a["id"]], "folders": {folder["id"]: [b["id"]]}}


def test_deleted_items_are_ignored_on_read_and_dropped_on_the_next_save(app: App) -> None:
    a, b = app.new_sheet("A"), app.new_sheet("B")
    put_order(app, "main", [a["id"], b["id"]])
    app.client.delete(f"/api/sheets/{a['id']}")
    stored = json.loads((app.data / "order.json").read_text("utf-8"))
    notebook = open_notebook(app)
    assert stored["notebooks"][notebook] == [a["id"], b["id"]]  # a delete leaves the file alone
    assert order(app)["main"] == [b["id"]]
    put_order(app, "main", [b["id"]])
    stored = json.loads((app.data / "order.json").read_text("utf-8"))
    assert stored["notebooks"][notebook] == [b["id"]]


def test_deleted_folder_keeps_the_file_and_reads_clean(app: App) -> None:
    folder = new_folder(app)
    sheet = app.new_sheet("A")
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    put_order(app, folder["id"], [sheet["id"]])
    app.client.delete(f"/api/folders/{folder['id']}")
    assert order(app)["folders"] == {}
    assert order(app)["main"] == []  # the sheet went to the trash with its folder


def test_moving_to_the_folder_it_is_already_in_keeps_its_place(app: App) -> None:
    a, b = app.new_sheet("A"), app.new_sheet("B")
    put_order(app, "main", [a["id"], b["id"]])
    app.client.put(f"/api/sheets/{a['id']}/folder", {"folder": None})
    assert order(app)["main"] == [a["id"], b["id"]]


def test_moving_a_sheet_drops_its_saved_place(app: App) -> None:
    folder = new_folder(app)
    a, b = app.new_sheet("A"), app.new_sheet("B")
    put_order(app, "main", [a["id"], b["id"]])
    app.client.put(f"/api/sheets/{a['id']}/folder", {"folder": folder["id"]})
    app.client.put(f"/api/sheets/{a['id']}/folder", {"folder": None})
    assert order(app)["main"] == [b["id"]]  # back in main, unordered: the page shows it on top


@pytest.mark.parametrize(
    "content", ["{", "[]", '{"main": 5}', '{"main": [], "folders": []}', "\xff"]
)
def test_malformed_file_means_no_custom_order(
    app: App, caplog: pytest.LogCaptureFixture, content: str
) -> None:
    app.new_sheet("A")
    (app.data / "order.json").write_bytes(content.encode("latin-1"))
    with caplog.at_level(logging.ERROR, logger="inkpad"):
        reply = app.client.get("/api/sheets")
    assert reply.status == 200
    assert reply.json["order"] == {"main": [], "folders": {}}
    assert "order.json" in caplog.text


def test_a_save_over_a_malformed_file_replaces_it(app: App) -> None:
    a = app.new_sheet("A")
    (app.data / "order.json").write_text("{", "utf-8")
    assert put_order(app, "main", [a["id"]]).status == 200
    assert order(app) == {"main": [a["id"]], "folders": {}}
