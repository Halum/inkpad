"""Members 2: a separate space per member, over HTTP, the socket, the agent and the inbox."""

import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from inkpad import members
from tests.conftest import App, Client, make_png

KEY_RE = re.compile(r"\b[a-km-np-z2-9]{24}\b")
FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
MISSING = "0123456789ab"  # a sheet, page or folder id nobody has
STROKE = {"id": "5" * 12, "color": "black", "width": 3, "points": [[100, 100, 0.5], [300, 120, 1]]}


def _command(app: App, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = members.main([*args, "--data", str(app.root)])
    return code, capsys.readouterr().out


def _add(app: App, capsys: pytest.CaptureFixture[str], name: str) -> str:
    code, out = _command(app, capsys, "add", name)
    assert code == 0, out
    match = KEY_RE.search(out)
    assert match, out
    return match[0]


def _login(app: App, key: str) -> Client:
    reply = app.anon.post("/api/login", {"key": key})
    assert reply.status == 200, reply.body
    return Client(app.port, reply.headers["set-cookie"].split(";")[0])


def _space(app: App, name: str) -> Path:
    member = next(m for m in members.registry(app.root) if m["name"] == name)
    return app.root / "spaces" / str(member["id"])


def _sheet(client: Client, name: str = "Test") -> dict[str, Any]:
    reply = client.post("/api/sheets", {"name": name})
    assert reply.status == 201, reply.body
    sheet: dict[str, Any] = reply.json
    return sheet


def _drop(space: Path, name: str, content: bytes) -> None:
    path = space / "inbox" / name
    path.write_bytes(content)
    stamp = time.time() - 10  # older than the inbox's 2 s freshness rule
    os.utime(path, (stamp, stamp))


def _connect(app: App, client: Client, sheet_id: str) -> ClientConnection:
    return connect(
        f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet_id}",
        origin=Origin(f"http://127.0.0.1:{app.port}"),
        additional_headers={"Cookie": client.cookie or ""},
        open_timeout=5,
    )


def _until(ws: ClientConnection, kind: str) -> Any:
    while (msg := json.loads(ws.recv(timeout=3)))["type"] != kind:
        pass
    return msg


def _read_until_closed(ws: ClientConnection) -> None:
    while True:
        ws.recv(timeout=5)


def _closed_with(ws: ClientConnection) -> int | None:
    with pytest.raises(ConnectionClosed) as err:
        _read_until_closed(ws)
    return err.value.rcvd.code if err.value.rcvd else None


def _fill(body: dict[str, Any] | None, ids: dict[str, str]) -> Any:
    if body is None:
        return None
    text = json.dumps(body)
    for name, value in ids.items():
        text = text.replace("{" + name + "}", value)
    return json.loads(text)


@pytest.fixture
def three(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> tuple[App, Client, Client]:
    """The admin plus two members, Ann and Ben, each logged in on one device."""
    app = start(agent_command=FAKE)
    ann = _login(app, _add(app, capsys, "Ann"))
    ben = _login(app, _add(app, capsys, "Ben"))
    return app, ann, ben


def test_every_route_on_another_members_things_answers_404_like_a_missing_one(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, ben = three
    _drop(_space(app, "Ann"), "scan.png", make_png(600, 800))
    listed = ann.get("/api/sheets").json["sheets"]
    assert [s["name"] for s in listed] == ["scan"]  # Ann's inbox fills Ann's list
    sheet = ann.get(f"/api/sheets/{listed[0]['id']}").json
    page = sheet["pages"][0]
    folder = ann.post("/api/folders", {"name": "Ann's folder"}).json
    theirs = {"sheet": sheet["id"], "page": page["id"], "folder": folder["id"]}
    missing = {"sheet": MISSING, "page": MISSING, "folder": MISSING}
    routes = [
        ("GET", "/api/sheets/{sheet}", None),
        ("PATCH", "/api/sheets/{sheet}", {"name": "mine now"}),
        ("POST", "/api/sheets/{sheet}/pages", {}),
        ("GET", "/api/sheets/{sheet}/pages/{page}/ink", None),
        ("PUT", "/api/sheets/{sheet}/position", {"page": "{page}", "y": 0}),
        ("PUT", "/api/sheets/{sheet}/folder", {"folder": None}),
        ("POST", "/api/sheets/{sheet}/ask", {"kind": "check"}),
        ("PATCH", "/api/folders/{folder}", {"name": "mine now"}),
        ("PUT", "/api/order", {"list": "{folder}", "ids": []}),
        ("DELETE", "/api/sheets/{sheet}/pages/{page}", None),
        ("GET", "/api/folders/{folder}", None),
        ("DELETE", "/api/folders/{folder}", None),
        ("DELETE", "/api/sheets/{sheet}", None),
        ("GET", "/files/{sheet}/" + page["background"], None),
    ]
    for other in (ben, app.client):  # the admin sees no member's work either
        for method, path, body in routes:
            got = other.request(method, path.format(**theirs), _fill(body, theirs))
            none = other.request(method, path.format(**missing), _fill(body, missing))
            assert (got.status, got.body) == (404, none.body), (method, path, got.body)
        assert other.get("/api/sheets").json["sheets"] == []
        assert other.get("/api/folders").json["folders"] == []
    assert ann.get(f"/api/sheets/{sheet['id']}").json["name"] == "scan"  # nothing was changed
    assert [f["name"] for f in ann.get("/api/folders").json["folders"]] == ["Ann's folder"]


def test_spaces_are_sibling_folders_and_the_admin_list_stays_the_admins(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, ben = three
    mine = app.new_sheet("Admin's")
    _sheet(ann, "Ann's")
    _sheet(ben, "Ben's")
    assert [s["name"] for s in app.client.get("/api/sheets").json["sheets"]] == ["Admin's"]
    assert [s["name"] for s in ann.get("/api/sheets").json["sheets"]] == ["Ann's"]
    assert [s["name"] for s in ben.get("/api/sheets").json["sheets"]] == ["Ben's"]
    spaces = sorted(p.parent for p in (app.root / "spaces").glob("*/sheets"))
    assert len(spaces) == 3
    assert app.data in spaces
    assert (app.data / "sheets" / mine["id"] / "sheet.json").is_file()
    assert (_space(app, "Ann") / "sheets").is_dir()


def test_the_page_learns_who_is_logged_in(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    assert ann.get("/api/me").json == {"name": "Ann", "admin": False}
    assert app.client.get("/api/me").json == {"name": "Admin", "admin": True}
    assert app.anon.get("/api/me").status == 401


def test_a_members_debug_save_omits_the_browser_string(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    body = {"log": [], "ua": "Mozilla/5.0 (iPad)", "viewport": {"w": 820, "h": 1180}}
    theirs = ann.post("/api/debug-log", body).json["file"]
    admins = app.client.post("/api/debug-log", body).json["file"]
    saved = json.loads((app.root / "debug" / _space(app, "Ann").name / theirs).read_text())
    assert "ua" not in saved
    assert saved["viewport"] == body["viewport"]
    assert json.loads((app.debug / admins).read_text())["ua"] == body["ua"]


def test_a_members_debug_saves_never_push_out_the_admins(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    body = {"log": [], "ua": "x", "viewport": {"w": 820, "h": 1180}}
    admins = app.client.post("/api/debug-log", body).json["file"]
    for _ in range(51):  # past the 50 kept
        assert ann.post("/api/debug-log", body).status == 201
    assert (app.debug / admins).is_file()  # one member's saves push out only their own
    theirs = app.root / "debug" / _space(app, "Ann").name
    assert len(list(theirs.glob("*.json"))) == 50


def test_a_name_that_looks_like_an_id_is_refused(
    three: tuple[App, Client, Client], capsys: pytest.CaptureFixture[str]
) -> None:
    app, _, _ = three
    assert _command(app, capsys, "add", _space(app, "Ben").name)[0] != 0
    assert [m["name"] for m in members.registry(app.root)] == ["Admin", "Ann", "Ben"]


def test_socket_ops_draws_and_counts_stay_inside_one_space(
    three: tuple[App, Client, Client], capsys: pytest.CaptureFixture[str]
) -> None:
    app, _, ben = three
    key = _add(app, capsys, "Cat")
    cat, second = _login(app, key), _login(app, key)  # two devices of Cat's
    sheet = _sheet(cat)
    page = sheet["pages"][0]["id"]
    with pytest.raises(InvalidStatus):  # no session: no socket
        _connect(app, Client(app.port), sheet["id"])
    with _connect(app, ben, sheet["id"]) as intruder:
        assert _until(intruder, "gone") == {"type": "gone"}  # like a deleted sheet
    with _connect(app, cat, sheet["id"]) as one, _connect(app, second, sheet["id"]) as two:
        assert _until(two, "count")["count"] == 2  # Ben's attempt never counted as a device
        one.send(json.dumps({"type": "add", "op": "a" * 12, "page": page, "stroke": STROKE}))
        assert _until(one, "ack")["op"] == "a" * 12
        assert _until(two, "add")["stroke"] == STROKE
    assert cat.get(f"/api/sheets/{sheet['id']}/pages/{page}/ink").json["strokes"]


def test_ask_claude_runs_in_the_members_own_sheet_folder(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, ben = three
    sheet = _sheet(ann)
    assert ben.post(f"/api/sheets/{sheet['id']}/ask", {"kind": "check"}).status == 404
    with _connect(app, ann, sheet["id"]) as ws:
        assert ann.post(f"/api/sheets/{sheet['id']}/ask", {"kind": "check"}).status == 202
        while _until(ws, "agent")["state"] != "working":
            pass
        while _until(ws, "agent")["state"] == "working":
            pass  # told to Ann's device until the run is over
    ran = json.loads((_space(app, "Ann") / "sheets" / sheet["id"] / "ran.json").read_text())
    assert ran["cwd"] == str(_space(app, "Ann") / "sheets" / sheet["id"])


def test_replacing_a_key_ends_that_members_sessions_and_sockets(
    three: tuple[App, Client, Client], capsys: pytest.CaptureFixture[str]
) -> None:
    app, ann, ben = three
    sheet = _sheet(ann)
    with _connect(app, ann, sheet["id"]) as ws:
        _until(ws, "count")
        code, out = _command(app, capsys, "replace-key", "ann")  # names match in any case
        assert code == 0
        assert _closed_with(ws) == 4401
    assert ann.get("/api/sheets").status == 401
    assert ben.get("/api/sheets").status == 200  # the others stay logged in
    match = KEY_RE.search(out)
    assert match
    again = _login(app, match[0])
    assert [s["id"] for s in again.get("/api/sheets").json["sheets"]] == [sheet["id"]]


def test_removing_a_member_ends_their_sessions_and_moves_the_space_to_the_trash(
    three: tuple[App, Client, Client], capsys: pytest.CaptureFixture[str]
) -> None:
    app, ann, ben = three
    sheet = _sheet(ann)
    space = _space(app, "Ann")
    with _connect(app, ann, sheet["id"]) as ws:
        _until(ws, "count")
        code, _ = _command(app, capsys, "remove", "Ann")
        assert code == 0
        assert _closed_with(ws) == 4401
    assert ann.get("/api/sheets").status == 401
    assert not space.exists()
    kept = [p for p in (app.root / "trash").iterdir() if f"space-{space.name}" in p.name]
    assert len(kept) == 1
    assert (kept[0] / "sheets" / sheet["id"] / "sheet.json").is_file()
    names = [m["name"] for m in json.loads((app.root / "members.json").read_text())["members"]]
    assert names == ["Admin", "Ben"]
    assert ben.get("/api/sheets").status == 200


def test_the_member_commands_refuse_what_they_must_not_do(
    three: tuple[App, Client, Client], capsys: pytest.CaptureFixture[str]
) -> None:
    app, _, _ = three
    before = (app.root / "members.json").read_text()
    assert _command(app, capsys, "remove", "Admin")[0] != 0  # the admin cannot be removed
    assert _command(app, capsys, "add", "ann")[0] != 0  # names are unique, in any case
    assert _command(app, capsys, "add", "  ")[0] != 0
    assert _command(app, capsys, "remove", "Nobody")[0] != 0
    assert (app.root / "members.json").read_text() == before
    assert app.client.get("/api/sheets").status == 200
    code, out = _command(app, capsys, "list")
    assert code == 0
    assert [line.split()[1] for line in out.strip().splitlines()] == ["Admin", "Ann", "Ben"]


def _wait(check: Callable[[], object], seconds: float = 10.0) -> None:
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_removing_a_member_cancels_their_running_claude_run(
    three: tuple[App, Client, Client], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    app, ann, _ = three
    sheet = _sheet(ann)
    gate = tmp_path / "gate"
    reply = ann.post(f"/api/sheets/{sheet['id']}/ask", {"kind": "check", "note": f"wait:{gate}"})
    assert reply.status == 202
    ran = _space(app, "Ann") / "sheets" / sheet["id"] / "ran.json"
    _wait(ran.is_file)
    pid = json.loads(ran.read_text())["pid"]
    assert _command(app, capsys, "remove", "Ann")[0] == 0
    _wait(lambda: not _alive(pid))  # no request needed: the server notices on its own
    trashed = next(p for p in (app.root / "trash").iterdir() if "-space-" in p.name)
    gate.touch()
    time.sleep(0.5)
    assert list(trashed.glob("sheets/*/requests/*.result.json")) == []  # nothing written after


def test_a_member_added_while_the_server_runs_gets_their_space_scanned(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(update_scan=0.05)
    key = _add(app, capsys, "Dee")
    space = _space(app, "Dee")
    _wait((space / "inbox" / ".processing").is_dir)  # opened without any request of Dee's
    dee = _login(app, key)
    sheet = _sheet(dee)
    hidden = space / "inbox" / f".update-{sheet['id']}-a"
    hidden.mkdir()
    (hidden / "update.json").write_text(json.dumps({"ops": [{"op": "add", "file": "p.png"}]}))
    (hidden / "p.png").write_bytes(make_png(300, 400))
    final = hidden.with_name(f"update-{sheet['id']}-a")
    hidden.rename(final)
    os.utime(final, (time.time() - 10, time.time() - 10))
    _wait(lambda: len(dee.get(f"/api/sheets/{sheet['id']}").json["pages"]) == 2)
    assert app.client.get(f"/api/sheets/{sheet['id']}").status == 404
