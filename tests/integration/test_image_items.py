"""Pictures in pages (#168, spec #164): the image layout item of a changes file."""

import json
import re
from typing import Any

import pytest
from PIL import Image

from tests.conftest import App, Client
from tests.integration.test_agent import FAKE, _ask, _wait_not_working
from tests.integration.test_agent_make import _note, _pages, _run
from tests.integration.test_cameras import CAM, image_bytes, sheet_with_camera, upload
from tests.integration.test_public import _add, _login

RED = (200, 30, 30)


@pytest.fixture
def agent_app(start: Any) -> App:
    app: App = start(agent_command=FAKE)
    return app


def _photo(app: App, size: tuple[int, int] = (300, 200)) -> tuple[str, str, str]:
    """A sheet with a camera holding one red photo: (sheet id, first page id, photo id)."""
    sheet_id, page = sheet_with_camera(app)
    reply = upload(app.client, sheet_id, body=image_bytes("JPEG", size))
    assert reply.status == 201, reply.body
    return sheet_id, page, reply.json["photo"]["id"]


def _pixels(app: App, sheet_id: str, background: str) -> Image.Image:
    with Image.open(app.data / "sheets" / sheet_id / background) as im:
        return im.convert("RGB")


def _near(px: object, want: tuple[int, int, int], off: int = 30) -> bool:
    assert isinstance(px, tuple)
    return all(abs(a - b) <= off for a, b in zip(px, want, strict=True))


def test_add_page_shows_a_photo_contained_in_its_box_as_a_jpeg_marked_photo(
    agent_app: App,
) -> None:
    sheet_id, first, photo = _photo(agent_app)
    image = {
        "kind": "image",
        "source": {"photo": photo, "camera": CAM},
        "x": 100,
        "y": 100,
        "w": 600,
        "h": 600,
    }
    _run(agent_app, sheet_id, "make", [{"op": "add_page", "after": first, "layout": [image]}])
    pages = _pages(agent_app, sheet_id)
    assert len(pages) == 2
    assert "photo" not in pages[0]
    assert pages[1]["photo"] is True
    assert re.fullmatch(r"bg-[0-9a-f]{12}\.jpg", pages[1]["background"])
    im = _pixels(agent_app, sheet_id, pages[1]["background"])
    assert im.size == (1240, 1754)
    assert _near(im.getpixel((400, 400)), RED)  # 300 x 200 fits as 600 x 400, centred
    assert _near(im.getpixel((400, 150)), (255, 255, 255))  # letterbox above it
    assert _near(im.getpixel((400, 650)), (255, 255, 255))  # and below


def _image(source: dict[str, str], **box: Any) -> dict[str, Any]:
    return {"kind": "image", "source": source, "x": 0, "y": 0, "w": 1240, "h": 1754} | box


def test_a_page_source_with_crop_and_cover_reuses_part_of_a_page_and_makes_no_mark(
    agent_app: App,
) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    blue = {"kind": "rect", "x": 100, "y": 100, "w": 200, "h": 100, "fill": True, "color": "blue"}
    _run(
        agent_app, sheet["id"], "make", [{"op": "set_background", "page": first, "layout": [blue]}]
    )
    crop = _image({"page": first}, crop=[100, 100, 200, 100], fit="cover", w=400, h=400)
    _run(agent_app, sheet["id"], "update", [{"op": "add_page", "layout": [crop]}])
    made = _pages(agent_app, sheet["id"])[1]
    assert "photo" not in made
    assert made["background"].endswith(".png")
    im = _pixels(agent_app, sheet["id"], made["background"])
    blue_rgb = (0x1A, 0x4F, 0xD6)
    assert _near(im.getpixel((5, 5)), blue_rgb)  # cover fills the whole box with the cut-out
    assert _near(im.getpixel((395, 395)), blue_rgb)
    assert _near(im.getpixel((450, 200)), (255, 255, 255))  # nothing outside the box


def test_the_photo_mark_carries_through_draw_on_and_page_sources_and_set_background_clears_it(
    agent_app: App,
) -> None:
    sheet_id, first, photo = _photo(agent_app)
    _run(
        agent_app,
        sheet_id,
        "make",
        [{"op": "draw_on", "page": first, "layout": [_image({"photo": photo, "camera": CAM})]}],
    )
    pages = _pages(agent_app, sheet_id)
    assert pages[0]["photo"] is True
    line = {"kind": "line", "points": [[0, 10], [100, 10]]}
    _run(
        agent_app,
        sheet_id,
        "update",
        [
            {"op": "draw_on", "page": first, "layout": [line]},  # the photo stays under it
            {"op": "add_page", "layout": [_image({"page": first}, w=300, h=300)]},
            {"op": "add_page", "layout": [line]},
        ],
    )
    pages = _pages(agent_app, sheet_id)
    assert [p.get("photo") for p in pages] == [True, True, None]
    assert pages[0]["background"].endswith(".jpg")
    assert pages[2]["background"].endswith(".png")
    _run(agent_app, sheet_id, "update", [{"op": "set_background", "page": first, "layout": [line]}])
    again = _pages(agent_app, sheet_id)[0]
    assert "photo" not in again
    assert again["background"].endswith(".png")


MISSING = "0123456789ab"


@pytest.mark.parametrize(
    "bad",
    [
        {"source": {"photo": "PHOTO", "camera": MISSING}},
        {"source": {"photo": MISSING, "camera": CAM}},
        {"source": {"page": MISSING}},
        {"source": {"photo": "PHOTO"}},
        {"source": {"page": "FIRST", "photo": "PHOTO"}},
        {"crop": [0, 0, 301, 200]},
        {"crop": [-1, 0, 10, 10]},
        {"crop": [0, 0, 0, 10]},
        {"crop": [10, 10, 0.4, 0.4]},
        {"crop": [0, 0, 10]},
        {"x": 1000, "w": 300},
        {"h": 0},
        {"fit": "stretch"},
    ],
)
def test_a_bad_image_fails_the_whole_file_and_changes_nothing(
    agent_app: App, bad: dict[str, Any]
) -> None:
    sheet_id, first, photo = _photo(agent_app)
    item = _image({"photo": photo, "camera": CAM}, w=300, h=300) | bad
    item = json.loads(json.dumps(item).replace("PHOTO", photo).replace("FIRST", first))
    before = _pages(agent_app, sheet_id)
    note = _note(agent_app, {"ops": [{"op": "add_page"}, {"op": "add_page", "layout": [item]}]})
    assert _ask(agent_app, sheet_id, {"kind": "make", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "failed"
    assert _pages(agent_app, sheet_id) == before
    requests = agent_app.data / "sheets" / sheet_id / "requests"
    result = json.loads(next(requests.glob("*.result.json")).read_text())
    assert "changes.json" in result["stderr"]  # refused as a bad file, not a crash


def test_a_camera_on_a_deleted_page_is_no_source(agent_app: App) -> None:
    sheet_id, first, photo = _photo(agent_app)
    _run(agent_app, sheet_id, "make", [{"op": "add_page"}])
    _run(agent_app, sheet_id, "update", [{"op": "delete_page", "page": first}])
    note = _note(
        agent_app,
        {"ops": [{"op": "add_page", "layout": [_image({"photo": photo, "camera": CAM})]}]},
    )
    assert _ask(agent_app, sheet_id, {"kind": "make", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "failed"


def test_at_most_ten_images_per_file(agent_app: App) -> None:
    sheet_id, _, photo = _photo(agent_app)
    image = _image({"photo": photo, "camera": CAM}, w=100, h=100)
    _run(agent_app, sheet_id, "make", [{"op": "add_page", "layout": [image] * 10}])
    assert len(_pages(agent_app, sheet_id)) == 2
    note = _note(
        agent_app,
        {
            "ops": [
                {"op": "add_page", "layout": [image] * 6},
                {"op": "add_page", "layout": [image] * 5},
            ]
        },
    )
    assert _ask(agent_app, sheet_id, {"kind": "make", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "failed"
    assert len(_pages(agent_app, sheet_id)) == 2


def test_a_page_keeps_its_picture_after_the_photo_is_deleted_or_the_source_page_changes(
    agent_app: App,
) -> None:
    sheet_id, first, photo = _photo(agent_app)
    _run(
        agent_app,
        sheet_id,
        "make",
        [
            {"op": "add_page", "layout": [_image({"photo": photo, "camera": CAM})]},
            {"op": "add_page", "layout": [_image({"page": first})]},
        ],
    )
    pages = _pages(agent_app, sheet_id)
    kept = {
        p["id"]: (agent_app.data / "sheets" / sheet_id / p["background"]).read_bytes()
        for p in pages[1:]
    }
    gone = agent_app.client.delete(f"/api/sheets/{sheet_id}/cameras/{CAM}/photos/{photo}")
    assert gone.status in (200, 204), gone.body
    line = {"kind": "line", "points": [[0, 10], [100, 10]], "width": 9}
    _run(agent_app, sheet_id, "update", [{"op": "set_background", "page": first, "layout": [line]}])
    after = _pages(agent_app, sheet_id)
    for page in after[1:]:
        path = agent_app.data / "sheets" / sheet_id / page["background"]
        assert path.read_bytes() == kept[page["id"]]
    im = _pixels(agent_app, sheet_id, after[1]["background"])
    assert _near(im.getpixel((620, 877)), RED)


def test_a_file_reads_a_page_source_as_it_was_before_its_own_ops(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    black = {"kind": "rect", "x": 0, "y": 0, "w": 1240, "h": 1754, "fill": True}
    _run(
        agent_app,
        sheet["id"],
        "make",
        [
            {"op": "set_background", "page": first, "layout": [black]},
            {"op": "add_page", "layout": [_image({"page": first})]},
        ],
    )
    made = _pages(agent_app, sheet["id"])[1]
    im = _pixels(agent_app, sheet["id"], made["background"])
    assert _near(im.getpixel((620, 877)), (255, 255, 255))  # first was blank before the file


# -- public sheets and Copy (review B2 ruling) ------------------------------------------------


@pytest.fixture
def admin_and_ann(start: Any, capsys: pytest.CaptureFixture[str]) -> tuple[App, Client]:
    app = start(agent_command=FAKE)
    return app, _login(app, _add(app, capsys, "Ann"))


def _photo_sheet(app: App) -> tuple[str, list[dict[str, Any]]]:
    """A public admin sheet: a plain page, a photo page and a page drawn from the photo page,
    with an audio item on each page: (sheet id, its pages)."""
    sheet_id, _, photo = _photo(app)
    _run(
        app,
        sheet_id,
        "make",
        [{"op": "add_page", "layout": [_image({"photo": photo, "camera": CAM})]}],
    )
    second = _pages(app, sheet_id)[1]["id"]
    _run(app, sheet_id, "update", [{"op": "add_page", "layout": [_image({"page": second})]}])
    pages = _pages(app, sheet_id)
    folder = app.data / "sheets" / sheet_id
    items = []
    for n, page in enumerate(pages):
        audio = f"{n + 10:012x}"
        (folder / f"audio-{audio}.mp3").write_bytes(b"ID3" + b"\0" * 50)
        items.append({"id": audio, "page": page["id"], "x": 5, "y": 5})
    (folder / "audio.json").write_text(json.dumps({"items": items}))
    assert app.client.put(f"/api/sheets/{sheet_id}/public", {"public": True}).status == 200
    return sheet_id, pages


def test_a_member_never_gets_photo_pages_of_a_public_sheet(
    admin_and_ann: tuple[App, Client],
) -> None:
    app, ann = admin_and_ann
    sheet_id, pages = _photo_sheet(app)
    assert [p.get("photo") for p in pages] == [None, True, True]
    seen = ann.get(f"/api/sheets/{sheet_id}").json
    assert seen["pages"] == [{"id": pages[0]["id"], "background": pages[0]["background"]}]
    assert [a["page"] for a in seen["audio"]] == [pages[0]["id"]]
    for page in pages[1:]:
        assert ann.get(f"/files/{sheet_id}/{page['background']}").status == 404
        assert app.client.get(f"/files/{sheet_id}/{page['background']}").status == 200
    listed = next(s for s in ann.get("/api/sheets").json["public"]["sheets"] if s["id"] == sheet_id)
    assert listed["pageCount"] == 1


def test_copy_skips_photo_pages_and_what_sits_on_them(admin_and_ann: tuple[App, Client]) -> None:
    app, ann = admin_and_ann
    sheet_id, _ = _photo_sheet(app)
    copy = ann.post(f"/api/sheets/{sheet_id}/copy", {})
    assert copy.status == 201, copy.body
    assert len(copy.json["pages"]) == 1
    assert "photo" not in copy.json["pages"][0]
    assert [a["page"] for a in copy.json["audio"]] == [copy.json["pages"][0]["id"]]
    folder = next((app.root / "spaces").glob(f"*/sheets/{copy.json['id']}"))
    assert not list(folder.glob("bg-*.jpg"))


def test_a_public_sheet_of_only_photo_pages_is_not_shown_or_copied(
    admin_and_ann: tuple[App, Client],
) -> None:
    app, ann = admin_and_ann
    sheet_id, pages = _photo_sheet(app)
    _run(app, sheet_id, "update", [{"op": "delete_page", "page": pages[0]["id"]}])
    assert ann.get(f"/api/sheets/{sheet_id}").status == 404
    assert ann.post(f"/api/sheets/{sheet_id}/copy", {}).status == 404
    assert sheet_id not in [s["id"] for s in ann.get("/api/sheets").json["public"]["sheets"]]


def _prompt(app: App, sheet_id: str, kind: str) -> str:
    _run(app, sheet_id, kind, note="show my photo")
    ran = json.loads((app.data / "sheets" / sheet_id / "ran.json").read_text())
    return str(ran["prompt"])


@pytest.mark.parametrize("kind", ["make", "update"])
def test_the_make_and_update_prompts_describe_the_image_item(agent_app: App, kind: str) -> None:
    sheet_id, _ = sheet_with_camera(agent_app)
    prompt = _prompt(agent_app, sheet_id, kind)
    assert '"kind": "image"' in prompt
    assert '"source": {"photo": "<photoId>", "camera": "<cameraId>"}' in prompt
    assert '"source": {"page": "<pageId>"}' in prompt
    assert '"crop"' in prompt
    assert '"fit": "cover"' in prompt
    assert "use draw_on, not set_background" in prompt
    plain = _prompt(agent_app, agent_app.new_sheet()["id"], kind)
    assert '"source": {"page": "<pageId>"}' in plain
    assert '"photo"' not in plain  # no cameras: the prompt names no photo source


def test_a_sheet_with_a_photo_page_but_no_cameras_still_gets_the_draw_on_advice(
    agent_app: App,
) -> None:
    sheet_id, first, photo = _photo(agent_app)
    image = _image({"photo": photo, "camera": CAM})
    _run(agent_app, sheet_id, "make", [{"op": "draw_on", "page": first, "layout": [image]}])
    (agent_app.data / "sheets" / sheet_id / "cameras.json").write_text('{"items": []}')
    prompt = _prompt(agent_app, sheet_id, "update")
    assert "use draw_on, not set_background" in prompt
    assert '"camera": "<cameraId>"' not in prompt  # no camera, so no photo source
