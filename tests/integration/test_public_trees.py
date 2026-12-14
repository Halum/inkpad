"""Nested folders 4 (ticket #155): public folder trees for members and copying a whole tree."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
from websockets.typing import Origin

from tests.conftest import App, Client
from tests.integration.test_public import _login, _public, _space, three
from tests.integration.test_spaces import _add
from tests.integration.test_write_limits import MB, SMALL

__all__ = ["three"]  # the fixture, imported for these tests


def _folder(app: App, name: str, parent: str | None = None, public: bool = False) -> str:
    reply = app.client.post("/api/folders", {"name": name, "parent": parent})
    assert reply.status == 201, reply.body
    folder_id: str = reply.json["id"]
    if public:
        assert app.client.put(f"/api/folders/{folder_id}/public", {"public": True}).status == 200
    return folder_id


def _sheet_in(app: App, name: str, folder: str) -> str:
    sheet_id: str = app.new_sheet(name)["id"]
    assert app.client.put(f"/api/sheets/{sheet_id}/folder", {"folder": folder}).status == 200
    return sheet_id


def _shape(node: dict[str, Any]) -> Any:
    """A public tree as names only: (name, [subfolders], [sheet names])."""
    return (
        node["name"],
        sorted(_shape(f) for f in node["folders"]),
        sorted(s["name"] for s in node["sheets"]),
    )


def test_a_public_folder_makes_everything_below_it_public_and_tops_the_section(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    course = _folder(app, "Geheimkurs")  # private: never named to a member
    unit = _folder(app, "Einheit 1", course, public=True)
    deep = _folder(app, "Übungen", unit)
    deeper = _folder(app, "Hören", deep)
    _sheet_in(app, "Blatt A", unit)
    _sheet_in(app, "Blatt B", deeper)
    _sheet_in(app, "Privat", course)
    shared = _folder(app, "Offen", public=True)
    _folder(app, "Leer", shared)

    reply = ann.get("/api/sheets")
    assert reply.status == 200, reply.body
    assert course not in reply.body.decode()
    assert "Geheimkurs" not in reply.body.decode()
    assert "Privat" not in reply.body.decode()
    section = reply.json["public"]
    assert sorted(_shape(f) for f in section["folders"]) == [
        ("Einheit 1", [("Übungen", [("Hören", [], ["Blatt B"])], [])], ["Blatt A"]),
        ("Offen", [("Leer", [], [])], []),
    ]
    top = next(f for f in section["folders"] if f["name"] == "Einheit 1")
    assert set(top) == {"id", "name", "created", "order", "folders", "sheets"}
    assert set(top["sheets"][0]) == {"id", "name", "created", "updated", "pageCount"}

    # a subfolder's own flag is kept under a public parent and counts again once it goes private
    assert app.client.put(f"/api/folders/{deep}/public", {"public": True}).status == 200
    assert len(_public(ann)["folders"]) == 2
    assert app.client.put(f"/api/folders/{unit}/public", {"public": False}).status == 200
    assert sorted(_shape(f) for f in _public(ann)["folders"]) == [
        ("Offen", [("Leer", [], [])], []),
        ("Übungen", [("Hören", [], ["Blatt B"])], []),
    ]
    assert _public(app.client) == {"folders": [], "sheets": []}  # the admin has the originals


def test_each_level_carries_the_admins_saved_order(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    top = _folder(app, "Kurs", public=True)
    sub = _folder(app, "Teil", top)
    first, second = _sheet_in(app, "Eins", top), _sheet_in(app, "Zwei", top)
    order = [second, sub, first]
    assert app.client.put("/api/order", {"list": top, "ids": order}).status == 200
    [node] = _public(ann)["folders"]
    assert node["order"] == order
    assert node["folders"][0]["order"] == []


def test_read_only_routes_follow_inheritance(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    course = _folder(app, "Kurs")
    unit = _folder(app, "Einheit", course, public=True)
    sheet_id = _sheet_in(app, "Tief", _folder(app, "Unten", unit))
    hidden = _sheet_in(app, "Oben", course)
    assert ann.get(f"/api/sheets/{sheet_id}").json["readOnly"] is True
    assert ann.get(f"/api/sheets/{hidden}").status == 404
    with pytest.raises(InvalidStatus) as refused:
        connect(
            f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet_id}",
            origin=Origin(f"http://127.0.0.1:{app.port}"),
            additional_headers={"Cookie": ann.cookie or ""},
            open_timeout=5,
        )
    assert refused.value.response.status_code == 403
    assert ann.post(f"/api/sheets/{sheet_id}/copy", {}).status == 201

    assert app.client.put(f"/api/folders/{unit}/public", {"public": False}).status == 200
    assert ann.get(f"/api/sheets/{sheet_id}").status == 404
    assert ann.post(f"/api/sheets/{sheet_id}/copy", {}).status == 404


def test_copy_folder_copies_the_whole_tree_with_its_order(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    course = _folder(app, "Kurs")  # private parent: copying starts at the public folder
    top = _folder(app, "A1", course, public=True)
    units = _folder(app, "Einheiten", top)
    hoeren = _folder(app, "Hören", units)
    intro = _sheet_in(app, "Intro", top)
    test = _sheet_in(app, "Test", top)
    _sheet_in(app, "Hörtext", hoeren)
    app.client.put("/api/order", {"list": top, "ids": [test, units, intro]})
    assert ann.post("/api/folders", {"name": "a1"}).status == 201  # the top name is taken
    assert ann.post("/api/folders", {"name": "Einheiten"}).status == 201  # only the top counts

    reply = ann.post(f"/api/folders/{units}/copy", {})  # a public subfolder copies alone
    assert reply.status == 201, reply.body
    assert reply.json["folder"]["name"] == "Einheiten (2)"
    reply = ann.post(f"/api/folders/{top}/copy", {})
    assert reply.status == 201, reply.body
    made = reply.json
    assert set(made) == {"folder", "folders", "sheets"}
    assert made["folder"]["name"] == "A1 (2)"
    assert "parent" not in made["folder"]
    assert [f["name"] for f in made["folders"]] == ["Einheiten", "Hören"]  # top down
    assert [s["name"] for s in made["sheets"]] == ["Test", "Hörtext", "Intro"]  # tree order

    folders = {f["id"]: f for f in ann.get("/api/folders").json["folders"]}
    new_units, new_hoeren = (f["id"] for f in made["folders"])
    assert folders[new_units]["parent"] == made["folder"]["id"]
    assert folders[new_hoeren]["parent"] == new_units
    by_name = {s["name"]: s for s in made["sheets"]}
    assert by_name["Hörtext"]["folder"] == new_hoeren
    assert by_name["Intro"]["folder"] == made["folder"]["id"]
    order = ann.get("/api/sheets").json["order"]["folders"]
    want = [by_name["Test"]["id"], new_units, by_name["Intro"]["id"]]
    assert order[made["folder"]["id"]] == want
    assert not {s["id"] for s in made["sheets"]} & {intro, test}


def _tree_too_big_for_ann(app: App) -> str:
    """A public tree whose second sheet passes Ann's 1 MB; its order puts the small one first."""
    top = _folder(app, "Hören", public=True)
    sub = _folder(app, "Teil 2", top)
    small = _sheet_in(app, "Klein", top)
    big = _sheet_in(app, "Groß", sub)
    folder = app.data / "sheets" / big
    page = app.client.get(f"/api/sheets/{big}").json["pages"][0]["id"]
    (folder / "audio-aaaaaaaaaaaa.mp3").write_bytes(b"ID3" + b"\0" * (MB + 1))
    item = {"id": "a" * 12, "page": page, "x": 50, "y": 60, "label": "Hör zu"}
    (folder / "audio.json").write_text(json.dumps({"items": [item]}))
    app.client.put("/api/order", {"list": top, "ids": [small, sub]})
    return top


def test_a_tree_copy_stopped_by_the_size_cap_keeps_what_it_made(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=SMALL)
    ann = _login(app, _add(app, capsys, "Ann"))
    top = _tree_too_big_for_ann(app)

    reply = ann.post(f"/api/folders/{top}/copy", {})
    assert reply.status == 413, reply.body
    assert "1 MB" in reply.json["error"]
    folders = ann.get("/api/folders").json["folders"]
    assert sorted(f["name"] for f in folders) == ["Hören", "Teil 2"]
    rows = ann.get("/api/sheets")
    assert [r["name"] for r in rows.json["sheets"]] == ["Klein"]
    made_top = next(f["id"] for f in folders if f["name"] == "Hören")
    made_sub = next(f["id"] for f in folders if f["name"] == "Teil 2")
    assert rows.json["order"]["folders"][made_top] == [rows.json["sheets"][0]["id"], made_sub]
    assert not any(p.name.startswith(".tmp-") for p in (_space(app, "Ann") / "sheets").iterdir())


def test_an_order_that_cannot_be_saved_never_hides_the_size_stop(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=SMALL)
    ann = _login(app, _add(app, capsys, "Ann"))
    top = _tree_too_big_for_ann(app)
    (_space(app, "Ann") / "order.json").mkdir()  # every order write in Ann's space fails

    reply = ann.post(f"/api/folders/{top}/copy", {})
    assert reply.status == 413, reply.body
    assert "1 MB" in reply.json["error"]
    assert [r["name"] for r in ann.get("/api/sheets").json["sheets"]] == ["Klein"]
