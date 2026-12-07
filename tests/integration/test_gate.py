"""The wall's gate (agent ADR 0037): the only way out of a walled run, to Anthropic's API only."""

import socket
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from inkpad.gate import Gate


@pytest.fixture
def gate_at() -> Iterator[Path]:
    # A short folder: a unix socket path is at most about 100 bytes.
    folder = Path(tempfile.mkdtemp(prefix="gate-", dir="/tmp"))
    yield folder / "s"
    folder.rmdir()


def _ask(path: Path, request: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(10)
        conn.connect(str(path))
        conn.sendall(request)
        return conn.recv(1024)


def test_the_gate_refuses_every_target_but_the_api_and_never_connects_to_it(
    gate_at: Path,
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as local:
        local.settimeout(0.3)
        port = local.getsockname()[1]
        gate = Gate(gate_at, allowed=frozenset({"localhost"}))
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
