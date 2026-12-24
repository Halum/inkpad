"""Every kind of placed item through the owner's reply, the public view, a copy, file serving and
page deletion: one row per kind, so a kind nobody thought through fails here."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from inkpad.placed import KINDS, OwnerItems
from tests.conftest import App, Client
from tests.integration.test_public import _add, _login, _space

ITEM = "a" * 12
PHOTO = "e" * 12
SPOT = {"x": 50, "y": 60, "label": "Teil 1"}
STAMP = "2026-12-01T10:00:00.000Z"
CLIP = b"ID3" + b"\0" * 50


@dataclass(frozen=True)
class Row:
    """What a kind promises. No field has a default: a kind without files says so."""

    item: dict[str, Any]  # as the sheet maker writes it, without id and page
    maker: dict[str, bytes]  # the maker's files, at most one clip: shared and copied
    writer: dict[str, bytes]  # the writer's own files: the owner's only
    records: dict[str, Any]  # list files the server keeps about the writer's files
    owner: dict[str, Any]  # the owner's entry, without id and page
    public: dict[str, Any]  # another member's entry on a public sheet
    page_json: dict[str, Any]  # what page.json in the trash gains


PHOTO_RECORD = {"camera": ITEM, "id": PHOTO, "uploaded": STAMP, "w": 30, "h": 20}
PHOTO_FILE = f"photo-{ITEM}-{PHOTO}.jpg"
TRANSCRIPT = {"state": "done", "lang": "de", "recorded": STAMP, "text": "geheim"}
BOX = [100, 200, 80, 30]

ROWS = {
    "audio": Row(
        item=SPOT,
        maker={f"audio-{ITEM}.mp3": CLIP},
        writer={},
        records={},
        owner=SPOT | {"file": f"audio-{ITEM}.mp3"},
        public=SPOT | {"file": f"audio-{ITEM}.mp3"},
        page_json={},
    ),
    "recorders": Row(
        item=SPOT | {"lang": "en"},
        maker={},
        writer={
            f"recording-{ITEM}.webm": b"\x1a\x45\xdf\xa3" + b"\0" * 50,
            f"transcript-{ITEM}.json": json.dumps(TRANSCRIPT).encode(),
        },
        records={},
        owner=SPOT
        | {"lang": "en", "state": "done"}
        | {
            "recording": {
                "file": f"recording-{ITEM}.webm",
                "lang": "de",
                "recorded": STAMP,
                "text": "geheim",
            }
        },
        public=SPOT | {"lang": "en"},
        page_json={},
    ),
    "cameras": Row(
        item=SPOT,
        maker={},
        writer={PHOTO_FILE: b"\xff\xd8\xff" + b"\0" * 50},
        records={"photos.json": {"items": [PHOTO_RECORD]}},
        owner=SPOT
        | {"photos": [{"id": PHOTO, "file": PHOTO_FILE, "uploaded": STAMP, "w": 30, "h": 20}]},
        public=SPOT,
        page_json={"photos": [PHOTO_RECORD]},
    ),
    "hints": Row(
        item={"boxes": [BOX], "text": "der Tisch"},
        maker={},
        writer={},
        records={},
        owner={"boxes": [BOX], "text": "der Tisch"},
        public={"boxes": [BOX], "text": "der Tisch"},
        page_json={},
    ),
    "sounds": Row(
        item={"box": BOX, "say": "der Tisch", "lang": "de", "side": "left"},
        maker={f"sound-{ITEM}.m4a": CLIP},
        writer={},
        records={},
        owner={"box": BOX, "side": "left", "file": f"sound-{ITEM}.m4a"},  # never what it says
        public={"box": BOX, "side": "left", "file": f"sound-{ITEM}.m4a"},
        page_json={},
    ),
}


@pytest.fixture
def two(start: Callable[..., App], capsys: pytest.CaptureFixture[str]) -> tuple[App, Client]:
    """The admin's app and a member, Ann."""
    app = start()
    return app, _login(app, _add(app, capsys, "Ann"))


def _place(app: App, kind: str, items: list[Any]) -> tuple[str, str, Path]:
    """A public sheet of two pages with the items on its first page: its id, that page's id and
    its folder. An item without a page gets the first one."""
    sheet = app.new_sheet("Set")
    sheet_id, page = sheet["id"], sheet["pages"][0]["id"]
    assert app.client.post(f"/api/sheets/{sheet_id}/pages", {}).status == 200
    folder = app.data / "sheets" / sheet_id
    rows = [{"id": ITEM, "page": page} | i if isinstance(i, dict) else i for i in items]
    (folder / f"{kind}.json").write_text(json.dumps({"items": rows}))
    assert app.client.put(f"/api/sheets/{sheet_id}/public", {"public": True}).status == 200
    return sheet_id, page, folder


def test_no_kind_is_left_out() -> None:
    """A new kind needs a row above, and its key in the type of the owner's reply."""
    assert set(ROWS) == set(KINDS)
    assert set(OwnerItems.__annotations__) == set(KINDS)


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_answers_for_owner_member_copy_files_and_page_delete(
    two: tuple[App, Client], kind: str
) -> None:
    app, ann = two
    row = ROWS[kind]
    sheet_id, page, folder = _place(app, kind, [row.item])
    planted = row.maker | row.writer
    for name, data in planted.items():
        (folder / name).write_bytes(data)
    for name, records in row.records.items():
        (folder / name).write_text(json.dumps(records))

    at = {"id": ITEM, "page": page}
    assert app.client.get(f"/api/sheets/{sheet_id}").json[kind] == [at | row.owner]
    seen = ann.get(f"/api/sheets/{sheet_id}")
    assert seen.json[kind] == [at | row.public]

    for name, data in planted.items():
        if not name.endswith(".json"):  # a transcript has no route, not even for its owner
            assert app.client.get(f"/files/{sheet_id}/{name}").body == data, name
        mine = ann.get(f"/files/{sheet_id}/{name}")
        assert mine.status == (200 if name in row.maker else 404), name
        if name in row.writer:
            assert name not in seen.body.decode()

    reply = ann.post(f"/api/sheets/{sheet_id}/copy", {})
    assert reply.status == 201, reply.body
    copy = reply.json
    copied = _space(app, "Ann") / "sheets" / copy["id"]
    assert {p.name for p in copied.iterdir()} == {"sheet.json", f"{kind}.json", *row.maker}
    listed = json.loads((copied / f"{kind}.json").read_text())
    assert listed == {"items": [{"id": ITEM, "page": copy["pages"][0]["id"]} | row.item]}

    assert app.client.delete(f"/api/sheets/{sheet_id}/pages/{page}").status == 200
    (trashed,) = (app.data / "trash").glob(f"*-{sheet_id}-{page}")
    left = {p.name for p in folder.iterdir()}
    assert not left & set(planted), "a file of the item stayed in the sheet folder"
    for name, data in planted.items():
        assert (trashed / name).read_bytes() == data
    for name in row.records:
        assert json.loads((folder / name).read_text()) == {"items": []}
    page_json = json.loads((trashed / "page.json").read_text())
    known = {"sheetId", "index", "page", "marks"}
    assert {k: v for k, v in page_json.items() if k not in known} == row.page_json


@pytest.mark.parametrize("kind", KINDS)
def test_a_bad_item_is_dropped_alone(app: App, kind: str) -> None:
    row = ROWS[kind]
    bad = [row.item | {"id": "b" * 12, "page": "f" * 12}, "no item", {"id": "c" * 12}]
    sheet_id, page, folder = _place(app, kind, [bad[0], row.item, *bad[1:]])
    for name, data in (row.maker | row.writer).items():
        (folder / name).write_bytes(data)
    for name, records in row.records.items():
        (folder / name).write_text(json.dumps(records))
    reply = app.client.get(f"/api/sheets/{sheet_id}").json
    assert reply[kind] == [{"id": ITEM, "page": page} | row.owner]


@pytest.mark.parametrize(
    ("kind", "prefix", "left"), [("audio", "audio", {"m4a"}), ("sounds", "sound", set())]
)
def test_the_twin_of_a_clip(
    two: tuple[App, Client], kind: str, prefix: str, left: set[str]
) -> None:
    """An item with an .mp3 and an .m4a plays the .mp3, and only that one is copied; both are
    served by name. Deleting the page leaves the .m4a of an audio item behind, not a sound's."""
    app, ann = two
    sheet_id, page, folder = _place(app, kind, [ROWS[kind].item])
    names = {ext: f"{prefix}-{ITEM}.{ext}" for ext in ("mp3", "m4a")}
    for name in names.values():
        (folder / name).write_bytes(CLIP)
    assert ann.get(f"/api/sheets/{sheet_id}").json[kind][0]["file"] == names["mp3"]
    for name in names.values():
        assert ann.get(f"/files/{sheet_id}/{name}").status == 200
    copy = ann.post(f"/api/sheets/{sheet_id}/copy", {}).json
    copied = _space(app, "Ann") / "sheets" / copy["id"]
    assert [p.name for p in copied.glob(f"{prefix}-*")] == [names["mp3"]]
    assert app.client.delete(f"/api/sheets/{sheet_id}/pages/{page}").status == 200
    assert {ext for ext, name in names.items() if (folder / name).exists()} == left


def test_deleting_a_page_with_an_empty_camera_writes_no_photos_json(app: App) -> None:
    sheet_id, page, folder = _place(app, "cameras", [SPOT])
    assert app.client.delete(f"/api/sheets/{sheet_id}/pages/{page}").status == 200
    assert not (folder / "photos.json").exists()


@pytest.mark.parametrize("kind", ["audio", "sounds"])
def test_a_clip_is_served_to_its_owner_while_sheet_json_is_damaged(app: App, kind: str) -> None:
    sheet_id, _, folder = _place(app, kind, [ROWS[kind].item])
    ((name, data),) = ROWS[kind].maker.items()
    (folder / name).write_bytes(data)
    (folder / "sheet.json").write_text("{damaged")
    assert app.client.get(f"/files/{sheet_id}/{name}").body == data
