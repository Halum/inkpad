"""Sheet states (#251): fresh, in progress and done, as the server's sheet list says them."""

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import App, Client
from tests.integration.test_cameras import CAM, write_cameras
from tests.integration.test_cameras import upload as upload_photo
from tests.integration.test_ops import ack, new_id, open_ws, recv, send, stroke
from tests.integration.test_public import three  # noqa: F401 - a fixture
from tests.integration.test_recorders import REC, write_recorders
from tests.integration.test_recordings import upload as upload_recording

TEXT = {"kind": "text", "color": "black", "size": 32, "x": 100, "y": 200, "text": "der Tisch"}


def row(app: App, sheet: dict[str, Any], client: Client | None = None) -> dict[str, Any]:
    rows = (client or app.client).get("/api/sheets").json["sheets"]
    found: dict[str, Any] = next(r for r in rows if r["id"] == sheet["id"])
    return found


def state(app: App, sheet: dict[str, Any], client: Client | None = None) -> tuple[str, int]:
    found = row(app, sheet, client)
    return found["state"], found["answeredPages"]


def op(app: App, sheet: dict[str, Any], kind: str, n: int = 0, **fields: Any) -> None:
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, {"type": kind, "page": sheet["pages"][n]["id"], **fields}))


def write(app: App, sheet: dict[str, Any], n: int = 0) -> dict[str, Any]:
    item = stroke()
    op(app, sheet, "add", n, stroke=item)
    return item


def two_pages(app: App) -> dict[str, Any]:
    sheet = app.new_sheet()
    reply = app.client.post(f"/api/sheets/{sheet['id']}/pages", {})
    assert reply.status == 200, reply.body
    grown: dict[str, Any] = reply.json
    return grown


def spot(ident: str, sheet: dict[str, Any], n: int = 0) -> dict[str, Any]:
    return {"id": ident, "page": sheet["pages"][n]["id"], "x": 10, "y": 20}


def record(app: App, sheet: dict[str, Any]) -> None:
    write_recorders(app, sheet["id"], [spot(REC, sheet)])
    reply = upload_recording(app.client, sheet["id"])
    assert reply.status == 202, reply.body


def photograph(app: App, sheet: dict[str, Any]) -> str:
    write_cameras(app, sheet["id"], [spot(CAM, sheet)])
    reply = upload_photo(app.client, sheet["id"])
    assert reply.status == 201, reply.body
    return str(reply.json["photo"]["id"])


def done(app: App, sheet: dict[str, Any], on: object = True, client: Client | None = None) -> int:
    return (client or app.client).put(f"/api/sheets/{sheet['id']}/done", {"done": on}).status


# -- what the answers say -----------------------------------------------------------------------


def test_a_new_sheet_is_fresh_and_a_stroke_puts_it_in_progress(app: App) -> None:
    sheet = two_pages(app)
    assert state(app, sheet) == ("fresh", 0)
    write(app, sheet, 1)
    assert state(app, sheet) == ("progress", 1)
    write(app, sheet, 1)
    assert state(app, sheet) == ("progress", 1)  # pages count, not strokes
    write(app, sheet, 0)
    assert state(app, sheet) == ("progress", 2)


def test_a_typed_answer_counts(app: App) -> None:
    sheet = app.new_sheet()
    op(app, sheet, "add", stroke={"id": new_id(), **TEXT})
    assert state(app, sheet) == ("progress", 1)


def test_a_recording_counts_and_a_placed_recorder_does_not(app: App) -> None:
    sheet = app.new_sheet()
    write_recorders(app, sheet["id"], [spot(REC, sheet)])
    assert state(app, sheet) == ("fresh", 0)
    record(app, sheet)
    assert state(app, sheet) == ("progress", 1)


def test_a_photo_counts_until_it_is_deleted(app: App) -> None:
    sheet = app.new_sheet()
    write_cameras(app, sheet["id"], [spot(CAM, sheet)])
    assert state(app, sheet) == ("fresh", 0)
    photo = photograph(app, sheet)
    assert state(app, sheet) == ("progress", 1)
    path = f"/api/sheets/{sheet['id']}/cameras/{CAM}/photos/{photo}"
    assert app.client.delete(path).status == 200
    assert state(app, sheet) == ("fresh", 0)


def test_one_page_with_ink_and_a_photo_counts_once(app: App) -> None:
    sheet = two_pages(app)
    write(app, sheet)
    photograph(app, sheet)
    assert state(app, sheet) == ("progress", 1)


def test_erasing_every_answer_makes_it_fresh_again(app: App) -> None:
    sheet = app.new_sheet()
    first, second = write(app, sheet), write(app, sheet)
    op(app, sheet, "erase", id=first["id"])
    assert state(app, sheet) == ("progress", 1)
    op(app, sheet, "erase", id=second["id"])
    assert state(app, sheet) == ("fresh", 0)


def test_an_answer_that_went_to_the_trash_with_its_page_no_longer_counts(app: App) -> None:
    sheet = two_pages(app)
    write(app, sheet)
    record(app, sheet)
    photograph(app, sheet)
    page = sheet["pages"][0]["id"]
    assert app.client.delete(f"/api/sheets/{sheet['id']}/pages/{page}").status == 200
    assert state(app, sheet) == ("fresh", 0)


def test_marks_a_rename_and_a_position_are_no_answers(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    marks = {"pages": {page: [{"kind": "label", "x": 9, "y": 99, "text": "gut", "size": 32}]}}
    (app.data / "sheets" / sheet["id"] / "marks.json").write_text(json.dumps(marks))
    path = f"/api/sheets/{sheet['id']}"
    assert app.client.get(path).json["marks"]
    assert app.client.patch(path, {"name": "Neu"}).status == 200
    assert app.client.put(f"{path}/position", {"page": page, "y": 0.5}).status == 200
    assert state(app, sheet) == ("fresh", 0)


def test_a_sheet_from_before_and_one_written_while_the_server_was_off_are_right(
    start: Callable[..., App], tmp_path: Path
) -> None:
    app = start()
    old, empty = two_pages(app), app.new_sheet("Empty")
    before = {"strokes": [{k: v for k, v in stroke().items() if k != "id"}]}  # no ids, no rev
    ink = app.page_path(old["id"], old["pages"][1]["id"], ".ink.json")
    ink.write_text(json.dumps(before))
    assert state(app, old) == ("progress", 1)
    again = start(tmp_path / "data")
    assert (state(again, old), state(again, empty)) == (("progress", 1), ("fresh", 0))
    ink.unlink()  # moved away by hand, as a restore from the trash moves one back
    assert state(again, old) == ("fresh", 0)


def test_damaged_ink_counts_as_an_answer_and_the_list_still_loads(app: App) -> None:
    sheet, other = app.new_sheet(), app.new_sheet("Other")
    ink = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    ink.write_text("{not json")
    assert state(app, sheet) == ("progress", 1)
    assert state(app, other) == ("fresh", 0)
    assert ink.read_text() == "{not json"


def test_ink_nested_too_deep_breaks_neither_the_list_nor_a_start(
    start: Callable[..., App], tmp_path: Path
) -> None:
    app = start()
    sheet = app.new_sheet()
    ink = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    ink.write_text("[" * 200_000)
    assert state(app, sheet) == ("progress", 1)
    assert state(start(tmp_path / "data"), sheet) == ("progress", 1)
    assert ink.stat().st_size == 200_000


def test_the_list_reads_old_ink_in_a_folder_it_cannot_write_to(app: App) -> None:
    sheet = app.new_sheet()
    ink = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    ink.write_text(json.dumps({"strokes": [{k: v for k, v in stroke().items() if k != "id"}]}))
    ink.parent.chmod(0o555)
    try:
        assert state(app, sheet) == ("progress", 1)
    finally:
        ink.parent.chmod(0o755)


def test_ink_that_can_be_read_again_is_read_again(app: App) -> None:
    sheet = app.new_sheet()
    ink = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    ink.write_text('{"strokes": [], "erased": [], "ops": [], "rev": 1}')
    ink.chmod(0)
    assert state(app, sheet) == ("progress", 1)
    ink.chmod(0o644)
    assert state(app, sheet) == ("fresh", 0)


def test_the_list_does_not_read_ink_again_that_has_not_changed(app: App) -> None:
    sheet = app.new_sheet()
    ink = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    ink.write_text(json.dumps({"strokes": [stroke()], "erased": [], "ops": [], "rev": 1}))
    opened: list[str] = []
    watching = True

    def watch(event: str, args: tuple[Any, ...]) -> None:  # a hook stays for the whole process
        if watching and event == "open" and str(args[0]) == str(ink):
            opened.append(event)

    sys.addaudithook(watch)
    try:
        assert state(app, sheet) == ("progress", 1)
        assert len(opened) == 1
        assert state(app, sheet) == ("progress", 1)
        assert len(opened) == 1
        os.utime(ink)
        assert state(app, sheet) == ("progress", 1)
        assert len(opened) == 2
    finally:
        watching = False


# -- Done, said by hand --------------------------------------------------------------------------


def test_a_fresh_sheet_can_be_done_and_done_is_taken_away_by_hand(app: App) -> None:
    sheet = app.new_sheet()
    assert done(app, sheet) == 200
    assert state(app, sheet) == ("done", 0)
    assert done(app, sheet, False) == 200
    assert state(app, sheet) == ("fresh", 0)
    write(app, sheet)
    assert done(app, sheet) == 200
    assert state(app, sheet) == ("done", 1)
    assert done(app, sheet, False) == 200
    assert state(app, sheet) == ("progress", 1)


def test_done_leaves_the_changed_time_and_the_place_in_the_list_alone(app: App) -> None:
    older, newer = app.new_sheet("Older"), app.new_sheet("Newer")
    before = app.client.get("/api/sheets").json["sheets"]
    for on in (True, False):
        assert done(app, older, on) == 200
        after = app.client.get("/api/sheets").json["sheets"]
        assert [(r["id"], r["updated"]) for r in after] == [(r["id"], r["updated"]) for r in before]
    assert {r["id"] for r in before} == {older["id"], newer["id"]}


@pytest.mark.parametrize("answer", ["stroke", "text", "recording", "new recording", "photo"])
def test_a_new_answer_takes_done_away(app: App, answer: str) -> None:
    sheet = app.new_sheet()
    if answer == "new recording":
        record(app, sheet)
    assert done(app, sheet) == 200
    if answer == "stroke":
        write(app, sheet)
    elif answer == "text":
        op(app, sheet, "add", stroke={"id": new_id(), **TEXT})
    elif answer == "photo":
        photograph(app, sheet)
    else:
        record(app, sheet)
    assert state(app, sheet) == ("progress", 1)


def test_erasing_and_taking_the_erase_back_leave_done(app: App) -> None:
    sheet = app.new_sheet()
    item = write(app, sheet)
    assert done(app, sheet) == 200
    op(app, sheet, "erase", id=item["id"])
    assert state(app, sheet) == ("done", 0)
    op(app, sheet, "restore", stroke=item)
    assert state(app, sheet) == ("done", 1)


def test_what_is_refused_or_changes_nothing_leaves_done(app: App) -> None:
    sheet = two_pages(app)
    page, gone = (p["id"] for p in sheet["pages"])
    item = stroke()
    first = {"type": "add", "op": new_id(), "page": page, "stroke": item}
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, first))
    assert app.client.delete(f"/api/sheets/{sheet['id']}/pages/{gone}").status == 200
    record(app, sheet)
    photo = photograph(app, sheet)
    assert done(app, sheet) == 200
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, first))  # resent after a lost ack
        ack(ws, send(ws, {"type": "add", "page": page, "stroke": item}))  # a stroke it has
        ack(ws, send(ws, {"type": "add", "page": gone, "stroke": stroke()}))  # kept in the trash
        send(ws, {"type": "add", "page": page, "stroke": stroke() | {"color": "green"}})
        assert recv(ws)["type"] == "error"
    assert upload_recording(app.client, sheet["id"], body=b"no recording").status == 415
    assert upload_photo(app.client, sheet["id"], body=b"no photo").status == 415
    path = f"/api/sheets/{sheet['id']}/cameras/{CAM}/photos/{photo}"
    assert app.client.delete(path).status == 200
    assert state(app, sheet) == ("done", 1)


def test_done_survives_a_restart_a_rename_and_a_move(
    start: Callable[..., App], tmp_path: Path
) -> None:
    app = start()
    sheet = app.new_sheet()
    folder = app.client.post("/api/folders", {"name": "A1"}).json["id"]
    assert done(app, sheet) == 200
    path = f"/api/sheets/{sheet['id']}"
    assert app.client.patch(path, {"name": "Neu"}).status == 200
    assert app.client.put(f"{path}/folder", {"folder": folder}).status == 200
    assert state(start(tmp_path / "data"), sheet) == ("done", 0)


def test_done_checks_its_body_and_its_sheet(app: App) -> None:
    sheet = app.new_sheet()
    for bad in ("yes", 1, None):
        assert done(app, sheet, bad) == 400
    assert app.client.put(f"/api/sheets/{sheet['id']}/done", {}).status == 400
    assert done(app, {"id": "0123456789ab"}) == 404
    assert state(app, sheet) == ("fresh", 0)
    path = app.data / "sheets" / sheet["id"] / "sheet.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"done": "yes"}))
    assert state(app, sheet) == ("fresh", 0)  # only true counts


# -- each member's own ---------------------------------------------------------------------------


def test_a_public_sheet_never_shows_the_owners_state_and_a_copy_starts_fresh(
    three: tuple[App, Client, Client],  # noqa: F811
) -> None:
    app, ann, _ = three
    sheet = app.new_sheet("Shared")
    write(app, sheet)
    photograph(app, sheet)
    assert done(app, sheet) == 200
    assert app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True}).status == 200
    (shared,) = ann.get("/api/sheets").json["public"]["sheets"]
    assert set(shared) == {"id", "name", "created", "updated", "pageCount"}
    seen = ann.get(f"/api/sheets/{sheet['id']}").json
    assert not {"done", "state", "answeredPages"} & set(seen)
    assert (done(app, sheet, client=ann), done(app, sheet, False, ann)) == (404, 404)
    copy = ann.post(f"/api/sheets/{sheet['id']}/copy", {}).json
    assert state(app, copy, ann) == ("fresh", 0)
    assert done(app, copy, client=ann) == 200
    assert (state(app, copy, ann), state(app, sheet)) == (("done", 0), ("done", 1))


def test_another_members_sheet_is_refused(
    three: tuple[App, Client, Client],  # noqa: F811
) -> None:
    app, ann, ben = three
    own = ann.post("/api/sheets", {"name": "Ann's"}).json
    assert (done(app, own, client=ben), done(app, own)) == (404, 404)
    assert state(app, own, ann) == ("fresh", 0)
