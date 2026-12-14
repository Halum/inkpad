"""Nested folder drops: a drop's path below the inbox is the folder path (ticket #157)."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tests.conftest import App
from tests.integration.test_folder_drops import (
    PNG,
    age,
    done,
    failed_dir,
    folders,
    reasons,
    sheets,
    wait_for,
)


def drop_tree(app: App, name: str, files: dict[str, bytes | None]) -> Path:
    """Write a nested drop as a dot-folder (None makes an empty directory), rename it into
    place, then age it and everything in it."""
    hidden = app.data / "inbox" / f".{name}.tmp"
    hidden.mkdir()
    for rel, content in files.items():
        path = hidden / rel
        if content is None:
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    final = app.data / "inbox" / name
    hidden.rename(final)
    for root, dirs, names in os.walk(final, topdown=False):
        for entry in [*dirs, *names]:
            age(Path(root) / entry)
    age(final)
    return final


def tree(app: App) -> dict[str, str]:
    """Each folder's path, "A1/Übungen", by id."""
    rows = {f["id"]: f for f in folders(app)}

    def path(fid: str) -> str:
        row = rows[fid]
        return f"{path(row['parent'])}/{row['name']}" if row.get("parent") else row["name"]

    return {fid: path(fid) for fid in rows}


def test_a_nested_drop_fills_matched_and_new_folders_at_every_level(start: Any) -> None:
    app = start(update_scan=0.05)
    a1 = app.client.post("/api/folders", {"name": "A1"}).json
    app.client.post("/api/folders", {"name": "Hören", "parent": a1["id"]})
    drop = drop_tree(
        app,
        " a1 ",
        {
            "Top.png": PNG,
            "hören/H.png": PNG,
            "Übungen/U.png": PNG,
            "Übungen/U.png.instructions.md": b"grade it",
            "Übungen/Teil 1/Deep.png": PNG,
            "Übungen/Teil 1/failed/F.png": PNG,
            "Wortschatz": None,
        },
    )
    wait_for(lambda: done(app, drop))
    paths = tree(app)
    assert sorted(paths.values()) == [
        "A1",
        "A1/Hören",
        "A1/Wortschatz",
        "A1/Übungen",
        "A1/Übungen/Teil 1",
        "A1/Übungen/Teil 1/failed",
    ]
    assert [fid for fid, p in paths.items() if p == "A1"] == [a1["id"]]
    placed = {r["name"]: paths[r["folder"]] for r in sheets(app)}
    assert placed == {
        "Top": "A1",
        "H": "A1/Hören",
        "U": "A1/Übungen",
        "Deep": "A1/Übungen/Teil 1",
        "F": "A1/Übungen/Teil 1/failed",
    }
    u = next(r for r in sheets(app) if r["name"] == "U")
    assert (app.data / "sheets" / u["id"] / "instructions.md").read_bytes() == b"grade it"
    assert not failed_dir(app, " a1 ").exists()
    assert list((app.data / "inbox" / ".processing").iterdir()) == []


def test_a_bad_name_at_level_3_makes_no_folder_at_any_level(start: Any) -> None:
    app = start(update_scan=0.05)
    drop = drop_tree(
        app, "A1", {"a.png": PNG, "Übungen/b.png": PNG, f"Übungen/{'x' * 121}/c.png": PNG}
    )
    wait_for(lambda: done(app, drop))
    assert folders(app) == []
    assert sheets(app) == []
    bad = failed_dir(app, "A1")
    assert reasons(bad) == [f"Übungen/{'x' * 121}: a folder name must be 1..120 characters"]
    assert (bad / "Übungen" / ("x" * 121) / "c.png").read_bytes() == PNG
    assert (bad / "a.png").read_bytes() == PNG


def test_an_old_duplicate_pair_below_the_top_or_more_than_10_levels_fail_whole(
    start: Any,
) -> None:
    app = start(update_scan=0.05)
    rows = [  # an old pair below A1, from before unique names
        {"id": "a1a1a1a1a1a1", "name": "A1", "created": "2026-12-01T00:00:00Z"},
        {
            "id": "b1b1b1b1b1b1",
            "name": "Übungen",
            "created": "2026-12-01T00:00:00Z",
            "parent": "a1a1a1a1a1a1",
        },
        {
            "id": "c1c1c1c1c1c1",
            "name": "übungen ",
            "created": "2026-12-01T00:00:00Z",
            "parent": "a1a1a1a1a1a1",
        },
    ]
    (app.data / "folders.json").write_text(json.dumps({"folders": rows}), "utf-8")
    before = folders(app)
    pair = drop_tree(app, "A1", {"ÜBUNGEN/a.png": PNG})
    deep = drop_tree(app, "L1", {"/".join(f"L{n}" for n in range(2, 12)) + "/z.png": PNG})
    wait_for(lambda: done(app, pair, deep))
    assert sheets(app) == []
    assert folders(app) == before
    assert reasons(failed_dir(app, "A1")) == [
        'ÜBUNGEN: 2 folders are named "ÜBUNGEN"; rename one first'
    ]
    assert (failed_dir(app, "A1") / "ÜBUNGEN" / "a.png").read_bytes() == PNG
    too_deep = "/".join(f"L{n}" for n in range(2, 12))
    assert reasons(failed_dir(app, "L1")) == [f"{too_deep}: folders nest at most 10 levels deep"]


def test_entries_that_fail_inside_a_drop_keep_their_relative_path(start: Any) -> None:
    app = start(update_scan=0.05)
    drop = drop_tree(
        app,
        "A1",
        {
            "Übungen/good.png": PNG,
            "Übungen/notes.txt": b"hi",
            "Übungen/.hidden/x.png": PNG,
            "Übungen/.dot.png": PNG,
            "Übungen/ .spaced/y.png": PNG,
        },
    )
    wait_for(lambda: done(app, drop))
    assert [r["name"] for r in sheets(app)] == ["good"]
    bad = failed_dir(app, "A1")
    assert sorted(reasons(bad)) == [
        "Übungen/ .spaced: not a sheet file",
        "Übungen/.dot.png: not a sheet file",
        "Übungen/.hidden: not a sheet file",
        "Übungen/notes.txt: not a sheet file",
    ]
    assert (bad / "Übungen" / ".hidden" / "x.png").read_bytes() == PNG
    assert (bad / "Übungen" / "notes.txt").read_bytes() == b"hi"
    assert sorted(tree(app).values()) == ["A1", "A1/Übungen"]


def test_a_decomposed_level_name_matches_its_composed_folder(start: Any) -> None:
    app = start(update_scan=0.05)
    a1 = app.client.post("/api/folders", {"name": "A1"}).json
    composed = app.client.post("/api/folders", {"name": "\u00dcbungen", "parent": a1["id"]}).json
    drop = drop_tree(app, "A1", {"U\u0308bungen/a.png": PNG})  # Ü written decomposed
    wait_for(lambda: done(app, drop))
    assert len(folders(app)) == 2
    assert [r["folder"] for r in sheets(app)] == [composed["id"]]


def test_a_restart_of_a_nested_drop_keeps_relative_paths_and_imports_nothing_twice(
    start: Callable[..., App], tmp_path: Path
) -> None:
    data = tmp_path / "crashed"
    app = start(data)
    claimed = app.data / "inbox" / ".processing" / "A1"
    (claimed / "Übungen" / "Teil 1").mkdir(parents=True)
    (claimed / "Übungen" / "left.png").write_bytes(PNG)
    (claimed / "Übungen" / "Teil 1" / "deep.png").write_bytes(PNG)
    (claimed / "Hören").mkdir()  # emptied before the crash
    again = start(data, update_scan=0.05)
    assert not claimed.exists()
    bad = failed_dir(again, "A1")
    assert sorted(reasons(bad)) == [
        "Übungen/Teil 1/deep.png: interrupted by a restart",
        "Übungen/left.png: interrupted by a restart",
    ]
    assert (bad / "Übungen" / "Teil 1" / "deep.png").read_bytes() == PNG
    assert not (bad / "Hören").exists()
    wait_for(lambda: done(again))
    assert sheets(again) == []
