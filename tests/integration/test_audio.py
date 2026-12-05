"""Seam 1: a page's audio file (agent ADR 0027): sheet reply, range serving, page trash."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import App

BODY = bytes(range(256)) * 4  # 1024 bytes, every byte value is position-dependent


def put_audio(app: App, sheet_id: str, page_id: str, ext: str, body: bytes = BODY) -> Path:
    path = app.data / "sheets" / sheet_id / f"audio-{page_id}.{ext}"
    path.write_bytes(body)
    return path


def sheet_with_audio(app: App, ext: str = "mp3") -> tuple[str, str]:
    sheet = app.new_sheet()
    page_id = sheet["pages"][0]["id"]
    put_audio(app, sheet["id"], page_id, ext)
    return sheet["id"], page_id


def pages_audio(app: App, sheet_id: str) -> list[object]:
    return [p["audio"] for p in app.client.get(f"/api/sheets/{sheet_id}").json["pages"]]


def test_sheet_reply_audio_is_null_without_a_file(app: App) -> None:
    sheet = app.new_sheet()
    assert pages_audio(app, sheet["id"]) == [None]


@pytest.mark.parametrize("ext", ["mp3", "m4a"])
def test_sheet_reply_names_the_audio_file(app: App, ext: str) -> None:
    sid, pid = sheet_with_audio(app, ext)
    assert pages_audio(app, sid) == [f"audio-{pid}.{ext}"]


def test_mp3_wins_when_both_exist(app: App) -> None:
    sid, pid = sheet_with_audio(app, "m4a")
    put_audio(app, sid, pid, "mp3")
    assert pages_audio(app, sid) == [f"audio-{pid}.mp3"]


def test_audio_is_read_from_disk_at_request_time_and_other_pages_stay_null(app: App) -> None:
    sheet = app.new_sheet()
    second = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json["pages"][1]["id"]
    assert pages_audio(app, sheet["id"]) == [None, None]
    put_audio(app, sheet["id"], second, "mp3")
    assert pages_audio(app, sheet["id"]) == [None, f"audio-{second}.mp3"]


def test_socket_pages_message_has_no_audio_field(app: App) -> None:
    sid, _ = sheet_with_audio(app)
    assert app.live is not None
    assert all("audio" not in p for p in app.live.store.page_list(sid))


def test_full_file_is_200_with_type_and_accept_ranges(app: App) -> None:
    sid, pid = sheet_with_audio(app, "mp3")
    reply = app.client.get(f"/files/{sid}/audio-{pid}.mp3")
    assert reply.status == 200
    assert reply.body == BODY
    assert reply.headers["content-type"] == "audio/mpeg"
    assert reply.headers["accept-ranges"] == "bytes"
    assert reply.headers["content-length"] == str(len(BODY))


def test_m4a_content_type(app: App) -> None:
    sid, pid = sheet_with_audio(app, "m4a")
    reply = app.client.get(f"/files/{sid}/audio-{pid}.m4a")
    assert reply.headers["content-type"] == "audio/mp4"


@pytest.mark.parametrize(
    ("header", "first", "last"),
    [
        ("bytes=10-19", 10, 19),
        ("bytes=1000-", 1000, 1023),
        ("bytes=-24", 1000, 1023),
        ("bytes=0-0", 0, 0),
        ("bytes=1020-5000", 1020, 1023),
        ("bytes=-5000", 0, 1023),
    ],
)
def test_single_range_is_206(app: App, header: str, first: int, last: int) -> None:
    sid, pid = sheet_with_audio(app)
    reply = app.client.request("GET", f"/files/{sid}/audio-{pid}.mp3", headers={"Range": header})
    assert reply.status == 206
    assert reply.body == BODY[first : last + 1]
    assert reply.headers["content-range"] == f"bytes {first}-{last}/{len(BODY)}"
    assert reply.headers["content-length"] == str(last - first + 1)
    assert reply.headers["accept-ranges"] == "bytes"
    assert reply.headers["content-type"] == "audio/mpeg"


@pytest.mark.parametrize("header", ["bytes=1024-", "bytes=2000-3000", "bytes=-0", "bytes=20-10"])
def test_unsatisfiable_range_is_416(app: App, header: str) -> None:
    sid, pid = sheet_with_audio(app)
    reply = app.client.request("GET", f"/files/{sid}/audio-{pid}.mp3", headers={"Range": header})
    assert reply.status == 416
    assert reply.headers["content-range"] == f"bytes */{len(BODY)}"


@pytest.mark.parametrize("header", ["bytes=0-1,5-6", "items=0-1", "bytes=a-b", "bytes=", "junk"])
def test_multi_or_malformed_range_answers_the_whole_file(app: App, header: str) -> None:
    sid, pid = sheet_with_audio(app)
    reply = app.client.request("GET", f"/files/{sid}/audio-{pid}.mp3", headers={"Range": header})
    assert reply.status == 200
    assert reply.body == BODY


def test_large_file_streams_every_byte(app: App) -> None:
    sheet = app.new_sheet()
    pid = sheet["pages"][0]["id"]
    big = (bytes(range(251)) * 5000)[:1_200_000]
    put_audio(app, sheet["id"], pid, "mp3", big)
    reply = app.client.get(f"/files/{sheet['id']}/audio-{pid}.mp3")
    assert reply.body == big
    part = app.client.request(
        "GET", f"/files/{sheet['id']}/audio-{pid}.mp3", headers={"Range": "bytes=700000-"}
    )
    assert part.body == big[700000:]


def test_unknown_or_malformed_audio_paths_are_404(app: App) -> None:
    sid, pid = sheet_with_audio(app, "mp3")
    other = "0" * 12
    for path in [
        f"/files/{sid}/audio-{pid}.m4a",  # no such file
        f"/files/{sid}/audio-{other}.mp3",
        f"/files/{other}/audio-{pid}.mp3",
        f"/files/{sid}/audio-{pid}.MP3",
        f"/files/{sid}/audio-{pid}.wav",
        f"/files/{sid}/audio-{pid[:-1]}.mp3",
        f"/files/{sid}/audio-../{pid}.mp3",
        f"/files/{sid}/../{sid}/audio-{pid}.mp3",
        f"/files/{sid}/%2e%2e/audio-{pid}.mp3",
    ]:
        assert app.client.get(path).status == 404, path


def test_deleting_a_page_moves_its_audio_to_the_trash(app: App) -> None:
    sheet = app.new_sheet()
    sid = sheet["id"]
    first = sheet["pages"][0]["id"]
    app.client.post(f"/api/sheets/{sid}/pages", {})
    path = put_audio(app, sid, first, "m4a")
    assert app.client.delete(f"/api/sheets/{sid}/pages/{first}").status == 200
    assert not path.exists()
    (trashed,) = (app.data / "trash").iterdir()
    assert re.search(first, trashed.name)
    assert (trashed / path.name).read_bytes() == BODY
    assert app.client.get(f"/files/{sid}/{path.name}").status == 404


def test_every_audio_answer_carries_the_agent_marker_on_a_keyed_server(
    start: Callable[..., App],
) -> None:
    app = start(agent_key="k" * 20)
    sid, pid = sheet_with_audio(app)
    path = f"/files/{sid}/audio-{pid}.mp3"
    for header, status in [(None, 200), ("bytes=0-9", 206), ("bytes=5000-", 416)]:
        reply = app.client.request("GET", path, headers={"Range": header})
        assert reply.status == status
        assert reply.headers["x-inkpad-agent"] == "on", status
        assert reply.headers["cache-control"] == "no-cache", status
