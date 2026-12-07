"""The wall's gate (agent ADR 0037): a walled run has no network of its own, and this HTTPS
CONNECT proxy on a unix socket, bound into the wall, is its only way out: to the Anthropic API on
port 443 at a public address, nothing else (not the host, the tailnet or a private network)."""

import contextlib
import ipaddress
import logging
import socket
import threading
from pathlib import Path

from inkpad.relay import splice

log = logging.getLogger("inkpad")

ALLOWED = frozenset({"api.anthropic.com"})
HEAD_MAX = 8192


class Gate:
    """Listens on a unix socket at path until closed; one thread per connection."""

    def __init__(self, path: Path, allowed: frozenset[str] = ALLOWED) -> None:
        self.path = path
        self.allowed = allowed
        self._closed = False
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(path))
        self._server.listen()
        self._server.settimeout(0.5)  # closing does not wake a blocked accept on Linux
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        self._closed = True
        self._server.close()
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()

    def _serve(self) -> None:
        while not self._closed:
            try:
                conn, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(30)
        head = b""
        try:
            while b"\r\n\r\n" not in head and len(head) < HEAD_MAX:
                if not (chunk := conn.recv(1024)):
                    break
                head += chunk
        except OSError:
            conn.close()
            return
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        target = self._open(line)
        if target is None:
            log.warning("wall gate refused %r", line[:200])
            with contextlib.suppress(OSError):
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            conn.close()
            return
        conn.settimeout(None)
        target.settimeout(None)
        try:
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            if rest := head.split(b"\r\n\r\n", 1)[1]:
                target.sendall(rest)
        except OSError:
            conn.close()
            target.close()
            return
        splice(conn, target)

    def _open(self, line: str) -> socket.socket | None:
        """A connection to the request's target when it is a listed host on 443 at a public
        address; None for anything else."""
        method, _, rest = line.partition(" ")
        host, _, port = rest.partition(" ")[0].rpartition(":")
        if method != "CONNECT" or host not in self.allowed or port != "443":
            return None
        try:
            found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            return None
        for *_, address in found:
            ip = str(address[0])
            if not ipaddress.ip_address(ip).is_global:
                continue
            with contextlib.suppress(OSError):
                return socket.create_connection((ip, 443), timeout=10)
        return None
