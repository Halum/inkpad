"""Seam 1: positioned audio items (agent ADR 0027): audio.json, reply, ranges, page trash."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import App

BODY = bytes(range(256)) * 4  # 1024 bytes, every byte value is position-dependent
ITEM = "a1b2c3d4e5f6"
ITEM2 = "0123456789ab"


def put_audio(app: App, sheet_id: str, item_id: str, ext: str, body: bytes = BODY) -> Path:
    path = app.data / "sheets" / sheet_id / f"audio-{item_id}.{ext}"
    path.write_bytes(body)
    return path


def write_items(app: App, sheet_id: str, items: object) -> None:
    folder = app.data / "sheets" / sheet_id
    (folder / ".tmp-audio.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-audio.json").replace(folder / "audio.json")


def reply_audio(app: App, sheet_id: str) -> list[dict[str, Any]]:
    audio: list[dict[str, Any]] = app.client.get(f"/api/sheets/{sheet_id}").json["audio"]
    return audio


def sheet_with_audio(app: App, ext: str = "mp3") -> tuple[str, str]:
    """A sheet with one placed item and its file; returns the sheet id and the item id."""
    sheet = app.new_sheet()
    write_items(app, sheet["id"], [{"id": ITEM, "page": sheet["pages"][0]["id"], "x": 10, "y": 20}])
    put_audio(app, sheet["id"], ITEM, ext)
    return sheet["id"], ITEM


def test_sheet_reply_audio_is_empty_without_audio_json(app: App) -> None:
    sheet = app.new_sheet()
    assert reply_audio(app, sheet["id"]) == []
    assert all("audio" not in p for p in app.client.get(f"/api/sheets/{sheet['id']}").json["pages"])


@pytest.mark.parametrize("ext", ["mp3", "m4a"])
def test_sheet_reply_lists_the_item_with_its_file(app: App, ext: str) -> None:
    sid, item = sheet_with_audio(app, ext)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    assert reply_audio(app, sid) == [
        {"id": item, "page": page, "x": 10, "y": 20, "label": None, "file": f"audio-{item}.{ext}"}
    ]


def test_label_is_returned_and_mp3_wins_when_both_exist(app: App) -> None:
    sid, item = sheet_with_audio(app, "m4a")
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    write_items(app, sid, [{"id": item, "page": page, "x": 0, "y": 1754.0, "label": "Hörtext 1"}])
    put_audio(app, sid, item, "mp3")
    (got,) = reply_audio(app, sid)
    assert (got["label"], got["file"], got["x"], got["y"]) == (
        "Hörtext 1",
        f"audio-{item}.mp3",
        0,
        1754,
    )


def test_boundary_coordinates_and_label_length_are_accepted(app: App) -> None:
    sid, _ = sheet_with_audio(app)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    put_audio(app, sid, ITEM2, "mp3")
    write_items(app, sid, [{"id": ITEM2, "page": page, "x": 1240, "y": 1754, "label": "x" * 60}])
    assert [i["id"] for i in reply_audio(app, sid)] == [ITEM2]


def test_items_keep_file_order_and_a_page_can_hold_several(app: App) -> None:
    sid, _ = sheet_with_audio(app)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    put_audio(app, sid, ITEM2, "mp3")
    write_items(
        app,
        sid,
        [{"id": ITEM2, "page": page, "x": 5, "y": 5}, {"id": ITEM, "page": page, "x": 6, "y": 6}],
    )
    assert [i["id"] for i in reply_audio(app, sid)] == [ITEM2, ITEM]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "ABCDEF123456", "page": "P", "x": 1, "y": 1},
        {"id": "abc", "page": "P", "x": 1, "y": 1},
        {"id": 7, "page": "P", "x": 1, "y": 1},
        {"id": ITEM2, "page": "ffffffffffff", "x": 1, "y": 1},
        {"id": ITEM2, "page": [], "x": 1, "y": 1},
        {"id": ITEM2, "page": {}, "x": 1, "y": 1},
        {"id": ITEM2, "page": "P", "x": -1, "y": 1},
        {"id": ITEM2, "page": "P", "x": 1241, "y": 1},
        {"id": ITEM2, "page": "P", "x": 1, "y": -0.1},
        {"id": ITEM2, "page": "P", "x": 1, "y": 1755},
        {"id": ITEM2, "page": "P", "x": "1", "y": 1},
        {"id": ITEM2, "page": "P", "x": True, "y": 1},
        {"id": ITEM2, "page": "P", "y": 1},
        {"id": ITEM2, "page": "P", "x": 1, "y": 1, "label": ""},
        {"id": ITEM2, "page": "P", "x": 1, "y": 1, "label": "x" * 61},
        {"id": ITEM2, "page": "P", "x": 1, "y": 1, "label": "two\nlines"},
        {"id": ITEM2, "page": "P", "x": 1, "y": 1, "label": 5},
        {"id": ITEM, "page": "P", "x": 9, "y": 9},  # duplicate of the good item
        "text",
        None,
    ],
)
def test_an_invalid_item_is_dropped_and_the_good_one_stays(app: App, bad: object) -> None:
    sid, _ = sheet_with_audio(app)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    put_audio(app, sid, ITEM2, "mp3")
    if isinstance(bad, dict) and bad.get("page") == "P":
        bad = {**bad, "page": page}
    write_items(app, sid, [{"id": ITEM, "page": page, "x": 10, "y": 20}, bad])
    assert [(i["id"], i["x"]) for i in reply_audio(app, sid)] == [(ITEM, 10)]


def test_the_first_item_with_an_id_wins_even_when_it_is_invalid(app: App) -> None:
    sid, _ = sheet_with_audio(app)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    write_items(
        app,
        sid,
        [{"id": ITEM, "page": page, "x": 5000, "y": 1}, {"id": ITEM, "page": page, "x": 9, "y": 9}],
    )
    assert reply_audio(app, sid) == []


def test_an_item_without_a_file_is_dropped(app: App) -> None:
    sid, _ = sheet_with_audio(app)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    write_items(app, sid, [{"id": ITEM2, "page": page, "x": 1, "y": 1}])
    assert reply_audio(app, sid) == []


@pytest.mark.parametrize("raw", ["not json", "[]", '{"items": 5}', '{"items": {}}', "null", ""])
def test_a_malformed_audio_json_means_no_audio(app: App, raw: str) -> None:
    sid, _ = sheet_with_audio(app)
    (app.data / "sheets" / sid / "audio.json").write_text(raw)
    reply = app.client.get(f"/api/sheets/{sid}")
    assert reply.status == 200
    assert reply.json["audio"] == []


def test_at_most_twenty_items_per_page_in_file_order(app: App) -> None:
    sheet = app.new_sheet()
    sid = sheet["id"]
    first = sheet["pages"][0]["id"]
    second = app.client.post(f"/api/sheets/{sid}/pages").json["pages"][1]["id"]
    ids = [f"{n:012x}" for n in range(1, 24)]
    for item in ids:
        put_audio(app, sid, item, "mp3")
    items = [{"id": i, "page": first, "x": 1, "y": 1} for i in ids[:22]]
    items.append({"id": ids[22], "page": second, "x": 1, "y": 1})
    write_items(app, sid, items)
    got = reply_audio(app, sid)
    assert [i["id"] for i in got if i["page"] == first] == ids[:20]
    assert [i["id"] for i in got if i["page"] == second] == [ids[22]]


def test_audio_is_read_from_disk_at_request_time(app: App) -> None:
    sid, _ = sheet_with_audio(app)
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]["id"]
    write_items(app, sid, [{"id": ITEM2, "page": page, "x": 1, "y": 1}])
    assert reply_audio(app, sid) == []
    put_audio(app, sid, ITEM2, "mp3")
    assert [i["id"] for i in reply_audio(app, sid)] == [ITEM2]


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


def test_deleting_a_page_moves_its_items_files_to_the_trash(app: App) -> None:
    sheet = app.new_sheet()
    sid = sheet["id"]
    first = sheet["pages"][0]["id"]
    second = app.client.post(f"/api/sheets/{sid}/pages", {}).json["pages"][1]["id"]
    mine = put_audio(app, sid, ITEM, "m4a")
    also = put_audio(app, sid, ITEM2, "mp3")
    kept = put_audio(app, sid, "ffffffffffff", "mp3")
    write_items(
        app,
        sid,
        [
            {"id": ITEM, "page": first, "x": 1, "y": 1},
            {"id": ITEM2, "page": first, "x": 2, "y": 2},
            {"id": "ffffffffffff", "page": second, "x": 3, "y": 3},
        ],
    )
    assert app.client.delete(f"/api/sheets/{sid}/pages/{first}").status == 200
    assert not mine.exists()
    assert not also.exists()
    assert kept.exists()
    (trashed,) = (app.data / "trash").iterdir()
    assert re.search(first, trashed.name)
    assert (trashed / mine.name).read_bytes() == BODY
    assert (trashed / also.name).read_bytes() == BODY
    assert app.client.get(f"/files/{sid}/{mine.name}").status == 404
    assert [i["id"] for i in reply_audio(app, sid)] == ["ffffffffffff"]
    assert (
        json.loads((app.data / "sheets" / sid / "audio.json").read_text())["items"][0]["id"] == ITEM
    )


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
