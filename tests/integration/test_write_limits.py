"""Members 6: per-member caps on writes, so no member but the admin can fill the server's disk
(issue #97): sheets, folders, pages per sheet and the space's size, over HTTP and the socket."""

import json
import os
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from inkpad.members import limits_from_env
from inkpad.store import Limits
from tests.conftest import App, Client
from tests.integration.test_spaces import (
    FAKE,
    STROKE,
    _add,
    _connect,
    _login,
    _sheet,
    _space,
    _until,
)

MB = 1024 * 1024
SMALL = Limits(space_mb=1, sheets=2, folders=1, pages=3)


@pytest.fixture
def capped(start: Callable[..., App], capsys: pytest.CaptureFixture[str]) -> tuple[App, Client]:
    """The admin plus Ann, under small caps: 1 MB, 2 sheets, 1 folder, 3 pages a sheet."""
    app = start(agent_command=FAKE, limits=SMALL)
    return app, _login(app, _add(app, capsys, "Ann"))


def _refused(reply: Any, words: str) -> None:
    assert reply.status == 413, reply.body
    assert words in reply.json["error"], reply.json


def _public_sheet(app: App, name: str, audio_bytes: int = 0) -> dict[str, Any]:
    sheet = app.new_sheet(name)
    if audio_bytes:
        folder = app.data / "sheets" / sheet["id"]
        (folder / "audio-aaaaaaaaaaaa.mp3").write_bytes(b"ID3" + b"\0" * audio_bytes)
        page = sheet["pages"][0]["id"]
        item = {"id": "a" * 12, "page": page, "x": 50, "y": 60, "label": "Hör zu"}
        (folder / "audio.json").write_text(json.dumps({"items": [item]}))
    assert app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True}).status == 200
    return sheet


def _fill_trash(app: App, size: int = MB + 1) -> None:
    """Ann's space over its 1 MB: deleted things stay in her trash and count."""
    trash = _space(app, "Ann") / "trash"
    trash.mkdir(exist_ok=True)
    (trash / "big.bin").write_bytes(b"\0" * size)


def test_a_member_past_the_sheet_cap_is_refused_and_deleting_a_sheet_makes_room(
    capped: tuple[App, Client],
) -> None:
    app, ann = capped
    first, _ = _sheet(ann, "One"), _sheet(ann, "Two")
    _refused(ann.post("/api/sheets", {"name": "Three"}), "2 sheets")
    shared = _public_sheet(app, "Shared")
    _refused(ann.post(f"/api/sheets/{shared['id']}/copy", {}), "2 sheets")
    assert len(ann.get("/api/sheets").json["sheets"]) == 2
    assert ann.delete(f"/api/sheets/{first['id']}").status == 200
    assert ann.post(f"/api/sheets/{shared['id']}/copy", {}).status == 201
    for n in range(3):  # the admin has no caps
        app.new_sheet(f"Admin {n}")


def test_a_member_past_the_folder_cap_is_refused(capped: tuple[App, Client]) -> None:
    app, ann = capped
    assert ann.post("/api/folders", {"name": "One"}).status == 201
    _refused(ann.post("/api/folders", {"name": "Two"}), "1 folders")
    shared = app.client.post("/api/folders", {"name": "Set"}).json
    app.client.put(f"/api/folders/{shared['id']}/public", {"public": True})
    _refused(ann.post(f"/api/folders/{shared['id']}/copy", {}), "1 folders")
    assert [f["name"] for f in ann.get("/api/folders").json["folders"]] == ["One"]
    for name in ("A", "B"):
        assert app.client.post("/api/folders", {"name": name}).status == 201


def test_a_folder_copy_that_would_pass_the_sheet_cap_copies_nothing(
    capped: tuple[App, Client],
) -> None:
    app, ann = capped
    shared = app.client.post("/api/folders", {"name": "Set"}).json
    for name in ("A", "B", "C"):
        sheet = app.new_sheet(name)
        app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": shared["id"]})
    app.client.put(f"/api/folders/{shared['id']}/public", {"public": True})
    _refused(ann.post(f"/api/folders/{shared['id']}/copy", {}), "2 sheets")
    assert ann.get("/api/sheets").json["sheets"] == []
    assert ann.get("/api/folders").json["folders"] == []


def test_a_sheet_past_the_page_cap_is_refused(capped: tuple[App, Client]) -> None:
    app, ann = capped
    sheet = _sheet(ann)
    for _ in range(2):
        assert ann.post(f"/api/sheets/{sheet['id']}/pages", {}).status == 200
    _refused(ann.post(f"/api/sheets/{sheet['id']}/pages", {}), "3 pages")
    assert len(ann.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 3
    mine = app.new_sheet("Admin's")
    for _ in range(4):
        assert app.client.post(f"/api/sheets/{mine['id']}/pages", {}).status == 200


def test_a_copy_that_would_pass_the_space_size_is_refused_and_leaves_nothing(
    capped: tuple[App, Client],
) -> None:
    app, ann = capped
    shared = _public_sheet(app, "Listening", audio_bytes=MB + 1)
    _refused(ann.post(f"/api/sheets/{shared['id']}/copy", {}), "1 MB")
    sheets = _space(app, "Ann") / "sheets"
    assert sorted(p.name for p in sheets.iterdir()) == []  # no copy, no half-built folder
    small = _public_sheet(app, "Short", audio_bytes=1000)
    assert ann.post(f"/api/sheets/{small['id']}/copy", {}).status == 201


def test_a_full_space_refuses_new_sheets_folders_pages_asks_and_ink(
    capped: tuple[App, Client],
) -> None:
    app, ann = capped
    sheet = _sheet(ann)
    _fill_trash(app)
    _refused(ann.post("/api/sheets", {"name": "More"}), "full")
    _refused(ann.post("/api/folders", {"name": "More"}), "full")
    _refused(ann.post(f"/api/sheets/{sheet['id']}/pages", {}), "full")
    _refused(ann.post(f"/api/sheets/{sheet['id']}/ask", {"kind": "check"}), "full")
    page = sheet["pages"][0]["id"]
    with _connect(app, ann, sheet["id"]) as ws:
        _until(ws, "count")
        ws.send(json.dumps({"type": "add", "op": "1" * 12, "page": page, "stroke": STROKE}))
        error = _until(ws, "error")
        # the device keeps the op and sends it again later: the ink is not lost
        assert error["op"] == "1" * 12
        assert error["retry"] is True
        assert "full" in error["error"]
    assert ann.get(f"/api/sheets/{sheet['id']}/pages/{page}/ink").json["strokes"] == []
    # the admin is not capped: his own space takes ink and new sheets as before
    mine = app.new_sheet("Admin's")
    assert app.client.post(f"/api/sheets/{mine['id']}/pages", {}).status == 200


@pytest.fixture
def read_only_sheets(capped: tuple[App, Client]) -> Iterator[Path]:
    sheets = _space(capped[0], "Ann") / "sheets"
    sheets.chmod(stat.S_IRUSR | stat.S_IXUSR)
    yield sheets
    sheets.chmod(stat.S_IRWXU)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_a_write_error_in_the_members_space_is_a_server_error_not_a_missing_sheet(
    capped: tuple[App, Client], read_only_sheets: Path
) -> None:
    app, ann = capped
    shared = _public_sheet(app, "Shared")
    folder = app.client.post("/api/folders", {"name": "Set"}).json
    app.client.put(f"/api/sheets/{shared['id']}/folder", {"folder": folder["id"]})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    assert ann.post(f"/api/sheets/{shared['id']}/copy", {}).status == 500
    assert ann.post(f"/api/folders/{folder['id']}/copy", {}).status == 500  # never a quiet 201


def test_the_members_page_shows_each_space_and_its_cap(capped: tuple[App, Client]) -> None:
    app, ann = capped
    _public_sheet(app, "Listening", audio_bytes=5000)
    shared = app.client.get("/api/sheets").json["sheets"][0]
    assert ann.post(f"/api/sheets/{shared['id']}/copy", {}).status == 201
    rows = {m["name"]: m for m in app.client.get("/api/members").json["members"]}
    assert rows["Ann"]["spaceLimit"] == MB
    assert 5000 < rows["Ann"]["space"] < 20000
    assert rows["Admin"]["spaceLimit"] is None
    assert rows["Admin"]["space"] > 5000


def test_the_caps_are_settings_with_defaults() -> None:
    assert limits_from_env({}) == Limits(space_mb=500, sheets=300, folders=100, pages=100)
    env = {
        "INKPAD_MEMBER_SPACE_MB": "50",
        "INKPAD_MEMBER_SHEETS": "20",
        "INKPAD_MEMBER_FOLDERS": "5",
        "INKPAD_MEMBER_PAGES": "10",
    }
    assert limits_from_env(env) == Limits(space_mb=50, sheets=20, folders=5, pages=10)
