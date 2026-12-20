"""Seam 1: folders inside folders (#152, agent ADR 0053)."""

import json
from typing import Any

from tests.conftest import App

MISSING = "0123456789ab"


def create(app: App, name: str, parent: object = None) -> Any:
    return app.client.post("/api/folders", {"name": name, "parent": parent})


def new_folder(app: App, name: str, parent: str | None = None) -> str:
    reply = create(app, name, parent)
    assert reply.status == 201, reply.body
    ident: str = reply.json["id"]
    return ident


def parents(app: App) -> dict[str, str | None]:
    reply = app.client.get("/api/folders")
    assert reply.status == 200, reply.body
    return {f["name"]: f.get("parent") for f in reply.json["folders"]}


def test_create_a_folder_inside_a_folder(app: App) -> None:
    a1 = new_folder(app, "A1")
    reply = create(app, "Übungen", a1)
    assert reply.status == 201
    assert reply.json["parent"] == a1
    assert parents(app) == {"A1": None, "Übungen": a1}


def test_a_bad_or_unknown_parent_is_refused(app: App) -> None:
    assert create(app, "x", 5).status == 400
    assert create(app, "x", "nope").status == 400
    assert create(app, "x", MISSING).status == 404
    assert parents(app) == {}


def saved(app: App) -> list[dict[str, Any]]:
    folders: list[dict[str, Any]] = json.loads((app.data / "folders.json").read_text("utf-8"))[
        "folders"
    ]
    return folders


def store(app: App, *rows: tuple[str, str, object]) -> None:
    """Write folders.json by hand: (id, name, parent) rows."""
    folders = [
        {"id": i, "name": n, "created": "2026-12-01T10:00:00.000Z", "parent": p} for i, n, p in rows
    ]
    (app.data / "folders.json").write_text(json.dumps({"folders": folders}), "utf-8")


def hex_id(n: int) -> str:
    return f"{n:012x}"


def test_names_are_unique_per_parent(app: App) -> None:
    a1 = new_folder(app, "A1")
    a2 = new_folder(app, "A2")
    first = new_folder(app, "Übungen", a1)
    assert create(app, "Übungen", a2).status == 201
    assert create(app, "Übungen").status == 201
    clash = create(app, "  ÜBUNGEN ", a1)
    assert clash.status == 409
    assert clash.json == {"error": 'A folder named "ÜBUNGEN" already exists.'}
    other = new_folder(app, "Hören", a1)
    assert app.client.patch(f"/api/folders/{other}", {"name": "übungen"}).status == 409
    renamed = app.client.patch(f"/api/folders/{first}", {"name": "A1"})  # the parent's own name
    assert renamed.status == 200
    assert renamed.json["parent"] == a1


def test_damaged_parents_read_as_top_level(app: App) -> None:
    a, b, c, d, e, f = (hex_id(n) for n in range(1, 7))
    store(
        app,
        (a, "number", 5),
        (b, "unknown", MISSING),
        (c, "self", c),
        (d, "loop1", e),
        (e, "loop2", d),
        (f, "below", d),  # hangs below the loop: keeps its parent
    )
    assert parents(app) == {
        "number": None,
        "unknown": None,
        "self": None,
        "loop1": None,
        "loop2": None,
        "below": d,
    }
    # a write that leaves a record's parent alone keeps the stored value
    assert app.client.patch(f"/api/folders/{a}", {"name": "still"}).status == 200
    assert [row["parent"] for row in saved(app)] == [5, MISSING, c, e, d, d]


def test_a_chain_past_level_ten_reads_as_top_level(app: App) -> None:
    rows = [(hex_id(n), f"L{n}", hex_id(n - 1) if n > 1 else None) for n in range(1, 13)]
    store(app, *reversed(rows))
    read = parents(app)
    assert read["L10"] == hex_id(9)
    assert read["L11"] is None
    assert read["L12"] == hex_id(11)


def test_level_eleven_cannot_be_created(app: App) -> None:
    parent = None
    for n in range(1, 11):
        parent = new_folder(app, f"L{n}", parent)
    reply = create(app, "L11", parent)
    assert reply.status == 400
    assert reply.json == {"error": "folders nest at most 10 levels deep"}
    assert len(saved(app)) == 10


def test_an_old_folders_file_reads_as_before(app: App) -> None:
    old = {"id": hex_id(1), "name": "Deutsch", "created": "2026-11-01T10:00:00.000Z"}
    twin = {**old, "id": hex_id(2)}  # a duplicate from before unique names
    (app.data / "folders.json").write_text(json.dumps({"folders": [old, twin]}), "utf-8")
    assert app.client.get("/api/folders").json == {"folders": [old, twin]}


def test_each_list_orders_its_own_subfolders_and_sheets(app: App) -> None:
    top = new_folder(app, "A1")
    sub = new_folder(app, "Unit", top)
    sheet = app.new_sheet("In")
    assert app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": top}).status == 200
    ids = [sheet["id"], sub]
    assert app.client.put("/api/order", {"list": top, "ids": ids}).status == 200
    main = {"list": "main", "notebook": app.open_notebook, "ids": [sub, top]}
    assert app.client.put("/api/order", main).status == 200
    order = app.client.get("/api/sheets").json["order"]
    assert order == {"main": [top], "folders": {top: ids}}
