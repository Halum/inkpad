"""Seam 1: folders, moving sheets in and out, deleting a folder."""

import json
import re
from typing import Any

from tests.conftest import FIXTURES, App

HEX12 = re.compile(r"[0-9a-f]{12}")
MISSING = "0123456789ab"


def new_folder(app: App, name: str = "German") -> dict[str, Any]:
    reply = app.client.post("/api/folders", {"name": name})
    assert reply.status == 201, reply.body
    folder: dict[str, Any] = reply.json
    return folder


def move(app: App, sheet_id: str, folder: object) -> Any:
    return app.client.put(f"/api/sheets/{sheet_id}/folder", {"folder": folder})


def test_create_folder_and_list_it(app: App) -> None:
    assert app.client.get("/api/folders").json == {"folders": []}
    folder = new_folder(app, "  Deutsch A1 ")
    assert HEX12.fullmatch(folder["id"])
    assert folder["name"] == "Deutsch A1"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", folder["created"])
    assert app.client.get("/api/folders").json == {"folders": [folder]}
    stored = json.loads((app.data / "folders.json").read_text("utf-8"))
    assert stored["folders"] == [folder]


def test_rename_folder(app: App) -> None:
    folder = new_folder(app)
    reply = app.client.patch(f"/api/folders/{folder['id']}", {"name": "Kapitel"})
    assert reply.status == 200
    assert reply.json == {**folder, "name": "Kapitel"}
    assert app.client.get("/api/folders").json == {"folders": [reply.json]}


def test_move_sheet_into_a_folder_and_out_again(app: App) -> None:
    folder = new_folder(app)
    sheet = app.new_sheet("Übung")
    assert sheet["folder"] is None
    reply = move(app, sheet["id"], folder["id"])
    assert reply.status == 200
    assert reply.json["folder"] == folder["id"]
    row = app.client.get("/api/sheets").json["sheets"][0]
    assert row["folder"] == folder["id"]
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["folder"] == folder["id"]
    assert move(app, sheet["id"], None).status == 200
    assert app.client.get("/api/sheets").json["sheets"][0]["folder"] is None


def test_moving_does_not_change_the_updated_time(app: App) -> None:
    folder = new_folder(app)
    sheet = app.new_sheet()
    moved = move(app, sheet["id"], folder["id"]).json
    assert moved["updated"] == sheet["updated"]


def test_delete_folder_takes_its_sheets_to_the_trash_and_leaves_the_others(app: App) -> None:
    folder = new_folder(app)
    other = new_folder(app, "Other")
    inside = app.new_sheet("In")
    kept = app.new_sheet("Kept")
    move(app, inside["id"], folder["id"])
    move(app, kept["id"], other["id"])
    reply = app.client.delete(f"/api/folders/{folder['id']}")
    assert reply.status == 200
    assert reply.json == {"ok": True}
    assert app.client.get("/api/folders").json == {"folders": [other]}
    (row,) = app.client.get("/api/sheets").json["sheets"]
    assert (row["id"], row["folder"]) == (kept["id"], other["id"])
    (trashed,) = (app.data / "trash").glob(f"*-{folder['id']}.tree.json")
    assert json.loads(trashed.read_text("utf-8")) == {
        "folders": [folder],
        "sheets": [inside["id"]],
    }


def test_new_sheets_land_in_no_folder_and_a_dangling_folder_reads_as_none(app: App) -> None:
    folder = new_folder(app)
    sheet = app.new_sheet()
    move(app, sheet["id"], folder["id"])
    (app.data / "folders.json").write_text(json.dumps({"folders": []}), "utf-8")
    assert app.client.get("/api/sheets").json["sheets"][0]["folder"] is None


def test_unknown_folder_ids_answer_404(app: App) -> None:
    sheet = app.new_sheet()
    assert app.client.patch(f"/api/folders/{MISSING}", {"name": "x"}).status == 404
    assert app.client.delete(f"/api/folders/{MISSING}").status == 404
    assert move(app, sheet["id"], MISSING).status == 404
    assert move(app, MISSING, None).status == 404
    assert app.client.patch("/api/folders/nothex", {"name": "x"}).status == 404


def test_bad_bodies_answer_400(app: App) -> None:
    folder = new_folder(app)
    sheet = app.new_sheet()
    assert app.client.post("/api/folders", {}).status == 400
    assert app.client.post("/api/folders", {"name": "   "}).status == 400
    assert app.client.post("/api/folders", {"name": "x" * 500}).status == 400
    assert app.client.post("/api/folders", ["name"]).status == 400
    assert app.client.patch(f"/api/folders/{folder['id']}", {"name": 5}).status == 400
    assert move(app, sheet["id"], 5).status == 400
    assert move(app, sheet["id"], "not-an-id").status == 400
    assert app.client.put(f"/api/sheets/{sheet['id']}/folder", {}).status == 400
    assert app.client.get("/api/folders").json == {"folders": [folder]}


def test_folder_writes_need_a_json_content_type(app: App) -> None:
    status, _ = app.raw(
        b"POST /api/folders HTTP/1.0\r\nContent-Type: text/plain\r\nContent-Length: 2\r\n\r\n{}"
    )
    assert status == 415


def test_imported_sheets_land_in_no_folder(app: App) -> None:
    new_folder(app)
    app.drop("worksheet.pdf", (FIXTURES / "two-page.pdf").read_bytes())
    (row,) = app.client.get("/api/sheets").json["sheets"]
    assert row["folder"] is None


def test_a_damaged_folders_file_never_fails_a_sheet_request(app: App) -> None:
    sheet = app.new_sheet()
    (app.data / "folders.json").write_text("{not json", "utf-8")
    assert app.client.get(f"/api/sheets/{sheet['id']}").json["folder"] is None
    assert app.client.post(f"/api/sheets/{sheet['id']}/pages").status == 200
    assert app.client.patch(f"/api/sheets/{sheet['id']}", {"name": "Neu"}).status == 200
    assert app.client.post("/api/sheets", {"name": "Zwei"}).status == 201
    rows = app.client.get("/api/sheets")
    assert rows.status == 200
    assert all(r["folder"] is None for r in rows.json["sheets"])
    assert app.client.get("/api/folders").status == 500  # the folder screens stay loud
    assert app.client.post("/api/folders", {"name": "x"}).status == 500


def test_a_wrong_typed_folder_in_sheet_json_reads_as_no_folder(app: App) -> None:
    sheet = app.new_sheet()
    path = app.data / "sheets" / sheet["id"] / "sheet.json"
    data = json.loads(path.read_text("utf-8"))
    data["folder"] = ["x"]
    path.write_text(json.dumps(data), "utf-8")
    assert app.client.get("/api/sheets").json["sheets"][0]["folder"] is None


def test_delete_folder_skips_a_damaged_sheet_and_a_stray_entry(app: App) -> None:
    folder = new_folder(app)
    good = app.new_sheet("Good")
    bad = app.new_sheet("Bad")
    move(app, good["id"], folder["id"])
    (app.data / "sheets" / bad["id"] / "sheet.json").write_text("{", "utf-8")
    (app.data / "sheets" / "stray-file").write_text("x", "utf-8")
    assert app.client.delete(f"/api/folders/{folder['id']}").status == 200
    assert app.client.get(f"/api/sheets/{good['id']}").status == 404
    assert (app.data / "sheets" / bad["id"]).is_dir()  # unreadable: nothing says where it is
    assert (app.data / "sheets" / "stray-file").is_file()


def test_creating_a_folder_with_a_used_name_answers_409(app: App) -> None:
    new_folder(app, "Deutsch A1")
    reply = app.client.post("/api/folders", {"name": "  deutsch a1 "})
    assert reply.status == 409
    assert reply.json == {"error": 'A folder named "deutsch a1" already exists.'}
    assert [f["name"] for f in app.client.get("/api/folders").json["folders"]] == ["Deutsch A1"]


def test_renaming_a_folder_to_a_used_name_answers_409_and_a_case_change_passes(app: App) -> None:
    deutsch = new_folder(app, "deutsch")
    other = new_folder(app, "Englisch")
    clash = app.client.patch(f"/api/folders/{other['id']}", {"name": "DEUTSCH "})
    assert clash.status == 409
    assert clash.json == {"error": 'A folder named "DEUTSCH" already exists.'}
    own = app.client.patch(f"/api/folders/{deutsch['id']}", {"name": "Deutsch"})
    assert own.status == 200
    names = [f["name"] for f in app.client.get("/api/folders").json["folders"]]
    assert names == ["Deutsch", "Englisch"]


def test_old_duplicates_stay_and_renaming_one_to_the_other_answers_409(app: App) -> None:
    rows = [
        {"id": f"{n:012x}", "name": "Kapitel", "created": "2026-12-01T00:00:00.000Z"}
        for n in (1, 2)
    ]
    (app.data / "folders.json").write_text(json.dumps({"folders": rows}), "utf-8")
    assert app.client.get("/api/folders").json == {"folders": rows}
    reply = app.client.patch(f"/api/folders/{rows[1]['id']}", {"name": "kapitel"})
    assert reply.status == 409
    assert app.client.get("/api/folders").json == {"folders": rows}
