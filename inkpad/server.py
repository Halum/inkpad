"""Thin HTTP adapter over the store, plus static files for the page app."""

import hashlib
import http.cookies
import ipaddress
import json
import logging
import mimetypes
import os
import posixpath
import re
import socket
import threading
from collections.abc import Callable, Iterable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from inkpad import members as registry
from inkpad.agent import LimitError
from inkpad.base import (
    ConflictError,
    InvalidError,
    NotFoundError,
    QuotaError,
    StoreError,
    UnauthorizedError,
    UnsupportedError,
    open_regular,
    parse_json,
)
from inkpad.members import COOKIE, SESSION_SECONDS, Members, Spaces
from inkpad.placed import FILES as PLACED_FILES
from inkpad.render import BENGALI_FONT, FONT
from inkpad.store import Folder, Store

log = logging.getLogger("inkpad")

APP_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_BODY = 20 * 1024 * 1024
DEBUG_PATH = "/api/debug-log"
MAX_DEBUG_BODY = 256 * 1024
FONTS = {"/fonts/" + f.name: f for f in (FONT, BENGALI_FONT)}  # the font files the canvas loads
# Types the standard library may not know on every Python version.
EXTRA_TYPES = {".webmanifest": "application/manifest+json", ".ico": "image/x-icon"}
CONTENT_LENGTH_RE = re.compile(r"[0-9]{1,10}")
HOST_RE = re.compile(r"(?:\[(?P<v6>[^\]]+)\]|(?P<name>[^:\[\]]+))(?::[0-9]{1,5})?")
ID = "[0-9a-f]{12}"
FILE_RE = re.compile(
    rf"/files/(?P<sheet>{ID})/(?P<name>bg-{ID}\.(?:png|jpg)|{PLACED_FILES})"  # no other name
)
# The two mutating routes that are not JSON (agent ADRs 0041 and 0058): matched before the JSON
# check.
RECORDING_PATH = re.compile(rf"/api/sheets/(?P<sheet>{ID})/recorders/(?P<recorder>{ID})/recording")
RECORDING_TYPES = {"audio/mp4": "m4a", "audio/webm": "webm", "audio/ogg": "ogg"}
MAX_RECORDING = 50 * 1024 * 1024
PHOTO_PATH = re.compile(rf"/api/sheets/(?P<sheet>{ID})/cameras/(?P<camera>{ID})/photos")
PHOTO_TYPES = {"image/jpeg": "jpeg", "image/png": "png", "image/webp": "webp"}
MAX_PHOTO = 25 * 1024 * 1024
RANGE_RE = re.compile(
    r"bytes=(\d{0,15})-(\d{0,15})"
)  # one range; anything else gets the whole file
AUDIO_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
}
LOGIN_PAGE = "login.html"
# What the login page needs, served without a session; every other path needs one.
OPEN_FILES = {"/login.js", "/app.css", "/favicon.ico", "/manifest.webmanifest"}
OPEN_PREFIXES = ("/icons/",)
LOCKED_PREFIXES = ("/api/", "/files/", "/fonts/")  # answer 401 JSON, never the login page
CHUNK = 64 * 1024

Handler = Callable[[re.Match[str], object], tuple[int, object]]
Route = tuple[str, re.Pattern[str], Handler, bool]


def _obj(body: object) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise InvalidError("body must be a JSON object")
    return body


def host_only(value: str) -> str | None:
    """The host name of a Host header with its port removed, or None if malformed."""
    match = HOST_RE.fullmatch(value.strip())
    if match is None:
        return None
    return (match["v6"] or match["name"]).lower().rstrip(".")


def allowed_host_names(extra: Iterable[str] = ()) -> frozenset[str]:
    """Names (besides IP literals) a request may use in its Host header."""
    own = socket.gethostname().lower()
    names = {"localhost", own}
    if "." not in own:
        names.add(f"{own}.local")
    names.update(h.strip().lower().rstrip(".") for h in extra if h.strip())
    return frozenset(names)


def listed_names(extra: Iterable[str]) -> frozenset[str]:
    """The names of INKPAD_ALLOWED_HOSTS: reached over HTTPS through a proxy."""
    return frozenset(h.strip().lower().rstrip(".") for h in extra if h.strip())


def host_allowed(value: str, allowed: frozenset[str]) -> bool:
    host = host_only(value)
    if host is None:
        return False
    if host in allowed:
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def origin_ok(origin: str, host: str, allowed: frozenset[str], http_port: int) -> bool:
    """The page's own origin: http://<host>:<port> or https://<listed name> on 443."""
    parts = urlsplit(origin)
    origin_host = host_only(parts.netloc)
    try:
        port = parts.port
    except ValueError:
        return False
    if origin_host is None:
        return False
    if parts.scheme == "https":  # behind tailscale serve on 443, always a listed name
        return port in (None, 443) and origin_host in allowed
    # Unlike Host, an IP-literal Origin passes only when it is the address the page itself
    # used, so a page served from any other IP cannot connect.
    same_host = origin_host in allowed or origin_host == host_only(host)
    return parts.scheme == "http" and port == http_port and same_host


def session_token(cookie_header: str | None) -> str | None:
    """The login session token in a Cookie header, if there is one."""
    if not cookie_header:
        return None
    jar = http.cookies.SimpleCookie()
    try:
        jar.load(cookie_header)
    except http.cookies.CookieError:
        return None
    morsel = jar.get(COOKIE)
    return morsel.value if morsel else None


def session_cookie(token: str, max_age: int, secure: bool) -> str:
    """HttpOnly, SameSite=Strict, Path=/, no Domain; Secure when served over HTTPS (a listed
    name, reached through the proxy). Max-Age keeps it across app restarts."""
    cookie = f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}"
    return cookie + ("; Secure" if secure else "")


def make_handler(
    spaces: Spaces,
    app_dir: Path,
    allowed: frozenset[str],
    request_timeout: float,
    ws_port: int = 0,
    *,
    members: Members,
    listed: frozenset[str] = frozenset(),
) -> type[BaseHTTPRequestHandler]:
    root = app_dir.resolve()
    ctx = threading.local()  # the request handled by this thread: headers, session, cookie

    def own() -> Store:
        """The logged-in member's store: every route sees only that member's space."""
        return spaces.store(ctx.member)

    def route(method: str, pattern: str, fn: Handler, wants_body: bool = False) -> Route:
        return (method, re.compile(pattern), fn, wants_body)

    routes: list[Route] = [
        route("GET", "/api/config", lambda m, b: (200, {"wsPort": ws_port})),
        route("GET", "/api/me", lambda m, b: (200, spaces.profile(ctx.member))),
        route("POST", "/api/login", lambda m, b: (200, _logged_in(b)), wants_body=True),
        route("POST", "/api/logout", lambda m, b: (200, _logged_out())),
        route(
            "POST",
            "/api/device",
            lambda m, b: (200, {"ok": members.set_device(ctx.token, _obj(b).get("device"))}),
            wants_body=True,
        ),
        route(
            "POST",
            f"/api/sheets/(?P<sheet>{ID})/ask",
            lambda m, b: (202, {"state": spaces.ask(ctx.member, m["sheet"], b)}),
            wants_body=True,
        ),
        route(
            "POST",
            DEBUG_PATH,
            lambda m, b: (201, _debug_saved(b)),
            wants_body=True,
        ),
        route("GET", "/api/notebooks", lambda m, b: (200, own().list_notebooks())),
        route(
            "POST",
            "/api/notebooks",
            lambda m, b: (201, own().create_notebook(_obj(b).get("name"))),
            wants_body=True,
        ),
        route(
            "PUT",
            "/api/notebooks/open",
            lambda m, b: (200, own().open_notebook(_obj(b).get("notebook"))),
            wants_body=True,
        ),
        route(
            "PATCH",
            f"/api/notebooks/(?P<notebook>{ID})",
            lambda m, b: (200, own().rename_notebook(m["notebook"], _obj(b).get("name"))),
            wants_body=True,
        ),
        route(
            "DELETE",
            f"/api/notebooks/(?P<notebook>{ID})",
            lambda m, b: (200, _deleted(own().delete_notebook, m["notebook"])),
        ),
        route(
            "GET",
            f"/api/notebooks/(?P<notebook>{ID})/guide",
            lambda m, b: (200, own().read_guide(m["notebook"])),
        ),
        route(
            "PUT",
            f"/api/notebooks/(?P<notebook>{ID})/guide",
            lambda m, b: (200, own().write_guide(m["notebook"], _obj(b).get("guide"))),
            wants_body=True,
        ),
        route(
            "GET",
            "/api/folders",
            lambda m, b: (200, {"folders": own().list_folders(ctx.notebook)}),
        ),
        route(
            "POST",
            "/api/folders",
            lambda m, b: (201, _folder_created(_obj(b))),
            wants_body=True,
        ),
        route(
            "PATCH",
            f"/api/folders/(?P<folder>{ID})",
            lambda m, b: (200, own().rename_folder(m["folder"], _obj(b).get("name"))),
            wants_body=True,
        ),
        route(
            "GET",
            f"/api/folders/(?P<folder>{ID})",
            lambda m, b: (200, own().folder_contents(m["folder"])),
        ),
        route(
            "DELETE",
            f"/api/folders/(?P<folder>{ID})",
            lambda m, b: (200, _deleted(own().delete_folder, m["folder"])),
        ),
        route(
            "PUT",
            f"/api/folders/(?P<folder>{ID})/parent",
            lambda m, b: (
                200,
                own().move_folder(m["folder"], _required(b, "parent"), _obj(b).get("notebook")),
            ),
            wants_body=True,
        ),
        route(
            "PUT",
            f"/api/sheets/(?P<sheet>{ID})/folder",
            lambda m, b: (
                200,
                own().set_sheet_folder(m["sheet"], _required(b, "folder"), _obj(b).get("notebook")),
            ),
            wants_body=True,
        ),
        route(
            "PUT",
            f"/api/sheets/(?P<sheet>{ID})/position",
            lambda m, b: (200, _position_saved(m["sheet"], _obj(b))),
            wants_body=True,
        ),
        route(
            "PUT",
            "/api/order",
            lambda m, b: (200, _order_saved(_obj(b))),
            wants_body=True,
        ),
        route(
            "GET",
            "/api/sheets",
            lambda m, b: (200, spaces.sheet_list(ctx.member, ctx.notebook)),
        ),
        route(
            "PUT",
            f"/api/sheets/(?P<sheet>{ID})/public",
            lambda m, b: (
                200,
                spaces.store_if_admin(ctx.member).set_public(m["sheet"], _obj(b).get("public")),
            ),
            wants_body=True,
        ),
        route(
            "PUT",
            f"/api/sheets/(?P<sheet>{ID})/done",
            lambda m, b: (200, own().set_done(m["sheet"], _obj(b).get("done"))),
            wants_body=True,
        ),
        route(
            "POST",
            f"/api/sheets/(?P<sheet>{ID})/copy",
            lambda m, b: (201, spaces.copy_sheet(ctx.member, m["sheet"], _sheet_fields(b)[1])),
            wants_body=True,
        ),
        route(
            "POST",
            f"/api/folders/(?P<folder>{ID})/copy",
            lambda m, b: (201, spaces.copy_folder(ctx.member, m["folder"], _sheet_fields(b)[1])),
            wants_body=True,
        ),
        route(
            "PUT",
            f"/api/folders/(?P<folder>{ID})/public",
            lambda m, b: (
                200,
                spaces.store_if_admin(ctx.member).set_folder_public(
                    m["folder"], _obj(b).get("public")
                ),
            ),
            wants_body=True,
        ),
        route(
            "POST",
            "/api/sheets",
            lambda m, b: (201, own().create_sheet(*_sheet_fields(b))),
            wants_body=True,
        ),
        route(
            "GET",
            f"/api/sheets/(?P<sheet>{ID})",
            lambda m, b: (200, spaces.sheet(ctx.member, m["sheet"])),
        ),
        route(
            "PATCH",
            f"/api/sheets/(?P<sheet>{ID})",
            lambda m, b: (200, own().rename_sheet(m["sheet"], _obj(b).get("name"))),
            wants_body=True,
        ),
        route(
            "DELETE",
            f"/api/sheets/(?P<sheet>{ID})",
            lambda m, b: (200, _deleted(own().delete_sheet, m["sheet"])),
        ),
        route(
            "POST",
            f"/api/sheets/(?P<sheet>{ID})/pages",
            lambda m, b: (
                200,
                own().add_page(m["sheet"], _obj(b).get("after") if b is not None else None),
            ),
        ),
        route(
            "DELETE",
            f"/api/sheets/(?P<sheet>{ID})/pages/(?P<page>{ID})",
            lambda m, b: (200, own().delete_page(m["sheet"], m["page"])),
        ),
        route(
            "DELETE",
            f"{PHOTO_PATH.pattern}/(?P<photo>{ID})",
            lambda m, b: (
                200,
                _deleted(spaces.delete_photo, ctx.member, m["sheet"], m["camera"], m["photo"]),
            ),
        ),
        route(
            "GET",
            f"/api/sheets/(?P<sheet>{ID})/pages/(?P<page>{ID})/ink",
            lambda m, b: (200, own().get_ink(m["sheet"], m["page"])),
        ),
        # Ink is written only over the socket. A v1 tab treats 404 as "page deleted" and drops
        # its unsaved copy, so the old PUT /png path stays known and answers 405 like PUT /ink.
        route("-", f"/api/sheets/(?P<sheet>{ID})/pages/(?P<page>{ID})/png", lambda m, b: (405, {})),
    ]

    # The admin page's endpoints: for any other member they do not exist (404 like a missing route).
    admin_routes: list[Route] = [
        route(
            "GET",
            "/api/members",
            lambda m, b: (200, {"members": spaces.member_stats()}),
        ),
        route(
            "POST",
            "/api/members",
            lambda m, b: (201, _registry(lambda: registry.new_member(spaces.root, _name(b)))),
            wants_body=True,
        ),
        route(
            "POST",
            f"/api/members/(?P<member>{ID})/key",
            lambda m, b: (200, {"key": _rekeyed(m["member"])}),
        ),
        route(
            "PATCH",
            f"/api/members/(?P<member>{ID})",
            lambda m, b: (
                200,
                _registry(lambda: registry.rename_member(spaces.root, m["member"], _name(b))),
            ),
            wants_body=True,
        ),
        route(
            "DELETE",
            f"/api/members/(?P<member>{ID})",
            lambda m, b: (200, _member_removed(m["member"])),
        ),
    ]

    def _registry[T](change: Callable[[], T]) -> T:
        """A change to the members registry: an unknown member is not found, a refusal invalid."""
        try:
            return change()
        except LookupError as exc:
            raise NotFoundError("not found") from exc
        except ValueError as exc:
            raise InvalidError(str(exc)) from exc

    def _rekeyed(member_id: str) -> str:
        ctx.secret = True
        return _registry(lambda: registry.replace_key(spaces.root, member_id))

    def _name(body: object) -> object:
        ctx.secret = True
        return _obj(body).get("name")

    def _member_removed(member_id: str) -> dict[str, bool]:
        _registry(lambda: registry.remove_member(spaces.root, member_id))
        return {"ok": True}

    def _is_admin() -> bool:
        try:
            return bool(spaces.profile(ctx.member)["admin"])
        except NotFoundError:
            return False

    def _secure() -> bool:
        return host_only(ctx.headers.get("Host") or "") in listed

    def _logged_in(body: object) -> dict[str, bool]:
        token = members.login(_obj(body).get("key"))
        ctx.cookie = session_cookie(token, SESSION_SECONDS, _secure())
        return {"ok": True}

    def _logged_out() -> dict[str, bool]:
        members.logout(ctx.token)
        ctx.cookie = session_cookie("", 0, _secure())
        return {"ok": True}

    def _debug_saved(body: object) -> dict[str, str]:
        """Only the admin's debug logs keep the browser string: nothing personal of a member."""
        ua_ok = isinstance(body, dict) and isinstance(body.get("ua"), str)
        if ua_ok and isinstance(body, dict) and not spaces.profile(ctx.member)["admin"]:
            body = {k: v for k, v in body.items() if k != "ua"}
        return own().save_debug_log(body)

    def _required(body: object, key: str) -> object:
        fields = _obj(body)
        if key not in fields:
            raise InvalidError(f"{key} is required (a folder id or null)")
        return fields[key]

    def _order_saved(fields: dict[str, Any]) -> dict[str, bool]:
        own().set_order(fields.get("list"), fields.get("ids"), fields.get("notebook"))
        return {"ok": True}

    def _position_saved(sheet_id: str, fields: dict[str, Any]) -> dict[str, bool]:
        own().set_position(sheet_id, fields.get("page"), fields.get("y"))
        return {"ok": True}

    def _sheet_fields(body: object) -> tuple[object, object]:
        fields = _obj(body) if body is not None else {}
        return fields.get("name"), fields.get("notebook")

    def _folder_created(fields: dict[str, Any]) -> Folder:
        return own().create_folder(
            fields.get("name"), parent=fields.get("parent"), notebook=fields.get("notebook")
        )

    def _deleted(delete: Callable[..., None], *ids: str) -> dict[str, bool]:
        delete(*ids)
        return {"ok": True}

    class RequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "InkPad"
        timeout = request_timeout  # a stalled client must not pin a thread forever

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            log.info("%s %s", self.address_string(), format % args)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_PATCH(self) -> None:
            self._handle("PATCH")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def do_OPTIONS(self) -> None:
            self._json(405, {"error": "method not allowed"})

        def do_HEAD(self) -> None:
            self._json(405, {"error": "method not allowed"})

        def send_error(
            self, code: int, message: str | None = None, explain: str | None = None
        ) -> None:
            if self.request_version == "HTTP/0.9":  # stdlib omits headers for 0.9
                self.request_version = "HTTP/1.0"
            self._json(code, {"error": message or HTTPStatus(code).phrase})

        # -- plumbing -------------------------------------------------------

        def _head(
            self, status: int, ctype: str, length: int, extra: dict[str, str] | None = None
        ) -> None:
            """The headers every answer shares, so none can miss the agent marker."""
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            # An answer holding a member key is never stored; every other answer revalidates.
            secret = getattr(ctx, "secret", False)
            self.send_header("Cache-Control", "no-store" if secret else "no-cache")
            if cookie := getattr(ctx, "cookie", None):
                self.send_header("Set-Cookie", cookie)
            self.end_headers()

        def _send(self, status: int, ctype: str, data: bytes) -> None:
            self._head(status, ctype, len(data))
            self.wfile.write(data)

        def _json(self, status: int, payload: object) -> None:
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._send(status, "application/json; charset=utf-8", data)

        def _handle(self, method: str) -> None:
            try:
                host = self.headers.get("Host")
                if host is not None and not host_allowed(host, allowed):
                    self._json(421, {"error": "unexpected Host header"})
                    return
                path = urlsplit(self.path).path
                ctx.headers, ctx.cookie, ctx.secret = self.headers, None, False
                asked = parse_qs(urlsplit(self.path).query).get("notebook")
                ctx.notebook = asked[-1] if asked else None  # ?notebook= on the two lists
                ctx.token = session_token(self.headers.get("Cookie"))
                session = members.session(ctx.token)
                ctx.member = session.member if session else None
                if session and session.refreshed:  # the browser keeps it 90 more days
                    ctx.cookie = session_cookie(ctx.token or "", SESSION_SECONDS, _secure())
                if session is None and not self._open(method, posixpath.normpath(unquote(path))):
                    if method == "GET" and not path.startswith(LOCKED_PREFIXES):
                        self._login_page()
                    else:
                        self._json(401, {"error": "log in first"})
                    return
                if path.startswith("/api/"):
                    self._api(method, path)
                elif path.startswith("/files/") and method == "GET":
                    self._file(path)
                elif path in FONTS and method == "GET":
                    self._send(200, "font/ttf", FONTS[path].read_bytes())  # exact paths, ADR 0024
                elif method == "GET":
                    self._static(path)
                else:
                    self._json(405, {"error": "method not allowed"})
            except ConnectionError:
                # The client left mid-reply (tab closed, reload, Wi-Fi drop); nobody to answer.
                log.debug("client disconnected during %s %s", method, self.path)
                self.close_connection = True
            except Exception:
                log.exception("unhandled error")
                self._json(500, {"error": "internal error"})

        @staticmethod
        def _open(method: str, path: str) -> bool:
            """The login page, the login endpoint and the files the login page loads."""
            if method == "POST":
                return path == "/api/login"
            return method == "GET" and (path in OPEN_FILES or path.startswith(OPEN_PREFIXES))

        def _login_page(self) -> None:
            body = _stamp_assets((root / LOGIN_PAGE).read_bytes(), root)
            self._send(200, "text/html; charset=utf-8", body)

        def _api(self, method: str, path: str) -> None:
            if method == "POST" and (upload := RECORDING_PATH.fullmatch(path)):
                self._upload(upload)
                return
            if method == "POST" and (upload := PHOTO_PATH.fullmatch(path)):
                self._photo(upload)
                return
            table = routes + admin_routes if _is_admin() else routes
            found = [(r, m) for r in table if (m := r[1].fullmatch(path))]
            if not found:
                self._json(404, {"error": "not found"})
                return
            hit = next(((r, m) for r, m in found if r[0] == method), None)
            if hit is None:
                self._json(405, {"error": "method not allowed"})
                return
            (_, _, fn, wants_body), match = hit
            raw = b""
            if method != "GET":
                length_header = self.headers.get("Content-Length")
                if length_header is not None:
                    if not CONTENT_LENGTH_RE.fullmatch(length_header):
                        self._json(400, {"error": "bad Content-Length"})
                        return
                    if int(length_header) > (MAX_DEBUG_BODY if path == DEBUG_PATH else MAX_BODY):
                        self._json(413, {"error": "body too large"})
                        return
                    try:
                        raw = self.rfile.read(int(length_header))
                    except TimeoutError:
                        self._json(408, {"error": "request timed out"})
                        return
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype != "application/json":
                    self._json(415, {"error": "Content-Type must be application/json"})
                    return
                if wants_body and length_header is None:
                    self._json(411, {"error": "Content-Length required"})
                    return
            self._answer(method, path, lambda: fn(match, parse_json(raw) if raw else None))

        def _upload_head(
            self, types: dict[str, str], limit: int, too_big: str
        ) -> tuple[str, int] | None:
            """The checks a non-JSON upload passes before its body is read, in agent ADR 0041's
            order: 403 Origin, 415 Content-Type, 411 and 400 Content-Length, 413 over the limit.
            Returns the type's short name and the length, or None once it has answered."""
            origin = self.headers.get("Origin")
            port = cast("tuple[str, int]", self.server.server_address)[1]
            if origin is not None and not origin_ok(
                origin, self.headers.get("Host") or "", allowed, int(port)
            ):
                self._json(403, {"error": "forbidden"})
                return None
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            kind = types.get(ctype)
            if kind is None:
                self._json(415, {"error": "Content-Type must be " + _either(list(types))})
                return None
            length = self.headers.get("Content-Length")
            if length is None:
                self._json(411, {"error": "Content-Length required"})
                return None
            if not CONTENT_LENGTH_RE.fullmatch(length):
                self._json(400, {"error": "bad Content-Length"})
                return None
            if int(length) > limit:
                self._json(413, {"error": too_big})
                return None
            return kind, int(length)

        def _photo(self, match: re.Match[str]) -> None:
            """A photo upload: an image/* body, never JSON (agent ADR 0058)."""
            head = self._upload_head(PHOTO_TYPES, MAX_PHOTO, "a photo can be at most 25 MB")
            if head is None:
                return
            kind, size = head

            def save() -> tuple[int, object]:
                photo = spaces.save_photo(
                    ctx.member,
                    match["sheet"],
                    match["camera"],
                    kind=kind,
                    body=self.rfile,
                    length=size,
                )
                return 201, {"photo": photo}

            try:
                self._answer("POST", match[0], save)
            except TimeoutError:
                self._json(408, {"error": "request timed out"})

        def _upload(self, match: re.Match[str]) -> None:
            """A recording upload: an audio/* body, never JSON (agent ADR 0041)."""
            head = self._upload_head(
                RECORDING_TYPES, MAX_RECORDING, "a recording can be at most 50 MB"
            )
            if head is None:
                return
            ext, size = head
            lang = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get("lang", [])
            if lang not in (["de"], ["en"]):
                self._json(400, {"error": "lang must be de or en"})
                return
            sheet_id, recorder_id = match["sheet"], match["recorder"]

            def save() -> tuple[int, object]:
                state = spaces.save_recording(
                    ctx.member,
                    sheet_id,
                    recorder_id,
                    lang=lang[0],
                    ext=ext,
                    body=self.rfile,
                    length=size,
                )
                return 202, {"state": state}

            try:
                self._answer("POST", match[0], save)
            except TimeoutError:
                self._json(408, {"error": "request timed out"})

        def _answer(self, method: str, path: str, call: Callable[[], tuple[int, object]]) -> None:
            """Run a route and answer with its status, or the status its store error maps to."""
            try:
                status, payload = call()
            except NotFoundError as exc:
                self._json(404, {"error": str(exc)})
            except ConflictError as exc:
                self._json(409, {"error": str(exc)})
            except InvalidError as exc:
                self._json(400, {"error": str(exc)})
            except LimitError as exc:
                self._json(429, {"error": str(exc)})
            except QuotaError as exc:
                self._json(413, {"error": str(exc)})
            except UnsupportedError as exc:
                self._json(415, {"error": str(exc)})
            except UnauthorizedError as exc:
                self._json(401, {"error": str(exc)})
            except StoreError as exc:
                log.error("store error on %s %s: %s", method, path, exc)  # noqa: TRY400
                self._json(500, {"error": str(exc)})
            else:
                self._json(status, payload)

        def _file(self, path: str) -> None:
            match = FILE_RE.fullmatch(path)
            try:
                if match is None:
                    raise NotFoundError("not found")
                target = spaces.file(ctx.member, match["sheet"], match["name"])
                if target.suffix in AUDIO_TYPES:
                    self._audio(target)
                    return
                with open_regular(target) as handle:  # never a link, FIFO or socket (ADR 0038)
                    body = handle.read()
                ctype = "image/png" if target.suffix == ".png" else "image/jpeg"
                background = target.name.startswith("bg-")
                extra = None if background else {"X-Content-Type-Options": "nosniff"}
                self._head(200, ctype, len(body), extra)
                self.wfile.write(body)
            except (StoreError, OSError):
                self._json(404, {"error": "not found"})

        def _head_audio(
            self, status: int, target: Path, length: int, extra: dict[str, str]
        ) -> None:
            self._head(
                status,
                AUDIO_TYPES[target.suffix],
                length,
                {"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff", **extra},
            )

        def _audio(self, target: Path) -> None:
            """Stream a page's audio from disk; iPad Safari needs real 206 answers (ADR 0027)."""
            with open_regular(target) as handle:
                size = os.fstat(handle.fileno()).st_size
                first, last, status = 0, size - 1, 200
                spec = RANGE_RE.fullmatch(self.headers.get("Range", "").strip())
                if spec and (spec[1] or spec[2]):
                    if spec[1]:
                        first = int(spec[1])
                        last = min(int(spec[2]), size - 1) if spec[2] else size - 1
                    else:  # the last n bytes
                        first = max(size - int(spec[2]), 0)
                    if first > last or first >= size or (not spec[1] and int(spec[2]) == 0):
                        self._head_audio(416, target, 0, {"Content-Range": f"bytes */{size}"})
                        return
                    status = 206
                extra = {"Content-Range": f"bytes {first}-{last}/{size}"} if status == 206 else {}
                self._head_audio(status, target, last - first + 1, extra)
                handle.seek(first)
                left = last - first + 1
                while left > 0 and (chunk := handle.read(min(CHUNK, left))):
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def _static(self, path: str) -> None:
            rel = unquote(path).lstrip("/") or "index.html"
            try:
                target = (root / rel).resolve()
            except (OSError, ValueError):
                self._json(404, {"error": "not found"})
                return
            if not target.is_relative_to(root) or not target.is_file():
                self._json(404, {"error": "not found"})
                return
            ctype = (
                EXTRA_TYPES.get(target.suffix.lower())
                or mimetypes.guess_type(target.name)[0]
                or "application/octet-stream"
            )
            if ctype.startswith("text/"):
                ctype += "; charset=utf-8"
            body = target.read_bytes()
            if target == root / "index.html":
                body = _stamp_assets(body, root)
            self._send(200, ctype, body)

    return RequestHandler


def _either(names: list[str]) -> str:
    """ "a, b or c"."""
    return ", ".join(names[:-1]) + " or " + names[-1]


def _stamp_assets(html: bytes, root: Path) -> bytes:
    """Link app.js and app.css with a hash of their content.

    The proxy in front may tell browsers to keep scripts and styles for hours whatever
    Cache-Control says; index.html is not kept, so a new hash makes a device fetch the new code.
    """
    for name in ("app.js", "app.css", "login.js"):
        path = root / name
        if path.is_file():
            stamp = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
            for attr in ('src="', 'href="'):
                old = f'{attr}{name}"'.encode()
                html = html.replace(old, f'{attr}{name}?v={stamp}"'.encode())
    return html


def make_server(
    spaces: Spaces,
    host: str,
    port: int,
    app_dir: Path = APP_DIR,
    *,
    allowed_hosts: Iterable[str] = (),
    timeout: float = 30.0,
    ws_port: int = 0,
    members: Members,
) -> ThreadingHTTPServer:
    handler = make_handler(
        spaces,
        app_dir,
        allowed_host_names(allowed_hosts),
        timeout,
        ws_port,
        members=members,
        listed=listed_names(allowed_hosts),
    )
    return ThreadingHTTPServer((host, port), handler)
