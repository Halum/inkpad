"""The WebSocket push: marks reach an open sheet without polling."""

import contextlib
import json
import socket
import time
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from tests.conftest import App

STROKE = {"kind": "stroke", "points": [[10, 10], [200, 200]], "width": 4}


def _connect(app: App, path: str, origin: str | None = None) -> ClientConnection:
    return connect(
        f"ws://127.0.0.1:{app.ws_port}{path}",
        origin=Origin(origin or f"http://127.0.0.1:{app.port}"),
        additional_headers={"Cookie": app.cookie},
        open_timeout=5,
        max_queue=None,  # a full queue of unread messages holds up the close for 10 s
    )


def _write_marks(app: App, sheet: dict[str, Any], items: list[dict[str, Any]]) -> None:
    folder = app.data / "sheets" / sheet["id"]
    tmp = folder / ".tmp-marks.json"
    tmp.write_text(json.dumps({"pages": {sheet["pages"][0]["id"]: items}}))
    tmp.rename(folder / "marks.json")


def _next(ws: ClientConnection) -> Any:
    """The next message that is not a device count or a page list."""
    while (msg := json.loads(ws.recv(timeout=2)))["type"] in ("count", "pages", "agent"):
        pass
    return msg


def test_config_names_the_websocket_port(app: App) -> None:
    assert app.client.get("/api/config").json == {"wsPort": app.ws_port}


def test_connect_gets_marks_then_a_push_on_each_change(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    _write_marks(app, sheet, [STROKE])
    with _connect(app, f"/ws?sheet={sheet['id']}") as ws:
        assert _next(ws) == {"type": "marks", "sheet": sheet["id"], "marks": {page: [STROKE]}}
        _write_marks(app, sheet, [])
        assert _next(ws) == {"type": "marks", "sheet": sheet["id"], "marks": {}}


@pytest.mark.parametrize("origin", ["http://evil.example", "http://203.0.113.5"])
def test_a_foreign_origin_is_refused(app: App, origin: str) -> None:
    sheet = app.new_sheet()
    with pytest.raises(InvalidStatus) as err:
        _connect(app, f"/ws?sheet={sheet['id']}", origin=origin)
    assert err.value.response.status_code == 403


def test_an_ip_origin_matching_the_host_is_accepted(app: App) -> None:
    sheet = app.new_sheet()
    with _connect(app, f"/ws?sheet={sheet['id']}", origin=f"http://127.0.0.1:{app.port}") as ws:
        assert _next(ws)["type"] == "marks"


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:{other}",  # another web app on this machine
        "http://127.0.0.1",
        "https://127.0.0.1:{port}",
        "ws://127.0.0.1:{port}",
        "https://localhost:{port}",
        "http://localhost:{other}",
    ],
)
def test_an_origin_with_the_right_host_but_another_port_or_scheme_is_refused(
    app: App, origin: str
) -> None:
    sheet = app.new_sheet()
    with pytest.raises(InvalidStatus) as err:
        _connect(app, f"/ws?sheet={sheet['id']}", origin=origin.format(port=app.port, other=3000))
    assert err.value.response.status_code == 403


@pytest.mark.parametrize("origin", ["https://localhost", "https://localhost:443"])
def test_an_https_origin_of_an_allowed_name_is_accepted(app: App, origin: str) -> None:
    sheet = app.new_sheet()
    with _connect(app, f"/ws?sheet={sheet['id']}", origin=origin) as ws:
        assert _next(ws)["type"] == "marks"


@pytest.mark.parametrize("path", ["/ws/?sheet={id}", "/ws?sheet={id}&v=2", "/ws?v=2&sheet={id}"])
def test_proxy_variants_of_the_path_are_accepted(app: App, path: str) -> None:
    sheet = app.new_sheet()
    with _connect(app, path.format(id=sheet["id"])) as ws:
        assert _next(ws)["type"] == "marks"


def test_a_missing_origin_is_refused(app: App) -> None:
    sheet = app.new_sheet()
    with pytest.raises(InvalidStatus) as err:
        connect(f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet['id']}", open_timeout=5)
    assert err.value.response.status_code == 403


def test_a_foreign_host_is_refused(app: App) -> None:
    sheet = app.new_sheet()
    request = (
        f"GET /ws?sheet={sheet['id']} HTTP/1.1\r\nHost: evil.example\r\n"
        f"Origin: http://127.0.0.1:{app.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", app.ws_port), timeout=5) as sock:
        sock.sendall(request.encode())
        assert sock.recv(100).split(b" ")[1] == b"403"


@pytest.mark.parametrize(
    "path",
    ["/", "/ws", "/ws?sheet=nothex", "/other?sheet=abcdefabcdef", "/ws?sheet=abcdefabcdef0"],
)
def test_a_bad_path_is_closed_with_1008(app: App, path: str) -> None:
    with _connect(app, path) as ws, pytest.raises(ConnectionClosed) as err:
        ws.recv(timeout=2)
    assert err.value.rcvd is not None
    assert err.value.rcvd.code == 1008


def test_an_unknown_sheet_gets_gone(app: App) -> None:
    with _connect(app, "/ws?sheet=abcdefabcdef") as ws:
        assert _next(ws) == {"type": "gone"}
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=2)


def test_a_sheet_deleted_while_open_gets_gone(app: App) -> None:
    sheet = app.new_sheet()
    with _connect(app, f"/ws?sheet={sheet['id']}") as ws:
        assert _next(ws)["type"] == "marks"
        assert app.client.delete(f"/api/sheets/{sheet['id']}").status == 200
        assert _next(ws) == {"type": "gone"}
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=2)


def test_a_big_client_message_closes_the_socket(app: App) -> None:
    sheet = app.new_sheet()
    with _connect(app, f"/ws?sheet={sheet['id']}") as ws:
        _next(ws)
        ws.send("x" * (256 * 1024 + 1))
        with pytest.raises(ConnectionClosed) as err:
            _next(ws)  # skips the count that came with the join
    assert err.value.rcvd is not None
    assert err.value.rcvd.code == 1009


def _stalled(app: App, sheet_id: str) -> socket.socket:
    """A client that upgrades and then never reads a frame or answers a close."""
    sock = socket.create_connection(("127.0.0.1", app.ws_port), timeout=5)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    sock.sendall(
        (
            f"GET /ws?sheet={sheet_id} HTTP/1.1\r\nHost: 127.0.0.1:{app.ws_port}\r\n"
            f"Origin: http://127.0.0.1:{app.port}\r\nCookie: {app.cookie}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
    )
    assert sock.recv(12).endswith(b"101")
    return sock


def test_a_stalled_client_does_not_delay_others(app: App) -> None:
    sheet = app.new_sheet()
    with _stalled(app, sheet["id"]), _connect(app, f"/ws?sheet={sheet['id']}") as ws:
        assert _next(ws)["type"] == "marks"
        _write_marks(app, sheet, [STROKE])
        assert _next(ws)["type"] == "marks"
        assert app.client.delete(f"/api/sheets/{sheet['id']}").status == 200
        assert _next(ws) == {"type": "gone"}  # within 2 s although the stalled one never closes


def test_more_than_32_sockets_get_503(app: App) -> None:
    sheet = app.new_sheet()
    with contextlib.ExitStack() as stack:
        for _ in range(32):
            ws = stack.enter_context(_connect(app, f"/ws?sheet={sheet['id']}"))
            _next(ws)
        with pytest.raises(InvalidStatus) as err:
            _connect(app, f"/ws?sheet={sheet['id']}")
        assert err.value.response.status_code == 503
    with _connect(app, f"/ws?sheet={sheet['id']}") as ws:  # freed again once they close
        assert _next(ws)["type"] == "marks"


def test_a_silent_client_is_dropped_after_three_seconds(app: App) -> None:
    with socket.create_connection(("127.0.0.1", app.ws_port), timeout=6) as raw:
        start = time.monotonic()
        assert raw.recv(1) == b""  # closed without a handshake
        assert time.monotonic() - start < 4.5
