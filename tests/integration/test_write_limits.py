"""Members 6: a per-member cap on writes, so no member but the admin can fill the server's disk
(issue #97): the space's size, over HTTP and the socket."""

import json
import os
import stat
import subprocess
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
    _wait,
)

MB = 1024 * 1024
SMALL = Limits(space_mb=1)


@pytest.fixture
def capped(start: Callable[..., App], capsys: pytest.CaptureFixture[str]) -> tuple[App, Client]:
    """The admin plus Ann, under a small size cap: 1 MB."""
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


OLD_COUNT_SETTINGS = ("INKPAD_MEMBER_SHEETS", "INKPAD_MEMBER_FOLDERS", "INKPAD_MEMBER_PAGES")


def test_a_member_has_no_sheet_folder_or_page_count_caps(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    env = dict.fromkeys(OLD_COUNT_SETTINGS, "1")  # a server's old settings, now ignored
    app = start(limits=limits_from_env(env))
    ann = _login(app, _add(app, capsys, "Ann"))
    sheet, _ = _sheet(ann, "One"), _sheet(ann, "Two")
    for name in ("One", "Two"):
        assert ann.post("/api/folders", {"name": name}).status == 201
    for _ in range(2):
        assert ann.post(f"/api/sheets/{sheet['id']}/pages", {}).status == 200
    shared = app.client.post("/api/folders", {"name": "Set"}).json
    for name in ("A", "B"):
        inside = app.new_sheet(name)
        app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": shared["id"]})
    app.client.put(f"/api/folders/{shared['id']}/public", {"public": True})
    assert ann.post(f"/api/folders/{shared['id']}/copy", {}).status == 201
    assert len(ann.get("/api/sheets").json["sheets"]) == 4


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
    assert rows["Ann"]["space"] > 5000  # the copied audio counts
    # the disk her space takes, as du sees it on this filesystem, whatever its block size
    assert abs(rows["Ann"]["space"] - _disk(_space(app, "Ann"))) <= 64 * 1024
    assert rows["Admin"]["spaceLimit"] is None
    assert rows["Admin"]["space"] > 5000


def test_the_size_cap_is_a_setting_and_the_old_count_settings_are_ignored() -> None:
    assert limits_from_env({}) == Limits(space_mb=500)
    env = {"INKPAD_MEMBER_SPACE_MB": "50", **dict.fromkeys(OLD_COUNT_SETTINGS, "none")}
    assert limits_from_env(env) == Limits(space_mb=50)


def _disk(path: Path) -> int:
    """What a folder takes on disk, by du (blocks, folders included), in bytes."""
    out = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, check=True)
    return int(out.stdout.split()[0]) * 1024


def test_new_and_deleted_sheets_cannot_fill_the_disk_through_the_trash(
    capped: tuple[App, Client],
) -> None:
    app, ann = capped
    for _ in range(400):  # each round leaves a small sheet folder in the trash
        made = ann.post("/api/sheets", {"name": "Again"})
        if made.status == 413:
            break
        assert ann.delete(f"/api/sheets/{made.json['id']}").status == 200
    _refused(made, "full")
    assert _disk(_space(app, "Ann")) <= MB + 64 * 1024


def test_an_ink_flood_stops_near_the_size_cap(capped: tuple[App, Client]) -> None:
    app, ann = capped
    _fill_trash(app, MB - 300_000)  # before the sheet, so the space's last measure holds it
    sheet = _sheet(ann)
    page = sheet["pages"][0]["id"]
    points = [[100 + i % 1000, 100 + i // 4, 0.5] for i in range(4000)]
    refused = 0
    with _connect(app, ann, sheet["id"]) as ws:
        _until(ws, "count")
        for n in range(40):
            stroke = {"id": f"{n:012x}", "color": "black", "width": 3, "points": points}
            ws.send(
                json.dumps({"type": "add", "op": f"{n + 1:012x}", "page": page, "stroke": stroke})
            )
            reply = json.loads(ws.recv(timeout=5))
            while reply["type"] not in ("ack", "error"):
                reply = json.loads(ws.recv(timeout=5))
            refused += reply["type"] == "error"
    assert refused > 0
    assert _disk(_space(app, "Ann")) <= MB * 1.15


def _make(app: App, client: Client, sheet_id: str, tmp_path: Path, pages: int) -> Path:
    """Ask a make run whose changes file adds pages; returns the sheet's requests folder."""
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps({"ops": [{"op": "add_page"}] * pages}))
    reply = client.post(
        f"/api/sheets/{sheet_id}/ask", {"kind": "make", "note": f"changes:{changes}"}
    )
    assert reply.status == 202, reply.body
    return _space(app, "Ann") / "sheets" / sheet_id / "requests"


def _result(requests: Path) -> dict[str, Any]:
    _wait(lambda: any(requests.glob("*.result.json")))
    result: dict[str, Any] = json.loads(next(requests.glob("*.result.json")).read_text())
    return result


def test_ask_claude_adds_pages_past_100_on_a_members_sheet(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    app = start(agent_command=FAKE)
    ann = _login(app, _add(app, capsys, "Ann"))
    sheet = _sheet(ann)
    for _ in range(99):
        assert ann.post(f"/api/sheets/{sheet['id']}/pages", {}).status == 200
    assert _result(_make(app, ann, sheet["id"], tmp_path, 2))["state"] == "done"
    assert len(ann.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 102


def test_ask_claude_changes_are_refused_when_the_space_fills_during_the_run(
    capped: tuple[App, Client], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, ann = capped
    sheet = _sheet(ann)
    gate = tmp_path / "gate"
    monkeypatch.setenv("INKPAD_FAKE_GATE", str(gate))
    requests = _make(app, ann, sheet["id"], tmp_path, 1)
    _fill_trash(app)
    gate.touch()
    result = _result(requests)
    assert result["state"] == "failed"
    assert "full" in result["reply"]
    assert len(ann.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 1


HINTED = {
    "kind": "text",
    "x": 100,
    "y": 200,
    "text": "Tisch",
    "size": 40,
    "hints": [{"on": "Tisch", "text": "table"}] * 40,
}


@pytest.mark.parametrize(
    ("ops", "reason"),
    [
        ([{"op": "burn"}], "changes.json: op 1: unknown op"),
        ([{"op": "draw_on", "page": "PAGE", "layout": [HINTED]}] * 2, "Your space is full"),
    ],
    ids=["the file is checked before the room", "the room before what the file plans"],
)
def test_a_changes_file_is_checked_then_the_room_then_what_it_plans(
    capped: tuple[App, Client],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ops: list[dict[str, Any]],
    reason: str,
) -> None:
    app, ann = capped
    sheet = _sheet(ann)
    gate = tmp_path / "gate"
    monkeypatch.setenv("INKPAD_FAKE_GATE", str(gate))
    requests = _make(app, ann, sheet["id"], tmp_path, 1)
    text = json.dumps({"ops": ops}).replace("PAGE", sheet["pages"][0]["id"])
    (tmp_path / "changes.json").write_text(text)
    _fill_trash(app)
    gate.touch()
    assert reason in _result(requests)["refused"]
