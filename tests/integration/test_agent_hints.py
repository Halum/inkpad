"""Ask AI writes hints (#202, spec #200): the changes file, the live message and the prompts."""

import errno
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from inkpad import store as store_module
from tests.conftest import App
from tests.integration.test_agent import FAKE, _ask, _wait_not_working
from tests.integration.test_agent_make import _note, _pages, _run
from tests.integration.test_cameras import _next
from tests.integration.test_hints import HINT, HINT2, hint, reply_hints, write_hints
from tests.integration.test_live import _connect

Box = list[float]


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_command=FAKE)


def text(words: str, *hints: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """A text layout item with hints on it."""
    item = {"kind": "text", "x": 120, "y": 400, "text": words, "size": 60, "hints": list(hints)}
    return item | fields


def words_drawn(app: App, sheet_id: str, page: int) -> list[tuple[int, int, int, int]]:
    """Where the words of a page's one line of print really are: (left, top, right, bottom) of the
    dark pixels, split at gaps as wide as a space."""
    name = _pages(app, sheet_id)[page]["background"]
    with Image.open(app.data / "sheets" / sheet_id / name) as im:
        dark = im.convert("L").point(lambda v: 255 if v < 200 else 0)
    columns = [x for x in range(dark.width) if dark.crop((x, 0, x + 1, dark.height)).getbbox()]
    spans: list[list[int]] = []
    for x in columns:
        if spans and x - spans[-1][1] < 14:
            spans[-1][1] = x + 1
        else:
            spans.append([x, x + 1])
    found = []
    for left, right in spans:
        box = dark.crop((left, 0, right, dark.height)).getbbox()
        assert box
        found.append((left, box[1], right, box[3]))
    return found


def assert_around(box: Box, word: tuple[int, int, int, int]) -> None:
    x, y, w, h = box
    left, top, right, bottom = word
    assert abs(x - left) <= 8  # a letter's own side bearing
    assert abs(x + w - right) <= 8
    assert y <= top
    assert y + h >= bottom


@pytest.mark.parametrize(
    ("line", "on", "nth"),
    [
        ("Der Tisch ist rund", "Tisch", 1),
        ("AVAVAVAV To", "To", 1),  # kerned print before it
        ("rund und rund", "rund", 0),  # the first occurrence counts
        ("das ist টেবিল hier", "টেবিল", 2),
        ("টেবিল ist der Tisch", "Tisch", 3),
        ("das ist কি hier", "ক", 2),  # half of a joined letter counts as the whole
        ("das ist কি hier", "\N{BENGALI VOWEL SIGN I}", 2),
    ],
)
def test_a_hint_on_a_text_item_is_boxed_where_the_words_are_drawn(
    agent_app: App, line: str, on: str, nth: int
) -> None:
    sheet = agent_app.new_sheet()
    layout = [text(line, {"on": on, "text": " table "})]
    _run(agent_app, sheet["id"], "make", [{"op": "add_page", "layout": layout}])
    (made,) = reply_hints(agent_app.client, sheet["id"])
    assert made["page"] == _pages(agent_app, sheet["id"])[1]["id"]
    assert made["text"] == "table"
    (box,) = made["boxes"]
    assert_around(box, words_drawn(agent_app, sheet["id"], 1)[nth])


def test_hints_of_a_group_are_one_hint_with_a_box_per_line(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    layout = [
        text("Ich gehe heute", {"on": "gehe heute", "text": "I am going", "group": "s1"}),
        text("Haus", {"on": "Haus", "text": "house"}, y=700),
        text("nach Hause.", {"on": "nach Hause.", "group": "s1"}, y=480),
    ]
    _run(agent_app, sheet["id"], "make", [{"op": "add_page", "layout": layout}])
    sentence, house = reply_hints(agent_app.client, sheet["id"])
    assert (sentence["text"], house["text"]) == ("I am going", "house")
    assert len(house["boxes"]) == 1
    first, second = sentence["boxes"]
    assert first[0] > 120
    assert (second[0], second[1]) == (120, first[1] + 80)


@pytest.mark.parametrize(
    ("x", "size", "words"),
    [(400, 8, "i"), (1236, 40, "Haus"), (0, 8, "i"), (1238, 8, "i"), (1100, 200, "Haus")],
)
def test_a_small_or_overhanging_box_is_widened_and_kept_inside_the_page(
    agent_app: App, x: int, size: int, words: str
) -> None:
    sheet = agent_app.new_sheet()
    layout = [text(words, {"on": words, "text": "a"}, x=x, y=4, size=size)]
    _run(agent_app, sheet["id"], "make", [{"op": "add_page", "layout": layout}])
    ((left, top, w, h),) = reply_hints(agent_app.client, sheet["id"])[0]["boxes"]
    assert w >= 8
    assert h >= 8
    assert left >= 0
    assert top == 0
    assert left + w <= 1240
    assert left <= x < left + w


def _sheet_with(app: App, *hints: dict[str, Any]) -> tuple[str, str]:
    """A sheet whose page has these hints: (sheet id, page id)."""
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    write_hints(app, sheet["id"], [h | {"page": page} for h in hints])
    return sheet["id"], page


def test_set_hints_replaces_them_and_an_equal_hint_keeps_its_id(agent_app: App) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""), hint("", id=HINT2, text="saucer"))
    before = agent_app.client.get(f"/api/sheets/{sheet_id}").json["pages"]
    same = {"boxes": [[139, 374, 108, 30]], "text": " cup "}
    given = [{"boxes": [[10, 20, 30, 40], [10, 60, 30, 40]], "text": "new"}, same, same]
    _run(agent_app, sheet_id, "update", [{"op": "set_hints", "page": page, "hints": given}])
    new, kept, twin = reply_hints(agent_app.client, sheet_id)
    assert (new["text"], new["boxes"]) == ("new", given[0]["boxes"])
    assert kept == hint(page)
    assert twin == kept | {"id": twin["id"]}
    assert len({new["id"], kept["id"], twin["id"], HINT2}) == 4
    assert agent_app.client.get(f"/api/sheets/{sheet_id}").json["pages"] == before
    assert not list((agent_app.data / "sheets" / sheet_id).glob("*.ink.json"))


def test_an_empty_set_hints_removes_them_and_the_old_file_is_in_the_trash(agent_app: App) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    old = (agent_app.data / "sheets" / sheet_id / "hints.json").read_bytes()
    _run(agent_app, sheet_id, "update", [{"op": "set_hints", "page": page, "hints": []}])
    assert reply_hints(agent_app.client, sheet_id) == []
    (trashed,) = (agent_app.data / "trash").glob(f"*-{sheet_id}-hints")
    assert (trashed / "hints.json").read_bytes() == old


def test_set_background_drops_old_hints_draw_on_adds_and_recolor_keeps(agent_app: App) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    other = agent_app.client.post(f"/api/sheets/{sheet_id}/pages", {}).json["pages"][-1]["id"]
    write_hints(agent_app, sheet_id, [hint(page), hint(other, id=HINT2)])

    def texts() -> list[tuple[str, str]]:
        return [(h["page"], h["text"]) for h in reply_hints(agent_app.client, sheet_id)]

    def layout(word: str) -> list[dict[str, Any]]:
        return [text(word, {"on": word, "text": word.upper()})]

    drawn = {"op": "draw_on", "page": page, "layout": layout("one")}
    _run(agent_app, sheet_id, "update", [drawn])
    assert sorted(texts()) == sorted([(other, "cup"), (page, "cup"), (page, "ONE")])
    assert HINT in [h["id"] for h in reply_hints(agent_app.client, sheet_id)]
    black = {"op": "recolor", "boxes": [[0, 0, 1240, 1000]], "from": "#111111", "to": "#1a4fd6"}
    kept = reply_hints(agent_app.client, sheet_id)
    _run(agent_app, sheet_id, "update", [black | {"page": page}])
    assert reply_hints(agent_app.client, sheet_id) == kept
    new = {"op": "set_background", "page": page, "layout": layout("two")}
    _run(agent_app, sheet_id, "update", [new, drawn | {"layout": layout("three")}])
    assert texts() == [(other, "cup"), (page, "TWO"), (page, "THREE")]
    _run(agent_app, sheet_id, "update", [new | {"layout": []}])
    assert texts() == [(other, "cup")]


def test_hints_of_a_page_the_same_file_deletes_are_gone(agent_app: App) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    ops: list[dict[str, Any]] = [
        {"op": "add_page", "layout": [text("neu", {"on": "neu", "text": "new"})]},
        {"op": "delete_page", "page": page},
    ]
    _run(agent_app, sheet_id, "update", ops)
    (only,) = reply_hints(agent_app.client, sheet_id)
    assert (only["page"], only["text"]) == (_pages(agent_app, sheet_id)[0]["id"], "new")


BOX = [10, 20, 30, 40]
GOOD = {"boxes": [BOX], "text": "ok"}


def _layout_op(*hints: object, **fields: Any) -> dict[str, Any]:
    item = text("Der Tisch", **fields) | {"hints": list(hints)}
    return {"op": "draw_on", "page": "PAGE", "layout": [item]}


@pytest.mark.parametrize(
    "bad",
    [
        _layout_op({"on": "Stuhl", "text": "chair"}),
        _layout_op({"on": "", "text": "x"}),
        _layout_op({"on": " ", "text": "x"}),
        _layout_op({"on": 3, "text": "x"}),
        _layout_op({"on": "Tisch"}),
        _layout_op({"on": "Tisch", "group": "a"}),  # the first of a group has the text
        _layout_op({"on": "Tisch", "text": "x", "group": ""}),
        _layout_op({"on": "Tisch", "text": "x", "group": "g" * 21}),
        _layout_op({"on": "Tisch", "text": "x" * 301}),
        _layout_op({"on": "Tisch", "text": "a\tb"}),
        _layout_op({"on": "Tisch", "text": "\N{ZERO WIDTH JOINER}"}),
        _layout_op("Tisch"),
        _layout_op({"on": "Tisch", "text": "x"}, text="Der\nTisch"),
        _layout_op({"on": "Tisch", "text": "x"}, x=1240),  # drawn wholly outside the page
        _layout_op(*[{"on": "Tisch", "text": "x", "group": "g"}] * 7),
        _layout_op(*[{"on": "Tisch", "text": "x"}] * 60),  # with the old one it is 61
        {
            "op": "draw_on",
            "page": "PAGE",
            "layout": [{"kind": "rect", "x": 1, "y": 1, "w": 9, "h": 9, "hints": []}],
        },
        {"op": "set_hints", "page": "0" * 12, "hints": []},
        {"op": "set_hints", "page": "PAGE"},
        {"op": "set_hints", "page": "PAGE", "hints": [GOOD] * 61},
        {"op": "set_hints", "page": "PAGE", "hints": ["x"]},
        {"op": "set_hints", "page": "PAGE", "hints": [GOOD | {"boxes": []}]},
        {"op": "set_hints", "page": "PAGE", "hints": [GOOD | {"boxes": [BOX] * 7}]},
        {"op": "set_hints", "page": "PAGE", "hints": [GOOD | {"boxes": [[1, 2, 7, 40]]}]},
        {"op": "set_hints", "page": "PAGE", "hints": [GOOD | {"boxes": [[1230, 2, 30, 40]]}]},
        {"op": "set_hints", "page": "PAGE", "hints": [GOOD | {"text": " "}]},
        {"op": "set_hints", "page": "PAGE", "hints": [{"boxes": [BOX]}]},
    ],
)
def test_an_invalid_hint_fails_the_whole_file_with_a_reason(
    agent_app: App, bad: dict[str, Any]
) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    before = agent_app.client.get(f"/api/sheets/{sheet_id}").json
    good = {"op": "set_hints", "page": page, "hints": [GOOD]}
    ops = [{"op": "add_page"}, good | {"hints": [GOOD, hint(page)]}]
    if bad.get("op") == "draw_on" and len(bad["layout"][0]["hints"]) == 60:
        ops = []
    ops.append(json.loads(json.dumps(bad).replace("PAGE", page)))
    note = _note(agent_app, {"ops": ops})
    assert _ask(agent_app, sheet_id, {"kind": "update", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "failed"
    assert agent_app.client.get(f"/api/sheets/{sheet_id}").json == before
    folder = agent_app.data / "sheets" / sheet_id / "requests"
    refused = json.loads(next(folder.glob("*.result.json")).read_text())["refused"]
    assert refused.startswith(f"changes.json: op {len(ops)}: ")


def test_a_check_writes_no_hints(agent_app: App) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    _run(agent_app, sheet_id, "check", [{"op": "set_hints", "page": page, "hints": []}])
    assert reply_hints(agent_app.client, sheet_id) == [hint(page)]


def test_every_device_on_the_sheet_gets_the_whole_list_when_hints_change(agent_app: App) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    add = {"op": "add_page", "layout": [text("neu", {"on": "neu", "text": "new"})]}
    path = f"/ws?sheet={sheet_id}"
    with _connect(agent_app, path) as one, _connect(agent_app, path) as two:
        _run(agent_app, sheet_id, "update", [{"op": "draw_on", "page": page, "layout": []}])
        _run(agent_app, sheet_id, "update", [add])
        for ws in (one, two):  # the first message is the second run's: the first changed no hint
            message = _next(ws, "hints")
            assert message == {
                "type": "hints",
                "hints": reply_hints(agent_app.client, sheet_id),
            }
            assert [h["text"] for h in message["hints"]] == ["cup", "new"]


def _prompt(app: App, sheet_id: str, kind: str) -> str:
    assert app.agent
    return app.agent.prompt(sheet_id, {"kind": kind})


@pytest.mark.parametrize("kind", ["make", "update"])
def test_the_make_and_update_prompts_say_how_and_when_to_write_hints(
    agent_app: App, kind: str
) -> None:
    prompt = _prompt(agent_app, agent_app.new_sheet()["id"], kind)
    for told in (
        '"hints": [{"on": "Tisch", "text": "table"}]',
        '"group"',
        '{"op": "set_hints", "page": "<pageId>", "hints": [{"boxes": ',
        "at most 60 hints",
        "Add hints where they help the writer",
        "in the language the sheet, its instructions or the guide explains things in",
        "Add none when the note, the instructions or the guide says so",
        "give a clue, not the answer, unless the writer asked for the answer",
        "leave the hints of the other pages alone",
    ):
        assert told in prompt
    assert "Hints there are now" not in prompt


@pytest.mark.parametrize("kind", ["make", "update"])
def test_the_prompt_counts_the_hints_of_each_page_and_never_quotes_one(
    agent_app: App, kind: str
) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""), hint("", id=HINT2, text="a secret answer"))
    prompt = _prompt(agent_app, sheet_id, kind)
    assert f"Hints there are now: page {page}: 2. They are in hints.json" in prompt
    assert "secret" not in prompt


def test_the_prompt_stays_small_whatever_hints_json_holds(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    folder = agent_app.data / "sheets" / sheet["id"]
    empty = len(_prompt(agent_app, sheet["id"], "update"))
    data = json.loads((folder / "sheet.json").read_text())
    data["pages"] = [{"id": f"{n:012x}", "background": None} for n in range(300)]
    (folder / "sheet.json").write_text(json.dumps(data))
    rows = [
        hint(p["id"], id=f"{60 * n + k:012x}", text="x" * 300)
        for n, p in enumerate(data["pages"])
        for k in range(60)
    ]
    write_hints(agent_app, sheet["id"], rows)
    prompt = _prompt(agent_app, sheet["id"], "update")
    assert "and 200 more pages" in prompt
    assert len(prompt) - empty < 4000


def test_a_check_prompt_says_nothing_about_hints(agent_app: App) -> None:
    sheet_id, _ = _sheet_with(agent_app, hint(""))
    assert "hint" not in _prompt(agent_app, sheet_id, "check").lower()


def test_a_file_measures_at_most_600_hints(agent_app: App) -> None:
    sheet_id, _ = _sheet_with(agent_app, hint(""))
    page = {
        "op": "add_page",
        "layout": [text("a", *[{"on": "a", "text": "x"}] * 60)],
    }
    note = _note(agent_app, {"ops": [page] * 10 + [{"op": "add_page", "layout": [text("a")]}]})
    assert _ask(agent_app, sheet_id, {"kind": "make", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "idle"
    assert len(reply_hints(agent_app.client, sheet_id)) == 601
    more = page | {"layout": [text("a", {"on": "a", "text": "x"})]}
    note = _note(agent_app, {"ops": [page] * 10 + [more]})
    assert _ask(agent_app, sheet_id, {"kind": "make", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "failed"
    assert len(_pages(agent_app, sheet_id)) == 12
    assert "at most 600 hints" in _prompt(agent_app, sheet_id, "update")


def test_a_failed_write_keeps_the_hints_the_sheet_had(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheet_id, page = _sheet_with(agent_app, hint(""))
    real = store_module._atomic_write

    def full(path: Path, data: bytes, mode: int | None = None) -> None:
        if path.name == "hints.json":
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, data, mode)

    monkeypatch.setattr(store_module, "_atomic_write", full)
    note = _note(agent_app, {"ops": [{"op": "set_hints", "page": page, "hints": []}]})
    assert _ask(agent_app, sheet_id, {"kind": "update", "note": note}).status == 202
    assert _wait_not_working(agent_app, sheet_id) == "failed"
    assert reply_hints(agent_app.client, sheet_id) == [hint(page)]


@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_a_hints_file_that_is_no_regular_file_moves_to_the_trash_unfollowed(
    agent_app: App, kind: str
) -> None:
    sheet = agent_app.new_sheet()
    path = agent_app.data / "sheets" / sheet["id"] / "hints.json"
    real = agent_app.data / "real.json"
    real.write_text("kept")
    if kind == "link":
        path.symlink_to(real)
    else:
        os.mkfifo(path)
    page = sheet["pages"][0]["id"]
    _run(agent_app, sheet["id"], "update", [{"op": "set_hints", "page": page, "hints": [GOOD]}])
    assert [h["text"] for h in reply_hints(agent_app.client, sheet["id"])] == ["ok"]
    assert real.read_text() == "kept"
    (trashed,) = (agent_app.data / "trash").glob(f"*-{sheet['id']}-hints/hints.json")
    assert trashed.is_symlink() if kind == "link" else trashed.is_fifo()
