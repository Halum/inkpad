"""Recorders 2 (#115): recording upload, storage, replace to the trash, page removal, replay."""

import json
import os
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import App, Client, Reply
from tests.integration.test_recorders import REC, REC2, write_recorders
from tests.integration.test_spaces import _add, _login, _space
from tests.integration.test_write_limits import SMALL, _fill_trash

MP4 = b"\x00\x00\x00\x18ftypM4A " + bytes(range(256)) * 4
WEBM = b"\x1a\x45\xdf\xa3" + bytes(range(256)) * 4
OGG = b"OggS" + bytes(range(256)) * 4
MB = 1024 * 1024


def upload(
    client: Client,
    sheet_id: str,
    *,
    recorder: str = REC,
    body: bytes = MP4,
    ctype: str = "audio/mp4",
    query: str = "?lang=de",
    headers: dict[str, str | None] | None = None,
) -> Reply:
    path = f"/api/sheets/{sheet_id}/recorders/{recorder}/recording{query}"
    return client.request(
        "POST", path, raw=body, headers={"Content-Type": ctype, **(headers or {})}
    )


def sheet_with_recorder(app: App, client: Client | None = None) -> tuple[str, str]:
    """A sheet (the client's own) with one recorder on its first page: (sheet id, page id)."""
    reply = (client or app.client).post("/api/sheets", {"name": "Speak"})
    assert reply.status == 201, reply.body
    sheet = reply.json
    page = sheet["pages"][0]["id"]
    folder = sheet_folder(app, sheet["id"], client)
    (folder / ".tmp-recorders.json").write_text(
        json.dumps({"items": [{"id": REC, "page": page, "x": 10, "y": 20, "label": "Frage 1"}]})
    )
    (folder / ".tmp-recorders.json").replace(folder / "recorders.json")
    return sheet["id"], page


def sheet_folder(app: App, sheet_id: str, client: Client | None = None) -> Path:
    if client is None or client is app.client:
        return app.data / "sheets" / sheet_id
    return next(app.root.glob(f"spaces/*/sheets/{sheet_id}"))


def names(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir()}


def recorder(app: App, sheet_id: str, client: Client | None = None) -> dict[str, Any]:
    (got,) = (client or app.client).get(f"/api/sheets/{sheet_id}").json["recorders"]
    found: dict[str, Any] = got
    return found


def test_an_upload_is_stored_and_reads_as_transcribing(app: App) -> None:
    sid, _ = sheet_with_recorder(app)
    reply = upload(app.client, sid, query="?lang=en")
    assert (reply.status, reply.json) == (202, {"state": "transcribing"}), reply.body
    folder = sheet_folder(app, sid)
    assert (folder / f"recording-{REC}.m4a").read_bytes() == MP4
    transcript = json.loads((folder / f"transcript-{REC}.json").read_text())
    assert (transcript["lang"], transcript["state"]) == ("en", "transcribing")
    assert not [n for n in names(folder) if n.startswith(".")]  # the temp file was renamed
    got = recorder(app, sid)
    assert got["state"] == "transcribing"
    assert got["lang"] == "de"  # the recorder's own default is unchanged
    assert got["recording"] == {
        "file": f"recording-{REC}.m4a",
        "lang": "en",
        "recorded": transcript["recorded"],
    }


@pytest.mark.parametrize(
    ("body", "ctype", "ext"),
    [
        (WEBM, "audio/webm;codecs=opus", "webm"),
        (OGG, "audio/ogg; codecs=opus", "ogg"),
        (MP4, "Audio/MP4", "m4a"),
    ],
)
def test_each_recorded_format_keeps_the_extension_its_bytes_show(
    app: App, body: bytes, ctype: str, ext: str
) -> None:
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid, body=body, ctype=ctype).status == 202
    assert recorder(app, sid)["recording"]["file"] == f"recording-{REC}.{ext}"


@pytest.mark.parametrize(
    ("body", "ctype"),
    [
        (MP4, "application/json"),
        (MP4, "audio/mpeg"),
        (MP4, "text/plain"),
        (OGG, "audio/mp4"),  # declared one type, the bytes are another
        (b"RIFF" + bytes(100), "audio/webm"),  # bytes of no accepted type
        (b"", "audio/ogg"),
    ],
)
def test_other_types_and_mismatched_bytes_are_415_and_keep_nothing(
    app: App, body: bytes, ctype: str
) -> None:
    sid, _ = sheet_with_recorder(app)
    before = names(sheet_folder(app, sid))
    reply = upload(app.client, sid, body=body, ctype=ctype)
    assert reply.status == 415, reply.body
    assert names(sheet_folder(app, sid)) == before
    assert recorder(app, sid)["state"] == "none"


@pytest.mark.parametrize("query", ["", "?lang=fr", "?lang=", "?lang=de&lang=en", "?lang=DE"])
def test_a_missing_or_bad_language_is_400(app: App, query: str) -> None:
    sid, _ = sheet_with_recorder(app)
    reply = upload(app.client, sid, query=query)
    assert reply.status == 400, reply.body
    assert not (sheet_folder(app, sid) / f"recording-{REC}.m4a").exists()


def test_an_unknown_sheet_or_recorder_is_404(app: App) -> None:
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, "ffffffffffff").status == 404
    assert upload(app.client, sid, recorder=REC2).status == 404


def test_a_recorder_removed_from_the_file_takes_no_upload_and_serves_nothing(app: App) -> None:
    sid, page = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    write_recorders(app, sid, [{"id": REC2, "page": page, "x": 1, "y": 1}])
    assert upload(app.client, sid).status == 404
    assert app.client.get(f"/files/{sid}/recording-{REC}.m4a").status == 404
    assert recorder(app, sid) == {
        "id": REC2,
        "page": page,
        "x": 1,
        "y": 1,
        "label": None,
        "lang": "de",
        "state": "none",
    }
    assert (sheet_folder(app, sid) / f"recording-{REC}.m4a").is_file()  # kept on disk


def test_another_members_sheet_answers_404_like_a_missing_one(
    app: App, capsys: pytest.CaptureFixture[str]
) -> None:
    ann = _login(app, _add(app, capsys, "Ann"))
    sid, _ = sheet_with_recorder(app)
    assert app.client.put(f"/api/sheets/{sid}/public", {"public": True}).status == 200
    assert upload(ann, sid).status == 404  # the admin's sheet, even a public one
    assert upload(app.client, sid).status == 202
    assert ann.get(f"/files/{sid}/recording-{REC}.m4a").status == 404  # never to a non-owner
    own, _ = sheet_with_recorder(app, ann)
    assert upload(app.client, own).status == 404  # the admin cannot upload into Ann's sheet
    assert upload(ann, own).status == 202
    assert app.client.get(f"/files/{own}/recording-{REC}.m4a").status == 404
    assert ann.get(f"/files/{own}/recording-{REC}.m4a").status == 200


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        ("https://evil.example", 403),
        ("http://127.0.0.1:1", 403),
        ("null", 403),
        (None, 202),  # not sent: allowed
        ("own", 202),
    ],
)
def test_an_origin_other_than_the_pages_own_is_403(
    app: App, origin: str | None, status: int
) -> None:
    sid, _ = sheet_with_recorder(app)
    value = f"http://127.0.0.1:{app.port}" if origin == "own" else origin
    headers: dict[str, str | None] = {"Origin": value} if value else {}
    reply = upload(app.client, sid, headers=headers)
    assert reply.status == status, reply.body


def _raw_upload(app: App, sid: str, length: str | None) -> int:
    head = f"POST /api/sheets/{sid}/recorders/{REC}/recording?lang=de HTTP/1.0\r\n"
    head += "Content-Type: audio/mp4\r\n"
    if length is not None:
        head += f"Content-Length: {length}\r\n"
    status, _ = app.raw((head + "\r\n").encode())
    return status


def test_no_content_length_is_411_and_over_50_mb_is_413_before_reading(app: App) -> None:
    sid, _ = sheet_with_recorder(app)
    assert _raw_upload(app, sid, None) == 411
    assert _raw_upload(app, sid, str(50 * MB + 1)) == 413  # answered with no body sent
    assert _raw_upload(app, sid, "12x") == 400
    assert recorder(app, sid)["state"] == "none"


def test_a_body_cut_short_keeps_nothing(app: App) -> None:
    sid, _ = sheet_with_recorder(app)
    head = f"POST /api/sheets/{sid}/recorders/{REC}/recording?lang=de HTTP/1.0\r\n"
    head += f"Content-Type: audio/mp4\r\nContent-Length: {len(MP4) + 100}\r\n"
    if app.cookie:
        head += f"Cookie: {app.cookie}\r\n"
    with socket.create_connection(("127.0.0.1", app.port), timeout=30) as sock:
        sock.sendall((head + "\r\n").encode() + MP4)
        sock.shutdown(socket.SHUT_WR)
        sock.recv(65536)
    assert recorder(app, sid)["state"] == "none"
    assert not [n for n in names(sheet_folder(app, sid)) if n.startswith(".")]


def test_a_full_members_space_refuses_an_upload_with_its_own_message(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=SMALL)
    ann = _login(app, _add(app, capsys, "Ann"))
    sid, _ = sheet_with_recorder(app, ann)
    _fill_trash(app)
    reply = upload(ann, sid)
    assert reply.status == 413, reply.body
    assert "Your space is full" in reply.json["error"]
    assert not (sheet_folder(app, sid, ann) / f"recording-{REC}.m4a").exists()
    admin_sheet, _ = sheet_with_recorder(app)
    big = MP4 + bytes(2 * MB)  # past Ann's 1 MB cap: the admin has none
    assert upload(app.client, admin_sheet, body=big).status == 202


def test_a_recording_counts_toward_the_members_space(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=SMALL)
    ann = _login(app, _add(app, capsys, "Ann"))
    sid, _ = sheet_with_recorder(app, ann)
    assert upload(ann, sid, body=MP4 + bytes(MB // 2)).status == 202
    second, _ = sheet_with_recorder(app, ann)
    reply = upload(ann, second, body=MP4 + bytes(MB // 2 + 1))
    assert reply.status == 413, reply.body
    assert _space(app, "Ann").is_dir()


def _trash_with(app: App, name: str, data: Path | None = None) -> Path:
    (found,) = [p for p in ((data or app.data) / "trash").iterdir() if (p / name).exists()]
    return found


def test_replacing_a_recording_moves_the_old_one_and_its_transcript_to_the_trash(
    app: App,
) -> None:
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    folder = sheet_folder(app, sid)
    old_transcript = (folder / f"transcript-{REC}.json").read_bytes()
    assert upload(app.client, sid, body=WEBM, ctype="audio/webm", query="?lang=en").status == 202
    trashed = _trash_with(app, f"recording-{REC}.m4a")
    assert (trashed / f"recording-{REC}.m4a").read_bytes() == MP4
    assert (trashed / f"transcript-{REC}.json").read_bytes() == old_transcript
    assert not (folder / f"recording-{REC}.m4a").exists()
    assert (folder / f"recording-{REC}.webm").read_bytes() == WEBM
    got = recorder(app, sid)
    assert (got["state"], got["recording"]["file"], got["recording"]["lang"]) == (
        "transcribing",
        f"recording-{REC}.webm",
        "en",
    )


def test_deleting_a_page_moves_its_recordings_to_the_pages_trash(app: App) -> None:
    sid, page = sheet_with_recorder(app)
    app.client.post(f"/api/sheets/{sid}/pages", {})
    assert upload(app.client, sid).status == 202
    assert app.client.delete(f"/api/sheets/{sid}/pages/{page}").status == 200
    trashed = _trash_with(app, "page.json")
    assert {f"recording-{REC}.m4a", f"transcript-{REC}.json"} <= names(trashed)
    assert not {f"recording-{REC}.m4a", f"transcript-{REC}.json"} & names(sheet_folder(app, sid))


def test_a_changes_file_deleting_a_page_moves_its_recordings_too(app: App) -> None:
    sid, page = sheet_with_recorder(app)
    app.client.post(f"/api/sheets/{sid}/pages", {})
    assert upload(app.client, sid, body=OGG, ctype="audio/ogg").status == 202
    assert app.live is not None
    store = app.live.spaces.store(app.data.name)
    changes = json.dumps({"ops": [{"op": "delete_page", "page": page}]}).encode()
    assert store.apply_changes(sid, changes) == 1
    trashed = _trash_with(app, "page.json")
    assert {f"recording-{REC}.ogg", f"transcript-{REC}.json"} <= names(trashed)


def test_replay_is_streamed_with_ranges_and_nosniff(app: App) -> None:
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid, body=WEBM, ctype="audio/webm").status == 202
    path = f"/files/{sid}/recording-{REC}.webm"
    whole = app.client.get(path)
    assert (whole.status, whole.headers["content-type"], whole.body) == (200, "audio/webm", WEBM)
    assert whole.headers["x-content-type-options"] == "nosniff"
    part = app.client.request("GET", path, headers={"Range": "bytes=0-3"})
    assert (part.status, part.body) == (206, WEBM[:4])
    assert part.headers["content-range"] == f"bytes 0-3/{len(WEBM)}"
    assert app.client.get(f"/files/{sid}/recording-{REC}.m4a").status == 404


def test_a_damaged_or_missing_transcript_reads_as_failed(app: App) -> None:
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    transcript = sheet_folder(app, sid) / f"transcript-{REC}.json"
    transcript.write_text("{broken")
    assert recorder(app, sid)["state"] == "failed"
    transcript.unlink()
    assert recorder(app, sid)["state"] == "failed"


@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_a_planted_recording_is_never_served_and_an_upload_moves_it_aside(
    app: App, tmp_path: Path, kind: str
) -> None:
    sid, _ = sheet_with_recorder(app)
    target = tmp_path / "secret.m4a"
    target.write_bytes(MP4)
    planted = sheet_folder(app, sid) / f"recording-{REC}.m4a"
    if kind == "link":
        planted.symlink_to(target)
    else:
        os.mkfifo(planted)
    assert app.client.get(f"/files/{sid}/recording-{REC}.m4a").status == 404
    assert recorder(app, sid)["state"] == "none"
    assert upload(app.client, sid, body=OGG, ctype="audio/ogg").status == 202
    assert target.read_bytes() == MP4  # the link's target is untouched
    trashed = _trash_with(app, f"recording-{REC}.m4a")
    assert os.path.lexists(trashed / f"recording-{REC}.m4a")
    assert recorder(app, sid)["recording"]["file"] == f"recording-{REC}.ogg"


def test_a_planted_transcript_reads_as_failed(app: App, tmp_path: Path) -> None:
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    transcript = sheet_folder(app, sid) / f"transcript-{REC}.json"
    transcript.unlink()
    os.mkfifo(transcript)
    assert recorder(app, sid)["state"] == "failed"
