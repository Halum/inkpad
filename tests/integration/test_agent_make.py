"""Ask Claude make and update: the agent's changes.json is applied to its own sheet only."""

import json
import re
import time
from collections.abc import Callable
from typing import Any

import pytest
from PIL import Image

from tests.conftest import App
from tests.integration.test_agent import FAKE, KEY, _ask, _unlock, _wait_not_working


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY, agent_command=FAKE)


def _run(
    app: App, sheet_id: str, kind: str, changes: list[dict[str, Any]] | None = None, **extra: Any
) -> None:
    """Ask, with a fake agent told to write these changes, and wait for the run to end."""
    note = _note(app, {"ops": changes}) if changes is not None else extra.pop("note", None)
    body = {"kind": kind, **({"note": note} if note else {}), **extra}
    reply = _ask(app, sheet_id, _unlock(app), body)
    assert reply.status == 202, reply.body
    assert _wait_not_working(app, sheet_id) == "idle"


_files = iter(range(10_000))


def _note(app: App, doc: object, prefix: str = "changes:") -> str:
    """A note the fake agent obeys: it writes the JSON file the prefix names as changes.json."""
    path = app.data / f"fake-changes-{next(_files)}.json"
    path.write_text(json.dumps(doc))
    return prefix + str(path)


def _pages(app: App, sheet_id: str) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = app.client.get(f"/api/sheets/{sheet_id}").json["pages"]
    return pages


@pytest.mark.parametrize("kind", ["make", "update"])
def test_make_and_update_are_accepted_and_recorded(agent_app: App, kind: str) -> None:
    sheet = agent_app.new_sheet()
    reply = _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": kind, "note": "ten pages"})
    assert reply.status == 202
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"
    folder = agent_app.data / "sheets" / sheet["id"]
    recorded = json.loads(next((folder / "requests").glob("*Z.json")).read_text())
    assert recorded["kind"] == kind
    assert recorded["note"] == "ten pages"


def test_the_prompt_for_make_says_what_may_be_changed(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    _run(agent_app, sheet["id"], "make", note="a vocabulary test")
    ran = json.loads((agent_app.data / "sheets" / sheet["id"] / "ran.json").read_text())
    assert "changes.json" in ran["prompt"]
    assert "a vocabulary test" in ran["prompt"]
    assert "never write ink" in ran["prompt"].lower()


def test_an_unknown_kind_is_still_400(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    assert _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "burn"}).status == 400


def test_changes_add_a_page_with_a_drawn_background(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    layout = [
        {"kind": "rect", "x": 100, "y": 100, "w": 400, "h": 200},
        {"kind": "text", "x": 120, "y": 200, "text": "Der Tisch", "size": 48},
    ]
    _run(agent_app, sheet["id"], "make", [{"op": "add_page", "after": first, "layout": layout}])
    pages = _pages(agent_app, sheet["id"])
    assert len(pages) == 2
    assert pages[0]["id"] == first
    background = pages[1]["background"]
    assert re.fullmatch(r"bg-[0-9a-f]{12}\.png", background)
    with Image.open(agent_app.data / "sheets" / sheet["id"] / background) as im:
        assert im.size == (1240, 1754)
        assert min(im.convert("L").tobytes()) < 128  # something dark was drawn
    assert not (agent_app.data / "sheets" / sheet["id"] / "changes.json").exists()


def test_changes_set_a_background_and_delete_a_page_to_the_trash(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    _run(agent_app, sheet["id"], "make", [{"op": "add_page"}, {"op": "add_page"}])
    second, third = (p["id"] for p in _pages(agent_app, sheet["id"])[1:])
    layout = [{"kind": "line", "points": [[0, 100], [1240, 100]], "width": 3}]
    _run(
        agent_app,
        sheet["id"],
        "update",
        [
            {"op": "set_background", "page": first, "layout": layout},
            {"op": "delete_page", "page": second},
        ],
    )
    pages = _pages(agent_app, sheet["id"])
    assert [p["id"] for p in pages] == [first, third]
    assert re.fullmatch(r"bg-[0-9a-f]{12}\.png", pages[0]["background"])
    assert any(second in d.name for d in (agent_app.data / "trash").iterdir())


def test_a_replaced_background_is_drawn_into_the_page_png(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    layout = [{"kind": "rect", "x": 0, "y": 0, "w": 1240, "h": 1754, "fill": True}]
    _run(
        agent_app,
        sheet["id"],
        "update",
        [{"op": "set_background", "page": first, "layout": layout}],
    )
    png = agent_app.data / "sheets" / sheet["id"] / f"{first}.png"
    for _ in range(100):
        try:
            with Image.open(png) as im:
                if max(im.convert("L").tobytes()) < 50:
                    break
        except OSError:
            pass
        time.sleep(0.05)
    else:
        pytest.fail("the page PNG never showed the new background")


@pytest.mark.parametrize(
    "bad",
    [
        {"op": "delete_page", "page": "0" * 12},  # not a page of this sheet
        {"op": "burn"},
        {"op": "add_page", "after": "0" * 12},
        {
            "op": "set_background",
            "page": "FIRST",
            "layout": [{"kind": "text", "x": 1, "y": 1, "text": "x" * 201, "size": 20}],
        },
        {
            "op": "set_background",
            "page": "FIRST",
            "layout": [{"kind": "rect", "x": 1200, "y": 1, "w": 100, "h": 10}],
        },
        {
            "op": "set_background",
            "page": "FIRST",
            "layout": [{"kind": "text", "x": -5, "y": 1, "text": "a", "size": 20}],
        },
        {"op": "set_background", "page": "FIRST", "layout": [{"kind": "line", "points": [[0, 0]]}]},
        {"op": "set_background", "page": "FIRST", "layout": [{"kind": "image"}]},
        {"op": "delete_page", "page": "FIRST"},  # the only page stays
    ],
)
def test_one_bad_op_fails_the_whole_request_and_changes_nothing(
    agent_app: App, bad: dict[str, Any]
) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    bad = json.loads(json.dumps(bad).replace("FIRST", first))
    note = _note(
        agent_app, {"ops": [{"op": "add_page"}, {"op": "delete_page", "page": first}, bad]}
    )
    assert (
        _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "update", "note": note}).status
        == 202
    )
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    assert [p["id"] for p in _pages(agent_app, sheet["id"])] == [first]
    result = json.loads(
        next(
            (agent_app.data / "sheets" / sheet["id"] / "requests").glob("*.result.json")
        ).read_text()
    )
    assert result["state"] == "failed"
    assert "changes.json" in result["stderr"]


def test_too_many_ops_fail_the_request(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    note = _note(agent_app, {"ops": [{"op": "add_page"}] * 51})
    assert (
        _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "make", "note": note}).status
        == 202
    )
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    assert len(_pages(agent_app, sheet["id"])) == 1


def test_changes_never_touch_ink(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    ink = agent_app.page_path(sheet["id"], first, ".ink.json")
    ink.write_text(json.dumps({"strokes": [], "erased": [], "ops": [], "rev": 7}))
    _run(agent_app, sheet["id"], "update", [{"op": "set_background", "page": first, "layout": []}])
    assert json.loads(ink.read_text())["rev"] == 7


def test_a_run_that_exits_non_zero_applies_nothing(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    note = _note(agent_app, {"ops": [{"op": "add_page"}]}, "failchanges:")
    assert (
        _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "make", "note": note}).status
        == 202
    )
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    assert len(_pages(agent_app, sheet["id"])) == 1


def test_an_umlaut_background_draws_glyphs_not_boxes(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]

    def drawn(text: str) -> bytes:
        item = [{"kind": "text", "x": 20, "y": 100, "text": text, "size": 80}]
        _run(
            agent_app,
            sheet["id"],
            "update",
            [{"op": "set_background", "page": first, "layout": item}],
        )
        with Image.open(
            agent_app.data
            / "sheets"
            / sheet["id"]
            / f"{_pages(agent_app, sheet['id'])[0]['background']}"
        ) as im:
            return im.crop((0, 0, 150, 130)).tobytes()

    plain, umlaut, sharp, tofu = drawn("a"), drawn("ä"), drawn("ß"), drawn(chr(0xE000))
    assert len({plain, umlaut, sharp, tofu}) == 4


def test_sessions_first_run_creates_later_runs_resume(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    folder = agent_app.data / "sheets" / sheet["id"]
    _run(agent_app, sheet["id"], "make", note="one")
    first = json.loads((folder / "ran.json").read_text())
    assert first["resume"] == "0"
    assert len(first["session"]) == 36
    _run(agent_app, sheet["id"], "update", note="two")
    second = json.loads((folder / "ran.json").read_text())
    assert second["resume"] == "1"
    assert second["session"] == first["session"]


def _fails_untouched(app: App, sheet: dict[str, Any], doc: object) -> None:
    note = _note(app, doc)
    assert _ask(app, sheet["id"], _unlock(app), {"kind": "update", "note": note}).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"
    assert len(_pages(app, sheet["id"])) == len(sheet["pages"])


def test_a_float_width_fails_the_request_instead_of_sticking_on_working(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    rect = {"kind": "rect", "x": 1, "y": 1, "w": 5, "h": 5, "width": 1.5}
    _fails_untouched(agent_app, sheet, {"ops": [{"op": "add_page", "layout": [rect]}]})
    assert (
        _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "check"}).status == 202
    )  # lock free


@pytest.mark.parametrize("field", ["after", "page"])
def test_the_id_of_a_page_added_in_the_same_file_is_not_a_page_of_the_sheet(
    agent_app: App, field: str
) -> None:
    sheet = agent_app.new_sheet()
    for bad in ("new", None) if field == "page" else ("new",):  # after: None means the end
        op: dict[str, Any] = {
            "op": "set_background" if field == "page" else "add_page",
            field: bad,
            "layout": [],
        }
        _fails_untouched(agent_app, sheet, {"ops": [{"op": "add_page"}, op]})
        _fails_untouched(
            agent_app, sheet, {"ops": [{"op": "add_page"}, {**op, "op": "delete_page"}]}
        )


def test_whatever_breaks_while_applying_ends_in_failed_with_a_result_file(
    agent_app: App, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = agent_app.new_sheet()

    def boom(*_: object) -> int:
        msg = "unexpected"
        raise RuntimeError(msg)

    assert agent_app.agent
    monkeypatch.setattr(agent_app.agent.store, "apply_changes", boom)
    _fails_untouched(agent_app, sheet, {"ops": [{"op": "add_page"}]})
    result = next((agent_app.data / "sheets" / sheet["id"] / "requests").glob("*.result.json"))
    assert json.loads(result.read_text())["state"] == "failed"
    assert "unexpected" in json.loads(result.read_text())["stderr"]
    assert "could not apply the changes" in caplog.text


def test_every_replaced_background_has_a_new_name_and_the_old_one_goes_to_the_trash(
    agent_app: App,
) -> None:
    sheet = agent_app.new_sheet()
    first = sheet["pages"][0]["id"]
    names = []
    for text in ("one", "two"):
        item = [{"kind": "text", "x": 20, "y": 100, "text": text, "size": 40}]
        _run(
            agent_app,
            sheet["id"],
            "update",
            [{"op": "set_background", "page": first, "layout": item}],
        )
        names.append(_pages(agent_app, sheet["id"])[0]["background"])
    assert names[0] != names[1]
    assert not (agent_app.data / "sheets" / sheet["id"] / names[0]).exists()
    assert any((d / names[0]).exists() for d in (agent_app.data / "trash").iterdir() if d.is_dir())
