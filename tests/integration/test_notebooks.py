"""Notebooks (spec #183, ticket #184): the registry and its migration, the notebook read rule,
the notebook endpoints and the list filters, over HTTP with real files on disk."""

import json
import logging
from collections.abc import Callable
from typing import Any

import pytest

from inkpad.store import Limits
from tests.conftest import App, Client
from tests.integration.test_spaces import _add, _login, _space

MISSING = "0123456789ab"


def _folder(app: App, name: str, parent: str | None = None) -> dict[str, Any]:
    reply = app.client.post("/api/folders", {"name": name, "parent": parent})
    assert reply.status == 201, reply.body
    folder: dict[str, Any] = reply.json
    return folder


def _restart_unmigrated(start: Callable[..., App], app: App) -> App:
    """The space as it was before notebooks: no registry, the order in its old shape."""
    (app.data / "notebooks.json").unlink()
    return start(app.root)


def test_a_space_with_sheets_migrates_into_deutschkurs(start: Callable[..., App]) -> None:
    app = start()
    a, b = app.new_sheet("A"), app.new_sheet("B")
    top = _folder(app, "Grammatik")
    inner = _folder(app, "Verben", top["id"])
    app.client.put(f"/api/sheets/{b['id']}/folder", {"folder": inner["id"]})
    main = [top["id"], a["id"]]
    (app.data / "order.json").write_text(json.dumps({"main": main, "folders": {}}))

    again = _restart_unmigrated(start, app)

    reply = again.client.get("/api/notebooks")
    assert reply.status == 200, reply.body
    [notebook] = reply.json["notebooks"]
    assert notebook["name"] == "Deutschkurs"
    assert reply.json["open"] == notebook["id"]
    listed = again.client.get("/api/sheets").json
    assert listed["notebook"] == notebook["id"]
    assert {s["id"] for s in listed["sheets"]} == {a["id"], b["id"]}
    assert listed["order"]["main"] == main
    assert {f["id"] for f in again.client.get("/api/folders").json["folders"]} == {
        top["id"],
        inner["id"],
    }
    stored = json.loads((again.data / "order.json").read_text("utf-8"))
    assert stored == {"notebooks": {notebook["id"]: main}, "folders": {}}


def test_an_empty_space_gets_one_notebook_named_notebook(app: App) -> None:
    reply = app.client.get("/api/notebooks")
    [notebook] = reply.json["notebooks"]
    assert notebook["name"] == "Notebook"
    assert reply.json["open"] == notebook["id"]


def test_the_migration_runs_once(start: Callable[..., App]) -> None:
    app = start()
    app.new_sheet("A")
    first = _restart_unmigrated(start, app).client.get("/api/notebooks").json
    registry = (app.data / "notebooks.json").read_bytes()
    second = start(app.root).client.get("/api/notebooks").json
    assert second == first
    assert (app.data / "notebooks.json").read_bytes() == registry


def _notebooks(client: Client) -> dict[str, Any]:
    reply = client.get("/api/notebooks")
    assert reply.status == 200, reply.body
    found: dict[str, Any] = reply.json
    return found


def _new(client: Client, name: str) -> dict[str, Any]:
    reply = client.post("/api/notebooks", {"name": name})
    assert reply.status == 201, reply.body
    notebook: dict[str, Any] = reply.json
    return notebook


def _ids(client: Client, path: str, key: str) -> set[str]:
    reply = client.get(path)
    assert reply.status == 200, reply.body
    return {row["id"] for row in reply.json[key]}


def test_a_damaged_registry_is_logged_never_replaced_and_the_lists_show_everything(
    start: Callable[..., App], caplog: pytest.LogCaptureFixture
) -> None:
    app = start()
    sheet = app.new_sheet("A")
    folder = _folder(app, "F")
    (app.data / "notebooks.json").write_text("{not json")
    with caplog.at_level(logging.ERROR, logger="inkpad"):
        again = start(app.root)
    assert "notebooks.json" in caplog.text
    assert (app.data / "notebooks.json").read_text() == "{not json"
    assert again.client.get("/api/notebooks").status == 500
    assert again.client.post("/api/notebooks", {"name": "Maths"}).status == 500
    listed = again.client.get("/api/sheets").json
    assert listed["notebook"] is None
    assert {s["id"] for s in listed["sheets"]} == {sheet["id"]}
    assert _ids(again.client, "/api/folders", "folders") == {folder["id"]}


def test_create_a_notebook_keeps_the_open_one(app: App) -> None:
    before = _notebooks(app.client)
    maths = _new(app.client, "  Maths ")
    assert maths["name"] == "Maths"
    assert set(maths) == {"id", "name", "created"}
    after = _notebooks(app.client)
    assert after["open"] == before["open"]
    assert [n["name"] for n in after["notebooks"]] == ["Notebook", "Maths"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 121, 5, None])
def test_a_notebook_name_is_1_to_120_characters(app: App, name: object) -> None:
    assert app.client.post("/api/notebooks", {"name": name}).status == 400
    assert app.client.post("/api/notebooks", {"name": "x" * 120}).status == 201


def test_notebook_names_are_unique_ignoring_case(app: App) -> None:
    _new(app.client, "Maths")
    reply = app.client.post("/api/notebooks", {"name": "MATHS "})
    assert reply.status == 409
    assert "Maths" in reply.json["error"] or "MATHS" in reply.json["error"]
    assert len(_notebooks(app.client)["notebooks"]) == 2


def test_a_space_holds_at_most_50_notebooks(app: App) -> None:
    for n in range(49):
        _new(app.client, f"N{n}")
    reply = app.client.post("/api/notebooks", {"name": "One more"})
    assert reply.status == 409
    assert "50" in reply.json["error"]


def test_switching_writes_the_open_notebook_and_another_device_sees_it(app: App) -> None:
    other = Client(app.port, app.cookie)  # a second device, same space
    maths = _new(app.client, "Maths")
    reply = app.client.put("/api/notebooks/open", {"notebook": maths["id"]})
    assert reply.status == 200, reply.body
    assert reply.json == {"open": maths["id"]}
    assert _notebooks(other)["open"] == maths["id"]
    assert other.get("/api/sheets").json["notebook"] == maths["id"]
    assert app.client.put("/api/notebooks/open", {"notebook": MISSING}).status == 404
    assert app.client.put("/api/notebooks/open", {"notebook": 7}).status == 404
    assert _notebooks(other)["open"] == maths["id"]


def _in_notebook(app: App, kind: str, item_id: str, notebook: object) -> None:
    """Put a notebook value on disk, as the moves of a later ticket will."""
    if kind == "sheet":
        path = app.data / "sheets" / item_id / "sheet.json"
        sheet = json.loads(path.read_text())
        sheet["notebook"] = notebook
        path.write_text(json.dumps(sheet))
        return
    path = app.data / "folders.json"
    data = json.loads(path.read_text())
    for folder in data["folders"]:
        if folder["id"] == item_id:
            folder["notebook"] = notebook
    path.write_text(json.dumps(data))


def test_lists_answer_for_the_open_notebook_or_the_one_asked(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    german, algebra = app.new_sheet("German"), app.new_sheet("Algebra")
    top, inner = _folder(app, "Top"), _folder(app, "Inner")
    app.client.put(f"/api/folders/{inner['id']}/parent", {"parent": top["id"]})
    filed = app.new_sheet("Filed")
    app.client.put(f"/api/sheets/{filed['id']}/folder", {"folder": inner["id"]})
    _in_notebook(app, "sheet", algebra["id"], maths["id"])
    _in_notebook(app, "folder", top["id"], maths["id"])
    _in_notebook(app, "folder", inner["id"], first)  # below the top: ignored
    _in_notebook(app, "sheet", filed["id"], first)  # in a folder: ignored

    assert _ids(app.client, "/api/sheets", "sheets") == {german["id"]}
    assert _ids(app.client, "/api/folders", "folders") == set()
    asked = app.client.get(f"/api/sheets?notebook={maths['id']}").json
    assert asked["notebook"] == maths["id"]
    assert {s["id"] for s in asked["sheets"]} == {algebra["id"], filed["id"]}
    assert _ids(app.client, f"/api/folders?notebook={maths['id']}", "folders") == {
        top["id"],
        inner["id"],
    }
    # asking for a notebook is not switching to it
    assert _notebooks(app.client)["open"] == first
    assert app.client.get(f"/api/sheets?notebook={MISSING}").status == 404
    assert app.client.get(f"/api/folders?notebook={MISSING}").status == 404
    assert app.client.get("/api/sheets?notebook=nope").status == 404


def test_a_dangling_or_missing_notebook_reads_as_the_default_and_is_kept(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    app.client.put("/api/notebooks/open", {"notebook": maths["id"]})
    lost, bare = app.new_sheet("Lost"), app.new_sheet("Bare")
    folder = _folder(app, "Lost folder")
    path = app.data / "sheets" / bare["id"] / "sheet.json"
    path.write_text(
        json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "notebook"})
    )
    _in_notebook(app, "sheet", lost["id"], MISSING)
    _in_notebook(app, "folder", folder["id"], ["not", "an", "id"])
    shown = app.client.get(f"/api/sheets?notebook={first}").json["sheets"]
    assert {s["id"] for s in shown} == {lost["id"], bare["id"]}
    assert _ids(app.client, f"/api/folders?notebook={first}", "folders") == {folder["id"]}
    assert _ids(app.client, "/api/sheets", "sheets") == set()
    stored = json.loads((app.data / "sheets" / lost["id"] / "sheet.json").read_text())
    assert stored["notebook"] == MISSING  # kept, not rewritten


def test_routes_by_id_ignore_notebooks(app: App) -> None:
    maths = _new(app.client, "Maths")
    sheet, folder = app.new_sheet("Algebra"), _folder(app, "Proofs")
    _in_notebook(app, "sheet", sheet["id"], maths["id"])
    _in_notebook(app, "folder", folder["id"], maths["id"])
    assert app.client.get(f"/api/sheets/{sheet['id']}").status == 200
    contents = app.client.get(f"/api/folders/{folder['id']}")
    assert contents.status == 200
    assert contents.json["notebook"] == maths["id"]


def test_each_notebook_keeps_its_own_main_order(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    a, b = app.new_sheet("A"), app.new_sheet("B")
    x, y = app.new_sheet("X"), app.new_sheet("Y")
    for sheet in (x, y):
        _in_notebook(app, "sheet", sheet["id"], maths["id"])
    body = {"list": "main", "ids": [b["id"], a["id"]], "notebook": first}
    assert app.client.put("/api/order", body).status == 200
    body = {"list": "main", "ids": [y["id"], x["id"]], "notebook": maths["id"]}
    assert app.client.put("/api/order", body).status == 200
    assert app.client.get("/api/sheets").json["order"]["main"] == [b["id"], a["id"]]
    asked = app.client.get(f"/api/sheets?notebook={maths['id']}").json
    assert asked["order"]["main"] == [y["id"], x["id"]]
    stored = json.loads((app.data / "order.json").read_text())
    assert stored == {
        "notebooks": {first: [b["id"], a["id"]], maths["id"]: [y["id"], x["id"]]},
        "folders": {},
    }


def test_a_members_space_gets_its_own_notebook(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start()
    ann = _login(app, _add(app, capsys, "Ann"))  # added while the server runs
    [own] = _notebooks(ann)["notebooks"]
    assert own["name"] == "Notebook"
    assert own["id"] not in {n["id"] for n in _notebooks(app.client)["notebooks"]}
    ann.post("/api/sheets", {"name": "Hers"})
    (_space(app, "Ann") / "notebooks.json").unlink()
    again = start(app.root)  # Ann's session outlives the restart
    [migrated] = _notebooks(Client(again.port, ann.cookie))["notebooks"]
    assert migrated["name"] == "Deutschkurs"


def test_members_see_the_public_section_in_every_notebook(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start()
    shared = app.new_sheet("Shared")
    app.client.put(f"/api/sheets/{shared['id']}/public", {"public": True})
    ann = _login(app, _add(app, capsys, "Ann"))
    maths = _new(ann, "Maths")
    for asked in ("", f"?notebook={maths['id']}"):
        public = ann.get("/api/sheets" + asked).json["public"]
        assert [s["id"] for s in public["sheets"]] == [shared["id"]]


def test_the_registry_counts_toward_a_members_space_cap(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=Limits(space_mb=1))
    ann = _login(app, _add(app, capsys, "Ann"))
    (_space(app, "Ann") / "notebooks.json").write_text(
        json.dumps(_notebooks(ann) | {"pad": "x" * 1024 * 1024})
    )
    reply = ann.post("/api/notebooks", {"name": "Maths"})
    assert reply.status == 413, reply.body


def test_saving_the_main_order_names_its_notebook(app: App) -> None:
    open_id = _notebooks(app.client)["open"]
    a, b = app.new_sheet("A"), app.new_sheet("B")
    assert app.client.put("/api/order", {"list": "main", "ids": [b["id"], a["id"]]}).status == 400
    body = {"list": "main", "ids": [b["id"], a["id"]], "notebook": open_id}
    assert app.client.put("/api/order", body).status == 200
    assert app.client.put("/api/order", body | {"notebook": MISSING}).status == 404
    assert app.client.get("/api/sheets").json["order"]["main"] == [b["id"], a["id"]]


def test_with_a_damaged_registry_the_one_list_can_still_be_ordered(
    start: Callable[..., App],
) -> None:
    app = start()
    a, b = app.new_sheet("A"), app.new_sheet("B")
    (app.data / "notebooks.json").write_text("{not json")
    again = start(app.root)
    reply = again.client.put("/api/order", {"list": "main", "ids": [b["id"], a["id"]]})
    assert reply.status == 200, reply.body
    assert again.client.get("/api/sheets").json["order"]["main"] == [b["id"], a["id"]]
    stored = json.loads((app.data / "order.json").read_text())
    assert stored["main"] == [b["id"], a["id"]]
