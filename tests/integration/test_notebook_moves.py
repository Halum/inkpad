"""Moves across notebooks (spec #183, ticket #187): the two move calls take an optional
`notebook`; over HTTP with real files on disk."""

import json
from typing import Any

from tests.conftest import App
from tests.integration.test_nested_folders import new_folder, saved
from tests.integration.test_notebooks import MISSING, _ids, _new


def move_sheet(app: App, sheet: str, folder: object, **notebook: object) -> Any:
    return app.client.put(f"/api/sheets/{sheet}/folder", {"folder": folder, **notebook})


def move_folder(app: App, folder: str, parent: object, **notebook: object) -> Any:
    return app.client.put(f"/api/folders/{folder}/parent", {"parent": parent, **notebook})


def sheets_of(app: App, notebook: str) -> set[str]:
    return _ids(app.client, f"/api/sheets?notebook={notebook}", "sheets")


def folders_of(app: App, notebook: str) -> set[str]:
    return _ids(app.client, f"/api/folders?notebook={notebook}", "folders")


def test_a_sheet_moves_to_the_top_level_of_another_notebook(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    sheet = app.new_sheet("Algebra")["id"]
    reply = move_sheet(app, sheet, None, notebook=maths)
    assert reply.status == 200, reply.body
    assert sheets_of(app, maths) == {sheet}
    assert sheets_of(app, first) == set()


def test_a_sheet_put_in_a_folder_takes_its_notebook_and_a_differing_one_is_refused(
    app: App,
) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    proofs = new_folder(app, "Proofs")
    assert move_folder(app, proofs, None, notebook=maths).status == 200
    sheet = app.new_sheet("Algebra")["id"]
    refused = move_sheet(app, sheet, proofs, notebook=first)
    assert refused.status == 400, refused.body
    assert sheets_of(app, first) == {sheet}
    assert move_sheet(app, sheet, proofs, notebook=maths).status == 200
    assert sheets_of(app, maths) == {sheet}
    assert move_sheet(app, sheet, proofs).status == 200
    assert sheets_of(app, maths) == {sheet}


def test_a_sheet_taken_out_of_a_folder_stays_in_the_folders_notebook(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    proofs = app.client.post("/api/folders", {"name": "Proofs", "notebook": maths}).json["id"]
    sheet = app.new_sheet("Algebra")["id"]  # stored in the first notebook
    assert move_sheet(app, sheet, proofs).status == 200
    assert move_sheet(app, sheet, None).status == 200
    assert sheets_of(app, maths) == {sheet}
    assert sheets_of(app, first) == set()


def test_a_folder_moved_to_another_notebook_takes_its_whole_tree(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    unit = new_folder(app, "Unit")
    sub = new_folder(app, "Sub", unit)
    sheet = app.new_sheet("Deep")["id"]
    assert move_sheet(app, sheet, sub).status == 200
    reply = move_folder(app, unit, None, notebook=maths)
    assert reply.status == 200, reply.body
    assert reply.json["notebook"] == maths
    assert folders_of(app, maths) == {unit, sub}
    assert sheets_of(app, maths) == {sheet}
    assert folders_of(app, first) == set()
    assert sheets_of(app, first) == set()


def test_a_folder_put_in_a_folder_of_another_notebook_follows_it(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    proofs = app.client.post("/api/folders", {"name": "Proofs", "notebook": maths}).json["id"]
    unit = new_folder(app, "Unit")
    assert move_folder(app, unit, proofs, notebook=first).status == 400
    assert move_folder(app, unit, proofs).status == 200
    assert folders_of(app, maths) == {proofs, unit}
    out = move_folder(app, unit, None)  # back to the top: of the notebook it is in
    assert out.status == 200
    assert folders_of(app, maths) == {proofs, unit}


def test_a_top_level_name_clash_counts_in_the_target_notebook_only(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    new_folder(app, "Exams")  # top level of the first notebook
    proofs = app.client.post("/api/folders", {"name": "Proofs", "notebook": maths}).json["id"]
    exams = new_folder(app, "exams", proofs)
    reply = move_folder(app, exams, None)  # to the top of Maths: no Exams there
    assert reply.status == 200, reply.body
    clash = move_folder(app, exams, None, notebook=first)
    assert clash.status == 409
    assert clash.json["error"] == 'A folder named "exams" already exists.'
    assert folders_of(app, maths) == {proofs, exams}


def test_a_move_drops_the_saved_place_and_no_change_keeps_it(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    a, b = new_folder(app, "A"), new_folder(app, "B")
    sheet = app.new_sheet("S")["id"]
    main = {"list": "main", "notebook": first}
    assert app.client.put("/api/order", main | {"ids": [sheet, b, a]}).status == 200
    assert move_folder(app, a, None, notebook=first).status == 200
    assert move_sheet(app, sheet, None, notebook=first).status == 200
    assert app.client.get("/api/sheets").json["order"]["main"] == [sheet, b, a]
    assert move_folder(app, a, None, notebook=maths).status == 200
    assert move_sheet(app, sheet, None, notebook=maths).status == 200
    assert app.client.get("/api/sheets").json["order"]["main"] == [b]


def test_an_unknown_notebook_is_404_and_moves_nothing(app: App) -> None:
    first = app.open_notebook
    a = new_folder(app, "A")
    sheet = app.new_sheet("S")["id"]
    for bad in (MISSING, "nope", 5):
        assert move_folder(app, a, None, notebook=bad).status == 404
        assert move_sheet(app, sheet, None, notebook=bad).status == 404
        assert move_folder(app, a, None, notebook=bad).status == 404
    assert folders_of(app, first) == {a}
    assert sheets_of(app, first) == {sheet}


def stored_sheet(app: App, sheet: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((app.data / "sheets" / sheet / "sheet.json").read_text())
    return found


def stored_folder(app: App, folder: str) -> dict[str, Any]:
    (found,) = [f for f in saved(app) if f["id"] == folder]
    result: dict[str, Any] = found
    return result


def test_a_move_writes_only_the_moved_record(app: App) -> None:
    first = app.open_notebook
    maths = _new(app.client, "Maths")["id"]
    unit = new_folder(app, "Unit")
    sub = new_folder(app, "Sub", unit)
    deep = app.new_sheet("Deep")["id"]  # stores the first notebook, then is filed below Unit
    assert move_sheet(app, deep, sub).status == 200
    assert move_folder(app, unit, None, notebook=maths).status == 200
    assert stored_folder(app, unit)["notebook"] == maths
    assert "notebook" not in stored_folder(app, sub)
    assert stored_sheet(app, deep)["notebook"] == first
    proofs = app.client.post("/api/folders", {"name": "Proofs", "notebook": maths}).json["id"]
    other = app.new_sheet("Other")["id"]
    assert move_sheet(app, other, proofs).status == 200  # into a folder: the value is left alone
    assert stored_sheet(app, other)["notebook"] == first
    assert sheets_of(app, maths) == {deep, other}


def test_a_move_that_changes_nothing_keeps_a_dangling_value_and_writes_nothing(app: App) -> None:
    first = app.open_notebook
    sheet = app.new_sheet("S")["id"]
    path = app.data / "sheets" / sheet / "sheet.json"
    path.write_text(json.dumps(stored_sheet(app, sheet) | {"notebook": MISSING}))
    folder = new_folder(app, "F")
    store_value(app, folder, MISSING)
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (path, app.data / "folders.json")]
    for notebook in ({}, {"notebook": first}):
        assert move_sheet(app, sheet, None, **notebook).status == 200
        assert move_folder(app, folder, None, **notebook).status == 200
    after = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (path, app.data / "folders.json")]
    assert after == before
    assert stored_sheet(app, sheet)["notebook"] == MISSING
    assert sheets_of(app, first) == {sheet}


def store_value(app: App, folder: str, notebook: str) -> None:
    path = app.data / "folders.json"
    data = json.loads(path.read_text())
    for row in data["folders"]:
        if row["id"] == folder:
            row["notebook"] = notebook
    path.write_text(json.dumps(data))


def test_with_a_damaged_registry_a_move_ignores_notebook_and_stamps_nothing(app: App) -> None:
    first = app.open_notebook
    f = new_folder(app, "F")
    sub = new_folder(app, "Sub", f)
    sheet = app.new_sheet("S")["id"]
    assert move_sheet(app, sheet, f).status == 200
    (app.data / "notebooks.json").write_text("{not json")
    assert move_sheet(app, sheet, None, notebook=MISSING).status == 200
    assert move_folder(app, sub, None, notebook=MISSING).status == 200
    assert stored_sheet(app, sheet)["notebook"] == first
    assert stored_sheet(app, sheet)["folder"] is None
    assert "notebook" not in stored_folder(app, sub)
    assert "parent" not in stored_folder(app, sub)
