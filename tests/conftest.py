"""Shared fixtures: the real server in a thread, plus a tiny HTTP client."""

import http.client
import json
import os
import socket
import struct
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from inkpad.agent import Agent
from inkpad.live import LiveServer
from inkpad.server import allowed_host_names, make_server
from inkpad.store import Store

FIXTURES = Path(__file__).parent / "fixtures"
WEB = Path(__file__).parent.parent / "web"
PAGE_W, PAGE_H = 1240, 1754


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body)


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(
        self,
        method: str,
        path: str,
        body: object | None = None,
        *,
        raw: bytes | None = None,
        headers: dict[str, str | None] | None = None,
    ) -> Reply:
        hdrs: dict[str, str] = {}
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
    client: Client
    data: Path
    port: int
    ws_port: int
    live: LiveServer | None = None
    agent: Agent | None = None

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

    def _start(
        data: Path | None = None,
        *,
        agent_key: str | None = None,
        agent_command: list[str] | None = None,
        agent_fail_delay: float = 0.0,
        agent_timeout: float = 60.0,
        **store_options: Any,
    ) -> App:
        data = data or tmp_path / "data"
        store = Store(data, **store_options)
        agent = Agent(
            store, agent_key, agent_command, fail_delay=agent_fail_delay, timeout=agent_timeout
        )
        live = LiveServer(store, "127.0.0.1", 0, allowed_host_names(), agent=agent)
        server = make_server(store, "127.0.0.1", 0, WEB, ws_port=live.port, agent=agent)
        threading.Thread(target=live.serve_forever, daemon=True).start()
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        servers.append((server, live))
        port = server.server_address[1]
        live.http_port = port  # known only once the HTTP server is bound
        return App(Client(port), data, port, live.port, live, agent)

    yield _start
    for server, live in servers:
        live.shutdown()
        server.shutdown()
        server.server_close()
        live.store.close()


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start()
