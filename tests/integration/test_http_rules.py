"""Seam 1: request rules, headers, static files."""

import hashlib
import re
from pathlib import Path

from tests.conftest import App

SHEET = "0123456789ab"
PAGE = "ba9876543210"
RENAME = f"/api/sheets/{SHEET}"


def test_mutating_request_needs_json_content_type(app: App) -> None:
    wrong: list[dict[str, str | None]] = [{"Content-Type": "text/plain"}, {"Content-Type": None}]
    for headers in wrong:
        reply = app.client.request("POST", "/api/sheets", raw=b"{}", headers=headers)
        assert reply.status == 415
    assert (
        app.client.request("DELETE", f"/api/sheets/{SHEET}", headers={"Content-Type": None}).status
        == 415
    )
    # JSON with a charset parameter is still JSON
    ok = app.client.request(
        "POST",
        "/api/sheets",
        raw=b"{}",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    assert ok.status == 201


def test_body_route_without_content_length_is_411(app: App) -> None:
    head = f"PATCH {RENAME} HTTP/1.0\r\nContent-Type: application/json\r\n\r\n"
    status, _ = app.raw(head.encode())
    assert status == 411


def test_body_over_20_mb_is_413(app: App) -> None:
    head = (
        f"PATCH {RENAME} HTTP/1.0\r\nContent-Type: application/json\r\n"
        f"Content-Length: {20 * 1024 * 1024 + 1}\r\n\r\n"
    )
    status, _ = app.raw(head.encode())
    assert status == 413


def test_malformed_json_is_400(app: App) -> None:
    sheet = app.new_sheet()
    path = f"/api/sheets/{sheet['id']}"
    for raw in (b"{", b'{"name": NaN}', b'{"name": Infinity}', b"\xff\xfe", b"[" * 100000):
        assert app.client.request("PATCH", path, raw=raw).status == 400


def test_no_cors_headers_and_no_cache(app: App) -> None:
    for path in ("/api/sheets", "/", "/api/sheets/0123456789ab", "/nope"):
        reply = app.client.get(path)
        assert reply.headers["cache-control"] == "no-cache"
        assert not [h for h in reply.headers if h.startswith("access-control-")]
    reply = app.client.request("OPTIONS", "/api/sheets")
    assert not [h for h in reply.headers if h.startswith("access-control-")]
    assert reply.status >= 400


def test_static_index_is_served(app: App) -> None:
    reply = app.client.get("/")
    assert reply.status == 200
    assert reply.headers["content-type"].startswith("text/html")
    assert b"Ink Pad" in reply.body
    assert app.client.get("/index.html").body == reply.body


def test_static_path_traversal_is_404(app: App) -> None:
    for path in (
        "/../pyproject.toml",
        "/%2e%2e/pyproject.toml",
        "/..%2fpyproject.toml",
        "//etc/passwd",
        "/%00",
        "/missing.js",
        "/../web/index.html/../../pyproject.toml",
    ):
        assert app.client.get(path).status == 404, path


def test_index_links_scripts_and_styles_by_content_hash(app: App) -> None:
    """A proxy may keep app.js for hours; a new hash in the uncached index fetches the new one."""
    web = Path(__file__).resolve().parents[2] / "web"
    body = app.client.get("/").body
    for name in ("app.js", "app.css"):
        stamp = hashlib.sha256((web / name).read_bytes()).hexdigest()[:12]
        assert f'"{name}?v={stamp}"'.encode() in body
        assert not re.search(rf'"{re.escape(name)}"'.encode(), body)
        assert app.client.get(f"/{name}?v={stamp}").body == (web / name).read_bytes()
