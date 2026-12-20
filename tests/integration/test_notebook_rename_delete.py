"""Renaming and deleting notebooks (spec #183, ticket #186): every refusal, the trash file, a
delete cut off part way, and a restored item naming a deleted notebook, over HTTP with real files
on disk."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from inkpad import store
from tests.conftest import App
from tests.integration.test_notebooks import MISSING, _folder, _ids, _in_notebook, _new, _notebooks


def _trash_files(app: App) -> list[Path]:
    return sorted((app.data / "trash").glob("*.notebook.json"))


def _maths(app: App) -> dict[str, Any]:
    return _new(app.client, "Maths")


def test_rename_a_notebook(app: App) -> None:
    maths = _maths(app)
    reply = app.client.patch(f"/api/notebooks/{maths['id']}", {"name": "  Mathe "})
    assert reply.status == 200, reply.body
    assert reply.json == maths | {"name": "Mathe"}
    assert [n["name"] for n in _notebooks(app.client)["notebooks"]] == ["Notebook", "Mathe"]


def test_a_notebook_may_take_its_own_name_in_another_case(app: App) -> None:
    maths = _maths(app)
    reply = app.client.patch(f"/api/notebooks/{maths['id']}", {"name": "MATHS"})
    assert reply.status == 200, reply.body
    assert reply.json["name"] == "MATHS"


@pytest.mark.parametrize("name", ["", "   ", "x" * 121, 5, None])
def test_a_rename_is_1_to_120_characters(app: App, name: object) -> None:
    maths = _maths(app)
    assert app.client.patch(f"/api/notebooks/{maths['id']}", {"name": name}).status == 400
    assert app.client.patch(f"/api/notebooks/{maths['id']}", {"name": "x" * 120}).status == 200


def test_a_rename_to_another_notebooks_name_is_refused(app: App) -> None:
    maths = _maths(app)
    reply = app.client.patch(f"/api/notebooks/{maths['id']}", {"name": "notebook "})
    assert reply.status == 409
    assert "already exists" in reply.json["error"]
    assert [n["name"] for n in _notebooks(app.client)["notebooks"]] == ["Notebook", "Maths"]


def test_renaming_or_deleting_an_unknown_notebook_is_not_found(app: App) -> None:
    _maths(app)
    assert app.client.patch(f"/api/notebooks/{MISSING}", {"name": "X"}).status == 404
    assert app.client.delete(f"/api/notebooks/{MISSING}").status == 404


def test_deleting_a_notebook_that_holds_sheets_is_refused_with_the_count(app: App) -> None:
    maths = _maths(app)
    top, inner = _folder(app, "Top"), _folder(app, "Inner")
    app.client.put(f"/api/folders/{inner['id']}/parent", {"parent": top["id"]})
    _in_notebook(app, "folder", top["id"], maths["id"])
    deep, loose = app.new_sheet("Deep"), app.new_sheet("Loose")
    app.client.put(f"/api/sheets/{deep['id']}/folder", {"folder": inner["id"]})
    _in_notebook(app, "sheet", loose["id"], maths["id"])

    reply = app.client.delete(f"/api/notebooks/{maths['id']}")
    assert reply.status == 409
    assert "2 sheets" in reply.json["error"]
    app.client.delete(f"/api/sheets/{loose['id']}")
    reply = app.client.delete(f"/api/notebooks/{maths['id']}")
    assert reply.status == 409
    assert "1 sheet" in reply.json["error"]
    assert len(_notebooks(app.client)["notebooks"]) == 2
    assert _trash_files(app) == []


def test_the_last_notebook_cannot_be_deleted(app: App) -> None:
    [only] = _notebooks(app.client)["notebooks"]
    reply = app.client.delete(f"/api/notebooks/{only['id']}")
    assert reply.status == 409
    assert "last" in reply.json["error"]
    assert _notebooks(app.client)["notebooks"] == [only]


def test_an_empty_notebook_and_its_empty_folders_go_to_the_trash(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _maths(app)
    kept = _folder(app, "Kept")  # in the first notebook
    top, inner, side = _folder(app, "Top"), _folder(app, "Inner"), _folder(app, "Side")
    app.client.put(f"/api/folders/{inner['id']}/parent", {"parent": top["id"]})
    for folder in (top, side):
        _in_notebook(app, "folder", folder["id"], maths["id"])
    order = [side["id"], top["id"]]
    body = {"list": "main", "ids": order, "notebook": maths["id"]}
    assert app.client.put("/api/order", body).status == 200
    records = {f["id"]: f for f in json.loads((app.data / "folders.json").read_text())["folders"]}

    reply = app.client.delete(f"/api/notebooks/{maths['id']}")

    assert reply.status == 200, reply.body
    [trashed] = _trash_files(app)
    assert trashed.name.endswith(f"-{maths['id']}.notebook.json")
    saved = json.loads(trashed.read_text())
    assert set(saved) == {"notebook", "order", "guide", "folders"}
    assert saved["notebook"] == maths
    assert saved["order"] == order
    assert saved["guide"] is None
    assert {f["id"] for f in saved["folders"]} == {top["id"], inner["id"], side["id"]}
    assert all(f == records[f["id"]] for f in saved["folders"])  # records as stored
    assert [n["id"] for n in _notebooks(app.client)["notebooks"]] == [first]
    assert _ids(app.client, "/api/folders", "folders") == {kept["id"]}
    stored = [f["id"] for f in json.loads((app.data / "folders.json").read_text())["folders"]]
    assert stored == [kept["id"]]


def test_deleting_the_open_notebook_opens_the_default(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths, music = _maths(app), _new(app.client, "Music")
    app.client.put("/api/notebooks/open", {"notebook": music["id"]})
    assert app.client.delete(f"/api/notebooks/{maths['id']}").status == 200
    assert _notebooks(app.client)["open"] == music["id"]  # not the open one: stays
    assert app.client.delete(f"/api/notebooks/{music['id']}").status == 200
    assert _notebooks(app.client)["open"] == first


def test_deleting_the_default_notebook_opens_the_next_oldest(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _maths(app)
    _new(app.client, "Music")
    assert app.client.delete(f"/api/notebooks/{first}").status == 200
    assert _notebooks(app.client)["open"] == maths["id"]


def test_a_delete_cut_off_part_way_leaves_the_notebook_and_repeating_finishes(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    maths = _maths(app)
    folder = _folder(app, "Empty")
    _in_notebook(app, "folder", folder["id"], maths["id"])
    real = store._atomic_write

    def cut_at_the_registry(path: Path, data: bytes) -> None:
        if path.name == "notebooks.json":
            raise OSError("disk gone")
        real(path, data)

    monkeypatch.setattr(store, "_atomic_write", cut_at_the_registry)
    assert app.client.delete(f"/api/notebooks/{maths['id']}").status == 500
    monkeypatch.setattr(store, "_atomic_write", real)

    assert maths["id"] in {n["id"] for n in _notebooks(app.client)["notebooks"]}
    [first_try] = _trash_files(app)
    assert [f["id"] for f in json.loads(first_try.read_text())["folders"]] == [folder["id"]]
    assert app.client.delete(f"/api/notebooks/{maths['id']}").status == 200
    assert maths["id"] not in {n["id"] for n in _notebooks(app.client)["notebooks"]}


def test_a_restored_item_naming_a_deleted_notebook_reads_as_the_default(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _maths(app)
    sheet, folder = app.new_sheet("Algebra"), _folder(app, "Proofs")
    _in_notebook(app, "sheet", sheet["id"], maths["id"])
    _in_notebook(app, "folder", folder["id"], maths["id"])
    # As a restore by hand would leave them: the records still name a notebook now deleted.
    path = app.data / "notebooks.json"
    registry = json.loads(path.read_text())
    registry["notebooks"] = [n for n in registry["notebooks"] if n["id"] != maths["id"]]
    path.write_text(json.dumps(registry))

    assert _ids(app.client, f"/api/sheets?notebook={first}", "sheets") == {sheet["id"]}
    assert _ids(app.client, f"/api/folders?notebook={first}", "folders") == {folder["id"]}


def test_delete_answers_500_with_a_damaged_folders_file(app: App) -> None:
    maths = _maths(app)
    folder = _folder(app, "Algebra")
    _in_notebook(app, "folder", folder["id"], maths["id"])
    sheet = app.new_sheet("Proof")
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    (app.data / "folders.json").write_text("{not json")
    assert app.client.delete(f"/api/notebooks/{maths['id']}").status == 500
    assert maths["id"] in {n["id"] for n in _notebooks(app.client)["notebooks"]}
    assert _trash_files(app) == []


def test_rename_and_delete_answer_500_with_a_damaged_registry(start: Callable[..., App]) -> None:
    app = start()
    maths = _maths(app)
    (app.data / "notebooks.json").write_text("{not json")
    again = start(app.root)
    assert again.client.patch(f"/api/notebooks/{maths['id']}", {"name": "X"}).status == 500
    assert again.client.delete(f"/api/notebooks/{maths['id']}").status == 500
    assert (app.data / "notebooks.json").read_text() == "{not json"
