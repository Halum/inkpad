"""A run's changes file (agent ADR 0020) as plain values: bytes and a page list in, a refusal with
its reason or a finished plan out. No server, no agent process, no store."""

import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from inkpad import changes
from inkpad.base import InvalidError, Page

PAGE, OTHER = "a" * 12, "b" * 12
PAGES: list[Page] = [{"id": PAGE, "background": None}, {"id": OTHER, "background": None}]
CAMERA, PHOTO = "c" * 12, "d" * 12
Op = dict[str, Any]


def raw(*ops: object) -> bytes:
    return json.dumps({"ops": ops}).encode()


def text(words: str = "Der Tisch", **fields: Any) -> Op:
    return {"kind": "text", "x": 100, "y": 200, "text": words, "size": 40} | fields


def draw(*items: object, page: str = PAGE, op: str = "draw_on") -> Op:
    return {"op": op, "page": page, "layout": list(items)}


def rect(**fields: Any) -> Op:
    return {"kind": "rect", "x": 100, "y": 100, "w": 200, "h": 100, "fill": True} | fields


def image(**fields: Any) -> Op:
    box = {"x": 0, "y": 0, "w": 1240, "h": 1754}
    return {"kind": "image", "source": {"page": PAGE}} | box | fields


def recolored(*boxes: list[int], src: str = "#111111", dst: str = "#1a4fd6") -> Op:
    return {"op": "recolor", "page": PAGE, "boxes": list(boxes), "from": src, "to": dst}


SAY_AND_ID = {"id": "e" * 12, "say": "der Tisch"}


@pytest.mark.parametrize(
    ("given", "reason"),
    [
        (b"{", "invalid JSON"),  # the one reason without the file's name
        (b"[]", "changes.json: ops must be a list of 1 to 50 operations"),
        (raw(), "changes.json: ops must be a list of 1 to 50 operations"),
        (raw("x"), "changes.json: op 1: an op must be an object"),
        (raw({"op": "burn"}), "changes.json: op 1: unknown op"),
        (raw(draw(page="f" * 12)), "changes.json: op 1: page is not a page of this sheet"),
        (
            raw({"op": "add_page", "after": "f" * 12}),
            "changes.json: op 1: after is not a page of this sheet",
        ),
        (
            raw({"op": "delete_page", "page": PAGE}, draw()),
            "changes.json: op 2: page is not a page of this sheet",
        ),
        (
            raw({"op": "delete_page", "page": PAGE}, {"op": "delete_page", "page": OTHER}),
            "changes.json: op 2: a sheet needs at least one page",
        ),
        (
            raw(draw(text(), text("a\nb"))),
            "changes.json: op 1: layout item 2: text must be one line, without line breaks",
        ),
        (
            raw(draw(text(x=-1))),
            "changes.json: op 1: layout item 1: a coordinate is outside the page",
        ),
        (
            raw(draw(rect(width=True))),
            "changes.json: op 1: layout item 1: width must be a whole number from 1 to 20",
        ),
        (
            raw(draw(rect(x=1200))),
            "changes.json: op 1: layout item 1: a rectangle must lie inside the page",
        ),
        (
            raw(draw(rect(hints=[]))),
            "changes.json: op 1: layout item 1: only a text item takes hints and sounds",
        ),
        (
            raw(draw({"kind": "circle"})),
            "changes.json: op 1: layout item 1: a layout item is a text, line, rect or image",
        ),
        (
            raw(draw(image(source={"url": "x"}))),
            'changes.json: op 1: layout item 1: an image source is {"photo", "camera"} or {"page"}',
        ),
        (
            raw(draw(image(source={"page": "f" * 12}))),
            "changes.json: op 1: an image's page is not a page of this sheet",
        ),
        (
            raw(recolored([0, 0, 9, 9], src="#ffffff")),
            "changes.json: op 1: from must be a #rrggbb colour other than white",
        ),
        (
            raw(recolored(*[[0, 0, 1240, 1754]] * 3)),
            "changes.json: op 1: recolor area too large: at most two page areas per file",
        ),
        (
            raw(draw(text(hints=[{"on": "Stuhl", "text": "chair"}]))),
            "changes.json: op 1: layout item 1: a hint's on must be a part of its item's text",
        ),
        (
            raw({"op": "set_hints", "page": PAGE, "hints": [{"boxes": [], "text": "x"}]}),
            "changes.json: op 1: a hint needs 1 to 6 boxes",
        ),
        (
            raw(draw(text(sounds=[{"on": "Tisch", "lang": "fr"}]))),
            "changes.json: op 1: layout item 1: a sound's lang must be de or en",
        ),
        (
            raw({"op": "set_sounds", "page": PAGE, "sounds": [SAY_AND_ID]}),
            "changes.json: op 1: sound 1: a sound kept by its id takes only box and side;"
            " other words need a new sound",
        ),
    ],
)
def test_a_file_that_breaks_a_rule_is_refused_with_its_reason(given: bytes, reason: str) -> None:
    with pytest.raises(InvalidError) as refused:
        changes.check(given, PAGES)
    assert str(refused.value) == reason


# -- plans: the same file with the sheet folder it is for ----------------------------------------

BOX = [100, 200, 80, 30]
RED, BLUE = (192, 0, 0), (26, 79, 214)


def put(folder: Path, kind: str, *items: Op) -> None:
    (folder / f"{kind}.json").write_text(json.dumps({"items": items}))


def hint(n: int = 0, page: str = PAGE, words: str = "the table") -> Op:
    return {"id": f"{n:012x}", "page": page, "boxes": [BOX], "text": words}


def sound(n: int = 0, page: str = PAGE, say: str = "der Tisch") -> Op:
    ident = f"{n:012x}"
    return {"id": ident, "page": page, "box": BOX, "say": say, "lang": "de", "side": "right"}


def coloured(folder: Path, name: str, color: tuple[int, int, int]) -> str:
    Image.new("RGB", (1240, 1754), color).save(folder / name)
    return name


def plan(folder: Path, *ops: Op, pages: list[Page] = PAGES) -> changes.Plan:
    return changes.check(raw(*ops), pages).plan(folder)


def seen(picture: changes.Picture | None, x: int, y: int) -> tuple[int, ...]:
    assert picture
    with Image.open(io.BytesIO(picture.data)) as im:
        pixel = im.convert("RGB").getpixel((x, y))
    assert isinstance(pixel, tuple)
    return pixel


def backgrounds(made: changes.Plan) -> list[changes.Picture]:
    return [step.background for step in made.steps if isinstance(step, changes.SetBackground)]


def camera_with(folder: Path, data: bytes) -> None:
    put(folder, "cameras", {"id": CAMERA, "page": PAGE, "x": 10, "y": 10})
    record = {"camera": CAMERA, "id": PHOTO, "uploaded": "2026-12-01", "w": 40, "h": 30}
    put(folder, "photos", record)
    (folder / f"photo-{CAMERA}-{PHOTO}.jpg").write_bytes(data)


def shot(camera: str = CAMERA, photo: str = PHOTO) -> Op:
    return image(source={"camera": camera, "photo": photo})


FORTY = [{"on": "Tisch", "text": "table"}] * 40


@pytest.mark.parametrize(
    ("op", "reason"),
    [
        (
            draw(shot(camera="f" * 12)),
            "changes.json: an image's camera is not a camera on a page of this sheet",
        ),
        (
            draw(shot(photo="f" * 12)),
            "changes.json: an image's photo is not a photo of that camera",
        ),
        (draw(shot()), f"changes.json: photo {PHOTO}: the photo could not be read"),
        (draw(image(crop=[0, 0, 1241, 10])), "changes.json: crop is outside the source"),
        (draw(image(crop=[0, 0, 0.2, 10])), "changes.json: crop is smaller than one pixel"),
        (
            recolored([0, 0, 50, 50]),
            "changes.json: nothing to recolor: no pixel in the boxes has that colour",
        ),
        (
            recolored([0, 0, 50, 50]) | {"page": OTHER},
            "changes.json: nothing to recolor: the page has no background",
        ),
        (
            {"op": "set_sounds", "page": PAGE, "sounds": [{"id": "f" * 12}]},
            "changes.json: op 1: sound 1: its id is not a sound of this page, or is used twice",
        ),
        (draw(text(hints=FORTY)), "changes.json: op 1: at most 60 hints per page"),
        (
            draw(text(x=1240, hints=FORTY[:1])),
            "changes.json: op 1: layout item 1: a hint's words are drawn outside the page",
        ),
    ],
)
def test_a_file_that_does_not_fit_the_sheet_is_refused_and_nothing_is_written(
    tmp_path: Path, op: Op, reason: str
) -> None:
    pages: list[Page] = [{"id": PAGE, "background": coloured(tmp_path, "bg.png", RED)}, PAGES[1]]
    camera_with(tmp_path, b"\xff\xd8\xff no picture")
    put(tmp_path, "hints", *(hint(n) for n in range(40)))
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(InvalidError) as refused:
        plan(tmp_path, op, pages=pages)
    assert str(refused.value) == reason
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_steps_come_in_file_order_and_an_added_page_has_its_id_already(tmp_path: Path) -> None:
    words = text(hints=[{"on": "Tisch", "text": "table"}], sounds=[{"on": "Tisch"}])
    made = plan(
        tmp_path,
        {"op": "add_page", "after": PAGE, "layout": [words]},
        {"op": "delete_page", "page": PAGE},
        {"op": "add_page"},
        draw(rect(), page=OTHER, op="set_background"),
    )
    first, gone, blank, last = made.steps
    assert isinstance(first, changes.AddPage)
    assert first.after == PAGE
    assert first.background
    assert gone == changes.DeletePage(PAGE)
    assert isinstance(blank, changes.AddPage)
    assert (blank.after, blank.background) == (None, None)
    assert isinstance(last, changes.SetBackground)
    assert last.page == OTHER
    assert len({first.page, blank.page, PAGE, OTHER}) == 4
    assert [h["page"] for h in made.hints or []] == [first.page]
    assert [(s["page"], s.get("say")) for s in made.sounds or []] == [(first.page, "Tisch")]
    assert made.ops == 4


def test_ops_on_one_page_build_on_each_other_but_a_page_source_is_from_before_the_file(
    tmp_path: Path,
) -> None:
    pages: list[Page] = [{"id": PAGE, "background": coloured(tmp_path, "bg.png", RED)}, PAGES[1]]
    made = plan(
        tmp_path,
        draw(rect(color="#111111")),
        recolored([0, 0, 1240, 1754]),
        draw(image(), page=OTHER),
        pages=pages,
    )
    drawn, repainted, copied = backgrounds(made)
    assert (seen(drawn, 150, 150), seen(drawn, 600, 600)) == ((17, 17, 17), RED)
    assert (seen(repainted, 150, 150), seen(repainted, 600, 600)) == (BLUE, RED)
    assert (seen(copied, 150, 150), seen(copied, 600, 600)) == (RED, RED)


def test_the_photo_mark_follows_the_picture(tmp_path: Path) -> None:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "green").save(out, "JPEG")
    camera_with(tmp_path, out.getvalue())
    pages: list[Page] = [
        {"id": PAGE, "background": coloured(tmp_path, "bg.png", RED), "photo": True},
        PAGES[1],
    ]
    made = plan(
        tmp_path,
        draw(rect()),  # a photo page stays one
        draw(image(), page=OTHER),  # and passes it on
        draw(rect(), page=OTHER, op="set_background"),  # until the photo is gone
        draw(shot(), page=OTHER),
        pages=pages,
    )
    pictures = backgrounds(made)
    assert [p.photo for p in pictures] == [True, True, False, True]
    assert [p.data[:2] == b"\xff\xd8" for p in pictures] == [True, True, False, True]  # JPEG


def test_an_equal_hint_or_sound_keeps_its_id_and_no_change_is_none(tmp_path: Path) -> None:
    put(tmp_path, "hints", hint(1), hint(2, OTHER))
    put(tmp_path, "sounds", sound(1), sound(2, OTHER))
    same_hint = {"boxes": [BOX], "text": "the table"}
    same_sound = {"box": BOX, "say": "der Tisch"}
    hints = {"op": "set_hints", "page": PAGE, "hints": [same_hint]}
    sounds = {"op": "set_sounds", "page": PAGE, "sounds": [same_sound]}
    kept = plan(tmp_path, hints, sounds)
    assert (kept.hints, kept.sounds, kept.steps) == (None, None, [])
    more = plan(
        tmp_path,
        hints | {"hints": [same_hint, {"boxes": [BOX], "text": "new"}]},
        sounds | {"sounds": [{"id": f"{1:012x}", "side": "left"}, same_sound | {"say": "neu"}]},
    )
    assert more.hints
    assert [h["text"] for h in more.hints] == ["the table", "the table", "new"]
    assert [h["id"] for h in more.hints[:2]] == [f"{2:012x}", f"{1:012x}"]
    assert more.sounds
    assert [(s["id"], s["side"]) for s in more.sounds[:2]] == [
        (f"{2:012x}", "right"),
        (f"{1:012x}", "left"),
    ]
    assert more.sounds[2].get("say") == "neu"
