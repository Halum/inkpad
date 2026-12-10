"""The wall's gate (agent ADR 0037): the only way out of a walled run, to Anthropic's API only."""

import socket
import time
from pathlib import Path

import pytest

from inkpad.gate import CONNECTIONS, Gate


def _connect(path: Path) -> socket.socket:
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(10)
    conn.connect(str(path))
    return conn


def _ask(path: Path, request: bytes, *, end: bool = False) -> bytes:
    with _connect(path) as conn:
        conn.sendall(request)
        if end:
            conn.shutdown(socket.SHUT_WR)
        return conn.recv(1024)


def test_the_gate_refuses_every_target_but_the_api_and_never_connects_to_it() -> None:
    with socket.create_server(("127.0.0.1", 0)) as local:
        local.settimeout(0.3)
        port = local.getsockname()[1]
        gate = Gate(allowed=frozenset({"localhost"}))
        gate_at = gate.path
        try:
            for target in (
                f"127.0.0.1:{port}",  # not a listed host
                f"localhost:{port}",  # listed, but not the HTTPS port
                "localhost:443",  # listed, but a local address
                "10.0.0.1:443",
                "100.64.0.1:443",
            ):
                answer = _ask(
                    gate_at, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()
                )
                assert answer.startswith(b"HTTP/1.1 403"), (target, answer)
            assert _ask(gate_at, b"GET http://localhost/ HTTP/1.1\r\n\r\n").startswith(
                b"HTTP/1.1 403"
            )
            with pytest.raises(TimeoutError):
                local.accept()  # nothing ever reached the local service
        finally:
            gate.close()
    assert not gate_at.exists()
    assert not gate_at.parent.exists()  # the gate's own folder goes with it


def test_a_head_that_never_ends_in_crlf_crlf_is_refused_before_anything_is_opened() -> None:
    gate = Gate()
    try:
        lf_only = b"CONNECT api.anthropic.com:443 HTTP/1.1\n\n"
        assert _ask(gate.path, lf_only, end=True).startswith(b"HTTP/1.1 403")
    finally:
        gate.close()


def test_a_gate_holds_a_few_connections_at_once_and_drops_the_rest_at_once() -> None:
    gate = Gate()
    try:
        held = [_connect(gate.path) for _ in range(CONNECTIONS)]
        extra = _connect(gate.path)
        assert extra.recv(1024) == b""  # closed at once, not left waiting
        extra.close()
        held.pop().close()  # a freed place takes the next connection again
        time.sleep(0.2)
        assert _ask(gate.path, b"GET / HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
        for conn in held:
            conn.close()
    finally:
        gate.close()


def test_a_gate_gives_a_slow_head_one_deadline_not_one_per_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("inkpad.gate.HEAD_SECONDS", 0.5)
    gate = Gate()
    try:
        with _connect(gate.path) as conn:
            started = time.monotonic()
            answer = b""
            for byte in b"CONNECT api.anthropic.com:443":  # one byte every 0.1 s
                try:
                    conn.sendall(bytes([byte]))
                except OSError:
                    break
                time.sleep(0.1)
            answer = conn.recv(1024)
            assert answer.startswith(b"HTTP/1.1 403")
            assert time.monotonic() - started < 2.5
    finally:
        gate.close()


def test_a_gate_logs_its_first_refusal_and_a_count_at_close_not_every_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gate = Gate()
    for target in ("127.0.0.1:25", "10.0.0.1:443", "100.64.0.1:443"):
        assert _ask(gate.path, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode()).startswith(
            b"HTTP/1.1 403"
        )
    gate.close()
    lines = [r.getMessage() for r in caplog.records if "wall gate" in r.getMessage()]
    assert lines == [
        "wall gate refused 'CONNECT 127.0.0.1:25 HTTP/1.1'",
        "wall gate refused 3 requests in all",
    ]


def test_closing_a_gate_twice_is_harmless() -> None:
    gate = Gate()
    gate.close()
    gate.close()
    assert not gate.path.parent.exists()
