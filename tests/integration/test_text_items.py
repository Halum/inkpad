"""Typed answers (agent ADR 0024): text items are ink, saved over the socket like strokes."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from PIL import ImageChops

from inkpad.render import FONT
from tests.conftest import App
from tests.integration.test_ops import ack, ink_file, new_id, open_ws, recv, send, stroke
from tests.integration.test_render import count, wait_png


def text_item(sid: str | None = None, **over: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": sid or new_id(),
        "kind": "text",
        "color": "blue",
        "size": 32,
        "x": 200,
        "y": 400,
        "text": "der Tisch, schön",
    }
    return item | over


def test_add_text_is_saved_acked_and_forwarded(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        op = send(a, {"type": "add", "page": page, "stroke": item})
        assert recv(a) == {"type": "ack", "op": op}
        assert recv(b) == {"type": "add", "page": page, "stroke": item}
    assert ink_file(app, sheet)["strokes"] == [item]
    assert app.client.get(f"/api/sheets/{sheet['id']}/pages/{page}/ink").json["strokes"] == [item]
    assert json.loads(app.page_path(sheet["id"], page, ".ink.json").read_bytes())["rev"] == 1


def test_erase_restore_and_resend_work_for_text_ids(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item, s = text_item(), stroke()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        add = {"type": "add", "page": page, "stroke": item}
        op = send(a, dict(add))
        assert recv(a) == {"type": "ack", "op": op}
        assert recv(b)["type"] == "add"
        ack(a, send(a, {"type": "add", "page": page, "stroke": s}))
        recv(b)
        assert send(a, dict(add, op=op)) == op  # resend of a known op: acked, not applied again
        ack(a, op)
        ack(a, send(a, {"type": "erase", "page": page, "id": item["id"]}))
        assert recv(b) == {"type": "erase", "page": page, "id": item["id"]}
        on_disk = ink_file(app, sheet)
        assert ([i["id"] for i in on_disk["strokes"]], on_disk["erased"]) == (
            [s["id"]],
            [item["id"]],
        )
        ack(a, send(a, {"type": "add", "page": page, "stroke": item}))  # erased id: ignored
        ack(a, send(a, {"type": "restore", "page": page, "stroke": item}))
        assert recv(b) == {"type": "restore", "page": page, "stroke": item}
    on_disk = ink_file(app, sheet)
    assert ([i["id"] for i in on_disk["strokes"]], on_disk["erased"]) == (
        [s["id"], item["id"]],
        [],
    )
    assert on_disk["strokes"][1] == item  # restored last, in the same shape


def test_a_text_op_for_a_deleted_page_is_kept_in_late_ops(app: App) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    app.client.post(f"/api/sheets/{sheet['id']}/pages")
    assert app.client.delete(f"/api/sheets/{sheet['id']}/pages/{first}").status == 200
    item = text_item()
    with open_ws(app, sheet) as a:
        ack(a, send(a, {"type": "add", "page": first, "stroke": item}))
    [late] = (app.data / "trash").glob(f"*-{sheet['id']}-{first}/late-ops.json")
    assert json.loads(late.read_text()) == [{"type": "add", "page": first, "stroke": item}]


def is_id(value: str) -> bool:
    return len(value) == 12 and all(c in "0123456789abcdef" for c in value)


def test_a_file_with_legacy_strokes_and_text_items_still_loads(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    old = {"color": "black", "width": 3, "points": [[1, 2, 0.5], [3, 4, 0.5]]}  # no id, no kind
    item = text_item()
    path = app.page_path(sheet["id"], page, ".ink.json")
    url = f"/api/sheets/{sheet['id']}/pages/{page}/ink"
    path.write_text(json.dumps({"strokes": [old, item]}))
    got = app.client.get(url).json["strokes"]
    assert got[0]["points"] == old["points"]
    assert is_id(got[0]["id"])
    assert got[1] == item
    path.write_text(json.dumps({"strokes": [old]}))
    only = app.client.get(url)
    assert only.status == 200
    assert only.json["strokes"][0]["points"] == old["points"]


def test_a_stored_text_item_without_an_id_makes_the_page_corrupt(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = {k: v for k, v in text_item().items() if k != "id"}
    app.page_path(sheet["id"], page, ".ink.json").write_text(json.dumps({"strokes": [item]}))
    got = app.client.get(f"/api/sheets/{sheet['id']}/pages/{page}/ink")
    assert got.status == 500


LONG = "x" * 300
BAD_ITEMS: list[tuple[str, dict[str, Any]]] = [
    ("size 20", {"size": 20}),
    ("size 32.5", {"size": 32.5}),
    ("size string", {"size": "32"}),
    ("size bool", {"size": True}),
    ("empty text", {"text": ""}),
    ("301 characters", {"text": "x" * 301}),
    ("301 emoji", {"text": "\U0001f600" * 301}),
    ("newline", {"text": "a\nb"}),
    ("tab", {"text": "a\tb"}),
    ("nul", {"text": "a\x00b"}),
    ("zero width space", {"text": "a\u200bb"}),
    ("bidi override", {"text": "a\u202eb"}),
    ("soft hyphen", {"text": "a\u00adb"}),
    ("line separator", {"text": "a\u2028b"}),
    ("paragraph separator", {"text": "a\u2029b"}),
    ("lone surrogate", {"text": "a\ud800b"}),
    ("text not a string", {"text": 5}),
    ("bad color", {"color": "green"}),
    ("x too small", {"x": -1241}),
    ("x too large", {"x": 2481}),
    ("y too small", {"y": -1755}),
    ("y too large", {"y": 3509}),
    ("x a string", {"x": "5"}),
    ("unknown kind", {"kind": "image"}),
    ("id not hex", {"id": "ZZZZZZZZZZZZ"}),
]


@pytest.mark.parametrize(("why", "over"), BAD_ITEMS, ids=[b[0] for b in BAD_ITEMS])
def test_a_bad_text_item_is_refused_and_nothing_is_saved(
    app: App, why: str, over: dict[str, Any]
) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item() | over
    with open_ws(app, sheet) as a:
        for kind in ("add", "restore"):
            op = send(a, {"type": kind, "page": page, "stroke": item})
            reply = recv(a)
            assert reply["type"] == "error", why
            assert reply["op"] == op, why
            assert "retry" not in reply
        good = send(a, {"type": "add", "page": page, "stroke": text_item()})
        assert recv(a) == {"type": "ack", "op": good}  # the socket is still fine
    assert len(ink_file(app, sheet)["strokes"]) == 1


@pytest.mark.parametrize(
    "text",
    [
        LONG,
        "\U0001f600" * 300,
        "a\u200d\U0001f600",
        "Stra\u00dfe \u00fc\u00f6\u00e4",
        " ",
        "\u00a0x",
    ],
    ids=["300 chars", "300 emoji", "zwj", "umlauts", "space", "nbsp"],
)
def test_text_within_the_limits_is_accepted(app: App, text: str) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item(text=text)
    with open_ws(app, sheet) as a:
        ack(a, send(a, {"type": "add", "page": page, "stroke": item}))
    assert ink_file(app, sheet)["strokes"] == [item]


@pytest.mark.parametrize("size", [24, 32, 44])
def test_the_three_pen_sizes_and_the_edge_coordinates_are_accepted(app: App, size: int) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    with open_ws(app, sheet) as a:
        ack(
            a,
            send(a, {"type": "add", "page": page, "stroke": text_item(size=size, x=-1240, y=3508)}),
        )
        ack(
            a,
            send(a, {"type": "add", "page": page, "stroke": text_item(size=size, x=2480, y=-1754)}),
        )
    assert len(ink_file(app, sheet)["strokes"]) == 2


def test_extra_fields_on_a_text_item_are_dropped(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        extra = item | {"points": [[1, 2, 3]], "z": 1}
        ack(a, send(a, {"type": "add", "page": page, "stroke": extra}))
        assert recv(b) == {"type": "add", "page": page, "stroke": item}
    assert ink_file(app, sheet)["strokes"] == [item]


def test_a_text_item_counts_as_one_item_and_no_points(
    start: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("inkpad.store.MAX_STROKES", 3)
    monkeypatch.setattr("inkpad.store.MAX_POINTS_TOTAL", 3)
    app = start()
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    three = {**stroke(), "points": [[1, 2, 0.5], [3, 4, 0.5], [5, 6, 0.5]]}
    with open_ws(app, sheet) as a:
        ack(a, send(a, {"type": "add", "page": page, "stroke": three}))  # point budget used up
        send(a, {"type": "add", "page": page, "stroke": stroke()})
        assert recv(a)["error"].startswith("page is full")
        ack(a, send(a, {"type": "add", "page": page, "stroke": text_item()}))  # 0 points
        ack(a, send(a, {"type": "add", "page": page, "stroke": text_item()}))
        send(a, {"type": "add", "page": page, "stroke": text_item()})  # the 4th item
        assert recv(a)["error"].startswith("page is full")
        ack(a, send(a, {"type": "erase", "page": page, "id": three["id"]}))
        ack(a, send(a, {"type": "add", "page": page, "stroke": text_item()}))
    assert len(ink_file(app, sheet)["strokes"]) == 3


def test_draw_stays_stroke_only(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        a.send(json.dumps({"type": "draw", "page": page, **item}))
        reply = recv(a)
        assert reply["type"] == "error"
        assert "op" not in reply
        a.send(
            json.dumps(
                {
                    "type": "draw",
                    "page": page,
                    **item,
                    "first": 0,
                    "width": 3,
                    "points": [[1, 2, 0.5]],
                }
            )
        )
        # a draw is rebuilt from its stroke fields only: kind and text never reach the others
        assert recv(b) == {
            "type": "draw",
            "page": page,
            "id": item["id"],
            "color": "blue",
            "width": 3,
            "first": 0,
            "points": [[1, 2, 0.5]],
        }


def test_the_page_png_draws_the_text_at_its_spot(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item(text="HHHH", color="black", size=44, x=300, y=500)
    with open_ws(app, sheet) as a:
        ack(a, send(a, {"type": "add", "page": page, "stroke": item}))
    grey = wait_png(app, sheet, 1).convert("L")
    box = ImageChops.invert(grey).point(lambda v: 255 if v > 100 else 0).getbbox()
    assert box is not None
    left, top, right, bottom = box
    assert 300 <= left <= 312  # baseline-left: H has a small left bearing
    assert 500 - 44 <= top <= 500 - 25  # capitals of a 44 unit font are about 32 tall
    assert 498 <= bottom <= 501  # they stand on the baseline, nothing below it
    assert 100 <= right - left <= 150  # four H's of about 30 units each


def test_the_png_text_uses_the_pen_colour(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    item = text_item(text="HHHH", color="red", size=44, x=300, y=500)
    with open_ws(app, sheet) as a:
        ack(a, send(a, {"type": "add", "page": page, "stroke": item}))
    im = wait_png(app, sheet, 1)
    assert count(im, lambda p: p[0] > 150 and p[1] < 40 and p[2] < 40) > 200  # the pen, #c00000


def test_the_font_is_served_as_font_ttf_from_the_one_source_file(app: App) -> None:
    got = app.client.get("/fonts/DejaVuSans.ttf")
    assert got.status == 200
    assert got.headers["content-type"] == "font/ttf"
    assert got.body == FONT.read_bytes()
    assert app.client.get("/fonts/nothing.ttf").status == 404
    assert app.client.get("/fonts/../store.py").status == 404
    assert app.client.get("/fonts/LICENSE_DEJAVU").status == 404


def test_the_agent_prompt_says_typed_answers_are_exact_in_ink_json(
    start: Callable[..., App],
) -> None:
    app = start(agent_key="k" * 16)
    assert app.agent
    sheet = app.new_sheet()
    for request in ({"kind": "check"}, {"kind": "check", "page": sheet["pages"][0]["id"]}):
        prompt = app.agent.prompt(sheet["id"], request)
        assert 'kind "text"' in prompt
        assert ".ink.json" in prompt
