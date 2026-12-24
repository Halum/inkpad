"""Every limit an Ask Claude prompt states is the one the server enforces: the number is read out of
the real prompt, then a file at that number passes and one past it is refused for that very reason.
A number no row knows fails the sweep at the end."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from inkpad.base import PAGE_H, PAGE_W, InvalidError
from inkpad.placed import CAMERA_FOOTPRINT
from tests.conftest import App
from tests.integration.test_agent import FAKE
from tests.integration.test_changes import (
    CAMERA,
    PAGE,
    Op,
    draw,
    image,
    plan,
    put,
    recolored,
    rect,
    text,
)


def hinted(**fields: Any) -> list[Op]:
    return [draw(text(hints=[{"on": "Tisch", "text": "table"} | fields]))]


def set_hints(count: int = 1, boxes: int = 1, w: int = 80, h: int = 30) -> list[Op]:
    hint = {"boxes": [[100, 200, w, h]] * boxes, "text": "table"}
    return [{"op": "set_hints", "page": PAGE, "hints": [hint] * count}]


def set_sounds(count: int = 1, w: int = 80, h: int = 30) -> list[Op]:
    sound = {"box": [100, 200, w, h], "say": "der Tisch"}
    return [{"op": "set_sounds", "page": PAGE, "sounds": [sound] * count}]


def over_pages(key: str, count: int) -> list[Op]:
    """So many hints or sounds on text items, 60 on each new page: only the file's cap can pass."""
    each = [min(60, count - done) for done in range(0, count, 60)]
    entry: Op = {"on": "Tisch", "text": "table"} if key == "hints" else {"on": "Tisch"}
    return [{"op": "add_page", "layout": [text() | {key: [entry] * n}]} for n in each]


def line(points: int) -> list[Op]:
    return [draw({"kind": "line", "points": [[5, 5]] * points})]


@dataclass(frozen=True)
class Limit:
    told: str  # the phrase in the prompt, the number as its one group
    ops: Callable[[int], list[Op]]  # a file with so many of it
    reason: str  # what refuses one past it; # stands for the number
    past: int = 1  # -1: the number is the least allowed


MAKE = {
    "ops": Limit(r"at most (\d+) ops", lambda n: [{"op": "add_page"}] * n, "list of 1 to # op"),
    "layout items": Limit(
        r"list of at most (\d+) items", lambda n: [draw(*[rect()] * n)], "list of at most # items"
    ),
    "page width": Limit(
        r"(\d+) x \d+ units", lambda n: [draw(text(x=n))], "a coordinate is outside the page"
    ),
    "page height": Limit(
        r"\d+ x (\d+) units", lambda n: [draw(text(y=n))], "a coordinate is outside the page"
    ),
    "text length": Limit(
        r"at most (\d+) characters, size",
        lambda n: [draw(text("x" * n))],
        "text must be 1 to # characters",
    ),
    "least text size": Limit(
        r"size (\d+) to \d+, ä", lambda n: [draw(text(size=n))], "text size must be a whole", -1
    ),
    "text size": Limit(
        r"size \d+ to (\d+), ä", lambda n: [draw(text(size=n))], "a whole number from 8 to #"
    ),
    "least line points": Limit(r"\((\d+) to \d+ points\)", line, "a line needs # to", -1),
    "line points": Limit(r"\(\d+ to (\d+) points\)", line, "to # points"),
    "images": Limit(
        r"At most (\d+) images per file",
        lambda n: [draw(*[image()] * n)],
        "at most # image items per file",
    ),
    "recolor boxes": Limit(
        r"boxes \(1 to (\d+), page units\)",
        lambda n: [draw(rect(color="#111111")), recolored(*[[100, 100, 9, 9]] * n)],
        "a list of 1 to # boxes",
    ),
    "hint text": Limit(
        r"hint's text is 1 to (\d+) characters",
        lambda n: hinted(text="x" * n),
        "a hint's text must be 1 to # characters",
    ),
    "hint line breaks": Limit(
        r"at most (\d+) line breaks",
        lambda n: hinted(text="x" + "\nx" * n),
        "at most # line breaks",
    ),
    "group name": Limit(
        r'"group" \(1 to (\d+) characters',
        lambda n: hinted(group="g" * n),
        "a hint's group must be 1 to # characters",
    ),
    "group parts": Limit(
        r"at most (\d+) parts in one layout",
        lambda n: [draw(text(hints=[{"on": "Tisch", "text": "table", "group": "g"}] * n))],
        "at most # hints in a group",
    ),
    "hint boxes": Limit(
        r"1 to (\d+) boxes \[x", lambda n: set_hints(boxes=n), "a hint needs 1 to # boxes"
    ),
    "hint box width": Limit(
        r"at least (\d+) by \d+\. It", lambda n: set_hints(w=n), "a hint's box must be", -1
    ),
    "hint box height": Limit(
        r"at least \d+ by (\d+)\. It", lambda n: set_hints(h=n), "a hint's box must be", -1
    ),
    "hints on a page": Limit(r"holds at most (\d+) hints", set_hints, "a list of at most # hints"),
    "hints in a file": Limit(
        r"file at most (\d+) hints on text items",
        lambda n: over_pages("hints", n),
        "at most # hints on text items per file",
    ),
    "say": Limit(
        r"left out, 1 to (\d+) characters",
        lambda n: [draw(text(sounds=[{"on": "Tisch", "say": "x" * n}]))],
        "a sound's say must be 1 to # characters",
    ),
    "sound box width": Limit(
        r"at least (\d+) by \d+, and", lambda n: set_sounds(w=n), "a sound's box must be", -1
    ),
    "sound box height": Limit(
        r"at least \d+ by (\d+), and", lambda n: set_sounds(h=n), "a sound's box must be", -1
    ),
    "sounds on a page": Limit(
        r"holds at most (\d+) sounds", set_sounds, "a list of at most # sounds"
    ),
    "sounds in a file": Limit(
        r"file at most (\d+) sounds",
        lambda n: over_pages("sounds", n),
        "at most # sounds per file",
    ),
}
REFUSED_COLOUR = r"a colour close to (#[0-9a-f]{6})"
LABEL = r"a label is at most (\d+) characters"
CHECK_SIZES = (r"page size \d+ x \d+,", r"up to \d+ x \d+ page units")
ADVICE = (  # numbers that nothing enforces
    r"lines of 60 to 80 units apart",
    r"about 28 units free",
    r"about 7% of words wrong in German and 5% in English",
)


@pytest.fixture
def prompts(start: Callable[..., App]) -> tuple[App, str, str, str]:
    """An app, its sheet with a camera and a recorder, and the check and make prompts of it."""
    app = start(agent_command=FAKE)
    sheet = app.new_sheet()
    folder = app.data / "sheets" / sheet["id"]
    page = sheet["pages"][0]["id"]
    for kind, more in (("cameras", {}), ("recorders", {"lang": "de"})):
        put(folder, kind, {"id": CAMERA, "page": page, "x": 10, "y": 10} | more)
    assert app.agent
    app.agent.speech = True
    told = [app.agent.prompt(sheet["id"], {"kind": kind}) for kind in ("check", "make")]
    return app, sheet["id"], told[0], told[1]


def number(pattern: str, prompt: str) -> int:
    (found,) = re.findall(pattern, prompt)
    return int(found)


@pytest.mark.parametrize("name", MAKE)
def test_a_limit_the_prompt_states_is_the_one_enforced(
    prompts: tuple[App, str, str, str], tmp_path: Path, name: str
) -> None:
    limit = MAKE[name]
    n = number(limit.told, prompts[3])
    plan(tmp_path, *limit.ops(n))
    with pytest.raises(InvalidError) as refused:
        plan(tmp_path, *limit.ops(n + limit.past))
    assert limit.reason.replace("#", str(n)) in str(refused.value)


def test_the_colour_the_prompt_refuses_is_refused(
    prompts: tuple[App, str, str, str], tmp_path: Path
) -> None:
    (red,) = re.findall(REFUSED_COLOUR, prompts[3])
    with pytest.raises(InvalidError, match="too close to the marks red"):
        plan(tmp_path, draw(rect(color=red)))


def test_the_numbers_of_a_check_prompt_are_the_enforced_ones(
    prompts: tuple[App, str, str, str],
) -> None:
    app, sheet_id, check, _ = prompts
    assert f"page size {PAGE_W} x {PAGE_H}," in check
    assert "up to {:g} x {:g} page units".format(*CAMERA_FOOTPRINT) in check
    n = number(LABEL, check)
    page = app.client.get(f"/api/sheets/{sheet_id}").json["pages"][0]["id"]
    labels = [{"kind": "label", "x": 900, "y": 900, "text": "x" * k} for k in (n, n + 1)]
    path = app.data / "sheets" / sheet_id / "marks.json"
    path.write_text(json.dumps({"pages": {page: labels}}))
    marks = app.client.get(f"/api/sheets/{sheet_id}").json["marks"][page]
    assert [len(m["text"]) for m in marks] == [n]


def test_no_prompt_states_a_number_without_a_row_here(prompts: tuple[App, str, str, str]) -> None:
    known = [limit.told for limit in MAKE.values()]
    known += [REFUSED_COLOUR, LABEL, *CHECK_SIZES, *ADVICE]
    known += [
        r"\b[0-9a-f]{12}\b",
        r"at x 10, y 10\b",
    ]  # ids, and where the camera and recorder stand
    for prompt in prompts[2:]:
        rest = prompt
        while (bare := re.sub(r"\{[^{}]*\}", "", rest)) != rest:  # the JSON examples
            rest = bare
        spans = [m.span() for pattern in known for m in re.finditer(pattern, rest)]
        left = "".join(" " if any(a <= i < b for a, b in spans) else c for i, c in enumerate(rest))
        assert re.findall(r".{0,40}\d.{0,40}", left) == []
