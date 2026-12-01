"""Seam 1: the install files (manifest, icons, favicon) and the index.html tags that link them."""

import io
import json
import re

import pytest
from PIL import Image

from tests.conftest import App

ICONS = {
    "/icons/icon-192.png": (192, 192),
    "/icons/icon-512.png": (512, 512),
    "/icons/icon-maskable-512.png": (512, 512),
    "/icons/apple-touch-icon.png": (180, 180),
    "/icons/favicon-32.png": (32, 32),
}


def test_manifest_is_served_as_manifest_json_with_the_install_fields(app: App) -> None:
    reply = app.client.get("/manifest.webmanifest")
    assert reply.status == 200
    assert reply.headers["content-type"].split(";")[0] == "application/manifest+json"
    manifest = json.loads(reply.body)
    assert manifest["id"] == "/"
    assert manifest["name"] == "Ink Pad"
    assert manifest["short_name"] == "Ink Pad"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    for key in ("background_color", "theme_color"):
        assert re.fullmatch(r"#[0-9a-f]{6}", manifest[key])
    icons = {(i["sizes"], i["purpose"]): i["src"] for i in manifest["icons"]}
    assert set(icons) == {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")}


def test_every_manifest_icon_is_served_as_a_png_of_its_size(app: App) -> None:
    manifest = json.loads(app.client.get("/manifest.webmanifest").body)
    for icon in manifest["icons"]:
        reply = app.client.get(icon["src"])
        assert reply.status == 200
        assert reply.headers["content-type"] == "image/png"
        side = int(icon["sizes"].split("x")[0])
        assert icon["type"] == "image/png"
        assert Image.open(io.BytesIO(reply.body)).size == (side, side)


@pytest.mark.parametrize(("path", "size"), ICONS.items())
def test_icon_files_are_png_of_the_right_size(app: App, path: str, size: tuple[int, int]) -> None:
    reply = app.client.get(path)
    assert reply.status == 200
    assert reply.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(reply.body)).size == size


def test_apple_touch_icon_is_opaque(app: App) -> None:
    """iOS fills transparency with black, so the home screen icon must have none."""
    image = Image.open(io.BytesIO(app.client.get("/icons/apple-touch-icon.png").body))
    assert image.convert("RGBA").getchannel("A").getextrema() == (255, 255)


def test_favicon_ico_is_served(app: App) -> None:
    reply = app.client.get("/favicon.ico")
    assert reply.status == 200
    assert reply.headers["content-type"] in ("image/x-icon", "image/vnd.microsoft.icon")
    assert Image.open(io.BytesIO(reply.body)).format == "ICO"


def test_index_links_the_manifest_icons_and_install_meta_tags(app: App) -> None:
    html = app.client.get("/").body.decode()
    for needle in (
        '<link rel="manifest" href="manifest.webmanifest">',
        '<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">',
        '<link rel="icon" href="favicon.ico" sizes="any">',
        '<link rel="icon" type="image/png" sizes="32x32" href="icons/favicon-32.png">',
        '<meta name="apple-mobile-web-app-title" content="Ink Pad">',
        '<meta name="apple-mobile-web-app-capable" content="yes">',
        '<meta name="mobile-web-app-capable" content="yes">',
    ):
        assert needle in html
    assert re.search(r'<meta name="theme-color" content="#[0-9a-f]{6}">', html)
    assert "viewport-fit=cover" in html


def test_no_service_worker_is_shipped(app: App) -> None:
    """Agent ADR 0023: offline caching could serve stale web files."""
    assert "serviceWorker" not in app.client.get("/app.js").body.decode()
