"""The changes file of an Ask Claude run (agent ADRs 0020 and 0077): what a changes.json may hold
and what it does to a sheet.

check() takes the raw file and the sheet's pages and refuses a file that breaks a rule; the
Changes it returns make a finished Plan from what the sheet folder holds. The caller holds the
store's lock from reading the sheet until the plan is carried out. This module only reads: it
takes no lock and writes, moves and tells nothing. The inbox's update.json is another format with
a parser of its own (agent ADR 0031).
"""

import contextlib
import io
import json
import math
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from PIL import Image

from inkpad.base import (
    PAGE_H,
    PAGE_W,
    InvalidError,
    Json,
    NotRegularError,
    Page,
    _hex_id,
    _is_int,
    _is_number,
    _new_id,
    open_regular,
    parse_json,
)
from inkpad.placed import (
    HINT_BOX_MIN,
    HINT_BOXES_MAX,
    HINT_BREAKS_MAX,
    HINT_TEXT_MAX,
    HINTS_MAX_PER_PAGE,
    SOUND_SAY_MAX,
    SOUNDS_MAX_PER_PAGE,
    Hint,
    PlacedItems,
    Sound,
    valid_box,
    valid_hint_text,
    valid_say,
)
from inkpad.render import (
    HEX_RE,
    LAYOUT_COLORS,
    MARKS_RED,
    PHOTO_QUALITY,
    decode_picture,
    draw_layout,
    fit_background,
    layout_color,
    recolor,
    text_extent,
)

MAX_OPS = 50
LAYOUT_OPS = ("add_page", "set_background", "draw_on")  # these may carry a layout
# On one page there is:
PAGE_OPS = ("set_background", "draw_on", "recolor", "set_hints", "set_sounds", "delete_page")
MAX_LAYOUT_ITEMS = 200
MAX_BOXES = 50
MAX_RECOLOR_AREA = 2 * PAGE_W * PAGE_H  # per file: the pixel loop runs under the store lock
LINE_POINTS_MIN = 2
MAX_LINE_POINTS = 500
TEXT_MAX = 200
TEXT_SIZE_MIN, TEXT_SIZE_MAX = 8, 200
MAX_MEASURED_HINTS = 600  # hints on text items per changes file: each lays its line out again
MAX_SOUNDS = 600  # per changes file, set_sounds entries too: each may be a request to the voice
MAX_IMAGES = 10  # image items per changes file: each source is decoded under the store lock
HINT_GROUP_MAX = 20  # characters of the name that joins hints of one layout
SIZE = (PAGE_W, PAGE_H)


class Picture(NamedTuple):
    """A page's new background, drawn and encoded."""

    data: bytes
    photo: bool  # it holds a photo: a JPEG, and the page is marked (agent ADR 0061), else a PNG


class AddPage(NamedTuple):
    page: str  # the new page's id, made by the plan: its hints and sounds carry it
    after: str | None  # None: at the end
    background: Picture | None


class SetBackground(NamedTuple):
    page: str
    background: Picture


class DeletePage(NamedTuple):
    page: str


Step = AddPage | SetBackground | DeletePage


class Plan(NamedTuple):
    """What a file does to its sheet, finished: no rule of the file can refuse it any more."""

    ops: int  # how many the file had
    steps: list[Step]  # to carry out in this order
    # The sheet's whole new list, None when no op changes it. An item may still be on a page that
    # a step deletes: leave it out when writing.
    hints: list[Hint] | None
    sounds: list[Sound] | None


class Changes:
    """A checked changes file; get one from check()."""

    def __init__(self, ops: list[Json], pages: Sequence[Page]) -> None:
        self._ops = ops
        self._pages = pages

    def plan(self, folder: Path) -> Plan:
        """The file's plan for the sheet in this folder, whose pages must still be the ones it was
        checked against. Every background is drawn here, so a drawing that fails changes nothing.
        Raises InvalidError when what the folder holds does not fit the file."""
        ops = [op | {"page": _new_id()} if op["op"] == "add_page" else op for op in self._ops]
        placed = PlacedItems(folder, [p["id"] for p in self._pages])
        hints = _plan_hints(placed.hints(), ops)
        sounds = _plan_sounds(placed.sounds(), ops)
        return Plan(len(ops), _draw(folder, self._pages, placed, ops), hints, sounds)


def check(raw: bytes, pages: Sequence[Page]) -> Changes:
    """The file checked as a whole against the sheet's pages: shape, limits, page ids, the last
    page staying. Opens nothing on disk. Raises InvalidError with the reason, which names the op
    and item; it is shown to the writer and repeated in the next prompt."""
    return Changes(_parse_changes(raw, [p["id"] for p in pages]), pages)


def _fail(why: str) -> InvalidError:
    return InvalidError(f"changes.json: {why}")


@contextlib.contextmanager
def _at(where: str) -> Iterator[None]:
    """Name the op or item a refusal inside is about, so the next run can find it."""
    try:
        yield
    except InvalidError as exc:
        raise _fail(f"{where}: {str(exc).removeprefix('changes.json: ')}") from exc


def _coord(value: object, high: float) -> float:
    if not _is_number(value) or not 0 <= value <= high:  # type: ignore[operator]
        raise _fail("a coordinate is outside the page")
    return float(value)  # type: ignore[arg-type]


def _layout_item(item: object) -> Json:
    """One background item, rebuilt from known fields only; anything odd fails the whole file."""
    if not isinstance(item, dict):
        raise _fail("a layout item must be an object")
    kind = item.get("kind")
    color = layout_color(item.get("color", "black"))
    if color is None:
        raise _fail("unknown color, or too close to the marks red")
    width = item.get("width", 2)
    if not _is_int(width) or not 1 <= width <= 20:
        raise _fail("width must be a whole number from 1 to 20")
    if kind == "text":
        text, size = item.get("text"), item.get("size")
        if not isinstance(text, str) or not 1 <= len(text) <= TEXT_MAX:
            raise _fail(f"text must be 1 to {TEXT_MAX} characters")
        if text.splitlines() != [text]:
            raise _fail("text must be one line, without line breaks")
        if not _is_int(size) or not TEXT_SIZE_MIN <= size <= TEXT_SIZE_MAX:
            raise _fail(f"text size must be a whole number from {TEXT_SIZE_MIN} to {TEXT_SIZE_MAX}")
        return {
            "kind": "text",
            "x": _coord(item.get("x"), PAGE_W),
            "y": _coord(item.get("y"), PAGE_H),
            "text": text,
            "size": size,
            "color": color,
            "hints": _item_hints(item.get("hints", []), text),
            "sounds": _item_sounds(item.get("sounds", []), text),
        }
    if "hints" in item or "sounds" in item:
        raise _fail("only a text item takes hints and sounds")
    if kind == "line":
        points = item.get("points")
        if not isinstance(points, list) or not LINE_POINTS_MIN <= len(points) <= MAX_LINE_POINTS:
            raise _fail(f"a line needs {LINE_POINTS_MIN} to {MAX_LINE_POINTS} points")
        pts = []
        for p in points:
            if not isinstance(p, list) or len(p) != 2:
                raise _fail("a line point must be [x, y]")
            pts.append([_coord(p[0], PAGE_W), _coord(p[1], PAGE_H)])
        return {"kind": "line", "points": pts, "width": width, "color": color}
    if kind == "rect":
        x, y = _coord(item.get("x"), PAGE_W), _coord(item.get("y"), PAGE_H)
        w, h = _coord(item.get("w"), PAGE_W), _coord(item.get("h"), PAGE_H)
        if w <= 0 or h <= 0 or x + w > PAGE_W or y + h > PAGE_H:
            raise _fail("a rectangle must lie inside the page")
        return {
            "kind": "rect",
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "width": width,
            "color": color,
            "fill": item.get("fill") is True,
        }
    if kind == "image":
        return _image_item(item)
    raise _fail("a layout item is a text, line, rect or image")


def _hint_text(value: object) -> str:
    if not isinstance(value, str) or not valid_hint_text(value):
        raise _fail(
            f"a hint's text must be 1 to {HINT_TEXT_MAX} characters with at most"
            f" {HINT_BREAKS_MAX} line breaks and no other control characters"
        )
    return value.strip()


def _item_hints(value: object, printed: str) -> list[Json]:
    """The hints of a text item that prints `printed`: on, text (None when left out) and group."""
    if not isinstance(value, list):
        raise _fail("hints must be a list")
    clean: list[Json] = []
    for hint in value:
        if not isinstance(hint, dict):
            raise _fail("a hint must be an object")
        on, group = hint.get("on"), hint.get("group")
        if not isinstance(on, str) or not on.strip() or on not in printed:
            raise _fail("a hint's on must be a part of its item's text")
        if group is not None and not (isinstance(group, str) and 1 <= len(group) <= HINT_GROUP_MAX):
            raise _fail(f"a hint's group must be 1 to {HINT_GROUP_MAX} characters")
        text = _hint_text(hint["text"]) if "text" in hint else None
        clean.append({"on": on, "text": text, "group": group})
    return clean


def _layout_hints(op: Json) -> list[tuple[list[list[float]], str]]:
    """The hints on an op's layout as (boxes, text), measured with the font that draws the
    words (spec #200). Hints that share a group are one: their boxes, the first one's text."""
    made: list[tuple[list[list[float]], str]] = []
    groups: dict[str, list[list[float]]] = {}
    for i, item in enumerate(op.get("layout", []), 1):
        for hint in item.get("hints", []):
            where = f"layout item {i}"
            boxes = groups.get(hint["group"]) if hint["group"] else None
            if boxes is None:
                if hint["text"] is None:
                    raise _fail(f"{where}: a hint needs a text, or a group whose first hint has it")
                boxes = []
                made.append((boxes, hint["text"]))
                if hint["group"]:
                    groups[hint["group"]] = boxes
            if len(boxes) == HINT_BOXES_MAX or len(made) > HINTS_MAX_PER_PAGE:
                raise _fail(
                    f"{where}: at most {HINT_BOXES_MAX} hints in a group"
                    f" and {HINTS_MAX_PER_PAGE} on a page"
                )
            box = _words_box(item, hint["on"])
            if box is None:
                raise _fail(f"{where}: a hint's words are drawn outside the page")
            boxes.append(box)
    return made


def _words_box(item: Json, on: str) -> list[float] | None:
    """Where the first `on` of a text item is drawn, as a box inside the page, or None when all
    of it lies outside."""
    start = item["text"].index(on)
    left, top, right, bottom = text_extent(
        item["text"], start, start + len(on), (item["x"], item["y"]), item["size"]
    )
    across, down = _on_page(left, right, PAGE_W), _on_page(top, bottom, PAGE_H)
    if across is None or down is None:
        return None
    return [across[0], down[0], across[1], down[1]]


def _on_page(low: float, high: float, edge: int) -> tuple[int, int] | None:
    """One side of a measured box as (start, length) in whole units: at least 8 long, widened
    around its middle, and inside the page. None when all of it lies outside."""
    if high <= 0 or low >= edge:
        return None
    start, end = math.floor(low), math.ceil(high)
    if end - start < HINT_BOX_MIN:
        start -= (HINT_BOX_MIN - (end - start)) // 2
        end = start + HINT_BOX_MIN
    start, end = max(0, start), min(edge, end)
    start = min(start, edge - HINT_BOX_MIN)  # a sliver at the edge still gets its 8 units
    return start, max(end, start + HINT_BOX_MIN) - start


def _set_hints_op(op: Json) -> Json:
    """A set_hints op from known fields: every hint a page has from now on (spec #200)."""
    hints = op.get("hints")
    if not isinstance(hints, list) or len(hints) > HINTS_MAX_PER_PAGE:
        raise _fail(f"hints must be a list of at most {HINTS_MAX_PER_PAGE} hints")
    clean = []
    for hint in hints:
        if not isinstance(hint, dict):
            raise _fail("a hint must be an object")
        boxes = hint.get("boxes")
        if not isinstance(boxes, list) or not 1 <= len(boxes) <= HINT_BOXES_MAX:
            raise _fail(f"a hint needs 1 to {HINT_BOXES_MAX} boxes")
        if not all(map(valid_box, boxes)):
            raise _fail(
                "a hint's box must be [x, y, w, h] inside the page,"
                f" at least {HINT_BOX_MIN} by {HINT_BOX_MIN}"
            )
        clean.append((boxes, _hint_text(hint.get("text"))))
    return {"op": "set_hints", "page": op["page"], "hints": clean}


def _sound_side(sound: Json) -> str:
    side = sound.get("side", "right")
    if side not in ("left", "right"):
        raise _fail("a sound's side must be left or right")
    return str(side)


def _spoken(sound: Json, say: object) -> Json:
    """What a new sound says, in which language and on which side its speaker stands."""
    if not isinstance(say, str) or not valid_say(say):
        raise _fail(
            f"a sound's say must be 1 to {SOUND_SAY_MAX} characters on one line, with a letter or"
            " digit and no control or unassigned characters"
        )
    lang = sound.get("lang", "de")
    if lang not in ("de", "en"):
        raise _fail("a sound's lang must be de or en")
    return {"say": say.strip(), "lang": lang, "side": _sound_side(sound)}


def _item_sounds(value: object, printed: str) -> list[Json]:
    """The sounds of a text item that prints `printed`; without a say they speak their `on`."""
    if not isinstance(value, list):
        raise _fail("sounds must be a list")
    clean: list[Json] = []
    for sound in value:
        if not isinstance(sound, dict):
            raise _fail("a sound must be an object")
        on = sound.get("on")
        if not isinstance(on, str) or not on.strip() or on not in printed:
            raise _fail("a sound's on must be a part of its item's text")
        clean.append({"on": on, **_spoken(sound, sound.get("say", on))})
    return clean


def _layout_sounds(op: Json) -> list[Json]:
    """The sounds on an op's layout with their boxes, measured as for hints (spec #207)."""
    made: list[Json] = []
    for i, item in enumerate(op.get("layout", []), 1):
        for sound in item.get("sounds", []):
            box = _words_box(item, sound["on"])
            if box is None:
                raise _fail(f"layout item {i}: a sound's words are drawn outside the page")
            made.append({**sound, "box": box})
    return made


def _set_sounds_op(op: Json) -> Json:
    """A set_sounds op from known fields: every sound a page has from now on, each new or, by its
    id, one the page has (spec #207, review B1)."""
    sounds = op.get("sounds")
    if not isinstance(sounds, list) or len(sounds) > SOUNDS_MAX_PER_PAGE:
        raise _fail(f"sounds must be a list of at most {SOUNDS_MAX_PER_PAGE} sounds")
    clean = []
    for n, sound in enumerate(sounds, 1):
        with _at(f"sound {n}"):
            clean.append(_sound_entry(sound))
    return {"op": "set_sounds", "page": op["page"], "sounds": clean}


def _sound_entry(sound: object) -> Json:
    if not isinstance(sound, dict):
        raise _fail("a sound must be an object")
    keeps = "id" in sound
    if ("box" in sound or not keeps) and not valid_box(sound.get("box")):
        raise _fail(
            "a sound's box must be [x, y, w, h] inside the page,"
            f" at least {HINT_BOX_MIN} by {HINT_BOX_MIN}"
        )
    if not keeps:
        return {"box": sound["box"], **_spoken(sound, sound.get("say"))}
    if not _hex_id(sound["id"]):
        raise _fail("a sound's id must be the id of a sound of this page")
    if "say" in sound or "lang" in sound:
        raise _fail("a sound kept by its id takes only box and side; other words need a new sound")
    entry: Json = {"id": sound["id"]}
    if "box" in sound:
        entry["box"] = sound["box"]
    if "side" in sound:
        entry["side"] = _sound_side(sound)
    return entry


def _new_sound(page: str, given: Json) -> Sound:
    return {
        "id": _new_id(),
        "page": page,
        "box": given["box"],
        "say": given["say"],
        "lang": given["lang"],
        "side": given["side"],
    }


def _replaced_sounds(page: str, here: list[Sound], given: list[Json]) -> list[Sound]:
    """A page's sounds after a set_sounds. An entry with an id keeps that sound, with its words
    and clip; one equal to a sound no id names keeps it too, each at most once."""
    old = {s["id"]: s for s in here}
    named = {entry.get("id") for entry in given}
    # those with a recording first: of two equal ones, that is the one to keep
    spare = sorted((s for s in here if s["id"] not in named), key=lambda s: "file" not in s)
    after: list[Sound] = []
    for n, entry in enumerate(given, 1):
        if "id" in entry:
            kept = old.pop(entry["id"], None)
            if kept is None:
                raise _fail(f"sound {n}: its id is not a sound of this page, or is used twice")
            box, side = entry.get("box", kept["box"]), entry.get("side", kept["side"])
            after.append({**kept, "box": box, "side": side})
            continue
        new = _new_sound(page, entry)
        same = next((s for s in spare if _same_sound(s, new)), None)
        if same:
            spare.remove(same)
        after.append(same or new)
    return after


def _same_sound(a: Sound, b: Sound) -> bool:
    return (a["box"], a.get("say"), a["lang"], a["side"]) == (
        b["box"],
        b.get("say"),
        b["lang"],
        b["side"],
    )


def _image_item(item: Json) -> Json:
    """An image item's shape (agent ADR 0061); its source is looked up when the file is applied."""
    source = item.get("source")
    if isinstance(source, dict) and source.keys() == {"photo", "camera"}:
        if not (_hex_id(source["photo"]) and _hex_id(source["camera"])):
            raise _fail("an image's photo and camera must be ids")
        clean: Json = {"photo": source["photo"], "camera": source["camera"]}
    elif isinstance(source, dict) and source.keys() == {"page"} and _hex_id(source["page"]):
        clean = {"page": source["page"]}
    else:
        raise _fail('an image source is {"photo", "camera"} or {"page"}')
    x, y = _coord(item.get("x"), PAGE_W), _coord(item.get("y"), PAGE_H)
    w, h = _coord(item.get("w"), PAGE_W), _coord(item.get("h"), PAGE_H)
    if w <= 0 or h <= 0 or x + w > PAGE_W or y + h > PAGE_H:
        raise _fail("an image box must lie inside the page")
    crop = item.get("crop")
    if crop is not None:
        if not (isinstance(crop, list) and len(crop) == 4 and all(_is_number(c) for c in crop)):
            raise _fail("crop must be [x, y, w, h] in source pixels")
        if crop[0] < 0 or crop[1] < 0 or crop[2] <= 0 or crop[3] <= 0:
            raise _fail("crop is outside the source")
        crop = [float(c) for c in crop]
    fit = item.get("fit", "contain")
    if fit not in ("contain", "cover"):
        raise _fail("fit must be contain or cover")
    return {
        "kind": "image",
        "source": clean,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "crop": crop,
        "fit": fit,
    }


def _layout(value: object) -> list[Json]:
    if not isinstance(value, list) or len(value) > MAX_LAYOUT_ITEMS:
        raise _fail(f"a layout is a list of at most {MAX_LAYOUT_ITEMS} items")
    items = []
    for n, item in enumerate(value, 1):
        with _at(f"layout item {n}"):
            items.append(_layout_item(item))
    return items


def _source_key(item: Json) -> str:
    """An image item's source and crop as one key: each is read and cut once per file."""
    return json.dumps([item["source"], item["crop"]], sort_keys=True)


def _recolor_op(op: Json) -> Json:
    """A recolor op from known fields: 1 to 50 boxes inside the page, two #rrggbb colours."""
    boxes = op.get("boxes")
    if not isinstance(boxes, list) or not 1 <= len(boxes) <= MAX_BOXES:
        raise _fail(f"boxes must be a list of 1 to {MAX_BOXES} boxes")
    clean = []
    for box in boxes:
        if not isinstance(box, list) or len(box) != 4:
            raise _fail("a box must be [x, y, w, h]")
        x, y = _coord(box[0], PAGE_W), _coord(box[1], PAGE_H)
        w, h = _coord(box[2], PAGE_W), _coord(box[3], PAGE_H)
        if w <= 0 or h <= 0 or x + w > PAGE_W or y + h > PAGE_H:
            raise _fail("a box must lie inside the page")
        clean.append([x, y, w, h])
    src, dst = op.get("from"), op.get("to")
    if not isinstance(src, str) or not HEX_RE.fullmatch(src) or src.lower() == "#ffffff":
        raise _fail("from must be a #rrggbb colour other than white")
    if layout_color(dst) is None or not HEX_RE.fullmatch(str(dst)):
        raise _fail("to must be a #rrggbb colour, not too close to the marks red")
    return {
        "op": "recolor",
        "page": op["page"],
        "boxes": clean,
        "from": src.lower(),
        "to": str(dst).lower(),
    }


def _parse_changes(raw: bytes, page_ids: list[str]) -> list[Json]:
    """The ops of a changes.json, checked as a whole against this sheet's pages.

    Shape: { "ops": [ { "op": "add_page", "after"?: id, "layout"?: [...] },
    { "op": "set_background", "page": id, "layout": [...] },
    { "op": "draw_on", "page": id, "layout": [...] },
    { "op": "recolor", "page": id, "boxes": [[x, y, w, h]], "from": "#rrggbb", "to": "#rrggbb" },
    { "op": "set_hints", "page": id, "hints": [ { "boxes": [[x, y, w, h]], "text" } ] },
    { "op": "set_sounds", "page": id, "sounds": [ { "box": [x, y, w, h], "say", "lang"?,
    "side"? } or { "id", "box"?, "side"? } ] },
    { "op": "delete_page", "page": id } ] }. A text item of a layout may carry hints and sounds.
    Page ids must be pages of this sheet; the sheet keeps at least one page. Raises InvalidError.
    """
    doc = parse_json(raw)
    ops = doc.get("ops") if isinstance(doc, dict) else None
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS:
        raise _fail(f"ops must be a list of 1 to {MAX_OPS} operations")
    ids: list[str | None] = [*page_ids]  # None stands for a page this file adds: no id matches it

    def known(value: object) -> bool:
        return isinstance(value, str) and value in ids

    checked: list[Json] = []
    recolored = 0.0
    for n, op in enumerate(ops, 1):
        with _at(f"op {n}"):
            if not isinstance(op, dict):
                raise _fail("an op must be an object")
            kind, page = op.get("op"), op.get("page")
            if kind in PAGE_OPS and not known(page):
                raise _fail("page is not a page of this sheet")
            if kind == "add_page":
                after = op.get("after")
                if after is not None and not known(after):
                    raise _fail("after is not a page of this sheet")
                item: Json = {"op": "add_page"}
                if after is not None:
                    item["after"] = after
                if "layout" in op:
                    item["layout"] = _layout(op["layout"])
                ids.insert(ids.index(after) + 1 if after is not None else len(ids), None)
            elif kind in ("set_background", "draw_on"):
                item = {"op": kind, "page": page, "layout": _layout(op.get("layout"))}
            elif kind == "recolor":
                item = _recolor_op(op)
                recolored += sum(w * h for _, _, w, h in item["boxes"])
                if recolored > MAX_RECOLOR_AREA:
                    raise _fail("recolor area too large: at most two page areas per file")
            elif kind == "set_hints":
                item = _set_hints_op(op)
            elif kind == "set_sounds":
                item = _set_sounds_op(op)
            elif kind == "delete_page":
                if len(ids) == 1:
                    raise _fail("a sheet needs at least one page")
                ids.remove(page)
                item = {"op": kind, "page": page}
            else:
                raise _fail("unknown op")
            checked.append(item)
    _check_layouts(checked, page_ids)
    return checked


def _check_layouts(ops: list[Json], page_ids: list[str]) -> None:
    """What the checked ops of a file may hold in all: each picture is decoded and each hint and
    sound on a text item measured under the store lock."""
    images = hints = sounds = 0
    for n, op in enumerate(ops, 1):
        layout = op.get("layout", [])
        sounds += len(op.get("sounds", [])) + sum(len(i.get("sounds", [])) for i in layout)
        if sounds > MAX_SOUNDS:
            raise _fail(f"op {n}: at most {MAX_SOUNDS} sounds per file")
        for item in layout:
            with _at(f"op {n}"):
                hints += len(item.get("hints", []))
                if hints > MAX_MEASURED_HINTS:
                    raise _fail(f"at most {MAX_MEASURED_HINTS} hints on text items per file")
                if item["kind"] != "image":
                    continue
                images += 1
                if images > MAX_IMAGES:
                    raise _fail(f"at most {MAX_IMAGES} image items per file")
                source_page = item["source"].get("page")
                if source_page is not None and source_page not in page_ids:  # as before this file
                    raise _fail("an image's page is not a page of this sheet")


def _plan_hints(shown: list[Hint], ops: list[Json]) -> list[Hint] | None:
    """The sheet's hints as the ops leave them, None when no op changes them (spec #200); a
    breach fails the file."""
    changed = False
    for n, op in enumerate(ops, 1):
        kind, page = op["op"], op["page"]
        if kind not in (*LAYOUT_OPS, "set_hints"):  # a deleted page's are dropped on read
            continue
        with _at(f"op {n}"):
            given = op["hints"] if kind == "set_hints" else _layout_hints(op)
        here = [h for h in shown if h["page"] == page]
        after = list(here) if kind == "draw_on" else []
        spare = list(here) if kind == "set_hints" else []  # an equal hint keeps its id
        for boxes, text in given:
            same = next((h for h in spare if h["boxes"] == boxes and h["text"] == text), None)
            if same:
                spare.remove(same)
            ident = same["id"] if same else _new_id()
            after.append({"id": ident, "page": page, "boxes": boxes, "text": text})
        if len(after) > HINTS_MAX_PER_PAGE:
            raise _fail(f"op {n}: at most {HINTS_MAX_PER_PAGE} hints per page")
        if after != here:
            shown = [h for h in shown if h["page"] != page] + after
            changed = True
    return shown if changed else None


def _plan_sounds(shown: list[Sound], ops: list[Json]) -> list[Sound] | None:
    """The sheet's sounds as the ops leave them, by the rules of _plan_hints (spec #207)."""
    changed = False
    for n, op in enumerate(ops, 1):
        kind, page = op["op"], op["page"]
        if kind not in (*LAYOUT_OPS, "set_sounds"):
            continue
        here = [s for s in shown if s["page"] == page]
        with _at(f"op {n}"):
            if kind == "set_sounds":
                after = _replaced_sounds(page, here, op["sounds"])
            else:
                after = list(here) if kind == "draw_on" else []
                after += [_new_sound(page, given) for given in _layout_sounds(op)]
            if len(after) > SOUNDS_MAX_PER_PAGE:
                raise _fail(f"at most {SOUNDS_MAX_PER_PAGE} sounds per page")
        if after != here:
            shown = [s for s in shown if s["page"] != page] + after
            changed = True
    return shown if changed else None


def _draw(folder: Path, pages: Sequence[Page], placed: PlacedItems, ops: list[Json]) -> list[Step]:
    """The page steps of the ops, their pictures drawn; a page's working image carries one op's
    result into the next op on that page. Image sources are read first, as this file found them
    (agent ADR 0061)."""
    known = {p["id"]: p for p in pages}
    pictures = _image_sources(folder, known, placed, ops)
    working: dict[str, Image.Image] = {}  # page id -> its background as the ops so far leave it
    photo = {p["id"]: p.get("photo") is True for p in pages}  # the same, for the mark

    def current(page: str) -> Image.Image | None:
        if page not in working:
            image = _background(folder, known[page])
            if image is None:
                return None
            working[page] = image
        return working[page]

    def redrawn(page: str, image: Image.Image, *, marked: bool) -> SetBackground:
        working[page], photo[page] = image, marked
        return SetBackground(page, _encode(image, photo=marked))

    steps: list[Step] = []
    for op in ops:
        page = op["page"]
        layout = [
            i | {"picture": pictures[_source_key(i)][0]} if i["kind"] == "image" else i
            for i in op.get("layout", [])
        ]
        marked = any(i["kind"] == "image" and pictures[_source_key(i)][1] for i in layout)
        match op["op"]:
            case "add_page":
                drawn = _encode(draw_layout(SIZE, layout), photo=marked) if "layout" in op else None
                steps.append(AddPage(page, op.get("after"), drawn))
            case "set_background":
                steps.append(redrawn(page, draw_layout(SIZE, layout), marked=marked))
            case "draw_on":
                image = draw_layout(SIZE, layout, current(page))
                steps.append(redrawn(page, image, marked=photo[page] or marked))
            case "recolor":
                base = current(page)
                if base is None:
                    raise _fail("nothing to recolor: the page has no background")
                image = base.copy()
                if not recolor(image, op["boxes"], op["from"], op["to"]):
                    raise _fail("nothing to recolor: no pixel in the boxes has that colour")
                steps.append(redrawn(page, image, marked=photo[page]))
            case "delete_page":
                steps.append(DeletePage(page))
    return steps


def _image_sources(
    folder: Path, pages: Mapping[str, Page], placed: PlacedItems, ops: list[Json]
) -> dict[str, tuple[Image.Image, bool]]:
    """Every image item's source, cropped, and whether it carries a photo: each read once,
    before any op applies, so a file never reads its own half-made result; a source that
    is not there, or a crop outside it, fails the file."""
    found: dict[str, tuple[Image.Image, bool]] = {}
    whole: dict[str, tuple[Image.Image, bool]] = {}
    for op in ops:
        for item in op.get("layout", []):
            if item["kind"] != "image" or _source_key(item) in found:
                continue
            source = item["source"]
            base = json.dumps(source, sort_keys=True)
            if base not in whole:
                if "page" in source:  # as the page shows it: white when it has no background
                    page = pages[source["page"]]
                    shown = _background(folder, page) or fit_background(SIZE, None)
                    whole[base] = (shown, page.get("photo") is True)
                else:
                    whole[base] = (_photo_picture(folder, placed, source), True)
            picture, marked = whole[base]
            crop = item["crop"]
            if crop is not None:
                x, y, w, h = crop
                if x + w > picture.width or y + h > picture.height:
                    raise _fail("crop is outside the source")
                box = (round(x), round(y), round(x + w), round(y + h))
                if box[2] <= box[0] or box[3] <= box[1]:
                    raise _fail("crop is smaller than one pixel")
                picture = picture.crop(box)
            found[_source_key(item)] = (picture, marked)
    return found


def _background(folder: Path, page: Page) -> Image.Image | None:
    """A page's background fitted to the page, None when it has none or its file is gone."""
    if not page["background"]:
        return None
    try:
        with open_regular(folder / page["background"]) as handle:
            return fit_background(SIZE, handle)
    except (FileNotFoundError, NotRegularError):
        return None


def _photo_picture(folder: Path, placed: PlacedItems, source: Json) -> Image.Image:
    """A listed photo of a camera placed on a page of this sheet, decoded like an upload."""
    camera = next((c for c in placed.cameras() if c["id"] == source["camera"]), None)
    if camera is None:
        raise _fail("an image's camera is not a camera on a page of this sheet")
    listed = next((p for p in camera["photos"] if p["id"] == source["photo"]), None)
    if listed is None:
        raise _fail("an image's photo is not a photo of that camera")
    try:
        return decode_picture(folder / listed["file"])
    except InvalidError as exc:
        raise _fail(f"photo {listed['id']}: {exc}") from exc


def _encode(image: Image.Image, *, photo: bool) -> Picture:
    """A drawn background as JPEG when it holds a photo (review N2), else PNG."""
    out = io.BytesIO()
    if photo:
        image.save(out, "JPEG", quality=PHOTO_QUALITY)
    else:
        image.save(out, "PNG")
    return Picture(out.getvalue(), photo)


# -- the format as the prompt of a make or update tells it (inkpad/agent.py) ----------------------
# Every limit is written from the constant that enforces it.

PHOTO_SOURCE = (  # the image item's photo source (agent ADR 0061), only when there are cameras
    'An image may also show a photo: "source": {"photo": "<photoId>", "camera": "<cameraId>"},'
    " with crop in the photo's pixels (its w and h are in photos.json in this folder). Use it"
    " to show a camera's photo on a page, for example to mark directly on the handwriting."
)
_RED = "#{:02x}{:02x}{:02x}".format(*MARKS_RED)
COLORS = (
    'Every item may have "color": '
    + ", ".join(f'"{name}"' for name in LAYOUT_COLORS)
    + f' or any "#rrggbb" (a colour close to {_RED}, the colour of the marks, is refused).'
)
HINTS_FORMAT = (
    "Hints: text hidden behind words of a page. The writer sees a dotted line under the words and"
    " a tap shows the text; a page PNG never shows hints. A text item of a layout may carry them:",
    '{"kind": "text", "x": 120, "y": 200, "text": "Der Tisch ist rund.", "size": 40, "hints":'
    ' [{"on": "Tisch", "text": "table"}]} ("on" is an exact part of that item\'s text, the first'
    " place it stands counts, and the server finds where it is drawn; the hint's text is 1 to"
    f" {HINT_TEXT_MAX}"
    f" characters with at most {HINT_BREAKS_MAX} line breaks). For one hint on a sentence that"
    " runs over several"
    f' text items, give each part the same "group" (1 to {HINT_GROUP_MAX} characters, at most'
    f" {HINT_BOXES_MAX} parts in one"
    " layout); only the first part needs the text.",
    "Where the print is a picture (a PDF or an image), use the op"
    ' {"op": "set_hints", "page": "<pageId>", "hints": [{"boxes": [[139, 374, 108, 30]], "text":'
    f' "table"}}]}}: 1 to {HINT_BOXES_MAX} boxes [x, y, w, h] in page units, one per line of the'
    " words, tight around"
    f" them, inside the page and at least {HINT_BOX_MIN} by {HINT_BOX_MIN}. It replaces all hints"
    " of the page, so repeat the"
    " ones to keep unchanged; an empty list removes them. It changes neither the print nor the"
    " ink.",
    f"A page holds at most {HINTS_MAX_PER_PAGE} hints, and one file at most {MAX_MEASURED_HINTS}"
    " hints on text items."
    " set_background drops the page's old hints with the old print;"
    " draw_on keeps them and adds; recolor keeps them.",
)
SOUNDS_FORMAT = (  # only with speech on: without it nothing makes the recordings (spec #207)
    "Sounds: words of a page the writer can hear. A small speaker stands at their upper corner and"
    " a tap plays them; the server makes the recording, and a page PNG never shows sounds. A text"
    " item of a layout may carry them:",
    '{"kind": "text", "x": 120, "y": 200, "text": "Hier ist ein Tisch", "size": 40, "sounds":'
    ' [{"on": "Tisch", "say": "der Tisch"}]} ("on" is an exact part of that item\'s text, the first'
    ' place it stands counts, and the server finds where it is drawn; "say" is what is spoken, "on"'
    f" when left out, 1 to {SOUND_SAY_MAX} characters on one line with a letter or digit; optional"
    ' "lang": "de" (the default) or "en", and "side": "right" (the default) or "left", where the'
    " speaker stands). For a sentence that runs over several text items, put one sound on the last"
    ' one, with "on" its words there and "say" the whole sentence.',
    "Where the print is a picture (a PDF or an image), or to change the sounds a page has, use the"
    ' op {"op": "set_sounds", "page": "<pageId>", "sounds": [{"box": [139, 374, 108, 30], "say":'
    ' "der Tisch"}, {"id": "<soundId>", "box": [139, 474, 108, 30]}]}: an entry is new ("box"'
    " [x, y, w, h] in page units, tight around the words, inside the page, at least"
    f" {HINT_BOX_MIN} by {HINT_BOX_MIN}, and"
    ' "say", optional "lang" and "side"), or keeps a sound the page has by its "id" from'
    ' sounds.json, with its words and recording (only "box" and "side" may be given to change'
    " them). It replaces all sounds of the page: name every one to keep by its id, an empty list"
    " removes them. It changes neither the print nor the ink.",
    f"A page holds at most {SOUNDS_MAX_PER_PAGE} sounds, and one file at most {MAX_SOUNDS} sounds,"
    " those of set_sounds counted.",
)
SOUNDS_DROPPED = (  # also with speech off, when the sheet has sounds: recordings are lost too
    "set_background drops the page's old sounds with the old print, somebody's own recordings"
    " among them; draw_on keeps them and adds; recolor keeps them."
)
PARTIAL_EDITS = (
    "set_background replaces the whole background with the layout on white. On a page whose"
    " background is a PDF or an image, prefer the two ops that keep it: draw_on draws the"
    " layout on top of the current background, e.g."
    ' {"op": "draw_on", "page": "<pageId>", "layout": [{"kind": "rect", "x": 100, "y": 300,'
    ' "w": 400, "h": 60, "fill": true, "color": "#ffe9a8"}]}; recolor repaints one colour'
    f" inside boxes (1 to {MAX_BOXES}, page units), keeping the shape and smooth edges of the"
    " words,"
    ' e.g. {"op": "recolor", "page": "<pageId>", "boxes": [[100, 300, 400, 60]],'
    ' "from": "#231f20", "to": "#1a4fd6"} (from is the colour the words have now, not'
    " white). Keep boxes tight to the words, so table rules are not repainted. A recolor"
    " that finds no such pixel in its boxes refuses the whole file."
)


def file_format(*, sounds: bool) -> list[str]:
    """The lines on the file, its ops and the items of a layout; set_sounds only with sounds."""
    return [
        '{"ops": [{"op": "add_page", "after": "<pageId>", "layout": [...]},'
        ' {"op": "set_background", "page": "<pageId>", "layout": [...]},'
        ' {"op": "draw_on", "page": "<pageId>", "layout": [...]},'
        ' {"op": "recolor", "page": "<pageId>", "boxes": [[x, y, w, h]], "from": "#rrggbb",'
        ' "to": "#rrggbb"},'
        ' {"op": "set_hints", "page": "<pageId>", "hints": [...]},'
        + (' {"op": "set_sounds", "page": "<pageId>", "sounds": [...]},' if sounds else "")
        + ' {"op": "delete_page", "page": "<pageId>"}]}',
        f'(at most {MAX_OPS} ops; add_page puts the page after "after", or at the end without it,'
        " and layout is optional; a deleted page goes to the trash; the last page stays).",
        f"A layout draws the page background, {PAGE_W} x {PAGE_H} units, origin top left, as a"
        " list of"
        f" at most {MAX_LAYOUT_ITEMS} items, all inside the page:",
        '{"kind": "text", "x": 120, "y": 200, "text": "Der Tisch", "size": 40} (x, y is the'
        f" baseline start, at most {TEXT_MAX} characters, size {TEXT_SIZE_MIN} to {TEXT_SIZE_MAX},"
        " ä ö ü ß and Bengali script"
        " work, in one line too),",
        f'{{"kind": "line", "points": [[0, 100], [1240, 100]], "width": 2}} ({LINE_POINTS_MIN} to'
        f" {MAX_LINE_POINTS} points),",
        '{"kind": "rect", "x": 100, "y": 100, "w": 400, "h": 200, "width": 2, "fill": false},',
        '{"kind": "image", "source": {"page": "<pageId>"}, "x": 100, "y": 900, "w": 1040,'
        ' "h": 600, "crop": [0, 0, 1240, 700], "fit": "cover"} (a picture: that page\'s'
        " background as it was before this file, to reuse part of an existing page). The"
        " picture is fitted into the box keeping its shape: contain (the default) shows all"
        ' of it, centred; "fit": "cover" fills the box and trims the rest. "crop": [x, y, w,'
        f" h] takes part of the source first, in page units. At most {MAX_IMAGES} images per file.",
    ]
