"""Seam: POST /api/debug-log saves the input log under data/debug, flagged logs under flags/."""

import json
from typing import Any

from tests.conftest import App

BODY: dict[str, Any] = {
    "log": [{"t": 0.0, "msg": "pointerdown"}],
    "ua": "test",
    "viewport": {"w": 820, "h": 1180},
}


def files(app: App) -> list[str]:
    return sorted(p.name for p in (app.root / "debug").iterdir())


def test_save_writes_a_file_and_names_it(app: App) -> None:
    reply = app.client.post("/api/debug-log", BODY)
    assert reply.status == 201, reply.body
    name = reply.json["file"]
    assert name.endswith(".json")
    assert files(app) == [name]
    assert json.loads((app.root / "debug" / name).read_text("utf-8")) == BODY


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
    assert not (app.root / "debug").exists() or files(app) == []


def test_a_body_over_256_kib_answers_413(app: App) -> None:
    big = {"log": ["x" * 1000] * 300, "ua": "a", "viewport": {}}
    assert app.client.post("/api/debug-log", big).status == 413
    assert not (app.root / "debug").exists() or files(app) == []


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


FLAG: dict[str, Any] = {"n": 1, "t": 5000.5, "at": "2026-12-03T10:00:00.000Z", "extra": "kept"}


def flag_files(app: App) -> list[str]:
    folder = app.root / "debug" / "flags"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_a_log_with_flags_is_saved_under_flags(app: App) -> None:
    body = {**BODY, "started": "2026-12-03T09:59:00.000Z", "flags": [FLAG]}
    reply = app.client.post("/api/debug-log", body)
    assert reply.status == 201, reply.body
    name = reply.json["file"]
    assert flag_files(app) == [name]
    assert files(app) == ["flags"]  # nothing else in data/debug
    assert json.loads((app.root / "debug" / "flags" / name).read_text("utf-8")) == body


def test_no_flags_or_an_empty_list_changes_nothing(app: App) -> None:
    plain = app.client.post("/api/debug-log", BODY).json["file"]
    empty = app.client.post("/api/debug-log", {**BODY, "flags": [], "started": "x"}).json["file"]
    assert files(app) == sorted([plain, empty])
    assert flag_files(app) == []


def test_only_the_newest_200_flag_files_are_kept(app: App) -> None:
    folder = app.root / "debug" / "flags"
    folder.mkdir(parents=True)
    old = [f"2020010{i // 100}T{i % 100:06d}000000Z.json" for i in range(200)]
    for name in old:
        (folder / name).write_text("{}", "utf-8")
    (app.root / "debug" / "20200101T000000000000Z.json").write_text("{}", "utf-8")
    new = app.client.post("/api/debug-log", {**BODY, "flags": [FLAG]}).json["file"]
    assert flag_files(app) == sorted([*old[1:], new])
    assert len(flag_files(app)) == 200
    assert (app.root / "debug" / "20200101T000000000000Z.json").exists()  # own cap


def test_bad_flags_answer_400(app: App) -> None:
    def post(flags: object, **more: object) -> int:
        return app.client.post("/api/debug-log", {**BODY, "flags": flags, **more}).status

    assert post("x") == 400
    assert post([1]) == 400
    assert post([{**FLAG, "n": True}]) == 400
    assert post([{**FLAG, "n": 0}]) == 400
    assert post([{**FLAG, "n": 1.5}]) == 400
    assert post([{**FLAG, "t": -1}]) == 400
    assert post([{**FLAG, "t": False}]) == 400
    assert post([{**FLAG, "t": "5"}]) == 400
    assert post([{**FLAG, "at": 3}]) == 400
    assert post([{"n": 1, "t": 1}]) == 400
    assert post([FLAG] * 51) == 400
    assert post([FLAG] * 50) == 201
    assert post([FLAG], started=3) == 400
    assert len(flag_files(app)) == 1
