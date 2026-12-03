"""Seam: POST /api/debug-log saves the page's input log as a file under data/debug."""

import json
from typing import Any

from tests.conftest import App

BODY: dict[str, Any] = {
    "log": [{"t": 0.0, "msg": "pointerdown"}],
    "ua": "test",
    "viewport": {"w": 820, "h": 1180},
}


def files(app: App) -> list[str]:
    return sorted(p.name for p in (app.data / "debug").iterdir())


def test_save_writes_a_file_and_names_it(app: App) -> None:
    reply = app.client.post("/api/debug-log", BODY)
    assert reply.status == 201, reply.body
    name = reply.json["file"]
    assert name.endswith(".json")
    assert files(app) == [name]
    assert json.loads((app.data / "debug" / name).read_text("utf-8")) == BODY


def test_bad_bodies_answer_400(app: App) -> None:
    assert app.client.post("/api/debug-log", ["x"]).status == 400
    assert app.client.post("/api/debug-log", {"log": "x", "ua": "a", "viewport": {}}).status == 400
    assert app.client.post("/api/debug-log", {"log": [], "ua": 1, "viewport": {}}).status == 400
    assert app.client.post("/api/debug-log", {"ua": "a", "viewport": {}}).status == 400
    assert app.client.post("/api/debug-log").status == 400
    raw = b"{nope"
    status, _ = app.raw(
        b"POST /api/debug-log HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n".encode()
        + raw
    )
    assert status == 400
    assert not (app.data / "debug").exists() or files(app) == []


def test_a_body_over_256_kib_answers_413(app: App) -> None:
    big = {"log": ["x" * 1000] * 300, "ua": "a", "viewport": {}}
    assert app.client.post("/api/debug-log", big).status == 413
    assert not (app.data / "debug").exists() or files(app) == []


def test_needs_the_json_content_type(app: App) -> None:
    status, _ = app.raw(
        b"POST /api/debug-log HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: text/plain\r\n"
        b"Content-Length: 2\r\nConnection: close\r\n\r\n{}"
    )
    assert status == 415


def test_only_the_newest_50_files_are_kept(app: App) -> None:
    names = [app.client.post("/api/debug-log", BODY).json["file"] for _ in range(53)]
    assert len(set(names)) == 53
    assert files(app) == sorted(names)[-50:]
