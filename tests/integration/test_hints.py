"""Hints (#201, spec #200): hints.json, the sheet reply, a public sheet and its copy."""

import json
import os
from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import App, Client
from tests.integration.test_spaces import _add, _login

HINT = "e1e2e3e4e5e6"
HINT2 = "0123456789ab"


def write_hints(app: App, sheet_id: str, items: object) -> None:
    folder = app.data / "sheets" / sheet_id
    (folder / ".tmp-hints.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-hints.json").replace(folder / "hints.json")


def reply_hints(client: Client, sheet_id: str) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = client.get(f"/api/sheets/{sheet_id}").json["hints"]
    return hints


def hint(page: str, **fields: Any) -> dict[str, Any]:
    return {"id": HINT, "page": page, "boxes": [[139, 374, 108, 30]], "text": "cup"} | fields


def test_the_sheet_reply_lists_a_placed_hint(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    assert reply_hints(app.client, sheet["id"]) == []  # no file
    write_hints(app, sheet["id"], [hint(page, text="  a cup\nto drink from ", extra="no")])
    assert reply_hints(app.client, sheet["id"]) == [hint(page, text="a cup\nto drink from")]


@pytest.mark.parametrize(
    "fields",
    [
        {"boxes": [[0, 0, 8, 8]]},
        {"boxes": [[0, 0, 1240, 1754]]},
        {"boxes": [[10.5, 20.5, 30.5, 40.5]]},
        {"boxes": [[1, 2, 30, 40]] * 6},
        {"text": "x" * 300},
        {"text": " " + "x" * 300 + " "},
        {"text": "1\n2\n3\n4\n5\n6\n7"},
        {"text": "ক্\N{ZERO WIDTH NON-JOINER}ষ ক\N{ZERO WIDTH JOINER}"},
    ],
)
def test_a_hint_at_each_limit_is_kept(app: App, fields: dict[str, Any]) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    write_hints(app, sheet["id"], [hint(page, **fields)])
    want = hint(page, **fields)
    assert reply_hints(app.client, sheet["id"]) == [want | {"text": want["text"].strip()}]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "XYZ"},
        {"page": "ffffffffffff"},
        {"boxes": None},
        {"boxes": []},
        {"boxes": [[1, 2, 30, 40]] * 7},
        {"boxes": [[1, 2, 30, 40], [1, 2, 30]]},
        {"boxes": [[1, 2, 7.9, 40]]},
        {"boxes": [[1, 2, 30, 7.9]]},
        {"boxes": [[-1, 2, 30, 40]]},
        {"boxes": [[1211, 2, 30, 40]]},
        {"boxes": [[1, 1715, 30, 40]]},
        {"boxes": [[1, 2, "30", 40]]},
        {"boxes": [[True, 2, 30, 40]]},
        {"text": None},
        {"text": " \n "},
        {"text": "\N{ZERO WIDTH JOINER} \n\N{ZERO WIDTH NON-JOINER}"},
        {"text": "x" * 301},
        {"text": "1\n2\n3\n4\n5\n6\n7\n8"},
        {"text": "a\tb"},
        {"text": "a\r\nb"},
        {"text": "a\N{LINE SEPARATOR}b"},
        {"text": "a\N{RIGHT-TO-LEFT OVERRIDE}b"},
        {"text": "a" + chr(0xD800) + "b"},
    ],
)
def test_each_bad_hint_is_dropped_alone(app: App, bad: dict[str, Any]) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    good = hint(page, id=HINT2)
    write_hints(app, sheet["id"], ["not a hint", hint(page) | bad, good])
    assert reply_hints(app.client, sheet["id"]) == [good]


def test_a_duplicate_hint_id_keeps_the_first_and_a_page_holds_60(app: App) -> None:
    sheet = app.new_sheet()
    second = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json["pages"][-1]["id"]
    page = sheet["pages"][0]["id"]
    ids = [f"{n:012x}" for n in range(61)]
    rows = [hint(page, id=i) for i in ids]
    on_second = hint(second, id="f" * 12)
    write_hints(app, sheet["id"], [rows[0] | {"text": "first"}, *rows, on_second])
    got = reply_hints(app.client, sheet["id"])
    assert [h["id"] for h in got] == [*ids[:60], "f" * 12]
    assert got[0]["text"] == "first"


@pytest.mark.parametrize("text", ["{not json", '{"items": {}}', "[]"])
def test_a_malformed_hints_file_means_no_hints_and_is_logged(
    app: App, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = app.new_sheet()
    (app.data / "sheets" / sheet["id"] / "hints.json").write_text(text)
    assert reply_hints(app.client, sheet["id"]) == []
    assert "hints.json" in caplog.text


@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_a_hints_file_that_is_a_link_or_fifo_is_never_followed(app: App, kind: str) -> None:
    sheet = app.new_sheet()
    folder = app.data / "sheets" / sheet["id"]
    if kind == "fifo":
        os.mkfifo(folder / "hints.json")
    else:
        real = app.data / "real.json"
        real.write_text(json.dumps({"items": [hint(sheet["pages"][0]["id"])]}))
        (folder / "hints.json").symlink_to(real)
    assert reply_hints(app.client, sheet["id"]) == []


def test_the_hints_of_a_deleted_page_are_dropped(app: App) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    second = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json["pages"][-1]["id"]
    write_hints(app, sheet["id"], [hint(first), hint(second, id=HINT2)])
    assert app.client.request("DELETE", f"/api/sheets/{sheet['id']}/pages/{first}").status == 200
    assert reply_hints(app.client, sheet["id"]) == [hint(second, id=HINT2)]


def test_a_public_sheet_shows_its_hints_and_a_copy_has_them_on_its_own_pages(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start()
    ann = _login(app, _add(app, capsys, "Ann"))
    sheet = app.new_sheet("Two pages")
    app.client.post(f"/api/sheets/{sheet['id']}/pages", {})
    folder = app.data / "sheets" / sheet["id"]
    data = json.loads((folder / "sheet.json").read_text())
    data["pages"][-1]["photo"] = True  # as an image layout item with a photo leaves it
    (folder / "sheet.json").write_text(json.dumps(data))
    page, photo_page = (p["id"] for p in data["pages"])
    write_hints(app, sheet["id"], [hint(page), hint(photo_page, id=HINT2)])
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    assert reply_hints(ann, sheet["id"]) == [hint(page)]

    made = ann.post(f"/api/sheets/{sheet['id']}/copy", {})
    assert made.status == 201, made.body
    want = [hint(made.json["pages"][0]["id"])]
    assert made.json["hints"] == want
    assert reply_hints(ann, made.json["id"]) == want
