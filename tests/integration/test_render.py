"""The server draws each page PNG (background plus ink, never marks) and stamps it with the rev."""

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from PIL import Image

from tests.conftest import FIXTURES, App
from tests.integration.test_ops import ack, ink_file, open_ws, send, stroke


def png_rev(path: Path) -> str | None:
    try:
        with Image.open(path) as im:
            return im.info.get("inkpad-rev")
    except FileNotFoundError:
        return None


def wait_png(app: App, sheet: dict[str, Any], rev: int, n: int = 0) -> Image.Image:
    """Wait until the page PNG shows this ink revision (Claude's freshness check), then load it."""
    path = app.page_path(sheet["id"], sheet["pages"][n]["id"], ".png")
    end = time.monotonic() + 15
    while png_rev(path) != str(rev):
        assert time.monotonic() < end, f"PNG rev {png_rev(path)} never reached {rev}"
        time.sleep(0.05)
    with Image.open(path) as im:
        return im.convert("RGB")


RGB = tuple[int, int, int]


def count(im: Image.Image, hit: Callable[[RGB], bool]) -> int:
    return sum(1 for px in im.get_flattened_data() if hit(cast(RGB, px)))


def ink_at(im: Image.Image, x: int, y: int) -> bool:
    """Darker than the white page at this pixel."""
    return sum(cast(RGB, im.getpixel((x, y)))) < 600


def dark(px: tuple[int, int, int]) -> bool:
    return max(px) < 90


def marks_red(px: tuple[int, int, int]) -> bool:
    return px[0] > 230 and px[1] < 80


def test_an_op_redraws_the_png_with_ink_and_no_marks(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    marks = {"kind": "stroke", "points": [[100, 600], [1100, 600]], "width": 12}
    (app.data / "sheets" / sheet["id"] / "marks.json").write_text(
        json.dumps({"pages": {page: [marks]}})
    )
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, {"type": "add", "page": page, "stroke": stroke()}))
    rev = ink_file(app, sheet)["rev"]
    assert rev == 1
    im = wait_png(app, sheet, rev)
    assert im.size == (1240, 1754)
    assert count(im, dark) > 300
    assert count(im, marks_red) == 0
    assert im.getpixel((50, 1500)) == (255, 255, 255)


def test_an_erase_redraws_the_png_without_the_stroke(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    s = stroke()
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, {"type": "add", "page": page, "stroke": s}))
        ack(ws, send(ws, {"type": "erase", "page": page, "id": s["id"]}))
    assert count(wait_png(app, sheet, 2), dark) == 0


def test_a_thin_low_pressure_stroke_is_a_connected_line(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    pts = [[100 + 4 * i, 500 + (i % 2) * 0.5, 0.12] for i in range(201)]  # 100..900, Baseus 0.12
    thin = {**stroke(), "color": "black", "width": 3, "points": pts}
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, {"type": "add", "page": page, "stroke": thin}))
    im = wait_png(app, sheet, 1)
    gaps = [x for x in range(105, 896) if not any(ink_at(im, x, y) for y in range(495, 507))]
    assert gaps == []  # no column along the line is left blank
    tall = [y for y in range(480, 520) if ink_at(im, 500, y)]
    assert 1 <= len(tall) <= 4  # width 3 x (0.3 + 1.4 x 0.12) = 1.4 units: thin, not bold


def test_the_png_holds_the_background(app: App) -> None:
    app.drop("photo.jpg", (FIXTURES / "photo.jpg").read_bytes())
    listed = app.client.get("/api/sheets").json["sheets"][0]
    sheet = app.client.get(f"/api/sheets/{listed['id']}").json
    with open_ws(app, sheet) as ws:
        ack(ws, send(ws, {"type": "add", "page": sheet["pages"][0]["id"], "stroke": stroke()}))
    im = wait_png(app, sheet, 1)
    assert count(im, lambda px: min(px) < 235) > 20000


def test_stale_pngs_are_drawn_on_start(app: App, start: Callable[..., App]) -> None:
    sheet = app.new_sheet()
    two = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    with open_ws(app, two) as ws:
        ack(ws, send(ws, {"type": "add", "page": two["pages"][0]["id"], "stroke": stroke()}))
    wait_png(app, two, 1)
    folder = app.data / "sheets" / sheet["id"]
    ink = ink_file(app, two)
    ink["rev"] = 7  # the ink moved on while the server was down
    (folder / f"{two['pages'][0]['id']}.ink.json").write_text(json.dumps(ink))
    (folder / f"{two['pages'][1]['id']}.png").unlink(missing_ok=True)
    again = start(app.data)
    wait_png(again, two, 7, n=0)
    assert count(wait_png(again, two, 0, n=1), dark) == 0  # a blank page gets a PNG too
