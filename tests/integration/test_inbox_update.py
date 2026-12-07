"""Seam 5: update a sheet in place from the inbox (agent ADR 0031)."""

import json
import os
import time
from pathlib import Path
from typing import Any

from tests.conftest import FIXTURES, App, make_png, png_size

TWO_PAGE = (FIXTURES / "two-page.pdf").read_bytes()
PHOTO = (FIXTURES / "photo.jpg").read_bytes()


def drop_update(
    app: App,
    sheet_id: str,
    ops: list[dict[str, Any]] | str,
    files: dict[str, bytes] | None = None,
    *,
    tag: str = "a",
    age: float = 10.0,
) -> Path:
    """Write an update folder as a dot-folder, rename it into place, age it past the 2 s rule."""
    name = f"update-{sheet_id}-{tag}"
    hidden = app.data / "inbox" / f".{name}"
    hidden.mkdir()
    raw = ops if isinstance(ops, str) else json.dumps({"ops": ops})
    (hidden / "update.json").write_text(raw, "utf-8")
    for fname, content in (files or {}).items():
        (hidden / fname).write_bytes(content)
    final = app.data / "inbox" / name
    hidden.rename(final)
    stamp = time.time() - age
    os.utime(final, (stamp, stamp))
    return final


def wait_for(check: Any, seconds: float = 8.0) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def sheet_of(app: App, sheet_id: str) -> dict[str, Any]:
    reply = app.client.get(f"/api/sheets/{sheet_id}")
    assert reply.status == 200
    sheet: dict[str, Any] = reply.json
    return sheet


def page_ids(app: App, sheet_id: str) -> list[str]:
    return [p["id"] for p in sheet_of(app, sheet_id)["pages"]]


def background(app: App, sheet_id: str, page: dict[str, Any]) -> bytes:
    reply = app.client.get(f"/files/{sheet_id}/{page['background']}")
    assert reply.status == 200
    return reply.body


def three_pages(app: App) -> dict[str, Any]:
    sheet = app.new_sheet("Lektion")
    for _ in range(2):
        app.client.post(f"/api/sheets/{sheet['id']}/pages")
    return sheet_of(app, sheet["id"])


def test_the_timer_applies_a_drop_with_no_list_load(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    drop_update(
        app,
        sheet["id"],
        [{"op": "add", "after": ids[0], "file": "new.png"}],
        {"new.png": make_png(300, 400)},
    )
    after = wait_for(lambda: len(page_ids(app, sheet["id"])) == 4 and page_ids(app, sheet["id"]))
    assert [after[0], after[2], after[3]] == [ids[0], ids[1], ids[2]]
    page = sheet_of(app, sheet["id"])["pages"][1]
    assert png_size(background(app, sheet["id"], page)) == (300, 400)


def trash_names(app: App) -> list[str]:
    return sorted(p.name for p in (app.data / "trash").iterdir())


def failed_folders(app: App) -> list[Path]:
    return sorted(p for p in (app.data / "inbox" / "failed").iterdir() if p.is_dir())


def test_add_at_the_end_and_after_a_page_with_jpeg_png_and_pdf_sources(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    drop_update(
        app,
        sheet["id"],
        [
            {"op": "add", "file": "a.jpg"},
            {"op": "add", "after": ids[1], "file": "two.pdf", "pdfPage": 2},
            {"op": "add", "after": ids[1], "file": "two.pdf"},
        ],
        {"a.jpg": PHOTO, "two.pdf": TWO_PAGE},
    )
    wait_for(lambda: len(page_ids(app, sheet["id"])) == 6)
    pages = sheet_of(app, sheet["id"])["pages"]
    assert [p["id"] for p in pages[:2]] == ids[:2]
    assert pages[2]["id"] != ids[2]
    assert pages[5]["background"].endswith(".jpg")
    assert [png_size(background(app, sheet["id"], p)) for p in pages[2:4]] == [
        (1240, 1754),
        (1754, 1240),
    ]
    assert pages[4]["id"] == ids[2]


def test_replace_gives_a_new_id_and_sends_ink_marks_and_background_to_the_trash(
    start: Any,
) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    folder = app.data / "sheets" / sheet["id"]
    (folder / f"{ids[1]}.ink.json").write_text('{"strokes": [], "erased": [], "ops": [], "rev": 0}')
    (folder / "marks.json").write_text(
        json.dumps(
            {"pages": {ids[1]: [{"kind": "label", "x": 5, "y": 50, "text": "x", "size": 32}]}}
        )
    )
    drop_update(
        app,
        sheet["id"],
        [{"op": "replace", "page": ids[1], "file": "n.png"}],
        {"n.png": make_png(10, 20)},
    )
    wait_for(lambda: ids[1] not in page_ids(app, sheet["id"]))
    after = page_ids(app, sheet["id"])
    assert len(after) == 3
    assert after[0] == ids[0]
    assert after[2] == ids[2]
    assert not (folder / f"{ids[1]}.ink.json").exists()
    (page_dir,) = [p for p in (app.data / "trash").iterdir() if p.name.endswith(ids[1])]
    assert (page_dir / f"{ids[1]}.ink.json").exists()
    assert json.loads((page_dir / "page.json").read_text())["marks"][0]["text"] == "x"
    assert png_size(background(app, sheet["id"], sheet_of(app, sheet["id"])["pages"][1])) == (
        10,
        20,
    )


def test_replace_on_a_one_page_sheet_works_and_delete_of_the_last_page_is_refused(
    start: Any,
) -> None:
    app = start(update_scan=0.05)
    sheet = app.new_sheet()
    only = sheet["pages"][0]["id"]
    drop_update(app, sheet["id"], [{"op": "delete", "page": only}], tag="a")
    wait_for(lambda: failed_folders(app))
    assert page_ids(app, sheet["id"]) == [only]
    (bad,) = failed_folders(app)
    assert "at least one page" in (bad / "reason.txt").read_text()
    drop_update(
        app,
        sheet["id"],
        [{"op": "replace", "page": only, "file": "n.png"}],
        {"n.png": make_png(5, 5)},
        tag="b",
    )
    wait_for(lambda: page_ids(app, sheet["id"]) != [only])
    assert len(page_ids(app, sheet["id"])) == 1


def test_delete_and_mixed_ops_apply_in_order_and_the_drop_goes_to_the_trash(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    drop_update(
        app,
        sheet["id"],
        [
            {"op": "delete", "page": ids[0]},
            {"op": "add", "after": ids[1], "file": "n.png"},
            {"op": "delete", "page": ids[2]},
        ],
        {"n.png": make_png(7, 9)},
        tag="mix",
    )
    wait_for(
        lambda: ids[0] not in page_ids(app, sheet["id"]) and len(page_ids(app, sheet["id"])) == 2
    )
    after = page_ids(app, sheet["id"])
    assert after[0] == ids[1]
    kept = [n for n in trash_names(app) if n.endswith(f"{sheet['id']}-update-mix")]
    assert len(kept) == 1
    assert (app.data / "trash" / kept[0] / "update.json").exists()
    assert not (app.data / "inbox" / f"update-{sheet['id']}-mix").exists()
    assert list((app.data / "inbox" / ".processing").iterdir()) == []


def test_two_drops_for_one_sheet_apply_in_name_order(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    drop_update(
        app, sheet["id"], [{"op": "add", "file": "a.png"}], {"a.png": make_png(11, 11)}, tag="b"
    )
    drop_update(
        app, sheet["id"], [{"op": "add", "file": "a.png"}], {"a.png": make_png(22, 22)}, tag="a"
    )
    wait_for(lambda: len(page_ids(app, sheet["id"])) == 3)
    pages = sheet_of(app, sheet["id"])["pages"]
    assert pages[0]["id"] == first
    assert [png_size(background(app, sheet["id"], p)) for p in pages[1:]] == [(22, 22), (11, 11)]


def test_a_later_drop_naming_a_replaced_page_fails_whole(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    png = {"n.png": make_png(5, 5)}
    drop_update(
        app, sheet["id"], [{"op": "replace", "page": ids[0], "file": "n.png"}], png, tag="a"
    )
    wait_for(lambda: ids[0] not in page_ids(app, sheet["id"]))
    before = page_ids(app, sheet["id"])
    drop_update(
        app,
        sheet["id"],
        [{"op": "delete", "page": ids[2]}, {"op": "delete", "page": ids[0]}],
        tag="b",
    )
    wait_for(lambda: failed_folders(app))
    assert page_ids(app, sheet["id"]) == before


def test_a_write_for_a_replaced_page_ends_in_late_ops(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    drop_update(
        app,
        sheet["id"],
        [{"op": "replace", "page": ids[1], "file": "n.png"}],
        {"n.png": make_png(5, 5)},
    )
    wait_for(lambda: ids[1] not in page_ids(app, sheet["id"]))
    stroke = {
        "id": "0123456789ab",
        "color": "black",
        "width": 3,
        "points": [[1, 1, 0.5], [2, 2, 0.5]],
    }
    op = {"type": "add", "op": "abcdefabcdef", "page": ids[1], "stroke": stroke}
    assert app.live is not None
    app.live.spaces.store(app.data.name).apply_op(sheet["id"], op, lambda _m: None)
    (page_dir,) = [p for p in (app.data / "trash").iterdir() if p.name.endswith(ids[1])]
    late = json.loads((page_dir / "late-ops.json").read_text())
    assert late[0]["stroke"]["id"] == "0123456789ab"


def test_the_saved_position_follows_a_replaced_page_and_goes_null_for_a_deleted_one(
    start: Any,
) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    assert (
        app.client.put(f"/api/sheets/{sheet['id']}/position", {"page": ids[1], "y": 0.4}).status
        == 200
    )
    drop_update(
        app,
        sheet["id"],
        [{"op": "replace", "page": ids[1], "file": "n.png"}],
        {"n.png": make_png(5, 5)},
    )
    wait_for(lambda: ids[1] not in page_ids(app, sheet["id"]))
    new = page_ids(app, sheet["id"])[1]
    assert sheet_of(app, sheet["id"])["position"] == {"page": new, "y": 0.4}
    drop_update(app, sheet["id"], [{"op": "delete", "page": new}], tag="b")
    wait_for(lambda: new not in page_ids(app, sheet["id"]))
    assert sheet_of(app, sheet["id"])["position"] is None


def test_sheet_name_folder_instructions_and_untouched_pages_are_kept(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    ids = page_ids(app, sheet["id"])
    folder = app.client.post("/api/folders", {"name": "F"}).json
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    (app.data / "sheets" / sheet["id"] / "instructions.md").write_text("hi")
    ink = app.data / "sheets" / sheet["id"] / f"{ids[0]}.ink.json"
    ink.write_text('{"strokes": [], "erased": [], "ops": [], "rev": 0}')
    drop_update(app, sheet["id"], [{"op": "add", "file": "n.png"}], {"n.png": make_png(5, 5)})
    wait_for(lambda: len(page_ids(app, sheet["id"])) == 4)
    now = sheet_of(app, sheet["id"])
    assert (now["id"], now["name"], now["folder"]) == (sheet["id"], "Lektion", folder["id"])
    assert (app.data / "sheets" / sheet["id"] / "instructions.md").read_text() == "hi"
    assert ink.exists()
    assert now["updated"] > sheet["updated"]


def test_a_dot_folder_and_a_fresh_folder_are_skipped(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = app.new_sheet()
    hidden = app.data / "inbox" / f".update-{sheet['id']}-x"
    hidden.mkdir()
    (hidden / "update.json").write_text('{"ops": [{"op": "add"}]}')
    drop_update(
        app,
        sheet["id"],
        [{"op": "add", "file": "n.png"}],
        {"n.png": make_png(5, 5)},
        tag="fresh",
        age=0,
    )
    time.sleep(0.6)
    assert len(page_ids(app, sheet["id"])) == 1
    assert hidden.exists()
    assert failed_folders(app) == []


def test_a_processing_leftover_at_start_goes_to_failed(start: Any, tmp_path: Path) -> None:
    data = tmp_path / "d2"
    leftover = data / "inbox" / ".processing" / "update-0123456789ab-x"
    leftover.mkdir(parents=True)
    (leftover / "update.json").write_text("{}")
    app = start(data)
    (bad,) = failed_folders(app)
    assert bad.name == "update-0123456789ab-x"
    assert "restart" in (bad / "reason.txt").read_text()
    assert not leftover.exists()


REFUSALS: list[tuple[str, Any, dict[str, bytes]]] = [
    ("unknown page", [{"op": "delete", "page": "0123456789ab"}], {}),
    ("missing file", [{"op": "add", "file": "nope.png"}], {}),
    ("path in name", [{"op": "add", "file": "../x.png"}], {"x.png": make_png(5, 5)}),
    ("subfolder name", [{"op": "add", "file": "d/x.png"}], {}),
    ("pdfPage past the end", [{"op": "add", "file": "t.pdf", "pdfPage": 3}], {"t.pdf": TWO_PAGE}),
    ("pdfPage zero", [{"op": "add", "file": "t.pdf", "pdfPage": 0}], {"t.pdf": TWO_PAGE}),
    (
        "pdfPage on an image",
        [{"op": "add", "file": "x.png", "pdfPage": 1}],
        {"x.png": make_png(5, 5)},
    ),
    ("bad extension", [{"op": "add", "file": "x.gif"}], {"x.gif": b"GIF89a"}),
    ("not an image", [{"op": "add", "file": "x.png"}], {"x.png": b"nope"}),
    ("51 ops", [{"op": "add", "file": "x.png"}] * 51, {"x.png": make_png(5, 5)}),
    ("no ops", [], {}),
    ("bad json", "{nope", {}),
    ("bad after", [{"op": "add", "after": "zz", "file": "x.png"}], {"x.png": make_png(5, 5)}),
    ("unknown op", [{"op": "move"}], {}),
]


def test_every_refusal_changes_nothing_and_lands_in_failed_with_a_reason(start: Any) -> None:
    app = start(update_scan=0.05)
    sheet = three_pages(app)
    before = sheet_of(app, sheet["id"])
    for n, (why, ops, files) in enumerate(REFUSALS):
        drop_update(app, sheet["id"], ops, files, tag=f"r{n}")
        wait_for(lambda n=n: len(failed_folders(app)) == n + 1)
        assert (failed_folders(app)[-1] / "reason.txt").read_text().strip(), why
    # a valid first op followed by an invalid one: nothing is applied
    drop_update(
        app,
        sheet["id"],
        [{"op": "add", "file": "x.png"}, {"op": "delete", "page": "0123456789ab"}],
        {"x.png": make_png(5, 5)},
        tag="zz",
    )
    wait_for(lambda: len(failed_folders(app)) == len(REFUSALS) + 1)
    assert sheet_of(app, sheet["id"]) == before


def test_an_update_for_an_unknown_sheet_and_a_symlink_are_refused(
    start: Any, tmp_path: Path
) -> None:
    app = start(update_scan=0.05)
    drop_update(app, "0123456789ab", [{"op": "add", "file": "x.png"}], {"x.png": make_png(5, 5)})
    wait_for(lambda: len(failed_folders(app)) == 1)
    sheet = app.new_sheet()
    outside = tmp_path / "secret.png"
    outside.write_bytes(make_png(5, 5))
    drop = drop_update(app, sheet["id"], [{"op": "add", "file": "x.png"}], {"x.png": b""}, tag="s")
    (drop / "x.png").unlink()
    (drop / "x.png").symlink_to(outside)
    wait_for(lambda: len(failed_folders(app)) == 2)
    assert len(page_ids(app, sheet["id"])) == 1
