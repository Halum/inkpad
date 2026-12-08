"""Issue 102: a link, FIFO or socket left in a sheet folder is never followed, opened, served or
copied, and never blocks the server (agent ADR 0038)."""

import contextlib
import json
import os
import socket
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from websockets.sync.client import connect
from websockets.typing import Origin

from inkpad import members
from tests.conftest import App, Client, make_png
from tests.integration.test_agent import FAKE, _ask, _wait_not_working
from tests.integration.test_inbox_update import drop_update, page_ids, wait_for
from tests.integration.test_ops import new_id, stroke
from tests.integration.test_public import _add, _login

KINDS = ["link", "member", "fifo", "socket"]  # link: to a file outside; member: into Ann's space
PLANTED = "PLANTED-102"  # content of every planted target; never in a reply or a copy
AUDIO = "a" * 12
QUICK = 5.0  # seconds a reply may take; a blocked open would never answer


def plant(path: Path, kind: str, target: Path) -> None:
    """Leave a non-regular entry at path, the way a run or a stray process could."""
    if kind in ("link", "member"):
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path)
    else:  # a socket path must be short: bind it relative to its folder
        here = Path.cwd()
        os.chdir(path.parent)
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(path.name)
        finally:
            os.chdir(here)


def quick[T](call: Callable[[], T]) -> T:
    """Run call, failing the test when it does not answer within QUICK seconds."""
    pool = ThreadPoolExecutor(1)
    try:
        return pool.submit(call).result(timeout=QUICK)
    finally:
        pool.shutdown(wait=False)


@pytest.fixture
def scene(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> Iterator[dict[str, Any]]:
    """The admin's sheet with a background and an audio item, Ann's space, and outside files."""
    app = start(agent_command=FAKE)
    ann = _login(app, _add(app, capsys, "Ann"))
    app.drop("worksheet.png", make_png(600, 800))
    listed = app.client.get("/api/sheets").json["sheets"][0]
    sheet = app.client.get(f"/api/sheets/{listed['id']}").json
    page = sheet["pages"][0]["id"]
    folder = app.data / "sheets" / sheet["id"]
    (folder / f"audio-{AUDIO}.mp3").write_bytes(b"ID3" + b"\0" * 500)
    (folder / "audio.json").write_text(
        json.dumps({"items": [{"id": AUDIO, "page": page, "x": 5, "y": 5}]})
    )
    member = next(m for m in members.registry(app.root) if m["name"] == "Ann")
    ann_sheet = ann.post("/api/sheets", {"name": "Ann's"}).json
    outside = tmp_path / "outside"
    outside.mkdir()
    yield {
        "app": app,
        "ann": ann,
        "sheet": sheet["id"],
        "page": page,
        "background": sheet["pages"][0]["background"],
        "folder": folder,
        "outside": outside,
        "ann_folder": app.root / "spaces" / str(member["id"]) / "sheets" / ann_sheet["id"],
    }
    for fifo in app.data.rglob("*"):  # a reader stuck on a FIFO (red run) gets its end of file
        if fifo.is_fifo():
            with contextlib.suppress(OSError):
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))


def _target(scene: dict[str, Any], kind: str, name: str, content: bytes) -> Path:
    """Where a planted link points: a secret file outside, or the same name in Ann's sheet."""
    base = scene["ann_folder"] if kind == "member" else scene["outside"]
    target: Path = base / name
    target.write_bytes(content)
    return target


def _docs(page: str) -> dict[str, bytes]:
    """Valid content for each sheet file, carrying the secret where the format allows."""
    label = {"kind": "label", "x": 10, "y": 10, "text": PLANTED, "size": 40}
    text = {"id": "t" * 12, "kind": "text", "color": "black", "size": 32, "x": 9, "y": 9}
    return {
        "marks.json": json.dumps({"pages": {page: [label]}}).encode(),
        "audio.json": json.dumps(
            {"items": [{"id": AUDIO, "page": page, "x": 1, "y": 1, "label": PLANTED}]}
        ).encode(),
        "position.json": json.dumps({"page": page, "y": 0.75, "note": PLANTED}).encode(),
        "ink.json": json.dumps(
            {"strokes": [{**text, "text": PLANTED}], "erased": [], "ops": [], "rev": 7}
        ).encode(),
        "sheet.json": json.dumps(
            {
                "name": PLANTED,
                "created": "x",
                "updated": "x",
                "pages": [{"id": page, "background": None}],
            }
        ).encode(),
        "bg": make_png(40, 40) + PLANTED.encode(),
        "audio": b"ID3" + PLANTED.encode(),
        "instructions.md": PLANTED.encode(),
    }


def _plant(scene: dict[str, Any], kind: str, name: str, doc: str | None = None) -> Path:
    path: Path = scene["folder"] / name
    if path.exists() or path.is_symlink():
        path.unlink()
    plant(path, kind, _target(scene, kind, name, _docs(scene["page"])[doc or name]))
    return path


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", ["marks.json", "audio.json", "position.json"])
def test_a_planted_marks_audio_or_position_file_is_neither_read_nor_blocking(
    scene: dict[str, Any], kind: str, name: str
) -> None:
    _plant(scene, kind, name)
    reply = quick(lambda: scene["app"].client.get(f"/api/sheets/{scene['sheet']}"))
    assert reply.status == 200
    assert PLANTED.encode() not in reply.body
    body = reply.json
    assert body["marks"] == {}
    assert body["position"] is None
    if name == "audio.json":
        assert body["audio"] == []


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("media", ["audio", "bg"])
def test_a_planted_audio_or_background_file_is_not_served(
    scene: dict[str, Any], kind: str, media: str
) -> None:
    name = f"audio-{AUDIO}.mp3" if media == "audio" else scene["background"]
    _plant(scene, kind, name, media)
    app: App = scene["app"]
    got = quick(lambda: app.client.get(f"/files/{scene['sheet']}/{name}"))
    assert got.status == 404
    assert PLANTED.encode() not in got.body
    if media == "audio":
        assert quick(lambda: app.client.get(f"/api/sheets/{scene['sheet']}")).json["audio"] == []


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", ["ink.json", "sheet.json"])
def test_a_planted_ink_or_sheet_file_is_refused_as_damaged(
    scene: dict[str, Any], kind: str, name: str
) -> None:
    sheet, page = scene["sheet"], scene["page"]
    file = f"{page}.ink.json" if name == "ink.json" else name
    _plant(scene, kind, file, name)
    path = f"/api/sheets/{sheet}/pages/{page}/ink" if name == "ink.json" else f"/api/sheets/{sheet}"
    got = quick(lambda: scene["app"].client.get(path))
    assert got.status == 500
    assert PLANTED.encode() not in got.body


def _png_rev(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with Image.open(path) as im:
            rev = im.info.get("inkpad-rev")
    except OSError:
        return None
    return rev if isinstance(rev, str) else None


def _wait_png(path: Path) -> None:
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if _png_rev(path) is not None:
            return
        time.sleep(0.05)
    pytest.fail(f"{path.name} was never drawn")


@pytest.mark.parametrize("kind", KINDS)
def test_a_planted_page_png_or_background_never_stalls_the_renderer(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    sheet, page = scene["sheet"], scene["page"]
    png = _plant(scene, kind, f"{page}.png", "bg")
    _plant(scene, kind, scene["background"], "bg")
    got = quick(lambda: app.client.get(f"/api/sheets/{sheet}/pages/{page}/ink"))
    assert got.status == 200  # its PNG is stale, so the page is queued for drawing
    other = app.new_sheet("Other")
    other_page = other["pages"][0]["id"]
    assert app.client.get(f"/api/sheets/{other['id']}/pages/{other_page}/ink").status == 200
    _wait_png(app.page_path(other["id"], other_page, ".png"))  # the worker got past the plant
    assert png.is_symlink() or not png.is_file() or _png_rev(png) is None


@pytest.mark.parametrize("kind", KINDS)
def test_a_planted_marks_file_never_blocks_the_live_socket(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    _plant(scene, kind, "marks.json")

    def first_marks() -> Any:
        with connect(
            f"ws://127.0.0.1:{app.ws_port}/ws?sheet={scene['sheet']}",
            origin=Origin(f"http://127.0.0.1:{app.port}"),
            additional_headers={"Cookie": app.cookie},
            open_timeout=QUICK,
        ) as ws:
            while True:
                msg = json.loads(ws.recv(timeout=QUICK))
                if msg["type"] == "marks":
                    return msg

    assert quick(first_marks)["marks"] == {}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", ["instructions.md", "bg", "audio"])
def test_a_copy_never_carries_a_planted_file_into_another_space(
    scene: dict[str, Any], kind: str, name: str
) -> None:
    app: App = scene["app"]
    ann: Client = scene["ann"]
    sheet = scene["sheet"]
    assert app.client.put(f"/api/sheets/{sheet}/public", {"public": True}).status == 200
    file = {"bg": scene["background"], "audio": f"audio-{AUDIO}.mp3"}.get(name, name)
    _plant(scene, kind, file, name)
    got = quick(lambda: ann.post(f"/api/sheets/{sheet}/copy", {}))
    assert PLANTED.encode() not in got.body
    if name == "bg":
        assert got.status == 404  # like a background gone meanwhile
    else:
        assert got.status == 201
        copied = scene["ann_folder"].parent / got.json["id"]
        assert (got.json["audio"] == []) == (name == "audio")
        assert not (copied / "instructions.md").exists()  # the scene has no real one
    for path in scene["ann_folder"].parent.rglob("*"):
        assert not path.is_symlink(), path
        if path.is_file() and path.parent != scene["ann_folder"]:
            assert PLANTED.encode() not in path.read_bytes(), path


# -- Ask Claude runs --------------------------------------------------------------------------


def _note_plant(scene: dict[str, Any], kind: str, name: str, doc: str) -> str:
    """A note the fake agent obeys: it leaves a link, FIFO or socket at name and ends well."""
    target = _target(scene, kind, f"run-{name}", _docs(scene["page"])[doc])
    return f"plant:{kind}:{name}:{target}"


@pytest.mark.parametrize("kind", KINDS)
def test_a_run_that_leaves_a_planted_temp_marks_file_is_refused(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    sheet = scene["sheet"]
    note = _note_plant(scene, kind, ".tmp-marks.json", "marks.json")
    assert quick(lambda: _ask(app, sheet, {"kind": "check", "note": note})).status == 202
    assert _wait_not_working(app, sheet) == "failed"
    folder: Path = scene["folder"]
    for name in ("marks.json", ".tmp-marks.json"):
        assert not os.path.lexists(folder / name), name
    (result,) = (folder / "requests").glob("*Z.result.json")
    assert "not a regular file" in json.loads(result.read_text())["refused"]
    (aside,) = (folder / "requests").glob("*Z.refused.tmp-marks.json")  # moved aside, unread
    assert aside.is_symlink() or not aside.is_file()
    assert quick(lambda: app.client.get(f"/api/sheets/{sheet}")).json["marks"] == {}


@pytest.mark.parametrize("kind", KINDS)
def test_a_run_that_leaves_a_planted_changes_file_is_refused(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    sheet = scene["sheet"]
    target_doc = json.dumps({"ops": [{"op": "add_page"}]}).encode()
    target = _target(scene, kind, "run-changes.json", target_doc)
    note = f"plant:{kind}:.tmp-changes.json:{target}"
    assert quick(lambda: _ask(app, sheet, {"kind": "make", "note": note})).status == 202
    assert _wait_not_working(app, sheet) == "failed"
    folder: Path = scene["folder"]
    (result,) = (folder / "requests").glob("*Z.result.json")
    assert "not a regular file" in json.loads(result.read_text())["refused"]
    assert len(app.client.get(f"/api/sheets/{sheet}").json["pages"]) == 1


@pytest.mark.parametrize("who", ["before", "run"])
def test_a_requests_folder_turned_into_a_link_is_never_written_through(
    scene: dict[str, Any], who: str
) -> None:
    app: App = scene["app"]
    sheet = scene["sheet"]
    folder: Path = scene["folder"]
    elsewhere: Path = scene["outside"] / "requests"
    elsewhere.mkdir()
    if who == "before":
        (folder / "requests").symlink_to(elsewhere)
        body = {"kind": "check", "note": "quiet"}
    else:
        body = {"kind": "check", "note": f"plant:link:requests:{elsewhere}"}
    assert quick(lambda: _ask(app, sheet, body)).status == 202
    _wait_not_working(app, sheet)
    assert list(elsewhere.iterdir()) == []
    assert not (folder / "requests").is_symlink()
    assert (folder / "requests").is_dir()
    assert list((folder / "requests").glob("*Z.result.json"))
    assert quick(lambda: _ask(app, sheet, {"kind": "check", "note": "quiet"})).status == 202
    assert _wait_not_working(app, sheet) == "idle"


@pytest.mark.parametrize("kind", KINDS)
def test_a_planted_session_or_old_request_never_blocks_an_ask(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    sheet = scene["sheet"]
    folder: Path = scene["folder"]
    (folder / "requests").mkdir()
    old = folder / "requests" / "20200101T000000000000Z.json"
    plant(old, kind, _target(scene, kind, "old.json", b'{"kind": "make"}'))
    plant(folder / "agent-session.json", kind, _target(scene, kind, "s.json", b'{"id": "x"}'))
    assert quick(lambda: _ask(app, sheet, {"kind": "make", "note": "quiet"})).status == 202
    assert _wait_not_working(app, sheet) == "idle"
    ran = json.loads((folder / "ran.json").read_text())
    assert ran["resume"] == "0"  # a planted session file is not a session


@pytest.mark.parametrize("kind", KINDS)
def test_a_planted_instructions_file_is_not_named_in_the_prompt(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    _plant(scene, kind, "instructions.md")
    assert app.agent
    assert "instructions.md" not in app.agent.prompt(scene["sheet"], {"kind": "check"})


def test_replacing_a_linked_background_moves_the_link_to_the_trash_unread(
    scene: dict[str, Any],
) -> None:
    app: App = scene["app"]
    sheet, page = scene["sheet"], scene["page"]
    link = _plant(scene, "link", scene["background"], "bg")
    target = link.readlink()
    before = target.read_bytes()
    changes = scene["outside"] / "set.json"
    layout = [{"kind": "text", "x": 100, "y": 200, "text": "neu", "size": 40}]
    ops = [{"op": "set_background", "page": page, "layout": layout}]
    changes.write_text(json.dumps({"ops": ops}))
    assert _ask(app, sheet, {"kind": "make", "note": f"changes:{changes}"}).status == 202
    assert _wait_not_working(app, sheet) == "idle"
    assert target.read_bytes() == before
    for path in (app.data / "trash").rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert PLANTED.encode() not in path.read_bytes(), path


def _late_op(scene: dict[str, Any]) -> None:
    """An offline device's add for the sheet, arriving after the sheet was deleted."""
    app: App = scene["app"]
    assert app.live
    store = app.live.spaces.store(app.data.name)
    op = {"type": "add", "op": new_id(), "page": scene["page"], "stroke": stroke()}
    store.apply_op(scene["sheet"], op, lambda _: None)


@pytest.mark.parametrize("kind", KINDS)
def test_a_planted_late_ops_file_in_a_deleted_sheet_never_blocks_or_loses_a_late_op(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    _plant(scene, kind, "late-ops.json", "marks.json")
    assert app.client.delete(f"/api/sheets/{scene['sheet']}").status == 200
    quick(lambda: _late_op(scene))
    (trash,) = (app.data / "trash").glob(f"*-{scene['sheet']}")
    kept = trash / "late-ops.json"
    assert not kept.is_symlink()
    late = json.loads(kept.read_text())
    assert [op["type"] for op in late] == ["add"]  # a fresh list: the planted entry is unread
    assert list(trash.glob("*.refused.late-ops.json"))  # moved aside, not deleted
    assert quick(lambda: app.client.get("/api/sheets")).status == 200


@pytest.mark.parametrize("kind", KINDS)
def test_a_planted_position_file_never_blocks_an_inbox_replace(
    scene: dict[str, Any], kind: str
) -> None:
    app: App = scene["app"]
    sheet, first = scene["sheet"], scene["page"]
    _plant(scene, kind, "position.json")
    drop_update(
        app, sheet, [{"op": "replace", "page": first, "file": "n.png"}], {"n.png": make_png(30, 30)}
    )
    assert wait_for(lambda: first not in page_ids(app, sheet), 8)
    assert quick(lambda: app.client.get("/api/sheets")).status == 200
