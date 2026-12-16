"""Cameras and photo upload (#165, spec #164): cameras.json, the sheet reply, upload, serving."""

import io
import json
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from websockets.sync.client import ClientConnection

from tests.conftest import App, Client, Reply, make_png
from tests.integration.test_live import _connect
from tests.integration.test_recordings import _trash_with, names, sheet_folder
from tests.integration.test_spaces import _add, _login
from tests.integration.test_write_limits import SMALL, _fill_trash

CAM = "c1c2c3c4c5c6"
CAM2 = "0123456789ab"


def write_cameras(app: App, sheet_id: str, items: object, folder: Any = None) -> None:
    folder = folder or app.data / "sheets" / sheet_id
    (folder / ".tmp-cameras.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-cameras.json").replace(folder / "cameras.json")


def reply_cameras(app: App, sheet_id: str) -> list[dict[str, Any]]:
    cameras: list[dict[str, Any]] = app.client.get(f"/api/sheets/{sheet_id}").json["cameras"]
    return cameras


def test_sheet_reply_lists_a_placed_camera_with_no_photos(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    write_cameras(app, sheet["id"], [{"id": CAM, "page": page, "x": 10, "y": 20}])
    assert reply_cameras(app, sheet["id"]) == [
        {"id": CAM, "page": page, "x": 10, "y": 20, "label": None, "photos": []}
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "XYZ"},
        {"page": "ffffffffffff"},
        {"x": -1},
        {"y": 1755},
        {"x": "10"},
        {"label": ""},
        {"label": "x" * 61},
        {"label": "two\nlines"},
    ],
)
def test_each_bad_camera_is_dropped_alone(app: App, bad: dict[str, Any]) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    good = {"id": CAM2, "page": page, "x": 1240, "y": 1754, "label": "x" * 60}
    write_cameras(app, sheet["id"], [{"id": CAM, "page": page, "x": 1, "y": 2} | bad, good])
    assert reply_cameras(app, sheet["id"]) == [good | {"photos": []}]


def test_a_duplicate_camera_id_keeps_the_first_and_a_page_holds_20(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    ids = [f"{n:012x}" for n in range(21)]
    items = [{"id": i, "page": page, "x": 0, "y": 0} for i in ids]
    write_cameras(app, sheet["id"], [items[0] | {"label": "first"}, *items])
    got = reply_cameras(app, sheet["id"])
    assert [c["id"] for c in got] == ids[:20]
    assert got[0]["label"] == "first"


@pytest.mark.parametrize("text", ["{not json", '{"items": {}}', "[]"])
def test_a_malformed_cameras_file_means_no_cameras_and_is_logged(
    app: App, text: str, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = app.new_sheet()
    (app.data / "sheets" / sheet["id"] / "cameras.json").write_text(text)
    assert reply_cameras(app, sheet["id"]) == []
    assert "cameras.json" in caplog.text


def test_no_cameras_file_means_an_empty_list(app: App) -> None:
    assert reply_cameras(app, app.new_sheet()["id"]) == []


# -- upload, storage, serving, the socket (review B3, S1 to S5, S10, N1) -----------------------

MB = 1024 * 1024


def image_bytes(fmt: str, size: tuple[int, int] = (300, 200), **save: Any) -> bytes:
    out = io.BytesIO()
    mode = "RGBA" if fmt == "PNG" else "RGB"
    Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30)).save(
        out, fmt, **save
    )
    return out.getvalue()


JPEG = image_bytes("JPEG")


def sheet_with_camera(app: App, client: Client | None = None) -> tuple[str, str]:
    """A sheet (the client's own) with one camera on its first page: (sheet id, page id)."""
    reply = (client or app.client).post("/api/sheets", {"name": "Notebook"})
    assert reply.status == 201, reply.body
    sheet = reply.json
    page = sheet["pages"][0]["id"]
    folder = sheet_folder(app, sheet["id"], client)
    write_cameras(app, sheet["id"], [{"id": CAM, "page": page, "x": 10, "y": 20}], folder)
    return sheet["id"], page


def upload(
    client: Client,
    sheet_id: str,
    *,
    camera: str = CAM,
    body: bytes = JPEG,
    ctype: str = "image/jpeg",
    headers: dict[str, str | None] | None = None,
) -> Reply:
    path = f"/api/sheets/{sheet_id}/cameras/{camera}/photos"
    return client.request(
        "POST", path, raw=body, headers={"Content-Type": ctype, **(headers or {})}
    )


def stored(app: App, sheet_id: str, photo: dict[str, Any], client: Client | None = None) -> Path:
    return sheet_folder(app, sheet_id, client) / str(photo["file"])


def test_an_uploaded_jpeg_is_stored_listed_and_answered_201(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    reply = upload(app.client, sid)
    assert reply.status == 201, reply.body
    photo = reply.json["photo"]
    assert set(photo) == {"id", "file", "uploaded", "w", "h"}
    assert photo["file"] == f"photo-{CAM}-{photo['id']}.jpg"
    assert (photo["w"], photo["h"]) == (300, 200)
    (cam,) = reply_cameras(app, sid)
    assert cam["photos"] == [photo]
    folder = sheet_folder(app, sid)
    assert json.loads((folder / "photos.json").read_text())["items"] == [
        {"camera": CAM, **{k: photo[k] for k in ("id", "uploaded", "w", "h")}}
    ]
    assert not [n for n in names(folder) if n.startswith(".")]  # the temp files went


@pytest.mark.parametrize(
    ("fmt", "ctype"), [("PNG", "image/png"), ("WEBP", "image/webp"), ("JPEG", "Image/JPEG; q=1")]
)
def test_png_and_webp_are_stored_as_jpeg(app: App, fmt: str, ctype: str) -> None:
    sid, _ = sheet_with_camera(app)
    reply = upload(app.client, sid, body=image_bytes(fmt), ctype=ctype)
    assert reply.status == 201, reply.body
    with Image.open(stored(app, sid, reply.json["photo"])) as im:
        assert (im.format, im.mode, im.size) == ("JPEG", "RGB", (300, 200))


def test_a_big_photo_is_scaled_to_2400_and_a_small_one_never_up(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    big = upload(app.client, sid, body=image_bytes("PNG", (3000, 1200)), ctype="image/png")
    small = upload(app.client, sid, body=image_bytes("JPEG", (120, 90)))
    assert (big.json["photo"]["w"], big.json["photo"]["h"]) == (2400, 960)
    with Image.open(stored(app, sid, big.json["photo"])) as im:
        assert im.size == (2400, 960)
    assert (small.json["photo"]["w"], small.json["photo"]["h"]) == (120, 90)


def test_orientation_is_applied_and_every_bit_of_metadata_is_gone(app: App) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 degrees clockwise to show
    exif[0x8825] = {2: (52.0, 31.0, 0.0)}  # GPSInfo: a latitude
    exif[0x010F] = "PhoneMaker"
    body = image_bytes(
        "JPEG",
        (300, 200),
        exif=exif.tobytes(),
        icc_profile=b"fake-icc" * 20,
        comment=b"SecretComment",
        xmp=b"<x:xmpmeta>SecretXmp</x:xmpmeta>",
    )
    sid, _ = sheet_with_camera(app)
    reply = upload(app.client, sid, body=body)
    assert reply.status == 201, reply.body
    data = stored(app, sid, reply.json["photo"]).read_bytes()
    with Image.open(io.BytesIO(data)) as im:
        assert im.size == (200, 300)  # turned upright
        assert dict(im.getexif()) == {}
        assert "icc_profile" not in im.info
        assert "exif" not in im.info
    assert b"PhoneMaker" not in data
    assert b"SecretComment" not in data
    assert b"SecretXmp" not in data
    assert b"Exif" not in data


@pytest.mark.parametrize(
    ("body", "ctype"),
    [
        (JPEG, "application/json"),
        (JPEG, "image/heic"),
        (JPEG, "image/gif"),
        (image_bytes("PNG"), "image/jpeg"),  # declared one type, the bytes are another
        (b"RIFF\x00\x00\x00\x00WAVE" + bytes(100), "image/webp"),
        (b"", "image/png"),
    ],
)
def test_other_types_and_mismatched_bytes_are_415_and_keep_nothing(
    app: App, body: bytes, ctype: str
) -> None:
    sid, _ = sheet_with_camera(app)
    before = names(sheet_folder(app, sid))
    reply = upload(app.client, sid, body=body, ctype=ctype)
    assert reply.status == 415, reply.body
    assert names(sheet_folder(app, sid)) == before


def test_bytes_pillow_cannot_decode_or_too_many_pixels_are_400(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    before = names(sheet_folder(app, sid))
    broken = JPEG[:200]  # a JPEG's start, then nothing
    assert upload(app.client, sid, body=broken).status == 400
    huge = make_png(6000, 5000)  # 30 million pixels, past MAX_PIXELS
    reply = upload(app.client, sid, body=huge, ctype="image/png")
    assert reply.status == 400, reply.body
    assert names(sheet_folder(app, sid)) == before
    assert reply_cameras(app, sid)[0]["photos"] == []


def test_an_unknown_sheet_or_camera_is_404(app: App) -> None:
    sid, page = sheet_with_camera(app)
    assert upload(app.client, "ffffffffffff").status == 404
    assert upload(app.client, sid, camera=CAM2).status == 404
    write_cameras(app, sid, [{"id": CAM2, "page": page, "x": 1, "y": 1}])
    assert upload(app.client, sid).status == 404  # removed from the file


@pytest.mark.parametrize(
    ("origin", "status"),
    [("https://evil.example", 403), ("null", 403), (None, 201), ("own", 201)],
)
def test_an_origin_other_than_the_pages_own_is_403(
    app: App, origin: str | None, status: int
) -> None:
    sid, _ = sheet_with_camera(app)
    value = f"http://127.0.0.1:{app.port}" if origin == "own" else origin
    reply = upload(app.client, sid, headers={"Origin": value} if value else {})
    assert reply.status == status, reply.body


def _raw_upload(app: App, sid: str, length: str | None, ctype: str = "image/jpeg") -> int:
    head = f"POST /api/sheets/{sid}/cameras/{CAM}/photos HTTP/1.0\r\nContent-Type: {ctype}\r\n"
    if length is not None:
        head += f"Content-Length: {length}\r\n"
    status, _ = app.raw((head + "\r\n").encode())
    return status


def test_length_rules_are_answered_before_the_body_is_read(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    assert _raw_upload(app, sid, None) == 411
    assert _raw_upload(app, sid, "12x") == 400
    assert _raw_upload(app, sid, str(25 * MB + 1)) == 413  # answered with no body sent
    assert _raw_upload(app, sid, "10", ctype="text/plain") == 415


def test_a_camera_holds_5_photos_and_the_sixth_is_409_before_the_body(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    for _ in range(5):
        assert upload(app.client, sid).status == 201
    reply = upload(app.client, sid)
    assert reply.status == 409, reply.body
    assert "5 photos" in reply.json["error"]
    assert _raw_upload(app, sid, str(len(JPEG))) == 409  # no body sent at all
    assert len(reply_cameras(app, sid)[0]["photos"]) == 5
    assert len(list(sheet_folder(app, sid).glob("photo-*.jpg"))) == 5


def test_a_body_cut_short_keeps_nothing(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    head = f"POST /api/sheets/{sid}/cameras/{CAM}/photos HTTP/1.0\r\n"
    head += f"Content-Type: image/jpeg\r\nContent-Length: {len(JPEG) + 100}\r\n"
    head += f"Cookie: {app.cookie}\r\n"
    with socket.create_connection(("127.0.0.1", app.port), timeout=30) as sock:
        sock.sendall((head + "\r\n").encode() + JPEG)
        sock.shutdown(socket.SHUT_WR)
        sock.recv(65536)
    assert reply_cameras(app, sid)[0]["photos"] == []
    assert not [n for n in names(sheet_folder(app, sid)) if n.startswith(".")]


def test_a_full_members_space_refuses_an_upload_with_its_own_message(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=SMALL)
    ann = _login(app, _add(app, capsys, "Ann"))
    sid, _ = sheet_with_camera(app, ann)
    _fill_trash(app)
    reply = upload(ann, sid)
    assert reply.status == 413, reply.body
    assert "Your space is full" in reply.json["error"]
    assert not list(sheet_folder(app, sid, ann).glob("photo-*"))


def test_a_photo_is_served_to_its_owner_only_never_from_a_public_sheet(
    app: App, capsys: pytest.CaptureFixture[str]
) -> None:
    ann = _login(app, _add(app, capsys, "Ann"))
    sid, _ = sheet_with_camera(app)
    assert app.client.put(f"/api/sheets/{sid}/public", {"public": True}).status == 200
    assert upload(ann, sid).status == 404  # the admin's sheet, even a public one
    photo = upload(app.client, sid).json["photo"]
    served = app.client.get(f"/files/{sid}/{photo['file']}")
    assert served.status == 200
    assert served.headers["content-type"] == "image/jpeg"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.body == stored(app, sid, photo).read_bytes()
    assert ann.get(f"/files/{sid}/{photo['file']}").status == 404  # a real name, still refused
    own, _ = sheet_with_camera(app, ann)
    theirs = upload(ann, own).json["photo"]
    assert app.client.get(f"/files/{own}/{theirs['file']}").status == 404
    assert ann.get(f"/files/{own}/{theirs['file']}").status == 200


def test_an_unlisted_photo_is_not_served(app: App) -> None:
    sid, page = sheet_with_camera(app)
    photo = upload(app.client, sid).json["photo"]
    folder = sheet_folder(app, sid)
    stray = f"photo-{CAM}-{'a' * 12}.jpg"
    (folder / stray).write_bytes(JPEG)  # a file with no record
    assert app.client.get(f"/files/{sid}/{stray}").status == 404
    assert [p["id"] for p in reply_cameras(app, sid)[0]["photos"]] == [photo["id"]]
    write_cameras(app, sid, [{"id": CAM2, "page": page, "x": 1, "y": 1}])
    assert app.client.get(f"/files/{sid}/{photo['file']}").status == 404  # camera removed
    assert stored(app, sid, photo).is_file()  # kept on disk, unlisted


def test_every_device_on_the_sheet_gets_the_camera_message(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    with _connect(app, f"/ws?sheet={sid}") as one, _connect(app, f"/ws?sheet={sid}") as two:
        first = upload(app.client, sid).json["photo"]
        second = upload(app.client, sid).json["photo"]
        for ws in (one, two):
            assert _next(ws, "camera") == {"type": "camera", "id": CAM, "photos": [first]}
            assert _next(ws, "camera") == {"type": "camera", "id": CAM, "photos": [first, second]}


def _next(ws: ClientConnection, kind: str) -> dict[str, Any]:
    while (msg := json.loads(ws.recv(timeout=10)))["type"] != kind:
        pass
    found: dict[str, Any] = msg
    return found


# -- deleting a photo, and a page with photos (#166, review S7) ---------------------------------


def photo_path(sheet_id: str, photo: dict[str, Any], camera: str = CAM) -> str:
    return f"/api/sheets/{sheet_id}/cameras/{camera}/photos/{photo['id']}"


def test_a_deleted_photo_moves_to_its_own_trash_folder(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    first = upload(app.client, sid).json["photo"]
    second = upload(app.client, sid).json["photo"]
    picture = stored(app, sid, first).read_bytes()
    reply = app.client.delete(photo_path(sid, first))
    assert (reply.status, reply.json) == (200, {"ok": True})
    assert reply_cameras(app, sid)[0]["photos"] == [second]
    assert app.client.get(f"/files/{sid}/{first['file']}").status == 404
    (trashed,) = (app.data / "trash").iterdir()
    assert trashed.name.endswith(f"-{sid}-photo-{first['id']}")
    assert names(trashed) == {first["file"], "photo.json"}
    assert (trashed / first["file"]).read_bytes() == picture
    record = {k: first[k] for k in ("id", "uploaded", "w", "h")}
    assert json.loads((trashed / "photo.json").read_text()) == {"camera": CAM, **record}
    folder = sheet_folder(app, sid)
    assert not (folder / first["file"]).exists()
    kept = json.loads((folder / "photos.json").read_text())["items"]
    assert [r["id"] for r in kept] == [second["id"]]


def test_a_full_camera_takes_a_photo_again_after_a_delete(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    photos = [upload(app.client, sid).json["photo"] for _ in range(5)]
    assert upload(app.client, sid).status == 409
    assert app.client.delete(photo_path(sid, photos[2])).status == 200
    assert upload(app.client, sid).status == 201


def test_deleting_an_unknown_photo_is_404_and_moves_nothing(
    app: App, capsys: pytest.CaptureFixture[str]
) -> None:
    sid, page = sheet_with_camera(app)
    both = [{"id": c, "page": page, "x": 1, "y": 1} for c in (CAM, CAM2)]
    write_cameras(app, sid, both)
    photo = upload(app.client, sid).json["photo"]
    assert app.client.delete(photo_path("a" * 12, photo)).status == 404
    assert app.client.delete(photo_path(sid, photo, "b" * 12)).status == 404
    assert app.client.delete(photo_path(sid, photo, CAM2)).status == 404  # another camera's
    assert app.client.delete(photo_path(sid, {"id": "d" * 12})).status == 404
    ann = _login(app, _add(app, capsys, "Ann"))
    assert app.client.put(f"/api/sheets/{sid}/public", {"public": True}).status == 200
    assert ann.delete(photo_path(sid, photo)).status == 404  # the admin's, even on a public sheet
    form: dict[str, str | None] = {"Content-Type": "text/plain"}
    assert app.client.request("DELETE", photo_path(sid, photo), headers=form).status == 415
    assert reply_cameras(app, sid)[0]["photos"] == [photo]
    assert app.client.delete(photo_path(sid, photo)).status == 200
    assert app.client.delete(photo_path(sid, photo)).status == 404  # already gone
    assert len(list((app.data / "trash").iterdir())) == 1


def test_a_delete_reaches_every_device_on_the_sheet(app: App) -> None:
    sid, _ = sheet_with_camera(app)
    first = upload(app.client, sid).json["photo"]
    second = upload(app.client, sid).json["photo"]
    with _connect(app, f"/ws?sheet={sid}") as one, _connect(app, f"/ws?sheet={sid}") as two:
        assert app.client.delete(photo_path(sid, first)).status == 200
        for ws in (one, two):
            assert _next(ws, "camera") == {"type": "camera", "id": CAM, "photos": [second]}


def test_the_last_camera_message_carries_the_newest_list(app: App) -> None:
    """An upload's message held up while a delete runs never lands after it with the old list."""
    sid, _ = sheet_with_camera(app)
    first = upload(app.client, sid).json["photo"]
    assert app.live is not None
    spaces = app.live.spaces
    entered, release = threading.Event(), threading.Event()
    sent: list[list[str]] = []

    def slow(_member: str, _sheet: str, message: dict[str, Any]) -> None:
        if not entered.is_set():
            entered.set()
            release.wait(10)
        sent.append([p["id"] for p in message["photos"]])

    spaces.recorder_listener = slow
    adding = threading.Thread(target=upload, args=(app.client, sid))
    adding.start()
    assert entered.wait(10)
    deleting = threading.Thread(target=app.client.delete, args=(photo_path(sid, first),))
    deleting.start()
    deleting.join(0.5)  # without the lock it sends its list now, before the held one
    release.set()
    adding.join(10)
    deleting.join(10)
    assert len(sent) == 2
    assert sent[-1] == [p["id"] for p in reply_cameras(app, sid)[0]["photos"]]


@pytest.mark.parametrize("by", ["page delete", "changes file"])
def test_removing_a_page_moves_its_cameras_photos_and_records(app: App, by: str) -> None:
    sid, page = sheet_with_camera(app)
    added = app.client.post(f"/api/sheets/{sid}/pages", {}).json
    other = next(p["id"] for p in added["pages"] if p["id"] != page)
    spots = [{"id": CAM, "page": page, "x": 1, "y": 1}, {"id": CAM2, "page": other, "x": 1, "y": 1}]
    write_cameras(app, sid, spots)
    gone = [upload(app.client, sid).json["photo"] for _ in range(2)]
    stays = upload(app.client, sid, camera=CAM2).json["photo"]
    if by == "page delete":
        assert app.client.delete(f"/api/sheets/{sid}/pages/{page}").status == 200
    else:
        assert app.live is not None
        changes = json.dumps({"ops": [{"op": "delete_page", "page": page}]}).encode()
        assert app.live.spaces.store(app.data.name).apply_changes(sid, changes) == 1
    trashed = _trash_with(app, "page.json")
    assert {p["file"] for p in gone} <= names(trashed)
    records = [{"camera": CAM, **{k: p[k] for k in ("id", "uploaded", "w", "h")}} for p in gone]
    assert json.loads((trashed / "page.json").read_text())["photos"] == records
    folder = sheet_folder(app, sid)
    assert {n for n in names(folder) if n.startswith("photo-")} == {stays["file"]}
    kept = json.loads((folder / "photos.json").read_text())["items"]
    assert [r["id"] for r in kept] == [stays["id"]]
    assert [c["photos"] for c in reply_cameras(app, sid)] == [[stays]]
