"""Seam 1: moving folders (#153, agent ADR 0053)."""

from typing import Any

from tests.conftest import App
from tests.integration.test_nested_folders import MISSING, new_folder, parents, saved


def move(app: App, folder: str, parent: object) -> Any:
    return app.client.put(f"/api/folders/{folder}/parent", {"parent": parent})


def order(app: App) -> dict[str, Any]:
    reply: dict[str, Any] = app.client.get("/api/sheets").json["order"]
    return reply


def test_a_moved_folder_keeps_its_id_contents_order_and_public_flag(app: App) -> None:
    a1, a2 = new_folder(app, "A1"), new_folder(app, "A2")
    unit = new_folder(app, "Unit", a1)
    sub = new_folder(app, "Sub", unit)
    sheet = app.new_sheet("s")["id"]
    assert app.client.put(f"/api/sheets/{sheet}/folder", {"folder": unit}).status == 200
    assert app.client.put("/api/order", {"list": unit, "ids": [sheet, sub]}).status == 200
    assert app.client.put(f"/api/folders/{unit}/public", {"public": True}).status == 200

    reply = move(app, unit, a2)
    assert reply.status == 200, reply.body
    assert (reply.json["id"], reply.json["parent"], reply.json["public"]) == (unit, a2, True)
    assert parents(app) == {"A1": None, "A2": None, "Unit": a2, "Sub": unit}
    assert order(app)["folders"][unit] == [sheet, sub]

    top = move(app, unit, None)
    assert top.status == 200
    assert "parent" not in top.json
    assert next(f for f in saved(app) if f["id"] == unit).get("parent") is None


def test_a_moved_folder_loses_its_saved_place(app: App) -> None:
    a1, a2 = new_folder(app, "A1"), new_folder(app, "A2")
    b = new_folder(app, "B", a2)
    main = {"list": "main", "notebook": app.open_notebook}
    assert app.client.put("/api/order", main | {"ids": [a2, a1]}).status == 200
    assert app.client.put("/api/order", {"list": a2, "ids": [b]}).status == 200
    assert move(app, a1, a2).status == 200
    assert order(app) == {"main": [a2], "folders": {a2: [b]}}


def test_a_move_to_the_same_parent_changes_nothing(app: App) -> None:
    a1 = new_folder(app, "A1")
    b, c = new_folder(app, "B", a1), new_folder(app, "C", a1)
    assert app.client.put("/api/order", {"list": a1, "ids": [c, b]}).status == 200
    main = {"list": "main", "notebook": app.open_notebook}
    assert app.client.put("/api/order", main | {"ids": [a1]}).status == 200
    assert move(app, b, a1).status == 200
    assert move(app, a1, None).status == 200
    assert order(app) == {"main": [a1], "folders": {a1: [c, b]}}


def test_a_folder_never_moves_into_itself_or_below(app: App) -> None:
    a = new_folder(app, "A")
    b = new_folder(app, "B", a)
    c = new_folder(app, "C", b)
    for target in (a, b, c):
        assert move(app, a, target).status == 400
    assert parents(app) == {"A": None, "B": a, "C": b}


def test_bad_and_unknown_moves_are_refused(app: App) -> None:
    a = new_folder(app, "A")
    assert move(app, a, 5).status == 400
    assert move(app, a, "nope").status == 400
    assert app.client.put(f"/api/folders/{a}/parent", {}).status == 400
    assert move(app, a, MISSING).status == 404
    assert move(app, MISSING, a).status == 404


def chain(app: App, name: str, length: int) -> list[str]:
    ids: list[str] = []
    for n in range(length):
        ids.append(new_folder(app, f"{name}{n}", ids[-1] if ids else None))
    return ids


def test_a_move_past_the_depth_limit_is_refused(app: App) -> None:
    deep = chain(app, "d", 9)  # levels 1 to 9
    tall = chain(app, "t", 2)  # height 2
    assert move(app, tall[0], deep[-1]).status == 400  # 9 + 2 > 10
    assert move(app, tall[0], deep[-2]).status == 200  # 8 + 2 = 10


def test_a_name_the_new_parent_has_answers_409(app: App) -> None:
    a = new_folder(app, "A")
    new_folder(app, "Übungen", a)
    other = new_folder(app, " übungen ")
    reply = move(app, other, a)
    assert reply.status == 409
    assert reply.json["error"] == 'A folder named "übungen" already exists.'
    assert parents(app)["übungen"] is None
