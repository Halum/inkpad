"""The two-way WebSocket: marks pushed to open sheets, stroke ops saved and forwarded."""

import contextlib
import json
import logging
import os
import threading
import time
from collections import deque
from http import HTTPStatus
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlsplit

from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response
from websockets.sync.server import Server, ServerConnection, serve

from inkpad.members import Members, Spaces
from inkpad.server import host_allowed, host_only, session_token
from inkpad.store import (
    ID_RE,
    InvalidError,
    Json,
    NotFoundError,
    QuotaError,
    Store,
    StoreError,
    parse_draw,
    parse_json,
)

log = logging.getLogger("inkpad")


class Room(NamedTuple):
    """Devices meet only inside one member's space: one member, one sheet."""

    member: str
    sheet: str


WATCH_SECONDS = 0.5
MAX_MESSAGE = 256 * 1024  # one stroke at the 5000-point limit is about 125 KB
MAX_CONNECTIONS = 32  # two threads and one fd each; Sajjad needs a handful
MAX_OUTBOUND = 64  # messages waiting for one device; past this it is closed and catches up

DRAWS_PER_SECOND = 120  # per connection: two frames of a 60 Hz pen, past it draws are dropped
DRAW_BURST = 30  # a short burst above the rate is fine

Stamp = tuple[int, int] | None  # (mtime_ns, inode) of a watched file, None when absent


LOGGED_OUT = 4401  # close code: the session ended; the page reloads into the login page


class Subscriber:
    """One open socket: its own queue and sender thread, so a slow device delays nobody else."""

    def __init__(self, conn: ServerConnection) -> None:
        self.conn = conn
        self._out: deque[tuple[str, bool]] = deque()  # (text, is a draw)
        self._tokens = float(DRAW_BURST)
        self._refilled = time.monotonic()
        self._cond = threading.Condition()
        self._overflow = False
        self._closing = False
        self._close_code = 1000
        self._stopped = False
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def allow_draw(self) -> bool:
        """Token bucket for the draws this device sends; only its own thread calls it."""
        now = time.monotonic()
        self._tokens = min(DRAW_BURST, self._tokens + (now - self._refilled) * DRAWS_PER_SECOND)
        self._refilled = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True

    def put(self, text: str, *, draw: bool = False) -> None:
        """Queue a message. A full queue drops draws first (they are never saved or worth a
        close); only when ops alone still do not fit is the device closed."""
        with self._cond:
            if self._overflow or self._stopped:
                return
            if len(self._out) >= MAX_OUTBOUND:
                if draw:
                    return
                self._out = deque(m for m in self._out if not m[1])
            if len(self._out) >= MAX_OUTBOUND:
                self._overflow = True
                self._out.clear()
            else:
                self._out.append((text, draw))
            self._cond.notify()

    def finish(self, code: int = 1000) -> None:
        """Send what is queued, then close the socket with the code."""
        with self._cond:
            self._closing = True
            self._close_code = code
            self._cond.notify()
        self._thread.join(timeout=10)

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify()

    def _drain(self) -> None:
        with contextlib.suppress(ConnectionClosed):
            while True:
                with self._cond:
                    while not (self._out or self._overflow or self._closing or self._stopped):
                        self._cond.wait()
                    if self._overflow:
                        code = 1013  # try again later: the reconnect catches up
                    elif self._out:
                        code = 0
                        text = self._out.popleft()[0]
                    elif self._closing:
                        code = self._close_code
                    else:
                        return
                if code:
                    self.conn.close(code)
                    return
                self.conn.send(text)


class LiveServer:
    """A websockets server; each connection's own thread reads its ops and watches its sheet."""

    def __init__(
        self,
        spaces: Spaces,
        host: str,
        port: int,
        allowed: frozenset[str],
        http_port: int = 0,
        *,
        members: Members,
    ) -> None:
        self.spaces = spaces
        self.members = members
        spaces.listener = self._agent_changed
        self.allowed = allowed
        self.http_port = http_port  # the page's own port, for the Origin check
        self._hub: dict[Room, set[Subscriber]] = {}
        self._hub_lock = threading.Lock()  # taken inside the store lock, never the other way
        self.server: Server = serve(
            self._handle,
            host,
            port,
            process_request=self._check,
            max_size=MAX_MESSAGE,
            max_queue=4,
            compression=None,
            open_timeout=3,  # a client that never finishes the handshake holds a thread
        )
        self.port: int = self.server.socket.getsockname()[1]

    def serve_forever(self) -> None:
        self.server.serve_forever()

    def shutdown(self) -> None:
        self.server.shutdown()

    def _check(self, conn: ServerConnection, request: Request) -> Response | None:
        """Refuse other sites' pages (cross-site WebSocket hijacking) and rebound host names."""
        host = request.headers.get("Host")
        origin = request.headers.get("Origin")
        if host is None or origin is None or not host_allowed(host, self.allowed):
            return conn.respond(HTTPStatus.FORBIDDEN, "forbidden\n")
        if not self._origin_ok(origin, host):
            return conn.respond(HTTPStatus.FORBIDDEN, "forbidden\n")
        member = self.members.member_of(session_token(request.headers.get("Cookie")))
        if not member or self._public_to(member, request.path):
            return conn.respond(HTTPStatus.FORBIDDEN, "forbidden\n")
        if len(self.server.connections) >= MAX_CONNECTIONS:
            return conn.respond(HTTPStatus.SERVICE_UNAVAILABLE, "too many connections\n")
        return None

    def _public_to(self, member: str, path: str) -> bool:
        """A member never gets a socket on the admin's public sheet: no draws, ops, marks,
        replies or device count reach them (agent ADR 0034)."""
        admin = self.spaces.admin()
        sheets = parse_qs(urlsplit(path).query).get("sheet", [])
        if member == admin or len(sheets) != 1 or not ID_RE.fullmatch(sheets[0]):
            return False
        return self.spaces.store(admin).is_public(sheets[0])

    def _origin_ok(self, origin: str, host: str) -> bool:
        """Only the page's own origin may write ink: http://<host>:<port> or https://<name>."""
        parts = urlsplit(origin)
        origin_host = host_only(parts.netloc)
        try:
            port = parts.port
        except ValueError:
            return False
        if origin_host is None:
            return False
        if parts.scheme == "https":  # behind tailscale serve on 443, always a listed name
            return port in (None, 443) and origin_host in self.allowed
        # Unlike Host, an IP-literal Origin passes only when it is the address the page itself
        # used, so a page served from any other IP cannot connect.
        same_host = origin_host in self.allowed or origin_host == host_only(host)
        return parts.scheme == "http" and port == self.http_port and same_host

    @staticmethod
    def _stamp(store: Store, sheet_id: str, name: str = "marks.json") -> Stamp:
        try:
            st = os.lstat(store.sheets / sheet_id / name)  # a link's target is never looked at
        except FileNotFoundError:
            return None
        return (st.st_mtime_ns, st.st_ino)

    @staticmethod
    def _marks(store: Store, sheet_id: str) -> Json | None:
        """The marks message, gone when the sheet was deleted, None when sheet.json is damaged."""
        try:
            marks = store.get_sheet(sheet_id)["marks"]
        except NotFoundError:
            return {"type": "gone"}
        except StoreError:
            return None  # keep the socket, the next change may fix it
        return {"type": "marks", "sheet": sheet_id, "marks": marks}

    def _handle(self, conn: ServerConnection) -> None:
        """Blocking here only ever delays this one client; websockets logs any crash."""
        token = session_token(conn.request.headers.get("Cookie")) if conn.request else None
        url = urlsplit(conn.request.path if conn.request else "")
        sheets = parse_qs(url.query).get("sheet", [])
        if url.path not in ("/ws", "/ws/") or len(sheets) != 1 or not ID_RE.fullmatch(sheets[0]):
            conn.close(1008, "expected /ws?sheet=<id>")
            return
        member = self.members.member_of(token)
        if member is None:  # ended between the handshake check and here
            conn.close(LOGGED_OUT)
            return
        with contextlib.suppress(ConnectionClosed):  # the client left: nothing to log
            self._serve(conn, Room(member, sheets[0]), token)

    @staticmethod
    def _pages(store: Store, sheet_id: str) -> list[Json] | None:
        try:
            return store.page_list(sheet_id)
        except StoreError:
            return None  # deleted or damaged: the marks check says which

    def _push_pages(
        self, sub: Subscriber, store: Store, sheet_id: str, seen: dict[str, Any]
    ) -> None:
        """Send `pages` when the sheet's page list differs from the last one this device got."""
        stamp = self._stamp(store, sheet_id, "sheet.json")
        if stamp == seen["stamp"]:
            return
        seen["stamp"] = stamp  # changes with every op too, so the list is compared, not the stamp
        listed = self._pages(store, sheet_id)
        if listed is not None and listed != seen["pages"]:
            seen["pages"] = listed
            sub.put(json.dumps({"type": "pages", "pages": listed}))

    @staticmethod
    def _agent_message(state: str, reply: Json | None) -> str:
        """The agent message; the reply field is there only when the last run left a reply."""
        return json.dumps({"type": "agent", "state": state, **({"reply": reply} if reply else {})})

    def _agent_changed(self, member: str, sheet_id: str, state: str, reply: Json | None) -> None:
        """Tell every device on the sheet what Claude is doing; called with no agent lock held."""
        text = self._agent_message(state, reply)
        with self._hub_lock:
            for sub in self._hub.get(Room(member, sheet_id), ()):
                sub.put(text)

    def _announce(self, room: Room) -> None:
        """Tell every device on the sheet how many connections are open; hub lock held."""
        subs = self._hub.get(room, set())
        text = json.dumps({"type": "count", "count": len(subs)})
        for sub in subs:
            sub.put(text)

    def _join(
        self, room: Room, sub: Subscriber, first: Json | None, pages: list[Json] | None
    ) -> None:
        """Register the device and send what it must know first; registered before the first
        message, so no op falls in between. A sheet that is not in the member's space is gone,
        exactly like a deleted one, and never counts as a device."""
        with self._hub_lock:
            if first == {"type": "gone"}:
                sub.put(json.dumps(first))
                return
            self._hub.setdefault(room, set()).add(sub)
            if first is not None:
                sub.put(json.dumps(first))
            if pages is not None:
                sub.put(json.dumps({"type": "pages", "pages": pages}))  # catches up a reconnect
            sub.put(self._agent_message(*self.spaces.agent(room.member).status(room.sheet)))
            self._announce(room)

    def _serve(self, conn: ServerConnection, room: Room, token: str | None) -> None:
        store, sheet_id = self.spaces.store(room.member), room.sheet
        stamp = self._stamp(store, sheet_id)  # before reading, so a change in between is pushed
        pages = self._pages(store, sheet_id)
        seen = {"stamp": self._stamp(store, sheet_id, "sheet.json"), "pages": pages}
        first = self._marks(store, sheet_id)
        sub = Subscriber(conn)
        self._join(room, sub, first, pages)
        try:
            if first == {"type": "gone"}:
                sub.finish()
                return
            next_check = time.monotonic() + WATCH_SECONDS
            while True:
                try:
                    raw = conn.recv(timeout=max(0.0, next_check - time.monotonic()))
                except TimeoutError:
                    pass
                else:
                    self._receive(sub, store, room, raw)
                if time.monotonic() < next_check:
                    continue  # wall-clock checks, so a stream of ops never starves the marks
                next_check = time.monotonic() + WATCH_SECONDS
                if (
                    self.members.member_of(token) != room.member
                ):  # logged out, key replaced, removed
                    sub.finish(LOGGED_OUT)
                    return
                gone = not (store.sheets / sheet_id / "sheet.json").exists()
                if not gone:
                    self._push_pages(sub, store, sheet_id, seen)
                new = self._stamp(store, sheet_id)
                if gone or new != stamp:
                    stamp = new
                    msg = self._marks(store, sheet_id)
                    if msg is not None:
                        sub.put(json.dumps(msg))
                    if msg == {"type": "gone"}:
                        sub.finish()
                        return
        finally:
            with self._hub_lock:
                subs = self._hub.get(room, set())
                subs.discard(sub)
                if not subs:
                    self._hub.pop(room, None)
                else:
                    self._announce(room)
            sub.stop()

    def _receive(self, sub: Subscriber, store: Store, room: Room, raw: str | bytes) -> None:
        """Apply one op: ack to the sender, the op to everyone else; a bad op gets an error."""
        msg: object = None
        sheet_id = room.sheet
        try:
            msg = parse_json(raw.encode() if isinstance(raw, str) else raw)
            if isinstance(msg, dict) and msg.get("type") == "draw":
                if sub.allow_draw():  # over the rate: dropped without a word
                    self._forward(room, parse_draw(msg), sub)
                return
            op_id = store.apply_op(sheet_id, msg, lambda op: self._forward(room, op, sub))
        except (InvalidError, NotFoundError) as exc:
            sub.put(json.dumps(_error(msg, str(exc))))
        except QuotaError as exc:  # the space is full: the device keeps the op until there is room
            sub.put(json.dumps(_error(msg, str(exc), retry=True)))
        except StoreError:  # not the op's fault: the device keeps it and sends it again
            sub.put(json.dumps(_error(msg, "not saved", retry=True)))
        except Exception:
            log.exception("op failed on sheet %s", sheet_id)
            sub.put(json.dumps(_error(msg, "internal error", retry=True)))
        else:
            sub.put(json.dumps({"type": "ack", "op": op_id}))

    def _forward(self, room: Room, op: Json, sender: Subscriber) -> None:
        text = json.dumps(op)
        draw = op["type"] == "draw"
        with self._hub_lock:
            for sub in self._hub.get(room, ()):
                if sub is not sender:
                    sub.put(text, draw=draw)


def _error(msg: object, reason: str, *, retry: bool = False) -> Json:
    """An error reply; it names the op id when that is well formed, never echoes the message.

    retry: the server failed to save a good op, so the device keeps it instead of dropping it.
    """
    reply: Json = {"type": "error", "error": reason}
    if retry:
        reply["retry"] = True
    op_id = msg.get("op") if isinstance(msg, dict) else None
    if isinstance(op_id, str) and ID_RE.fullmatch(op_id):
        reply["op"] = op_id
    return reply
