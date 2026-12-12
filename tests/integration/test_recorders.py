"""Recorders 1 (#114): recorders.json, the sheet reply, the public view and Copy."""

import json
from typing import Any

import pytest

from tests.conftest import App

REC = "a1b2c3d4e5f6"
REC2 = "0123456789ab"


def write_recorders(app: App, sheet_id: str, items: object) -> None:
    folder = app.data / "sheets" / sheet_id
    (folder / ".tmp-recorders.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-recorders.json").replace(folder / "recorders.json")


def reply_recorders(app: App, sheet_id: str) -> list[dict[str, Any]]:
    recorders: list[dict[str, Any]] = app.client.get(f"/api/sheets/{sheet_id}").json["recorders"]
    return recorders


def test_sheet_reply_lists_a_placed_recorder_with_state_none(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    write_recorders(app, sheet["id"], [{"id": REC, "page": page, "x": 10, "y": 20}])
    assert reply_recorders(app, sheet["id"]) == [
        {"id": REC, "page": page, "x": 10, "y": 20, "label": None, "lang": "de", "state": "none"}
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "XYZ"},
        {"id": "a1b2c3d4e5f"},
        {"page": "ffffffffffff"},
        {"x": -1},
        {"x": 1241},
        {"y": 1755},
        {"x": "10"},
        {"label": ""},
        {"label": "x" * 61},
        {"label": "two\nlines"},
        {"lang": "fr"},
        {"lang": None},
    ],
)
def test_each_bad_recorder_is_dropped_alone(app: App, bad: dict[str, Any]) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    good = {"id": REC2, "page": page, "x": 1240, "y": 1754, "label": "x" * 60, "lang": "en"}
    write_recorders(app, sheet["id"], [{"id": REC, "page": page, "x": 1, "y": 2} | bad, good])
    assert reply_recorders(app, sheet["id"]) == [good | {"state": "none"}]


def test_a_duplicate_id_keeps_only_the_first_item(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    first = {"id": REC, "page": page, "x": 1, "y": 2, "label": "Frage 1"}
    write_recorders(app, sheet["id"], [first, first | {"label": "Frage 2"}])
    assert [r["label"] for r in reply_recorders(app, sheet["id"])] == ["Frage 1"]


def test_an_invalid_first_item_still_claims_its_id(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    valid = {"id": REC, "page": page, "x": 1, "y": 2}
    write_recorders(app, sheet["id"], [valid | {"lang": "fr"}, valid])
    assert reply_recorders(app, sheet["id"]) == []


def test_a_recorder_on_a_deleted_page_drops_on_read(app: App) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    second = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json["pages"][-1]["id"]
    write_recorders(
        app,
        sheet["id"],
        [{"id": REC, "page": first, "x": 1, "y": 2}, {"id": REC2, "page": second, "x": 1, "y": 2}],
    )
    deleted = app.client.delete(f"/api/sheets/{sheet['id']}/pages/{first}")
    assert deleted.status == 200, deleted.body
    assert [r["id"] for r in reply_recorders(app, sheet["id"])] == [REC2]
    assert "recorders.json" in {p.name for p in (app.data / "sheets" / sheet["id"]).iterdir()}


def test_a_page_holds_at_most_20_recorders_in_file_order(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    ids = [f"{n:012x}" for n in range(21)]
    write_recorders(app, sheet["id"], [{"id": i, "page": page, "x": 0, "y": 0} for i in ids])
    assert [r["id"] for r in reply_recorders(app, sheet["id"])] == ids[:20]


@pytest.mark.parametrize("text", ["{not json", '{"items": {}}', "[]"])
def test_a_malformed_file_means_no_recorders_and_is_logged(
    app: App, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = app.new_sheet()
    (app.data / "sheets" / sheet["id"] / "recorders.json").write_text(text)
    assert reply_recorders(app, sheet["id"]) == []
    assert "recorders.json" in caplog.text


def test_no_recorders_file_means_an_empty_list(app: App) -> None:
    assert reply_recorders(app, app.new_sheet()["id"]) == []
