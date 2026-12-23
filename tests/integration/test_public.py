"""Members 3: the admin's public sheets and folders, read-only for members, and Copy."""

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from inkpad import members
from tests.conftest import App, Client, make_png
from tests.integration.test_cameras import CAM, upload

KEY_RE = re.compile(r"\b[a-km-np-z2-9]{24}\b")
MISSING = "0123456789ab"


def _add(app: App, capsys: pytest.CaptureFixture[str], name: str) -> str:
    assert members.main(["add", name, "--data", str(app.root)]) == 0
    match = KEY_RE.search(capsys.readouterr().out)
    assert match
    return match[0]


def _login(app: App, key: str) -> Client:
    reply = app.anon.post("/api/login", {"key": key})
    assert reply.status == 200, reply.body
    return Client(app.port, reply.headers["set-cookie"].split(";")[0])


@pytest.fixture
def three(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> tuple[App, Client, Client]:
    """The admin plus two members, Ann and Ben, each logged in on one device."""
    app = start()
    return app, _login(app, _add(app, capsys, "Ann")), _login(app, _add(app, capsys, "Ben"))


def _public(client: Client) -> dict[str, Any]:
    reply = client.get("/api/sheets")
    assert reply.status == 200, reply.body
    section: dict[str, Any] = reply.json["public"]
    return section


def _names(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(r["name"] for r in rows)


def test_the_admin_switches_sheets_and_folders_public_and_members_see_a_public_section(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, ben = three
    alone = app.new_sheet("Alone")
    app.new_sheet("Private")
    folder = app.client.post("/api/folders", {"name": "Set"}).json
    inside = app.new_sheet("Inside")
    app.client.put(f"/api/sheets/{inside['id']}/folder", {"folder": folder["id"]})
    flagged_in_private = app.new_sheet("Flagged")
    other = app.client.post("/api/folders", {"name": "Private set"}).json
    app.client.put(f"/api/sheets/{flagged_in_private['id']}/folder", {"folder": other["id"]})

    assert _public(ann) == {"folders": [], "sheets": []}
    reply = app.client.put(f"/api/sheets/{alone['id']}/public", {"public": True})
    assert reply.status == 200, reply.body
    assert reply.json["public"] is True
    assert app.client.put(f"/api/folders/{folder['id']}/public", {"public": True}).status == 200
    put = app.client.put(f"/api/sheets/{flagged_in_private['id']}/public", {"public": True})
    assert put.status == 200

    for member in (ann, ben):
        section = _public(member)
        assert _names(section["sheets"]) == ["Alone", "Flagged"]
        assert [(f["id"], f["name"]) for f in section["folders"]] == [(folder["id"], "Set")]
        assert _names(section["folders"][0]["sheets"]) == ["Inside"]
        row = section["folders"][0]["sheets"][0]
        assert set(row) == {"id", "name", "created", "updated", "pageCount"}
        assert member.get("/api/sheets").json["sheets"] == []  # nothing lands in their own list

    admin_rows = {r["name"]: r for r in app.client.get("/api/sheets").json["sheets"]}
    assert admin_rows["Alone"]["public"] is True
    assert admin_rows["Private"]["public"] is False
    assert {
        f["name"]: f.get("public", False) for f in app.client.get("/api/folders").json["folders"]
    } == {
        "Set": True,
        "Private set": False,
    }

    # switching off hides at once
    app.client.put(f"/api/sheets/{alone['id']}/public", {"public": False})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": False})
    assert _names(_public(ann)["sheets"]) == ["Flagged"]
    assert _public(ann)["folders"] == []


def test_only_the_admin_may_switch_public_and_the_body_is_checked(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    sheet = app.new_sheet("Mine")
    folder = app.client.post("/api/folders", {"name": "Set"}).json
    own = ann.post("/api/sheets", {"name": "Ann's"}).json
    own_folder = ann.post("/api/folders", {"name": "Ann's set"}).json
    for path in (
        f"/api/sheets/{sheet['id']}/public",
        f"/api/folders/{folder['id']}/public",
        f"/api/sheets/{own['id']}/public",
        f"/api/folders/{own_folder['id']}/public",
    ):
        got = ann.put(path, {"public": True})
        missing = ann.put(re.sub("[0-9a-f]{12}", MISSING, path), {"public": True})
        assert (got.status, got.body) == (missing.status, missing.body)
        assert got.status == 404
    assert _public(ann) == {"folders": [], "sheets": []}
    for bad in ({}, {"public": 1}, {"public": "yes"}, None):
        assert app.client.put(f"/api/sheets/{sheet['id']}/public", bad).status == 400
    assert app.client.put(f"/api/sheets/{MISSING}/public", {"public": True}).status == 404
    assert app.client.put(f"/api/folders/{MISSING}/public", {"public": True}).status == 404


STROKE = {"id": "5" * 12, "color": "black", "width": 3, "points": [[100, 100, 0.5], [300, 120, 1]]}


def _admin_sheet_with_everything(app: App) -> dict[str, Any]:
    """A public admin sheet with a background, audio, ink, marks, a position, a request, a Claude
    session and an answer key, all arranged on disk the way the server and agent leave them."""
    app.drop("worksheet.png", make_png(600, 800))
    sheet_id = app.client.get("/api/sheets").json["sheets"][0]["id"]
    folder = app.data / "sheets" / sheet_id
    sheet = app.client.get(f"/api/sheets/{sheet_id}").json
    page = sheet["pages"][0]["id"]
    (folder / f"{page}.ink.json").write_text(
        json.dumps({"strokes": [STROKE], "erased": [], "ops": [], "rev": 1})
    )
    (folder / "marks.json").write_text(
        json.dumps(
            {"pages": {page: [{"kind": "label", "x": 10, "y": 10, "text": "falsch", "size": 40}]}}
        )
    )
    (folder / "audio-aaaaaaaaaaaa.mp3").write_bytes(b"ID3" + b"\0" * 500)
    (folder / "audio.json").write_text(
        json.dumps({"items": [{"id": "a" * 12, "page": page, "x": 50, "y": 60, "label": "Hör zu"}]})
    )
    recorder = {"id": "b" * 12, "page": page, "x": 70, "y": 80, "label": "Frage 1"}
    (folder / "recorders.json").write_text(json.dumps({"items": [recorder]}))
    (folder / "recording-bbbbbbbbbbbb.webm").write_bytes(b"\x1a\x45\xdf\xa3" + b"\0" * 500)
    (folder / "transcript-bbbbbbbbbbbb.json").write_text('{"lang": "de", "state": "done"}')
    camera = {"id": CAM, "page": page, "x": 90, "y": 100, "label": "Heft"}
    (folder / "cameras.json").write_text(json.dumps({"items": [camera]}))
    assert upload(app.client, sheet_id).status == 201  # the admin's own photo answer
    (folder / "requests").mkdir()
    (folder / "requests" / "20261207T000000.json").write_text('{"kind": "check"}')
    (folder / "agent-session.json").write_text('{"id": "secret-session"}')
    (folder / "instructions.md").write_text(f"Page {page}: answers are A, B, C")
    assert (
        app.client.put(f"/api/sheets/{sheet_id}/position", {"page": page, "y": 0.5}).status == 200
    )
    assert app.client.put(f"/api/sheets/{sheet_id}/public", {"public": True}).status == 200
    return app.client.get(f"/api/sheets/{sheet_id}").json  # type: ignore[no-any-return]


def test_a_member_reads_a_public_sheet_stripped_to_its_backgrounds_and_audio(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    sheet = _admin_sheet_with_everything(app)
    assert sheet["marks"]
    assert sheet["position"]
    page = sheet["pages"][0]
    seen = ann.get(f"/api/sheets/{sheet['id']}")
    assert seen.status == 200, seen.body
    assert seen.json == {
        "id": sheet["id"],
        "name": sheet["name"],
        "created": sheet["created"],
        "updated": sheet["updated"],
        "pages": [{"id": page["id"], "background": page["background"]}],
        "folder": None,
        "public": True,
        "readOnly": True,
        "marks": {},
        "audio": sheet["audio"],
        "recorders": [
            {"id": "b" * 12, "page": page["id"], "x": 70, "y": 80, "label": "Frage 1", "lang": "de"}
        ],
        "cameras": [{"id": CAM, "page": page["id"], "x": 90, "y": 100, "label": "Heft"}],
        "hints": [],
        "sounds": [],
        "position": None,
    }
    photo = sheet["cameras"][0]["photos"][0]["file"]
    assert ann.get(f"/files/{sheet['id']}/{photo}").status == 404  # never the admin's photo
    for text in ("falsch", "secret-session", "answers are", "20261207", "photo-"):
        assert text not in seen.body.decode()
    background = ann.get(f"/files/{sheet['id']}/{page['background']}")
    assert background.status == 200
    assert background.body.startswith(b"\x89PNG")
    audio = ann.request(
        "GET", f"/files/{sheet['id']}/audio-aaaaaaaaaaaa.mp3", headers={"Range": "bytes=0-9"}
    )
    assert audio.status == 206
    assert audio.body.startswith(b"ID3")


def test_a_camera_on_a_photo_page_is_left_out_of_the_public_reply_and_the_copy(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    sheet = app.new_sheet("Zwei Seiten")
    second = app.client.post(f"/api/sheets/{sheet['id']}/pages", {}).json
    folder = app.data / "sheets" / sheet["id"]
    data = json.loads((folder / "sheet.json").read_text())
    photo_page = data["pages"][-1]["id"]
    data["pages"][-1]["photo"] = True  # as an image layout item with a photo leaves it
    (folder / "sheet.json").write_text(json.dumps(data))
    kept = {"id": CAM, "page": data["pages"][0]["id"], "x": 1, "y": 2, "label": None}
    on_photo = {"id": "d" * 12, "page": photo_page, "x": 1, "y": 2, "label": None}
    (folder / "cameras.json").write_text(json.dumps({"items": [kept, on_photo]}))
    assert second, "a second page was added"
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})
    assert ann.get(f"/api/sheets/{sheet['id']}").json["cameras"] == [kept]
    copy = ann.post(f"/api/sheets/{sheet['id']}/copy", {}).json
    assert [c["id"] for c in copy["cameras"]] == [CAM]


def test_every_other_route_on_a_public_sheet_answers_404_like_a_missing_one(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    sheet = _admin_sheet_with_everything(app)
    page = sheet["pages"][0]["id"]
    private = app.new_sheet("Private")
    folder = app.client.post("/api/folders", {"name": "Shared"}).json
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    routes = [
        ("PATCH", "/api/sheets/{sheet}", {"name": "mine now"}),
        ("POST", "/api/sheets/{sheet}/pages", {}),
        ("GET", "/api/sheets/{sheet}/pages/{page}/ink", None),
        ("PUT", "/api/sheets/{sheet}/position", {"page": "{page}", "y": 0}),
        ("PUT", "/api/sheets/{sheet}/folder", {"folder": None}),
        ("PUT", "/api/sheets/{sheet}/public", {"public": False}),
        ("PUT", "/api/folders/{folder}/public", {"public": False}),
        ("POST", "/api/sheets/{sheet}/ask", {"kind": "check"}),
        ("PATCH", "/api/folders/{folder}", {"name": "mine now"}),
        ("PUT", "/api/order", {"list": "{folder}", "ids": []}),
        ("DELETE", "/api/sheets/{sheet}/pages/{page}", None),
        ("GET", "/api/folders/{folder}", None),
        ("DELETE", "/api/folders/{folder}", None),
        ("DELETE", "/api/sheets/{sheet}", None),
        ("GET", "/files/{sheet}/{page}.png", None),
    ]

    def fill(text: str, ids: dict[str, str]) -> str:
        for name, value in ids.items():
            text = text.replace("{" + name + "}", value)
        return text

    for ids in (
        {"sheet": sheet["id"], "page": page, "folder": folder["id"]},
        {"sheet": private["id"], "page": private["pages"][0]["id"], "folder": folder["id"]},
    ):
        for method, path, body in routes:
            missing = {"sheet": MISSING, "page": MISSING, "folder": MISSING}
            filled = None if body is None else json.loads(fill(json.dumps(body), ids))
            got = ann.request(method, fill(path, ids), filled)
            want = ann.request(method, fill(path, missing), filled)
            assert (got.status, got.body) == (want.status, want.body), (method, path, got.body)
            assert got.status == 404, (method, path)
    assert ann.get(f"/api/sheets/{private['id']}").status == 404  # private stays invisible
    gone = app.data / "sheets" / sheet["id"]
    assert (gone / "sheet.json").exists()
    assert json.loads((gone / "sheet.json").read_text())["name"] == sheet["name"]


def test_a_member_gets_no_socket_on_a_public_sheet(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    sheet = app.new_sheet("Shared")
    app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True})

    def open_as(cookie: str) -> ClientConnection:
        return connect(
            f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet['id']}",
            origin=Origin(f"http://127.0.0.1:{app.port}"),
            additional_headers={"Cookie": cookie},
            open_timeout=5,
        )

    with pytest.raises(InvalidStatus) as refused:
        open_as(ann.cookie or "")
    assert refused.value.response.status_code == 403
    with open_as(app.cookie) as ws:  # the admin keeps working on the original
        assert json.loads(ws.recv(timeout=3))["type"] in {"marks", "count", "agent", "pages"}


def _space(app: App, name: str) -> Path:
    member = next(m for m in members.registry(app.root) if m["name"] == name)
    return app.root / "spaces" / str(member["id"])


def test_copy_makes_a_clean_snapshot_in_the_members_space(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    original = _admin_sheet_with_everything(app)
    source = app.data / "sheets" / original["id"]
    before = sorted(p.name for p in source.iterdir())

    reply = ann.post(f"/api/sheets/{original['id']}/copy", {})
    assert reply.status == 201, reply.body
    copy = reply.json
    assert copy["id"] != original["id"]
    assert copy["name"] == original["name"]
    assert copy["folder"] is None
    assert copy["public"] is False
    assert copy["marks"] == {}
    assert copy["position"] is None
    assert copy["recorders"] == [
        {"id": "b" * 12, "page": copy["pages"][0]["id"], "x": 70, "y": 80}
        | {"label": "Frage 1", "lang": "de", "state": "none"}
    ]
    assert copy["cameras"] == [
        {"id": CAM, "page": copy["pages"][0]["id"], "x": 90, "y": 100}
        | {"label": "Heft", "photos": []}
    ]
    old_page, new_page = original["pages"][0]["id"], copy["pages"][0]["id"]
    assert len(copy["pages"]) == 1
    assert new_page != old_page
    assert copy["audio"] == [
        {
            "id": "a" * 12,
            "page": new_page,
            "x": 50,
            "y": 60,
            "label": "Hör zu",
            "file": "audio-aaaaaaaaaaaa.mp3",
        }
    ]

    folder = _space(app, "Ann") / "sheets" / copy["id"]
    background = copy["pages"][0]["background"]
    assert background == f"bg-{new_page}.png"
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [
            "sheet.json",
            background,
            "audio.json",
            "audio-aaaaaaaaaaaa.mp3",
            "instructions.md",
            "recorders.json",
            "cameras.json",
        ]
    )  # never a recording, a transcript, a photo or photos.json
    assert (folder / background).read_bytes() == (
        source / original["pages"][0]["background"]
    ).read_bytes()
    assert (folder / "audio-aaaaaaaaaaaa.mp3").read_bytes() == (
        source / "audio-aaaaaaaaaaaa.mp3"
    ).read_bytes()
    assert (folder / "instructions.md").read_text() == f"Page {new_page}: answers are A, B, C"
    assert ann.get(f"/files/{copy['id']}/{background}").status == 200
    assert upload(ann, copy["id"]).status == 201  # the copy's camera works
    assert len(ann.get(f"/api/sheets/{copy['id']}").json["cameras"][0]["photos"]) == 1

    again = ann.post(f"/api/sheets/{original['id']}/copy", {}).json
    assert again["id"] not in {copy["id"], original["id"]}
    assert sorted(r["id"] for r in ann.get("/api/sheets").json["sheets"]) == sorted(
        [copy["id"], again["id"]]
    )
    assert sorted(p.name for p in source.iterdir()) == before  # the original is untouched

    # switching public off hides it at once; the copies stay the member's
    app.client.put(f"/api/sheets/{original['id']}/public", {"public": False})
    assert ann.get(f"/api/sheets/{original['id']}").status == 404
    assert ann.post(f"/api/sheets/{original['id']}/copy", {}).status == 404
    assert ann.get(f"/files/{original['id']}/{original['pages'][0]['background']}").status == 404
    assert ann.get(f"/api/sheets/{copy['id']}").status == 200


def test_only_public_sheets_and_folders_can_be_copied(three: tuple[App, Client, Client]) -> None:
    app, ann, ben = three
    private = app.new_sheet("Private")
    folder = app.client.post("/api/folders", {"name": "Private set"}).json
    bens = ben.post("/api/sheets", {"name": "Ben's"}).json
    missing_sheet = ann.post(f"/api/sheets/{MISSING}/copy", {})
    missing_folder = ann.post(f"/api/folders/{MISSING}/copy", {})
    assert missing_sheet.status == missing_folder.status == 404
    for path in (f"/api/sheets/{private['id']}/copy", f"/api/sheets/{bens['id']}/copy"):
        got = ann.post(path, {})
        assert (got.status, got.body) == (missing_sheet.status, missing_sheet.body)
    got = ann.post(f"/api/folders/{folder['id']}/copy", {})
    assert (got.status, got.body) == (missing_folder.status, missing_folder.body)
    assert ann.get("/api/sheets").json["sheets"] == []


def test_copying_a_public_folder_makes_a_same_named_folder_of_copies(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    folder = app.client.post("/api/folders", {"name": "Lektion 3"}).json
    sheets = [app.new_sheet(name) for name in ("Hören", "Lesen")]
    for sheet in sheets:
        app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    app.new_sheet("Outside")
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})

    reply = ann.post(f"/api/folders/{folder['id']}/copy", {})
    assert reply.status == 201, reply.body
    made = reply.json["folder"]
    assert made["name"] == "Lektion 3"
    assert made["id"] != folder["id"]
    assert [f["id"] for f in ann.get("/api/folders").json["folders"]] == [made["id"]]
    rows = ann.get("/api/sheets").json["sheets"]
    assert sorted(r["name"] for r in rows) == ["Hören", "Lesen"]
    assert {r["folder"] for r in rows} == {made["id"]}
    assert {r["id"] for r in rows} == {s["id"] for s in reply.json["sheets"]}
    assert not {r["id"] for r in rows} & {s["id"] for s in sheets}


def test_a_damaged_public_sheet_answers_404_like_a_missing_one(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    sheet = _admin_sheet_with_everything(app)
    background = sheet["pages"][0]["background"]
    (app.data / "sheets" / sheet["id"] / "sheet.json").write_text("{damaged")
    for path, missing in (
        (f"/api/sheets/{sheet['id']}", f"/api/sheets/{MISSING}"),
        (f"/files/{sheet['id']}/{background}", f"/files/{MISSING}/{background}"),
    ):
        got, want = ann.get(path), ann.get(missing)
        assert (got.status, got.body) == (want.status, want.body)
        assert got.status == 404
    got = ann.post(f"/api/sheets/{sheet['id']}/copy", {})
    want = ann.post(f"/api/sheets/{MISSING}/copy", {})
    assert (got.status, got.body) == (want.status, want.body)


def _public_folder(app: App, name: str) -> dict[str, Any]:
    folder: dict[str, Any] = app.client.post("/api/folders", {"name": name}).json
    sheet = app.new_sheet("Inside")
    app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    app.client.put(f"/api/folders/{folder['id']}/public", {"public": True})
    return folder


def test_copying_into_a_used_name_numbers_the_copy(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    folder = _public_folder(app, "Lektion 3")
    assert ann.post("/api/folders", {"name": "lektion 3"}).status == 201
    names = [
        ann.post(f"/api/folders/{folder['id']}/copy", {}).json["folder"]["name"] for _ in range(2)
    ]
    assert names == ["Lektion 3 (2)", "Lektion 3 (3)"]


def test_a_decomposed_name_counts_as_used_when_copying(
    three: tuple[App, Client, Client],
) -> None:
    app, ann, _ = three
    folder = _public_folder(app, "\u00dcbungen")  # Ü composed
    assert ann.post("/api/folders", {"name": "U\u0308bungen"}).status == 201  # decomposed
    copy = ann.post(f"/api/folders/{folder['id']}/copy", {}).json["folder"]["name"]
    assert copy == "\u00dcbungen (2)"


def test_copies_at_once_get_different_numbers(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    folder = _public_folder(app, "Lektion 4")
    with ThreadPoolExecutor(4) as pool:
        replies = list(
            pool.map(lambda _: ann.post(f"/api/folders/{folder['id']}/copy", {}), range(4))
        )
    assert [r.status for r in replies] == [201] * 4
    names = sorted(r.json["folder"]["name"] for r in replies)
    assert names == ["Lektion 4", "Lektion 4 (2)", "Lektion 4 (3)", "Lektion 4 (4)"]


def test_a_long_name_is_cut_so_the_number_fits(three: tuple[App, Client, Client]) -> None:
    app, ann, _ = three
    long = "Ü" * 117 + " ab"
    folder = _public_folder(app, long)
    assert ann.post(f"/api/folders/{folder['id']}/copy", {}).json["folder"]["name"] == long
    copy = ann.post(f"/api/folders/{folder['id']}/copy", {}).json["folder"]["name"]
    assert copy == "Ü" * 116 + " (2)"
