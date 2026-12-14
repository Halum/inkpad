"""Seam 1: deleting a folder deletes everything inside it (#154, agent ADR 0054)."""

import json
from typing import Any

from tests.conftest import App
from tests.integration.test_nested_folders import MISSING, new_folder, parents
from tests.integration.test_ops import stroke


def filed(app: App, name: str, folder: str | None) -> dict[str, Any]:
    sheet = app.new_sheet(name)
    reply = app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder})
    assert reply.status == 200, reply.body
    return sheet


def listed(app: App) -> set[str]:
    return {s["name"] for s in app.client.get("/api/sheets").json["sheets"]}


def trashed(app: App, sheet: dict[str, Any]) -> str:
    (folder,) = (app.data / "trash").glob(f"*-{sheet['id']}")
    assert (folder / "sheet.json").is_file()
    return folder.name.split("-")[0]


def tree(app: App) -> dict[str, Any]:
    """a1 holds unit, unit holds deep; one sheet at each level, one folder and sheet outside."""
    a1 = new_folder(app, "A1")
    unit = new_folder(app, "Unit 1", a1)
    deep = new_folder(app, "Hören", unit)
    other = new_folder(app, "B1")
    return {
        "a1": a1,
        "unit": unit,
        "deep": deep,
        "other": other,
        "sheets": [filed(app, "one", a1), filed(app, "two", unit), filed(app, "three", deep)],
        "kept": [filed(app, "outside", other), filed(app, "loose", None)],
    }


def test_get_a_folder_with_the_counts_of_everything_below(app: App) -> None:
    t = tree(app)
    reply = app.client.get(f"/api/folders/{t['a1']}")
    assert reply.status == 200
    assert reply.json["name"] == "A1"
    assert (reply.json["folders"], reply.json["sheets"]) == (2, 3)
    unit = app.client.get(f"/api/folders/{t['unit']}").json
    assert (unit["parent"], unit["folders"], unit["sheets"]) == (t["a1"], 1, 2)
    assert app.client.get(f"/api/folders/{MISSING}").status == 404
    (app.data / "folders.json").write_text("{", "utf-8")
    assert app.client.get(f"/api/folders/{t['a1']}").status == 500


def test_delete_takes_the_whole_tree_to_the_trash(app: App) -> None:
    t = tree(app)
    reply = app.client.delete(f"/api/folders/{t['a1']}")
    assert (reply.status, reply.json) == (200, {"ok": True})
    assert parents(app) == {"B1": None}
    assert listed(app) == {"outside", "loose"}
    assert len({trashed(app, s) for s in t["sheets"]}) == 1  # one stamp
    (record,) = (app.data / "trash").glob(f"*-{t['a1']}.tree.json")
    assert record.name.split("-")[0] == trashed(app, t["sheets"][0])
    saved = json.loads(record.read_text("utf-8"))
    assert [(f["id"], f.get("parent")) for f in saved["folders"]] == [
        (t["a1"], None),
        (t["unit"], t["a1"]),
        (t["deep"], t["unit"]),
    ]
    assert sorted(saved["sheets"]) == sorted(s["id"] for s in t["sheets"])


def test_deleting_a_subfolder_leaves_its_parent(app: App) -> None:
    t = tree(app)
    assert app.client.delete(f"/api/folders/{t['unit']}").status == 200
    assert parents(app) == {"A1": None, "B1": None}
    assert listed(app) == {"one", "outside", "loose"}


def test_a_late_add_for_a_sheet_removed_by_a_tree_delete_is_kept(app: App) -> None:
    t = tree(app)
    sheet = t["sheets"][2]
    page = sheet["pages"][0]["id"]
    s = stroke()
    assert app.live is not None
    store = app.live.spaces.store(app.data.name)
    assert app.client.delete(f"/api/folders/{t['a1']}").status == 200
    acked = store.apply_op(
        sheet["id"], {"type": "add", "op": "a" * 12, "page": page, "stroke": s}, lambda op: None
    )
    assert len(acked) == 12
    (late,) = (app.data / "trash").glob(f"*-{sheet['id']}/late-ops.json")
    assert json.loads(late.read_text("utf-8")) == [{"type": "add", "page": page, "stroke": s}]


def test_a_delete_stopped_part_way_and_repeated_finishes(app: App) -> None:
    t = tree(app)
    trash = app.data / "trash"
    before = (app.data / "folders.json").read_text("utf-8")
    assert app.client.delete(f"/api/folders/{t['a1']}").status == 200
    # as a stop after the first sheet would leave it: records and two sheets still there
    (app.data / "folders.json").write_text(before, "utf-8")
    for sheet in t["sheets"][:2]:
        (gone,) = trash.glob(f"*-{sheet['id']}")
        gone.rename(app.data / "sheets" / sheet["id"])
    assert app.client.delete(f"/api/folders/{t['a1']}").status == 200
    assert parents(app) == {"B1": None}
    assert listed(app) == {"outside", "loose"}
    for sheet in t["sheets"]:
        trashed(app, sheet)
