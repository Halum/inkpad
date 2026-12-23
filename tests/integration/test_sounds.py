"""Sounds (#208, spec #207): sounds.json, clips, the sheet reply, a public sheet and its copy."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from inkpad.store import Limits
from tests.conftest import App, Client, make_png
from tests.integration.test_audio import BODY
from tests.integration.test_inbox_update import drop_update, trash_names, wait_for
from tests.integration.test_spaces import _add, _login

SOUND = "e1e2e3e4e5e6"
SOUND2 = "0123456789ab"


def write_sounds(app: App, sheet_id: str, items: object) -> None:
    folder = app.data / "sheets" / sheet_id
    (folder / ".tmp-sounds.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-sounds.json").replace(folder / "sounds.json")


def put_clip(app: App, sheet_id: str, item_id: str = SOUND, ext: str = "mp3") -> Path:
    path = app.data / "sheets" / sheet_id / f"sound-{item_id}.{ext}"
    path.write_bytes(BODY)
    return path


def reply_sounds(client: Client, sheet_id: str) -> list[dict[str, Any]]:
    sounds: list[dict[str, Any]] = client.get(f"/api/sheets/{sheet_id}").json["sounds"]
    return sounds


def sound(page: str, **fields: Any) -> dict[str, Any]:
    return {"id": SOUND, "page": page, "box": [138, 372, 145, 28], "say": "der Hund"} | fields


def shown(page: str, item_id: str = SOUND, ext: str = "mp3", side: str = "right") -> dict[str, Any]:
    file = f"sound-{item_id}.{ext}"
    return {"id": item_id, "page": page, "box": [138, 372, 145, 28], "side": side, "file": file}


@pytest.mark.parametrize("ext", ["mp3", "m4a"])
def test_the_reply_lists_a_sound_with_its_clip_and_never_what_it_says(app: App, ext: str) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    assert reply_sounds(app.client, sheet["id"]) == []  # no file
    write_sounds(app, sheet["id"], [sound(page, lang="en", side="left", extra="no")])
    assert reply_sounds(app.client, sheet["id"]) == []  # no clip: a button that cannot play
    put_clip(app, sheet["id"], ext=ext)
    assert reply_sounds(app.client, sheet["id"]) == [shown(page, ext=ext, side="left")]


def test_a_recording_needs_no_words_and_mp3_wins(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = sound(page)
    del item["say"]
    write_sounds(app, sheet["id"], [item])
    put_clip(app, sheet["id"], ext="m4a")
    assert reply_sounds(app.client, sheet["id"]) == [shown(page, ext="m4a")]
    put_clip(app, sheet["id"], ext="mp3")
    assert reply_sounds(app.client, sheet["id"]) == [shown(page)]


@pytest.mark.parametrize(
    "fields",
    [
        {"box": [0, 0, 8, 8]},
        {"box": [0, 0, 1240, 1754]},
        {"say": "x" * 300},
        {"say": "  " + "x" * 300 + "\n"},
        {"say": "7"},
        {"say": "ক\N{ZERO WIDTH JOINER}ষ"},
        {"lang": "de", "side": "right"},
    ],
)
def test_limits_and_joiners_are_accepted(app: App, fields: dict[str, Any]) -> None:
    sheet = app.new_sheet()
    write_sounds(app, sheet["id"], [sound(sheet["pages"][0]["id"], **fields)])
    put_clip(app, sheet["id"])
    assert [s["id"] for s in reply_sounds(app.client, sheet["id"])] == [SOUND]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "XYZ"},
        {"id": None},
        {"page": "ffffffffffff"},
        {"page": []},
        {"box": None},
        {"box": [1, 2, 30]},
        {"box": [[1, 2, 30, 40]]},
        {"box": [1, 2, 7.9, 40]},
        {"box": [1211, 2, 30, 40]},
        {"box": [True, 2, 30, 40]},
        {"say": 7},
        {"say": "  "},
        {"say": "... !"},
        {"say": "\N{ZERO WIDTH JOINER}"},
        {"say": "x" * 301},
        {"say": "a\nb"},
        {"say": "a\tb"},
        {"say": "a\N{RIGHT-TO-LEFT OVERRIDE}b"},
        {"say": "a" + chr(0xD800) + "b"},
        {"say": "a" + chr(0xFFFE)},  # no character: XML, which the voice's request is, forbids it
        {"say": "a" + chr(0xFFFF)},
        {"say": "a" + chr(0x1FFFE)},
        {"lang": "fr"},
        {"lang": None},
        {"lang": []},
        {"side": "top"},
        {"side": {}},
    ],
)
def test_each_bad_sound_is_dropped_alone(app: App, bad: dict[str, Any]) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    write_sounds(app, sheet["id"], ["not a sound", sound(page) | bad, sound(page, id=SOUND2)])
    put_clip(app, sheet["id"])
    put_clip(app, sheet["id"], SOUND2)
    assert reply_sounds(app.client, sheet["id"]) == [shown(page, SOUND2)]


def test_the_cap_of_60_counts_sounds_without_a_clip_and_a_duplicate_keeps_the_first(
    app: App,
) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    ids = [f"{n:012x}" for n in range(61)]
    rows = [sound(page, id=i) for i in ids]
    wordless = {k: v for k, v in sound(page, id="a" * 12).items() if k != "say"}  # no clip: invalid
    write_sounds(app, sheet["id"], [wordless, rows[0] | {"side": "left"}, *rows])
    for item_id in (ids[0], ids[59], ids[60]):
        put_clip(app, sheet["id"], item_id)
    got = reply_sounds(app.client, sheet["id"])
    assert [(s["id"], s["side"]) for s in got] == [(ids[0], "left"), (ids[59], "right")]


@pytest.mark.parametrize("text", ["{not json", '{"items": {}}', "[]"])
def test_a_malformed_sounds_file_means_no_sounds_and_is_logged(
    app: App, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = app.new_sheet()
    (app.data / "sheets" / sheet["id"] / "sounds.json").write_text(text)
    assert reply_sounds(app.client, sheet["id"]) == []
    assert "sounds.json" in caplog.text


@pytest.mark.parametrize("name", ["sounds.json", f"sound-{SOUND}.mp3"])
@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_a_link_or_fifo_is_never_followed(app: App, kind: str, name: str) -> None:
    sheet = app.new_sheet()
    folder = app.data / "sheets" / sheet["id"]
    write_sounds(app, sheet["id"], [sound(sheet["pages"][0]["id"])])
    put_clip(app, sheet["id"])
    real = app.data / "real"
    (folder / name).rename(real)
    if kind == "fifo":
        os.mkfifo(folder / name)
    else:
        (folder / name).symlink_to(real)
    assert reply_sounds(app.client, sheet["id"]) == []
    if name != "sounds.json":
        assert app.client.get(f"/files/{sheet['id']}/{name}").status == 404


@pytest.mark.parametrize(("ext", "ctype"), [("mp3", "audio/mpeg"), ("m4a", "audio/mp4")])
def test_a_clip_is_served_with_ranges(app: App, ext: str, ctype: str) -> None:
    sheet = app.new_sheet()
    put_clip(app, sheet["id"], ext=ext)
    path = f"/files/{sheet['id']}/sound-{SOUND}.{ext}"
    whole = app.client.get(path)
    assert (whole.status, whole.body) == (200, BODY)
    assert whole.headers["content-type"] == ctype
    assert whole.headers["accept-ranges"] == "bytes"
    part = app.client.request("GET", path, headers={"Range": "bytes=10-19"})
    assert (part.status, part.body) == (206, BODY[10:20])
    assert part.headers["content-range"] == f"bytes 10-19/{len(BODY)}"
    assert app.anon.get(path).status == 401
    for other in (f"sound-{SOUND2}.mp3", f"sound-{SOUND}.wav", f"sound-{SOUND}.MP3"):
        assert app.client.get(f"/files/{sheet['id']}/{other}").status == 404


def test_deleting_a_page_moves_its_clips_to_the_trash(app: App) -> None:
    sheet = app.new_sheet()
    sid, first = sheet["id"], sheet["pages"][0]["id"]
    second = app.client.post(f"/api/sheets/{sid}/pages", {}).json["pages"][-1]["id"]
    write_sounds(app, sid, [sound(first), sound(second, id=SOUND2)])
    gone = [put_clip(app, sid, ext="mp3"), put_clip(app, sid, ext="m4a")]
    kept = put_clip(app, sid, SOUND2)
    assert app.client.delete(f"/api/sheets/{sid}/pages/{first}").status == 200
    (trashed,) = (app.data / "trash").iterdir()
    assert [(trashed / clip.name).read_bytes() for clip in gone] == [BODY, BODY]
    assert not any(clip.exists() for clip in gone)
    assert kept.exists()
    assert reply_sounds(app.client, sid) == [shown(second, SOUND2)]


def test_an_inbox_replace_moves_the_old_pages_clips_to_the_trash(start: Callable[..., App]) -> None:
    app = start(update_scan=0.05)
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    write_sounds(app, sheet["id"], [sound(page)])
    clip = put_clip(app, sheet["id"])
    ops = [{"op": "replace", "page": page, "file": "new.png"}]
    drop_update(app, sheet["id"], ops, {"new.png": make_png(300, 400)})
    wait_for(lambda: not clip.exists())
    (old,) = (n for n in trash_names(app) if n.endswith(page))
    assert (app.data / "trash" / old / clip.name).read_bytes() == BODY
    assert reply_sounds(app.client, sheet["id"]) == []


def test_a_public_sheet_plays_its_sounds_and_a_copy_brings_every_sound_and_the_clips_there_are(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start()
    ann = _login(app, _add(app, capsys, "Ann"))
    sheet = app.new_sheet("Two pages")
    sid = sheet["id"]
    app.client.post(f"/api/sheets/{sid}/pages", {})
    folder = app.data / "sheets" / sid
    data = json.loads((folder / "sheet.json").read_text())
    data["pages"][-1]["photo"] = True  # as an image layout item with a photo leaves it
    (folder / "sheet.json").write_text(json.dumps(data))
    page, photo_page = (p["id"] for p in data["pages"])
    unmade, hidden = "aaaaaaaaaaaa", "bbbbbbbbbbbb"
    items = [
        sound(page, lang="en", side="left"),
        sound(page, id=unmade),
        {k: v for k, v in sound(page, id=SOUND2).items() if k != "say"},
        sound(photo_page, id=hidden),
    ]
    write_sounds(app, sid, items)
    put_clip(app, sid)
    put_clip(app, sid, SOUND2, "m4a")
    put_clip(app, sid, hidden)
    app.client.put(f"/api/sheets/{sid}/public", {"public": True})
    want = [shown(page, side="left"), shown(page, SOUND2, "m4a")]
    assert reply_sounds(ann, sid) == want
    assert ann.get(f"/files/{sid}/sound-{SOUND}.mp3").body == BODY

    made = ann.post(f"/api/sheets/{sid}/copy", {})
    assert made.status == 201, made.body
    new_page = made.json["pages"][0]["id"]
    assert made.json["sounds"] == [s | {"page": new_page} for s in want]
    (copy,) = (app.root / "spaces").glob(f"*/sheets/{made.json['id']}")
    assert sorted(p.name for p in copy.glob("sound-*")) == [
        f"sound-{SOUND2}.m4a",
        f"sound-{SOUND}.mp3",
    ]
    assert json.loads((copy / "sounds.json").read_text())["items"] == [
        sound(new_page, lang="en", side="left"),
        sound(new_page, id=unmade, lang="de", side="right"),
        {k: v for k, v in sound(new_page, id=SOUND2).items() if k != "say"}
        | {"lang": "de", "side": "right"},
    ]


def test_a_copy_whose_clips_do_not_fit_the_members_space_is_refused(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=Limits(space_mb=1))
    ann = _login(app, _add(app, capsys, "Ann"))
    sheet = app.new_sheet()
    write_sounds(app, sheet["id"], [sound(sheet["pages"][0]["id"])])
    put_clip(app, sheet["id"]).write_bytes(b"x" * 1_100_000)
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    assert ann.post(f"/api/sheets/{sheet['id']}/copy", {}).status == 413
