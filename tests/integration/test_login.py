"""Members 1: the site is locked behind a member key; one admin, login sessions, the first start."""

import hashlib
import json
import logging
import os
import re
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from inkpad.members import replace_key, setup
from inkpad.store import Store
from tests.conftest import ROOT_DIR, App, Client

DAY = 86400
KEY_RE = re.compile(r"[a-km-np-z2-9]{24}")


def _cookie(reply_headers: dict[str, str]) -> str:
    return reply_headers.get("set-cookie", "")


def _login(app: App, key: str, host: str | None = None) -> tuple[int, str]:
    headers: dict[str, str | None] = {"Host": host} if host else {}
    reply = app.anon.request("POST", "/api/login", {"key": key}, headers=headers)
    return reply.status, _cookie(reply.headers)


def _token(set_cookie: str) -> str:
    match = re.match(r"inkpad_session=([0-9a-f]+);", set_cookie)
    assert match, set_cookie
    return match[1]


def _read_until_closed(ws: ClientConnection) -> None:
    while True:
        ws.recv(timeout=5)


def _as(app: App, token: str) -> Client:
    return Client(app.port, cookie=f"inkpad_session={token}")


# -- everything behind login -------------------------------------------------------------------


def test_a_stranger_gets_401_or_the_login_page_on_every_route(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    anon = app.anon
    for method, path in [
        ("GET", "/api/sheets"),
        ("GET", "/api/config"),
        ("GET", f"/api/sheets/{sheet['id']}"),
        ("GET", f"/api/sheets/{sheet['id']}/pages/{page}/ink"),
        ("POST", "/api/sheets"),
        ("DELETE", f"/api/sheets/{sheet['id']}"),
        ("PUT", f"/api/sheets/{sheet['id']}/pages/{page}/png"),
        ("POST", "/api/debug-log"),
        ("POST", f"/api/sheets/{sheet['id']}/ask"),
        ("GET", f"/files/{sheet['id']}/bg-{page}.png"),
        ("GET", "/fonts/DejaVuSans.ttf"),
        ("GET", "/api/nothing-here"),
    ]:
        reply = anon.request(method, path, {} if method != "GET" else None)
        assert reply.status == 401, (method, path, reply.status)
        assert reply.headers["content-type"].startswith("application/json")
    for path in ("/", "/index.html", "/app.js", "/no/such/page"):
        reply = anon.get(path)
        assert reply.status == 200
        assert reply.headers["content-type"].startswith("text/html")
        assert b'id="login"' in reply.body, path
        assert b"app.js" not in reply.body
    for path, ctype in [("/login.js", "text/javascript"), ("/app.css", "text/css")]:
        reply = anon.get(path)
        assert reply.status == 200, path
        assert reply.headers["content-type"].startswith(ctype), path
    assert sheet["id"].encode() not in anon.get("/").body


def test_the_socket_handshake_needs_a_session(app: App) -> None:
    sheet = app.new_sheet()
    url = f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet['id']}"
    origin = Origin(f"http://127.0.0.1:{app.port}")
    for cookie in (None, "inkpad_session=" + "0" * 64):
        headers = {"Cookie": cookie} if cookie else None
        with pytest.raises(InvalidStatus) as refused:
            connect(url, origin=origin, additional_headers=headers, open_timeout=5)
        assert refused.value.response.status_code == 403
    with connect(
        url, origin=origin, additional_headers={"Cookie": app.cookie}, open_timeout=5
    ) as ws:
        assert json.loads(ws.recv(timeout=5))["type"] == "marks"


# -- logging in --------------------------------------------------------------------------------


def test_the_right_key_sets_a_session_cookie(app: App) -> None:
    status, set_cookie = _login(app, app.key)
    assert status == 200
    parts = [p.strip() for p in set_cookie.split(";")]
    assert parts[0].startswith("inkpad_session=")
    assert {"HttpOnly", "SameSite=Strict", "Path=/", f"Max-Age={90 * DAY}"} <= set(parts)
    assert not any(p.lower().startswith(("domain", "secure")) for p in parts)
    token = _token(set_cookie)
    assert _as(app, token).get("/api/sheets").status == 200
    sessions = (app.root / "sessions.json").read_text()
    assert token not in sessions
    assert hashlib.sha256(token.encode()).hexdigest() in sessions


def test_the_cookie_is_secure_on_a_listed_name(start: Callable[..., App]) -> None:
    app = start(allowed_hosts=["ink.example"])
    status, set_cookie = _login(app, app.key, host="ink.example")
    assert status == 200
    assert "Secure" in [p.strip() for p in set_cookie.split(";")]
    assert "Secure" not in _login(app, app.key, host="127.0.0.1:1")[1]


def test_keys_are_24_unambiguous_characters_and_only_their_hash_is_kept(app: App) -> None:
    assert KEY_RE.fullmatch(app.key)
    registry = (app.root / "members.json").read_text()
    assert app.key not in registry
    members = json.loads(registry)["members"]
    assert len(members) == 1
    assert members[0]["admin"] is True
    assert re.fullmatch("[0-9a-f]{12}", members[0]["id"])
    assert hashlib.sha256(app.key.encode()).hexdigest() in registry


def test_a_wrong_key_waits_and_a_flood_of_them_never_locks_the_right_key_out(
    start: Callable[..., App],
) -> None:
    app = start(login_fail_delay=0.25)
    began = time.monotonic()
    assert _login(app, "x" * 24)[0] == 401
    assert time.monotonic() - began >= 0.25
    stop = threading.Event()
    wrong: list[int] = []
    answered: set[str] = set()  # attacker threads that have had a wrong key answered

    def flood() -> None:
        while not stop.is_set():
            wrong.append(_login(app, "y" * 24)[0])
            answered.add(threading.current_thread().name)

    attackers = [threading.Thread(target=flood) for _ in range(3)]
    for thread in attackers:
        thread.start()
    try:
        end = time.monotonic() + 5
        while len(answered) < len(attackers):  # every attacker is flooding
            assert time.monotonic() < end, "the flood never started"
            time.sleep(0.01)
        for _ in range(3):  # the right key gets in at once, every time, during the flood
            began = time.monotonic()
            status, set_cookie = _login(app, app.key)
            assert status == 200
            assert time.monotonic() - began < 2
            assert _as(app, _token(set_cookie)).get("/api/sheets").status == 200
    finally:
        stop.set()
        for thread in attackers:
            thread.join()
    assert wrong
    assert set(wrong) == {401}


def test_a_session_is_extended_on_use_at_most_once_an_hour(start: Callable[..., App]) -> None:
    now = [1_000_000.0]
    app = start(clock=lambda: now[0])
    token = _token(_login(app, app.key)[1])
    client = _as(app, token)
    now[0] += 1800
    reply = client.get("/api/sheets")
    assert reply.status == 200
    assert "set-cookie" not in reply.headers
    now[0] += 3600
    reply = client.get("/api/sheets")
    assert reply.status == 200
    assert f"Max-Age={90 * DAY}" in reply.headers["set-cookie"]
    now[0] += 89 * DAY
    assert client.get("/api/sheets").status == 200  # 90 days from the extension
    now[0] += 91 * DAY
    assert client.get("/api/sheets").status == 401


def test_logout_ends_the_session(app: App) -> None:
    token = _token(_login(app, app.key)[1])
    client = _as(app, token)
    reply = client.post("/api/logout", {})
    assert reply.status == 200
    assert "Max-Age=0" in reply.headers["set-cookie"]
    assert client.get("/api/sheets").status == 401
    assert app.client.get("/api/sheets").status == 200  # other devices stay logged in


# -- the first start -----------------------------------------------------------------------------


def test_the_first_admin_key_goes_to_a_private_file_deleted_at_first_login(
    tmp_path: Path, start: Callable[..., App], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    root = tmp_path / "fresh"
    key = setup(root)
    assert key is not None
    keyfile = root / "first-admin-key.txt"
    assert keyfile.read_text().strip() == key
    assert stat.S_IMODE(keyfile.stat().st_mode) == 0o600
    assert setup(root) is None  # a second start makes no new admin
    app = start(root, login=False)
    assert keyfile.exists()
    assert _login(app, key)[0] == 200
    assert not keyfile.exists()
    assert key not in caplog.text


def test_the_first_start_moves_the_data_into_the_admin_space(
    tmp_path: Path, start: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = (tmp_path / "data").resolve()
    before = Store(root)  # the data folder as the release before members left it
    sheet_id = before.create_sheet("Old")["id"]
    before.create_folder("Set")
    before.close()
    old = root / "sheets" / sheet_id
    (root / "order.json").write_text(json.dumps({"main": [sheet_id], "folders": {}}))
    (root / "trash" / "old-thing").write_text("x")
    (root / "debug").mkdir()
    (root / "debug" / "20260101T000000000000Z.json").write_text("{}")
    (root / "agent-tokens.json").write_text("{}")
    claude = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    transcripts = claude / "projects" / re.sub("[^A-Za-z0-9]", "-", str(old))
    transcripts.mkdir(parents=True)
    (transcripts / "s1.jsonl").write_text("{}")

    app = start(root)
    space = app.data
    assert space.parent == root / "spaces"
    assert (space / "sheets" / sheet_id / "sheet.json").is_file()
    for name in ("folders.json", "order.json", "trash/old-thing", "inbox"):
        assert (space / name).exists(), name
    for name in ("sheets", "folders.json", "order.json", "inbox", "agent-tokens.json"):
        assert not (root / name).exists(), name
    assert (app.debug / "20260101T000000000000Z.json").is_file()  # into the admin's own folder
    assert [s["name"] for s in app.client.get("/api/sheets").json["sheets"]] == ["Old"]
    assert [f["name"] for f in app.client.get("/api/folders").json["folders"]] == ["Set"]
    # on into the admin's own Claude folder, where walled runs keep them (agent ADR 0036)
    projects = root / "claude" / space.name / "projects"
    moved = projects / re.sub("[^A-Za-z0-9]", "-", str(space / "sheets" / sheet_id))
    assert (moved / "s1.jsonl").is_file()
    assert not transcripts.exists()

    (root / "sheets").mkdir()  # a second start moves nothing
    assert setup(root) is None
    assert (root / "sheets").is_dir()


# -- replacing the admin key from the terminal ---------------------------------------------------


def test_a_replaced_key_closes_the_open_sockets_with_4401(app: App) -> None:
    sheet = app.new_sheet()
    with connect(
        f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet['id']}",
        origin=Origin(f"http://127.0.0.1:{app.port}"),
        additional_headers={"Cookie": app.cookie},
        open_timeout=5,
    ) as ws:
        assert json.loads(ws.recv(timeout=5))["type"] == "marks"
        replace_key(app.root)
        with pytest.raises(ConnectionClosed) as closed:
            _read_until_closed(ws)
    assert closed.value.rcvd is not None
    assert closed.value.rcvd.code == 4401


def test_the_registry_and_sessions_are_readable_only_by_the_server_user(app: App) -> None:
    for name in ("members.json", "sessions.json"):
        assert stat.S_IMODE((app.root / name).stat().st_mode) == 0o600, name


def test_an_encoded_dot_dot_under_icons_gets_the_login_page(app: App) -> None:
    for path in ("/icons/..%2Findex.html", "/icons/..%2Fapp.js", "/icons/%2e%2e/app.js"):
        reply = app.anon.get(path)
        assert reply.status == 200, path
        assert b'id="login"' in reply.body, path
    assert app.anon.get("/icons/icon-192.png").headers["content-type"] == "image/png"


def test_the_terminal_replaces_the_admin_key_while_the_server_runs(app: App) -> None:
    old_session = app.client
    out = subprocess.run(
        [sys.executable, "-m", "inkpad.members", "replace-admin-key", "--data", str(app.root)],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ},
    ).stdout
    keys = KEY_RE.findall(out)
    assert len(keys) == 1
    assert keys[0] != app.key
    assert old_session.get("/api/sheets").status == 401
    assert _login(app, app.key)[0] == 401
    status, set_cookie = _login(app, keys[0])
    assert status == 200
    assert _as(app, _token(set_cookie)).get("/api/sheets").status == 200
    assert keys[0] not in (app.root / "members.json").read_text()
