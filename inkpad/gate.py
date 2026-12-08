"""The wall's gate (agent ADR 0037): a walled run has no network of its own, and this HTTPS
CONNECT proxy on a unix socket, bound into the wall, is its only way out: to the Anthropic API on
port 443 at a public address, nothing else (not the host, the tailnet or a private network)."""

import contextlib
import ipaddress
import logging
import socket
import tempfile
import threading
import time
from pathlib import Path

from inkpad.relay import splice

log = logging.getLogger("inkpad")

ALLOWED = frozenset({"api.anthropic.com"})
HEAD_MAX = 8192
HEAD_SECONDS = 10.0  # the whole CONNECT head, however slowly it comes
CONNECTIONS = 16  # at once per gate: the server's own sockets must not run out


class Gate:
    """Listens on a unix socket in a fresh temp folder of its own until closed; one thread per
    connection."""

    def __init__(self, allowed: frozenset[str] = ALLOWED) -> None:
        # A short temp folder: a unix socket path is at most about 100 bytes.
        self.path = Path(tempfile.mkdtemp(prefix="inkpad-gate-")) / "s"
        self.allowed = allowed
        self._closed = False
        self._refused = 0  # logged once, then counted: a flooding run must not flood the log
        self._count = threading.Lock()
        self._places = threading.BoundedSemaphore(CONNECTIONS)
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(self.path))
        self._server.listen()
        self._server.settimeout(0.5)  # closing does not wake a blocked accept on Linux
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.close()
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()
        with contextlib.suppress(FileNotFoundError):
            self.path.parent.rmdir()
        if self._refused > 1:
            log.warning("wall gate refused %d requests in all", self._refused)

    def _serve(self) -> None:
        while not self._closed:
            try:
                conn, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            if not self._places.acquire(blocking=False):
                conn.close()  # full: dropped at once, never queued
                continue
            threading.Thread(target=self._held, args=(conn,), daemon=True).start()

    def _held(self, conn: socket.socket) -> None:
        try:
            self._handle(conn)
        finally:
            self._places.release()

    def _handle(self, conn: socket.socket) -> None:
        head = b""
        deadline = time.monotonic() + HEAD_SECONDS
        try:
            while b"\r\n\r\n" not in head and len(head) < HEAD_MAX:
                if (left := deadline - time.monotonic()) <= 0:
                    break
                conn.settimeout(left)
                if not (chunk := conn.recv(1024)):
                    break
                head += chunk
        except TimeoutError:
            pass  # refused below, like any head that did not end
        except OSError:
            conn.close()
            return
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        target = self._open(line) if b"\r\n\r\n" in head else None
        if target is None:
            with self._count:
                self._refused += 1
                first = self._refused == 1
            if first:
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
