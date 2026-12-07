"""Runs inside the wall (agent ADR 0037), as its own stdlib-only program: the run's network
namespace holds only loopback, so this listens on 127.0.0.1, hands each connection to the gate's
unix socket bound into the wall, and starts the command with HTTPS_PROXY pointing at itself.

Usage: python -I -S relay.py <gate socket> <command...>; exits with the command's code.
"""

import contextlib
import os
import socket
import subprocess
import sys
import threading

TOKEN_FD = "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"  # noqa: S105 - a variable's name


def pipe(source: socket.socket, sink: socket.socket) -> None:
    """Copy one direction until it ends, then end that direction on the other side."""
    try:
        while data := source.recv(65536):
            sink.sendall(data)
    except OSError:
        pass
    with contextlib.suppress(OSError):
        sink.shutdown(socket.SHUT_WR)


def splice(one: socket.socket, other: socket.socket) -> None:
    """Both directions, until both have ended; then both sockets are closed."""
    back = threading.Thread(target=pipe, args=(other, one), daemon=True)
    back.start()
    pipe(one, other)
    back.join()
    one.close()
    other.close()


def _serve(listener: socket.socket, gate: str) -> None:  # pragma: no cover - inside the wall
    while True:
        conn, _ = listener.accept()
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            up.connect(gate)
        except OSError:
            conn.close()
            up.close()
            continue
        threading.Thread(target=splice, args=(conn, up), daemon=True).start()


def main(argv: list[str]) -> int:  # pragma: no cover - runs only inside the wall
    gate, command = argv[0], argv[1:]
    listener = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=_serve, args=(listener, gate), daemon=True).start()
    env = {**os.environ, "HTTPS_PROXY": f"http://127.0.0.1:{listener.getsockname()[1]}"}
    fds = (int(env[TOKEN_FD]),) if TOKEN_FD in env else ()
    return subprocess.run(command, env=env, pass_fds=fds, check=False).returncode  # noqa: S603


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
