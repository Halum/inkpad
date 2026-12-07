"""Seam 1: hardening from review round 1 (Host check, timeouts, durability, damaged files)."""

import json
import logging
import os
import socket
import stat
import struct
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from inkpad.members import COOKIE, Members, Spaces, admin_space, setup
from inkpad.server import make_server
from tests.conftest import WEB, App, Client

SHEET = "0123456789ab"
RENAME = f"/api/sheets/{SHEET}"
HOSTNAME = socket.gethostname().lower()
MISSING = object()


@pytest.fixture
def serve(tmp_path: Path) -> Iterator[Callable[..., App]]:
    servers = []
    spaces: list[Spaces] = []
    keys: list[str] = []

    def _serve(app_dir: Path = WEB, **options: Any) -> App:
        root = tmp_path / "data"
        keys.extend(filter(None, [setup(root)]))
        members = Members(root)
        data = admin_space(root)
        spaces.append(Spaces(root))
        server = make_server(spaces[-1], "127.0.0.1", 0, app_dir, members=members, **options)
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        servers.append(server)
        port = server.server_address[1]
        cookie = f"{COOKIE}={members.login(keys[0])}"
        # no live server here
        return App(Client(port, cookie), data, port, 0, root=root, key=keys[0], cookie=cookie)

    yield _serve
    for server in servers:
        server.shutdown()
        server.server_close()
    for opened in spaces:
        opened.close()


# -- 1. Host header (DNS rebinding) ---------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.0.0.1:8000",
        "localhost",
        "LocalHost:80",
        "[::1]:8000",
        "[::1]",
        "192.168.178.23:8000",
        "10.0.0.1",
        HOSTNAME,
        f"{HOSTNAME}:8000",
        HOSTNAME.upper(),
        HOSTNAME if "." in HOSTNAME else f"{HOSTNAME}.local",
        "extra.example.net",
        "Extra.Example.Net:9000",
    ],
)
def test_expected_host_names_are_accepted(serve: Callable[..., App], host: str) -> None:
    app = serve(allowed_hosts=["extra.example.net"])
    assert app.client.request("GET", "/api/sheets", headers={"Host": host}).status == 200


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "evil.example:8000",
        "localhost.evil.com",
        "127.0.0.1.evil.com",
        f"{HOSTNAME}.evil.com",
        "other.local",
        "",
        "[::1",
        "extra.example.net.evil.com",
    ],
)
def test_other_host_names_get_421(app: App, host: str) -> None:
    for method, path in (
        ("GET", "/api/sheets"),
        ("GET", "/"),
        ("GET", f"/files/{SHEET}/bg-{SHEET}.png"),
        ("POST", "/api/sheets"),
        ("DELETE", f"/api/sheets/{SHEET}"),
    ):
        reply = app.client.request(method, path, raw=b"{}", headers={"Host": host})
        assert reply.status == 421, (method, path)
        assert "error" in reply.json
        assert reply.headers["cache-control"] == "no-cache"
    assert app.client.get("/api/sheets").json["sheets"] == []


def test_request_without_host_header_is_allowed(app: App) -> None:
    status, _ = app.raw(b"GET /api/sheets HTTP/1.0\r\n\r\n")
    assert status == 200


# -- 2. stalled clients ------------------------------------------------------------------------


def test_stalled_body_is_cut_off_with_408(serve: Callable[..., App]) -> None:
    app = serve(timeout=0.5)
    started = time.monotonic()
    head = f"PATCH {RENAME} HTTP/1.0\r\nContent-Type: application/json\r\n"
    head += "Content-Length: 10\r\n\r\n"
    status, _ = app.raw(head.encode() + b"ab")
    assert status == 408
    assert time.monotonic() - started < 5


def test_silent_connection_is_closed(serve: Callable[..., App]) -> None:
    app = serve(timeout=0.5)
    started = time.monotonic()
    with socket.create_connection(("127.0.0.1", app.port), timeout=10) as sock:
        assert sock.recv(1024) == b""
    assert time.monotonic() - started < 5


# -- 3. Content-Length parsing -----------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [b"\xb2", b"-1", b"1e3", b"0x10", b"5000" + b"0" * 5000, b"12345678901", b"1 2", b"abc"],
)
def test_bad_content_length_is_400_not_500(app: App, value: bytes) -> None:
    head = f"PATCH {RENAME} HTTP/1.0\r\nContent-Type: application/json\r\n".encode()
    status, _ = app.raw(head + b"Content-Length: " + value + b"\r\n\r\n")
    assert status == 400
    status, _ = app.raw(
        f"DELETE /api/sheets/{SHEET} HTTP/1.0\r\nContent-Type: application/json\r\n".encode()
        + b"Content-Length: "
        + value
        + b"\r\n\r\n"
    )
    assert status == 400


# -- 4. durability -----------------------------------------------------------------------------


def test_writes_fsync_the_file_then_its_directory(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheet = app.new_sheet()
    kinds: list[str] = []
    real = os.fsync

    def spy(fd: int) -> None:
        kinds.append("dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real(fd)

    monkeypatch.setattr("inkpad.store.os.fsync", spy)
    assert app.client.patch(f"/api/sheets/{sheet['id']}", {"name": "x"}).status == 200
    assert kinds == ["file", "dir"]  # sheet.json, then its folder


def test_old_sheet_json_with_png_stale_is_still_read(app: App) -> None:
    sheet = app.new_sheet()
    data = json.loads(sheet_json(app, sheet["id"]).read_text())
    data["pages"][0]["pngStale"] = True
    sheet_json(app, sheet["id"]).write_text(json.dumps(data))
    assert app.client.get(f"/api/sheets/{sheet['id']}").status == 200
    assert app.client.post(f"/api/sheets/{sheet['id']}/pages").json["pages"][1].keys() == {
        "id",
        "background",
    }


# -- 5, 6, 11. damaged sheet.json ------------------------------------------------------------


def sheet_json(app: App, sheet_id: str) -> Path:
    return app.data / "sheets" / sheet_id / "sheet.json"


def test_sheet_id_comes_from_the_folder_not_the_file(app: App) -> None:
    first, second = app.new_sheet("first"), app.new_sheet("second")
    sheet_json(app, second["id"]).write_text(sheet_json(app, first["id"]).read_text())
    reply = app.client.patch(f"/api/sheets/{second['id']}", {"name": "renamed"})
    assert reply.status == 200
    assert reply.json["id"] == second["id"]
    assert json.loads(sheet_json(app, first["id"]).read_text())["name"] == "first"
    assert json.loads(sheet_json(app, second["id"]).read_text())["id"] == second["id"]


def test_path_like_id_in_sheet_json_cannot_escape(app: App) -> None:
    sheet = app.new_sheet()
    data = json.loads(sheet_json(app, sheet["id"]).read_text())
    data["id"] = "../../escape"
    sheet_json(app, sheet["id"]).write_text(json.dumps(data))
    assert app.client.patch(f"/api/sheets/{sheet['id']}", {"name": "x"}).status == 200
    assert not (app.data.parent / "escape").exists()
    assert [s["id"] for s in app.client.get("/api/sheets").json["sheets"]] == [sheet["id"]]


GOOD_PAGE = {"id": SHEET, "background": None}
DAMAGE: list[tuple[str, object]] = [
    ("name", MISSING),
    ("name", 5),
    ("created", MISSING),
    ("updated", 7),
    ("pages", MISSING),
    ("pages", "x"),
    ("pages", [5]),
    ("pages", [{"background": None}]),
    ("pages", [{**GOOD_PAGE, "id": "../x"}]),
    ("pages", [{**GOOD_PAGE, "background": 3}]),
    ("pages", [{**GOOD_PAGE, "background": "../../etc/passwd"}]),
    ("pages", [{**GOOD_PAGE, "pngStale": "no"}]),
]


@pytest.mark.parametrize(("key", "value"), DAMAGE)
def test_one_damaged_sheet_json_does_not_break_the_list(app: App, key: str, value: object) -> None:
    good, bad = app.new_sheet("good"), app.new_sheet("bad")
    data = json.loads(sheet_json(app, bad["id"]).read_text())
    if value is MISSING:
        del data[key]
    else:
        data[key] = value
    sheet_json(app, bad["id"]).write_text(json.dumps(data))
    listed = app.client.get("/api/sheets")
    assert listed.status == 200
    assert [s["id"] for s in listed.json["sheets"]] == [good["id"]]
    assert app.client.get(f"/api/sheets/{bad['id']}").status == 500


@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b"\xff"])
def test_a_sheet_with_unreadable_sheet_json_can_still_be_deleted(app: App, raw: bytes) -> None:
    sheet = app.new_sheet()
    sheet_json(app, sheet["id"]).write_bytes(raw)
    assert app.client.get("/api/sheets").json["sheets"] == []
    assert app.client.delete(f"/api/sheets/{sheet['id']}").status == 200
    (trashed,) = (app.data / "trash").iterdir()
    assert trashed.name.endswith(sheet["id"])
    assert app.client.delete(f"/api/sheets/{sheet['id']}").status == 404


BAD_STROKE = b'{"strokes":[{"color":"green","width":3,"points":[[1,2,3]]}]}'


# -- 7. corrupt ink ------------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [b"{", b"", b"[]", b'{"strokes": 5}', b"\xff", BAD_STROKE])
def test_corrupt_ink_is_a_loud_500_and_the_file_is_left_alone(
    app: App, raw: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = app.new_sheet()
    path = f"/api/sheets/{sheet['id']}/pages/{sheet['pages'][0]['id']}/ink"
    ink_file = app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json")
    ink_file.write_bytes(raw)
    with caplog.at_level(logging.WARNING, logger="inkpad"):
        reply = app.client.get(path)
    assert reply.status == 500
    assert "corrupt" in reply.json["error"]
    assert ink_file.read_bytes() == raw
    assert any("ink" in record.getMessage() for record in caplog.records)


def test_reading_ink_of_a_damaged_sheet_is_500(app: App) -> None:
    sheet = app.new_sheet()
    sid, pid = sheet["id"], sheet["pages"][0]["id"]
    data = json.loads(sheet_json(app, sid).read_text())
    del data["created"]
    sheet_json(app, sid).write_text(json.dumps(data))
    assert app.client.get(f"/api/sheets/{sid}/pages/{pid}/ink").status == 500
    assert not app.page_path(sid, pid, ".ink.json").exists()
    assert app.client.delete(f"/api/sheets/{sid}").status == 200


def test_creating_a_sheet_fsyncs_its_folder_entry(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    kinds: list[str] = []
    real = os.fsync

    def spy(fd: int) -> None:
        kinds.append("dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real(fd)

    monkeypatch.setattr("inkpad.store.os.fsync", spy)
    assert app.client.post("/api/sheets", {"name": "x"}).status == 201
    assert kinds == ["dir", "file", "dir"]  # sheets/ entry, then sheet.json and its folder


# -- 10. every response carries Cache-Control ----------------------------------------------------


def test_head_and_stdlib_error_pages_carry_cache_control(app: App) -> None:
    status, blob = app.raw(b"HEAD / HTTP/1.0\r\n\r\n")
    assert status == 405
    assert b"Cache-Control: no-cache" in blob
    for request in (b"TRACE / HTTP/1.0\r\n\r\n", b"GARBAGE\r\n\r\n", b"GET / HTTP/9.9\r\n\r\n"):
        status, blob = app.raw(request)
        assert status in {400, 501, 505}, request
        assert b"Cache-Control: no-cache" in blob, request


# -- 14. concurrency, symlinks, dev dependencies ----------------------------------------------


def test_concurrent_writes_do_not_lose_updates(app: App) -> None:
    sheet = app.new_sheet()
    sid = sheet["id"]
    with ThreadPoolExecutor(20) as pool:
        replies = list(pool.map(lambda _: app.client.post(f"/api/sheets/{sid}/pages"), range(20)))
    assert {r.status for r in replies} == {200}
    pages = app.client.get(f"/api/sheets/{sid}").json["pages"]
    assert len(pages) == 21
    assert len({p["id"] for p in pages}) == 21


def test_symlink_inside_the_app_dir_cannot_leak_files(
    serve: Callable[..., App], tmp_path: Path
) -> None:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<h1>Ink Pad</h1>")
    (tmp_path / "secret.txt").write_text("secret")
    (web / "leak.txt").symlink_to(tmp_path / "secret.txt")
    app = serve(app_dir=web)
    assert app.client.get("/").status == 200
    assert app.client.get("/leak.txt").status == 404


def test_client_disconnect_mid_response_is_not_an_error(
    serve: Callable[..., App], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "big.bin").write_bytes(b"x" * (32 << 20))
    app = serve(site)
    with socket.create_connection(("127.0.0.1", app.port)) as raw:
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        raw.sendall(
            f"GET /big.bin HTTP/1.1\r\nHost: 127.0.0.1\r\nCookie: {app.cookie}\r\n\r\n".encode()
        )
        raw.recv(1024)  # the server is now writing
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close = RST
    time.sleep(0.5)
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert app.client.get("/big.bin").status == 200  # the server keeps serving
