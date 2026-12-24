"""Shared fixtures: the real server in a thread, plus a tiny HTTP client."""

import http.client
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from inkpad.agent import Agent
from inkpad.live import LiveServer
from inkpad.members import COOKIE, Members, Spaces, admin_space, setup
from inkpad.server import allowed_host_names, make_server

ROOT_DIR = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
# Recordings wait for a transcript that never comes unless a test says otherwise (spec #113).
HOLD_TRANSCRIBER = [sys.executable, str(FIXTURES / "fake_transcriber.py"), "sleep", "-"]
WEB = Path(__file__).parent.parent / "web"
PAGE_W, PAGE_H = 1240, 1754


def wait_past(stamp: str, seconds: float = 2.0) -> None:
    """Return once the clock reads past stamp (the store's millisecond UTC format), so the next
    write sorts strictly newer."""
    end = time.monotonic() + seconds
    while datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z") <= stamp:
        if time.monotonic() > end:
            pytest.fail(f"the clock never passed {stamp}")
        time.sleep(0.001)


@pytest.hookimpl(trylast=True)  # after pytest has put the tests in the order they run in
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """INKPAD_TEST_SHARD=2/6 keeps every 6th test from the 2nd on: CI's six test jobs together run
    the whole suite, slow files are spread over all of them and a new file needs no list."""
    shard = os.environ.get("INKPAD_TEST_SHARD", "")
    if not shard:
        return
    match = re.fullmatch(r"(\d+)/(\d+)", shard)
    part, parts = map(int, match.groups()) if match else (0, 0)
    if not 1 <= part <= parts:
        raise pytest.UsageError(f"INKPAD_TEST_SHARD must be <part>/<parts>, not {shard!r}")
    kept = items[part - 1 :: parts]
    config.hook.pytest_deselected(items=[t for i, t in enumerate(items) if i % parts != part - 1])
    items[:] = kept


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body)


class Client:
    """HTTP to the test server; with a cookie it is a logged-in device."""

    def __init__(self, port: int, cookie: str | None = None) -> None:
        self.port = port
        self.cookie = cookie

    def request(
        self,
        method: str,
        path: str,
        body: object | None = None,
        *,
        raw: bytes | None = None,
        headers: dict[str, str | None] | None = None,
    ) -> Reply:
        hdrs: dict[str, str] = {"Cookie": self.cookie} if self.cookie else {}
        data = raw
        if body is not None:
            data = json.dumps(body, separators=(",", ":")).encode()
        if method != "GET":
            hdrs["Content-Type"] = "application/json"
        for key, value in (headers or {}).items():
            if value is None:
                hdrs.pop(key, None)
            else:
                hdrs[key] = value
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            return Reply(resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read())
        finally:
            conn.close()

    def get(self, path: str) -> Reply:
        return self.request("GET", path)

    def post(self, path: str, body: object | None = None) -> Reply:
        return self.request("POST", path, body)

    def put(self, path: str, body: object | None = None) -> Reply:
        return self.request("PUT", path, body)

    def patch(self, path: str, body: object | None = None) -> Reply:
        return self.request("PATCH", path, body)

    def delete(self, path: str) -> Reply:
        return self.request("DELETE", path)


@dataclass
class App:
    client: Client  # logged in as the admin
    data: Path  # the admin's space
    port: int
    ws_port: int
    live: LiveServer | None = None
    agent: Agent | None = None
    root: Path = Path()  # the data root: registry, sessions, debug logs, spaces
    key: str = ""  # the admin's member key
    cookie: str = ""  # the admin session's Cookie header

    @property
    def anon(self) -> Client:
        """A device that has not logged in."""
        return Client(self.port)

    @property
    def debug(self) -> Path:
        """The admin's debug logs: data/debug/<admin id>/."""
        return self.root / "debug" / self.data.name

    @property
    def token(self) -> str:
        return self.cookie.partition("=")[2]

    @property
    def open_notebook(self) -> str:
        """The admin's open notebook: a main-list order names it."""
        notebook: str = self.client.get("/api/notebooks").json["open"]
        return notebook

    def new_sheet(self, name: str = "Test") -> dict[str, Any]:
        reply = self.client.post("/api/sheets", {"name": name})
        assert reply.status == 201, reply.body
        sheet: dict[str, Any] = reply.json
        return sheet

    def page_path(self, sheet_id: str, page_id: str, suffix: str) -> Path:
        return self.data / "sheets" / sheet_id / f"{page_id}{suffix}"

    def drop(self, name: str, content: bytes, age: float = 10.0) -> Path:
        """Put a file in the inbox, aged so the 2 s freshness rule does not skip it."""
        path = self.data / "inbox" / name
        path.write_bytes(content)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def raw(self, request: bytes) -> tuple[int, bytes]:
        """Send raw bytes, return (status, rest of the response)."""
        if self.cookie:  # sent as the logged-in device, right after the request line
            line, sep, rest = request.partition(b"\r\n")
            request = line + sep + f"Cookie: {self.cookie}\r\n".encode() + rest
        with socket.create_connection(("127.0.0.1", self.port), timeout=30) as sock:
            sock.sendall(request)
            chunks = []
            while chunk := sock.recv(65536):
                chunks.append(chunk)
        blob = b"".join(chunks)
        return int(blob.split(b" ", 2)[1]), blob


def make_png(width: int, height: int) -> bytes:
    """A real 1-bit grayscale PNG, all black."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload)
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    row = b"\x00" + b"\x00" * ((width + 7) // 8)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def png_size(data: bytes) -> tuple[int, int]:
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Callable[..., App]]:
    servers = []
    keys: dict[Path, str] = {}  # first key per data root, so a restart logs in again

    def _start(
        data: Path | None = None,
        *,
        agent_command: list[str] | None = None,
        agent_timeout: float = 60.0,
        allowed_hosts: list[str] | None = None,
        login: bool = True,
        login_fail_delay: float = 0.0,
        clock: Callable[[], float] = time.time,
        transcribe_command: list[str] | None = HOLD_TRANSCRIBER,
        **store_options: Any,
    ) -> App:
        root = (data or tmp_path / "data").resolve()
        if key := setup(root):
            keys[root] = key
        members = Members(root, fail_delay=login_fail_delay, clock=clock)
        spaces = Spaces(
            root,
            command=agent_command,
            timeout=agent_timeout,
            clock=clock,
            transcribe_command=transcribe_command,
            **store_options,
        )
        admin = admin_space(root).name
        store, agent = spaces.store(admin), spaces.agent(admin)
        names = allowed_host_names(allowed_hosts or [])
        live = LiveServer(spaces, "127.0.0.1", 0, names, members=members)
        server = make_server(
            spaces,
            "127.0.0.1",
            0,
            WEB,
            allowed_hosts=allowed_hosts or [],
            ws_port=live.port,
            members=members,
        )
        threading.Thread(target=live.serve_forever, daemon=True).start()
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        servers.append((server, live))
        port = server.server_address[1]
        live.http_port = port  # known only once the HTTP server is bound
        key = keys.get(root, "")
        cookie = f"{COOKIE}={members.login(key)}" if login and key else ""
        return App(
            Client(port, cookie or None),
            store.data,
            port,
            live.port,
            live,
            agent,
            root=root,
            key=key,
            cookie=cookie,
        )

    yield _start
    for server, live in servers:
        live.shutdown()
        server.shutdown()
        server.server_close()
        live.spaces.close()


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start()
