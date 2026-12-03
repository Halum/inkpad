"""Ask Claude update: colours, draw_on and recolor edit part of a page (agent ADR 0025)."""

import json
import secrets
from collections.abc import Callable
from typing import Any

import pytest
from PIL import Image

from tests.conftest import App
from tests.integration.test_agent import FAKE, KEY, _ask, _unlock, _wait_not_working
from tests.integration.test_agent_make import _note, _pages, _run

PINK = (233, 30, 140)
TEAL = (0, 128, 128)
OFF_BLACK = (0x23, 0x1F, 0x20)


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY, agent_command=FAKE)


def _background(app: App, sheet: dict[str, Any]) -> str:
    """Give the first page a PDF-style background: pink words, a black rule, off-black words."""
    image = Image.new("RGB", (1240, 1754), "white")
    image.paste(PINK, (100, 100, 300, 140))  # pink words
    image.paste(PINK, (320, 100, 330, 140))
    image.paste((244, 142, 197), (340, 100, 350, 140))  # their smooth edge: half white, half pink
    image.paste((0, 0, 0), (100, 150, 900, 153))  # a table rule right under them
    image.paste(OFF_BLACK, (400, 200, 600, 240))  # words in the off-black a PDF prints
    image.paste(PINK, (700, 500, 800, 540))  # pink words outside every box below
    return _install(app, sheet, image)


def _install(app: App, sheet: dict[str, Any], image: Image.Image) -> str:
    folder = app.data / "sheets" / sheet["id"]
    name = f"bg-{secrets.token_hex(6)}.png"
    image.save(folder / name)
    doc = json.loads((folder / "sheet.json").read_text())
    doc["pages"][0]["background"] = name
    (folder / "sheet.json").write_text(json.dumps(doc))
    return name


def _pixels(app: App, sheet: dict[str, Any]) -> Image.Image:
    name = _pages(app, sheet["id"])[0]["background"]
    with Image.open(app.data / "sheets" / sheet["id"] / name) as im:
        return im.convert("RGB").copy()


def _near(got: Any, want: tuple[int, ...], by: int = 3) -> bool:
    return all(abs(g - w) <= by for g, w in zip(got, want, strict=True))


def _refused(app: App, sheet: dict[str, Any], ops: list[dict[str, Any]]) -> None:
    before = _pages(app, sheet["id"])
    note = _note(app, {"ops": ops})
    body = {"kind": "update", "note": note}
    assert _ask(app, sheet["id"], _unlock(app), body).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"
    assert _pages(app, sheet["id"]) == before


@pytest.mark.parametrize(
    ("color", "pixel"),
    [
        ("white", (255, 255, 255)),
        ("blue", (0x1A, 0x4F, 0xD6)),
        ("red", (0xC0, 0, 0)),
        ("#00AA00", (0, 0xAA, 0)),
        ("#00aa00", (0, 0xAA, 0)),
    ],
)
def test_a_layout_colour_can_be_a_pen_colour_white_or_any_hex(
    agent_app: App, color: str, pixel: tuple[int, int, int]
) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    black = {"kind": "rect", "x": 0, "y": 0, "w": 1240, "h": 1754, "fill": True}
    paint = {"kind": "rect", "x": 10, "y": 10, "w": 50, "h": 50, "fill": True, "color": color}
    _run(
        agent_app,
        sheet["id"],
        "update",
        [{"op": "set_background", "page": page, "layout": [black, paint]}],
    )
    assert _pixels(agent_app, sheet).getpixel((30, 30)) == pixel


@pytest.mark.parametrize(
    "color",
    ["#ff1744", "#FF1744", "#ff2a50", "#e8103c", "pink", "#12345", "#gggggg", "ff0000", 5, None],
)
def test_a_colour_near_the_marks_red_or_unknown_fails_the_file(agent_app: App, color: Any) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = {"kind": "rect", "x": 1, "y": 1, "w": 5, "h": 5, "color": color}
    _refused(agent_app, sheet, [{"op": "set_background", "page": page, "layout": [item]}])


def test_draw_on_keeps_what_the_background_already_shows(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    old = _background(agent_app, sheet)
    paint = {"kind": "rect", "x": 1000, "y": 1000, "w": 50, "h": 50, "fill": True, "color": "blue"}
    _run(agent_app, sheet["id"], "update", [{"op": "draw_on", "page": page, "layout": [paint]}])
    new = _pixels(agent_app, sheet)
    assert new.getpixel((1010, 1010)) == (0x1A, 0x4F, 0xD6)
    assert new.getpixel((150, 120)) == PINK
    assert new.getpixel((500, 220)) == OFF_BLACK
    assert new.getpixel((200, 151)) == (0, 0, 0)
    assert _pages(agent_app, sheet["id"])[0]["background"] != old
    assert not (agent_app.data / "sheets" / sheet["id"] / old).exists()
    assert any((d / old).exists() for d in (agent_app.data / "trash").iterdir() if d.is_dir())


def test_draw_on_a_page_without_a_background_draws_on_white(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    paint = {"kind": "rect", "x": 10, "y": 10, "w": 50, "h": 50, "fill": True, "color": "#00aa00"}
    _run(agent_app, sheet["id"], "update", [{"op": "draw_on", "page": page, "layout": [paint]}])
    new = _pixels(agent_app, sheet)
    assert new.size == (1240, 1754)
    assert new.getpixel((30, 30)) == (0, 0xAA, 0)
    assert new.getpixel((500, 500)) == (255, 255, 255)


def test_draw_on_fits_a_small_background_to_the_page_with_white_margins(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _install(
        agent_app, sheet, Image.new("RGB", (100, 50), (0, 0, 0))
    )  # fits as 1240 x 620, centred
    paint = {"kind": "rect", "x": 0, "y": 0, "w": 5, "h": 5, "fill": True, "color": "blue"}
    _run(agent_app, sheet["id"], "update", [{"op": "draw_on", "page": page, "layout": [paint]}])
    new = _pixels(agent_app, sheet)
    assert new.size == (1240, 1754)
    assert new.getpixel((620, 877)) == (0, 0, 0)
    assert new.getpixel((620, 100)) == (255, 255, 255)


def _recolor(page: str, boxes: list[list[float]], src: str, dst: str) -> dict[str, Any]:
    return {"op": "recolor", "page": page, "boxes": boxes, "from": src, "to": dst}


def test_recolor_repaints_only_matching_pixels_inside_the_boxes(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    # the box covers the pink words and the black rule under them
    _run(
        agent_app,
        sheet["id"],
        "update",
        [_recolor(page, [[90, 90, 230, 70]], "#e91e8c", "#008080")],
    )
    new = _pixels(agent_app, sheet)
    assert _near(new.getpixel((150, 120)), TEAL)  # pink words are teal now
    assert new.getpixel((200, 151)) == (0, 0, 0)  # the rule is left alone
    assert new.getpixel((325, 120)) == PINK  # pink, but outside the box
    assert new.getpixel((700 + 50, 520)) == PINK
    assert new.getpixel((500, 220)) == OFF_BLACK  # another colour, outside the box


def test_recolor_keeps_smooth_edges_by_blending_to_the_new_colour(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    _run(
        agent_app,
        sheet["id"],
        "update",
        [_recolor(page, [[300, 90, 100, 70]], "#e91e8c", "#008080")],
    )
    half = _pixels(agent_app, sheet).getpixel((345, 120))  # half way between white and pink
    assert _near(half, (128, 191, 191), 4)  # half way between white and teal


def test_recolor_matches_off_black_text_with_from_black(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    _run(
        agent_app,
        sheet["id"],
        "update",
        [_recolor(page, [[390, 190, 220, 60]], "#000000", "#1a4fd6")],
    )
    got = _pixels(agent_app, sheet).getpixel((500, 220))
    a = 0.872  # how far the off-black is from white towards black
    assert _near(got, tuple(round(255 + a * (c - 255)) for c in (0x1A, 0x4F, 0xD6)), 4)


def test_recolor_from_a_colour_to_itself_is_a_match_not_a_failure(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    _run(
        agent_app,
        sheet["id"],
        "update",
        [_recolor(page, [[90, 90, 230, 70]], "#e91e8c", "#e91e8c")],
    )
    assert _pixels(agent_app, sheet).getpixel((150, 120)) == PINK


def test_recolor_with_nothing_to_match_fails_the_file(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    _refused(agent_app, sheet, [_recolor(page, [[90, 90, 230, 70]], "#1a4fd6", "#008080")])


def test_recolor_on_a_page_without_a_background_fails_the_file(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _refused(agent_app, sheet, [_recolor(page, [[0, 0, 100, 100]], "#000000", "#008080")])


@pytest.mark.parametrize(
    "bad",
    [
        {"boxes": []},
        {"boxes": [[0, 0, 10, 10]] * 51},
        {"boxes": [[0, 0, 0, 10]]},
        {"boxes": [[0, 0, 10, -1]]},
        {"boxes": [[1200, 0, 100, 10]]},
        {"boxes": [[0, 1700, 10, 100]]},
        {"boxes": [[0, 0, 10]]},
        {"boxes": [[0, 0, 10, "x"]]},
        {"boxes": "all"},
        {"from": "#ffffff"},
        {"from": "#FFFFFF"},
        {"from": "black"},
        {"from": "#12345"},
        {"to": "#ff1744"},
        {"to": "blue"},
    ],
)
def test_a_malformed_recolor_fails_the_file(agent_app: App, bad: dict[str, Any]) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    op = {**_recolor(page, [[90, 90, 230, 70]], "#e91e8c", "#008080"), **bad}
    _refused(agent_app, sheet, [op])


def test_later_ops_see_the_background_the_earlier_ones_made(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    _background(agent_app, sheet)
    fill = {"kind": "rect", "x": 0, "y": 0, "w": 1240, "h": 1754, "fill": True, "color": "#e91e8c"}
    dot = {"kind": "rect", "x": 600, "y": 600, "w": 20, "h": 20, "fill": True, "color": "blue"}
    _run(
        agent_app,
        sheet["id"],
        "update",
        [
            {"op": "set_background", "page": page, "layout": [fill]},
            {"op": "draw_on", "page": page, "layout": [dot]},
            _recolor(page, [[0, 0, 1240, 1754]], "#e91e8c", "#008080"),
        ],
    )
    new = _pixels(agent_app, sheet)
    assert _near(new.getpixel((10, 10)), TEAL)  # the whole pink page was recoloured
    assert new.getpixel((610, 610)) == (0x1A, 0x4F, 0xD6)  # the blue dot is not pink
    assert new.getpixel((150, 120)) != PINK  # the old background is gone
