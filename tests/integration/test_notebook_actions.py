"""Device actions name their notebook (spec #183, ticket #185): creates, copies and the main
order land in the notebook the device shows, inbox imports in the open one; over HTTP with real
files on disk."""

import json
from collections.abc import Callable
from typing import Any

from tests.conftest import App, Client, make_png
from tests.integration.test_folder_drops import done, drop_folder, wait_for
from tests.integration.test_inbox_update import drop_update
from tests.integration.test_notebooks import MISSING, _ids, _new, _notebooks
from tests.integration.test_public import three  # noqa: F401  (a fixture)


def _post(client: Client, path: str, body: dict[str, Any], status: int = 201) -> dict[str, Any]:
    reply = client.post(path, body)
    assert reply.status == status, reply.body
    found: dict[str, Any] = reply.json
    return found


def test_a_new_sheet_lands_in_the_named_notebook_else_the_open_one(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    named = _post(app.client, "/api/sheets", {"name": "Algebra", "notebook": maths["id"]})
    plain = _post(app.client, "/api/sheets", {"name": "German"})
    assert _ids(app.client, f"/api/sheets?notebook={maths['id']}", "sheets") == {named["id"]}
    assert _ids(app.client, f"/api/sheets?notebook={first}", "sheets") == {plain["id"]}
    app.client.put("/api/notebooks/open", {"notebook": maths["id"]})
    later = _post(app.client, "/api/sheets", {"name": "Geometry"})
    assert _ids(app.client, "/api/sheets", "sheets") == {named["id"], later["id"]}
    for bad in (MISSING, "nope", 5):
        assert app.client.post("/api/sheets", {"name": "X", "notebook": bad}).status == 404
    assert len(app.client.get(f"/api/sheets?notebook={first}").json["sheets"]) == 1


def test_a_new_folder_lands_in_the_named_notebook_ignored_with_a_parent(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    top = _post(app.client, "/api/folders", {"name": "Proofs", "notebook": maths["id"]})
    inner = _post(
        app.client, "/api/folders", {"name": "In", "parent": top["id"], "notebook": first}
    )
    plain = _post(app.client, "/api/folders", {"name": "Verbs"})
    assert _ids(app.client, f"/api/folders?notebook={maths['id']}", "folders") == {
        top["id"],
        inner["id"],
    }
    assert _ids(app.client, f"/api/folders?notebook={first}", "folders") == {plain["id"]}
    assert "notebook" not in inner  # below the top it takes its top folder's notebook
    for bad in (MISSING, "nope"):
        assert app.client.post("/api/folders", {"name": "X", "notebook": bad}).status == 404
    # with a parent the notebook is ignored, an unknown one included
    assert (
        app.client.post(
            "/api/folders", {"name": "Y", "parent": top["id"], "notebook": MISSING}
        ).status
        == 201
    )


def test_top_level_folder_names_are_unique_within_their_notebook(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    german = _post(app.client, "/api/folders", {"name": "Exams"})
    _post(app.client, "/api/folders", {"name": " exams ", "notebook": maths["id"]})
    clash = app.client.post("/api/folders", {"name": "EXAMS", "notebook": first})
    assert clash.status == 409
    assert clash.json["error"] == 'A folder named "EXAMS" already exists.'
    other = _post(app.client, "/api/folders", {"name": "Drafts", "notebook": maths["id"]})
    assert app.client.patch(f"/api/folders/{other['id']}", {"name": "Exams"}).status == 409
    renamed = app.client.patch(f"/api/folders/{german['id']}", {"name": "Drafts"})
    assert renamed.status == 200, renamed.body


def test_copies_land_in_the_named_notebook_and_number_against_its_top_level(
    three: tuple[App, Client, Client],  # noqa: F811
) -> None:
    app, ann, _ = three
    sheet = app.new_sheet("Lesen")
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    verbs = _post(app.client, "/api/folders", {"name": "Verbs"})
    app.client.put(f"/api/folders/{verbs['id']}/public", {"public": True})
    first = _notebooks(ann)["open"]
    maths = _new(ann, "Maths")
    _post(ann, "/api/folders", {"name": "verbs"})  # taken in the open notebook only

    copy = _post(ann, f"/api/sheets/{sheet['id']}/copy", {"notebook": maths["id"]})
    plain = _post(ann, f"/api/sheets/{sheet['id']}/copy", {})
    assert _ids(ann, f"/api/sheets?notebook={maths['id']}", "sheets") == {copy["id"]}
    assert _ids(ann, f"/api/sheets?notebook={first}", "sheets") == {plain["id"]}

    there = _post(ann, f"/api/folders/{verbs['id']}/copy", {"notebook": maths["id"]})
    here = _post(ann, f"/api/folders/{verbs['id']}/copy", {})
    assert there["folder"]["name"] == "Verbs"
    assert here["folder"]["name"] == "Verbs (2)"
    assert there["folder"]["id"] in _ids(ann, f"/api/folders?notebook={maths['id']}", "folders")
    assert here["folder"]["id"] in _ids(ann, f"/api/folders?notebook={first}", "folders")

    before = (
        _ids(ann, f"/api/sheets?notebook={first}", "sheets"),
        _ids(ann, "/api/folders", "folders"),
    )
    for kind, item in (("sheets", sheet), ("folders", verbs)):
        assert ann.post(f"/api/{kind}/{item['id']}/copy", {"notebook": MISSING}).status == 404
    after = (
        _ids(ann, f"/api/sheets?notebook={first}", "sheets"),
        _ids(ann, "/api/folders", "folders"),
    )
    assert after == before


def test_two_devices_on_different_notebooks_create_and_order_apart(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    one, two = app.client, Client(app.port, app.cookie)  # two devices of one space
    a = _post(one, "/api/sheets", {"name": "A", "notebook": first})
    x = _post(two, "/api/sheets", {"name": "X", "notebook": maths["id"]})
    b = _post(one, "/api/sheets", {"name": "B", "notebook": first})
    y = _post(two, "/api/sheets", {"name": "Y", "notebook": maths["id"]})
    assert (
        one.put("/api/order", {"list": "main", "notebook": first, "ids": [b["id"], a["id"]]}).status
        == 200
    )
    assert (
        two.put(
            "/api/order", {"list": "main", "notebook": maths["id"], "ids": [y["id"], x["id"]]}
        ).status
        == 200
    )
    assert one.get(f"/api/sheets?notebook={first}").json["order"]["main"] == [b["id"], a["id"]]
    assert two.get(f"/api/sheets?notebook={maths['id']}").json["order"]["main"] == [
        y["id"],
        x["id"],
    ]
    assert one.put("/api/order", {"list": "main", "ids": [a["id"]]}).status == 400


PNG = make_png(100, 140)


def _open(client: Client, notebook: str) -> None:
    assert client.put("/api/notebooks/open", {"notebook": notebook}).status == 200


def test_an_inbox_file_lands_in_the_open_notebook(app: App) -> None:
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    _open(app.client, maths["id"])
    app.drop("Algebra.png", PNG)
    (row,) = app.client.get("/api/sheets").json["sheets"]
    assert row["name"] == "Algebra"
    assert app.client.get(f"/api/sheets?notebook={first}").json["sheets"] == []


def test_a_folder_drop_matches_its_top_folder_in_the_open_notebook_only(
    start: Callable[..., App],
) -> None:
    app = start(update_scan=0.05)
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    german = _post(app.client, "/api/folders", {"name": "Deutsch", "notebook": first})
    proofs = _post(app.client, "/api/folders", {"name": "Proofs", "notebook": maths["id"]})
    _open(app.client, maths["id"])
    one = drop_folder(app, "deutsch", {"Eins.png": PNG})
    two = drop_folder(app, "PROOFS", {"Zwei.png": PNG})
    wait_for(lambda: done(app, one, two))
    rows = {f["name"]: f for f in app.client.get("/api/folders").json["folders"]}
    assert set(rows) == {"deutsch", "Proofs"}
    assert rows["Proofs"]["id"] == proofs["id"]
    assert rows["deutsch"]["id"] != german["id"]
    assert _ids(app.client, f"/api/folders?notebook={first}", "folders") == {german["id"]}
    assert len(app.client.get("/api/sheets").json["sheets"]) == 2


def test_a_nested_folder_drop_lands_whole_in_the_open_notebook(start: Callable[..., App]) -> None:
    app = start(update_scan=0.05)
    first = _notebooks(app.client)["open"]
    maths = _new(app.client, "Maths")
    _open(app.client, maths["id"])
    hidden = app.data / "inbox" / ".Kurs.tmp"
    (hidden / "Woche 1").mkdir(parents=True)
    (hidden / "Woche 1" / "Eins.png").write_bytes(PNG)
    drop = hidden.rename(app.data / "inbox" / "Kurs")
    from tests.integration.test_folder_drops import age  # noqa: PLC0415

    for path in (drop / "Woche 1" / "Eins.png", drop / "Woche 1", drop):
        age(path)
    wait_for(lambda: done(app, drop))
    assert {f["name"] for f in app.client.get("/api/folders").json["folders"]} == {
        "Kurs",
        "Woche 1",
    }
    assert [s["name"] for s in app.client.get("/api/sheets").json["sheets"]] == ["Eins"]
    assert _ids(app.client, f"/api/folders?notebook={first}", "folders") == set()


def test_an_in_place_update_leaves_the_sheets_notebook_alone(start: Callable[..., App]) -> None:
    app = start(update_scan=0.05)
    maths = _new(app.client, "Maths")
    sheet = _post(app.client, "/api/sheets", {"name": "Algebra", "notebook": maths["id"]})
    page = sheet["pages"][0]["id"]
    drop = drop_update(
        app, sheet["id"], [{"op": "add", "after": page, "file": "new.png"}], {"new.png": PNG}
    )
    wait_for(
        lambda: (
            not drop.exists()
            and len(app.client.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 2
        )
    )
    stored = json.loads((app.data / "sheets" / sheet["id"] / "sheet.json").read_text())
    assert stored["notebook"] == maths["id"]
    assert _ids(app.client, f"/api/sheets?notebook={maths['id']}", "sheets") == {sheet["id"]}


def test_with_a_damaged_registry_nothing_is_stamped_and_names_clash_across_notebooks(
    app: App,
) -> None:
    maths = _new(app.client, "Maths")
    _post(app.client, "/api/folders", {"name": "Exams", "notebook": maths["id"]})
    (app.data / "notebooks.json").write_text("{not json")
    plain = _post(app.client, "/api/sheets", {"name": "Plain"})
    named = _post(app.client, "/api/sheets", {"name": "Named", "notebook": maths["id"]})
    folder = _post(app.client, "/api/folders", {"name": "Drafts", "notebook": maths["id"]})
    clash = app.client.post("/api/folders", {"name": "exams"})
    assert clash.status == 409, clash.body
    for sheet in (plain, named):
        stored = json.loads((app.data / "sheets" / sheet["id"] / "sheet.json").read_text())
        assert "notebook" not in stored
    stored_folders = json.loads((app.data / "folders.json").read_text())["folders"]
    assert "notebook" not in next(f for f in stored_folders if f["id"] == folder["id"])
    assert _ids(app.client, "/api/sheets", "sheets") == {plain["id"], named["id"]}
    assert folder["id"] in _ids(app.client, "/api/folders", "folders")
