"""Placed items: what a sheet maker puts on pages from a list file of its own. Five kinds, one row
each in the table below: audio, recorders, cameras, hints and sounds (agent ADR 0076).

The store asks a PlacedItems whole questions and names no kind there. This module only reads and
answers: it takes no lock, and writes, moves and copies nothing.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NamedTuple, NotRequired, TypedDict, TypeGuard, cast

from inkpad.base import (
    ID_RE,
    PAGE_H,
    PAGE_W,
    InvalidError,
    Json,
    NotFoundError,
    _has_control,
    _hex_id,
    _is_number,
    parse_json,
    read_regular,
    regular,
    warn_malformed,
)

AUDIO_EXTS = ("mp3", "m4a")  # mp3 wins when an item has both
PLACED_MAX_PER_PAGE = 20  # audio items, recorders or cameras
AUDIO_LABEL_MAX = 60
RECORDER_DEFAULT_LANG = "de"
RECORDING_EXTS = ("m4a", "webm", "ogg")  # one recording per recorder; m4a wins, then webm, ogg
TRANSCRIPT_STATES = ("transcribing", "done", "failed")
DAMAGED_TRANSCRIPT = "the transcript is damaged"
HINTS_MAX_PER_PAGE = 60
HINT_BOXES_MAX = 6  # per hint: one box per line of its words
HINT_BOX_MIN = 8  # page units, the least width and height
HINT_TEXT_MAX = 300
HINT_BREAKS_MAX = 6  # line breaks in one hint's text
SOUNDS_MAX_PER_PAGE = 60  # with or without a clip
SOUND_SAY_MAX = 300
AUDIO_RE = re.compile(r"audio-[0-9a-f]{12}\.(mp3|m4a)")
SOUND_RE = re.compile(r"sound-[0-9a-f]{12}\.(mp3|m4a)")
RECORDING_RE = re.compile(r"recording-([0-9a-f]{12})\.(m4a|webm|ogg)")
PHOTO_RE = re.compile(r"photo-([0-9a-f]{12})-([0-9a-f]{12})\.jpg")

# The room a recorder or camera panel takes, in page units right of and below its x, y, at the
# iPad's narrowest page (docs/page-app.md); the page app keeps each panel inside the page.
RECORDER_FOOTPRINT = (560.0, 340.0)
CAMERA_FOOTPRINT = (560.0, 220.0)


class Placed(TypedDict):
    """Anything a sheet maker places on a page from a file of its own."""

    id: str
    page: str


class AudioSpot(Placed):
    x: float
    y: float
    label: str | None


class AudioItem(AudioSpot):
    file: str  # audio-<id>.mp3 or .m4a in the sheet folder


class RecorderSpot(TypedDict):
    """A recorder as the sheet maker placed it in recorders.json (spec #113)."""

    id: str
    page: str
    x: float
    y: float
    label: str | None
    lang: Literal["de", "en"]


class Recording(TypedDict):
    """A recorder's recording and its transcript record, as the sheet reply carries them."""

    file: str  # recording-<id>.m4a, .webm or .ogg in the sheet folder
    lang: NotRequired[Literal["de", "en"]]  # the language spoken, from the upload
    recorded: NotRequired[str]  # when it was uploaded: the recording's generation
    seconds: NotRequired[float]  # measured by the transcriber
    text: NotRequired[str]
    error: NotRequired[str]


RecorderState = Literal["none", "transcribing", "done", "failed"]


class Recorder(RecorderSpot):
    state: RecorderState  # none: no recording yet
    recording: NotRequired[Recording]


class Photo(TypedDict):
    """A photo on a camera, as the sheet reply carries it (spec #164)."""

    id: str
    file: str  # photo-<cameraId>-<photoId>.jpg in the sheet folder
    uploaded: str
    w: int
    h: int


class Camera(AudioSpot):
    """A camera as the sheet maker placed it in cameras.json, with its photos in upload order."""

    photos: list[Photo]


class Hint(Placed):
    """Hidden text on words of a page, in hints.json: placed by the sheet maker or written by the
    server for an Ask AI run (spec #200)."""

    boxes: list[list[float]]  # [x, y, w, h] in page units, one per line of the hinted words
    text: str


class SoundView(Placed):
    """A sound as the sheet reply carries it: only one that can play, and never its words, which
    may be the page's answer (spec #207)."""

    box: list[float]  # [x, y, w, h] in page units: the words, or their part on the last line
    side: Literal["left", "right"]
    file: str  # sound-<id>.mp3 or .m4a in the sheet folder


class Sound(Placed):
    """A word or sentence to hear, as the sheet maker placed it in sounds.json (spec #207)."""

    box: list[float]
    say: NotRequired[str]  # what is spoken; an own recording needs none
    lang: Literal["de", "en"]
    side: Literal["left", "right"]
    file: NotRequired[str]  # its clip, when there is one


class OwnerItems(TypedDict):
    """Everything placed on a sheet, as its owner's reply carries it: read from the list files and
    the disk at request time, never in sheet.json."""

    audio: list[AudioItem]
    recorders: list[Recorder]
    cameras: list[Camera]
    hints: list[Hint]
    sounds: list[SoundView]


class Copied(NamedTuple):
    """What a copy of the sheet carries."""

    files: list[str]  # names in the sheet folder, copied under the same name
    lists: dict[str, list[Json]]  # list file name -> its items, on the copy's page ids


class Leaving(NamedTuple):
    """What goes to the trash with a page."""

    files: list[str]  # names in the sheet folder; not every one has to exist
    record: Json  # what page.json gains
    lists: dict[str, Json]  # files to write anew once the others have moved


# -- the files of one item ----------------------------------------------------------------------


def clip_names(sound_id: str) -> list[str]:
    """Every name a sound's clip can have; mp3 wins."""
    return [f"sound-{sound_id}.{ext}" for ext in AUDIO_EXTS]


def _first(folder: Path, names: Iterable[str]) -> str | None:
    """The first of the names that is a regular file."""
    return next((name for name in names if regular(folder / name)), None)


def recording_files(recorder_id: str) -> list[str]:
    """Every file a recorder's recording may leave in the sheet folder."""
    return [
        *(f"recording-{recorder_id}.{ext}" for ext in RECORDING_EXTS),
        f"transcript-{recorder_id}.json",
    ]


def recording_name(folder: Path, recorder_id: str) -> str | None:
    """The recorder's recording on disk, a regular file; m4a wins, then webm, then ogg."""
    for ext in RECORDING_EXTS:
        if regular(folder / f"recording-{recorder_id}.{ext}"):
            return f"recording-{recorder_id}.{ext}"
    return None


def read_transcript(path: Path) -> tuple[RecorderState, dict[str, Any]] | None:
    """A transcript record's state and its fields, or None when missing or damaged."""
    try:
        record = parse_json(read_regular(path))
    except (OSError, InvalidError):
        return None
    if not isinstance(record, dict):
        return None
    state, lang, recorded = record.get("state"), record.get("lang"), record.get("recorded")
    if state not in TRANSCRIPT_STATES or lang not in ("de", "en") or not isinstance(recorded, str):
        return None
    rest: dict[str, Any] = {"lang": lang, "recorded": recorded}
    for key, kinds in (("seconds", (int, float)), ("text", str), ("error", str)):
        value = record.get(key)
        if value is not None:
            if not isinstance(value, kinds) or isinstance(value, bool):
                return None
            rest[key] = value
    return cast("RecorderState", state), rest


def photo_name(camera_id: str, photo_id: str) -> str:
    """A photo's file in the sheet folder; PHOTO_RE matches exactly these."""
    return f"photo-{camera_id}-{photo_id}.jpg"


def photo_records(folder: Path) -> list[Json]:
    """photos.json's items as written (only the server writes it); malformed means none."""
    path = folder / "photos.json"
    try:
        data = parse_json(read_regular(path))
    except FileNotFoundError:
        return []
    except (OSError, InvalidError) as exc:
        warn_malformed(path, str(exc))
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def split_photos(folder: Path, going: Callable[[Json], bool]) -> tuple[list[Json], list[Json]]:
    """photos.json's records that go to the trash, and the ones that stay."""
    records = photo_records(folder)
    return [r for r in records if going(r)], [r for r in records if not going(r)]


def _photos(folder: Path) -> list[tuple[str, Photo]]:
    """(camera id, photo) for each record whose JPEG is on disk as a regular file: a record
    without its file, or a file without a record, is not listed (spec #164, review S1)."""
    found: list[tuple[str, Photo]] = []
    for r in photo_records(folder):
        cam, pid, uploaded, w, h = (r.get(k) for k in ("camera", "id", "uploaded", "w", "h"))
        if not (_hex_id(cam) and _hex_id(pid) and isinstance(uploaded, str)):
            continue
        if not (type(w) is int and type(h) is int and w > 0 and h > 0):
            continue
        name = photo_name(cam, pid)
        if regular(folder / name):
            found.append((cam, {"id": pid, "file": name, "uploaded": uploaded, "w": w, "h": h}))
    return found


# -- the item checks: one raw item of a list file, or None when any field is wrong ---------------


def _in_page(v: object, top: int) -> TypeGuard[float]:
    return isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= top


def _spot(item: object, pages: set[str]) -> AudioSpot | None:
    """An audio item without its file, a recorder without its language, or a camera."""
    if not isinstance(item, dict):
        return None
    item_id, page, x, y, label = (item.get(k) for k in ("id", "page", "x", "y", "label"))
    if not (
        isinstance(item_id, str)
        and ID_RE.fullmatch(item_id)
        and isinstance(page, str)
        and page in pages
    ):
        return None
    if not (_in_page(x, PAGE_W) and _in_page(y, PAGE_H)):
        return None
    if label is not None and not (
        isinstance(label, str) and 1 <= len(label) <= AUDIO_LABEL_MAX and not _has_control(label)
    ):
        return None
    spot: AudioSpot = {"id": item_id, "page": page, "x": x, "y": y, "label": label}
    return spot


def _audio(raw: object, pages: set[str], folder: Path) -> AudioItem | None:
    """An audio item without its file on disk is dropped (agent ADR 0027)."""
    spot = _spot(raw, pages)
    name = _first(folder, (f"audio-{spot['id']}.{ext}" for ext in AUDIO_EXTS)) if spot else None
    return None if spot is None or name is None else {**spot, "file": name}


def _recorder(raw: object, pages: set[str], _: Path) -> RecorderSpot | None:
    """lang is `de` or `en`, default `de` (spec #113)."""
    spot = _spot(raw, pages)
    lang = raw.get("lang", RECORDER_DEFAULT_LANG) if isinstance(raw, dict) else None
    if spot is None or lang not in ("de", "en"):
        return None
    return {**spot, "lang": "en" if lang == "en" else "de"}  # narrows to the Literal


def _valid_hint(item: object, pages: set[str]) -> Hint | None:
    """One hints.json item, its text trimmed, or None when any field is wrong (spec #200)."""
    if not isinstance(item, dict):
        return None
    item_id, page, boxes, text = (item.get(k) for k in ("id", "page", "boxes", "text"))
    if not (_hex_id(item_id) and isinstance(page, str) and page in pages):
        return None
    if not (isinstance(boxes, list) and 1 <= len(boxes) <= HINT_BOXES_MAX):
        return None
    if not (all(map(valid_box, boxes)) and isinstance(text, str) and valid_hint_text(text)):
        return None
    return {"id": item_id, "page": page, "boxes": boxes, "text": text.strip()}


def _valid_sound(item: object, pages: set[str]) -> Sound | None:
    """One sounds.json item without its clip, its words trimmed, or None when any field is wrong
    (spec #207)."""
    if not isinstance(item, dict):
        return None
    item_id, page, box, say = (item.get(k) for k in ("id", "page", "box", "say"))
    lang, side = item.get("lang", "de"), item.get("side", "right")
    if not (_hex_id(item_id) and isinstance(page, str) and page in pages and valid_box(box)):
        return None
    if lang not in ("de", "en") or side not in ("left", "right"):
        return None
    sound: Sound = {"id": item_id, "page": page, "box": box, "lang": lang, "side": side}
    if say is not None:
        if not (isinstance(say, str) and valid_say(say)):
            return None
        sound["say"] = say.strip()
    return sound


def valid_say(say: str) -> bool:
    """1 to 300 characters once trimmed, on one line, with a letter or digit to speak, and no
    control or format character but the joiners. Code points that are no character (Cn) are out
    too: the voice's request is XML, which forbids some, and the service's answer to a broken
    one could count as an outage and pause the voice for everyone."""
    say = say.strip()
    plain = re.sub("[\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}]", "", say)
    if any(unicodedata.category(c) == "Cn" for c in plain):
        return False
    return len(say) <= SOUND_SAY_MAX and any(map(str.isalnum, plain)) and not _has_control(plain)


def valid_box(box: object) -> TypeGuard[list[float]]:
    """[x, y, w, h] in page units, inside the page and at least 8 by 8."""
    if not (isinstance(box, list) and len(box) == 4 and all(map(_is_number, box))):
        return False
    x, y, w, h = box
    inside = x >= 0 and y >= 0 and x + w <= PAGE_W and y + h <= PAGE_H
    return bool(inside and min(w, h) >= HINT_BOX_MIN)


def valid_hint_text(text: str) -> bool:
    """1 to 300 characters once trimmed, at most 6 line breaks, and no control or format character
    but the line break and the joiners, which Bengali spelling needs."""
    text = text.strip()
    plain = re.sub("[\n\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}]", "", text)
    return (
        len(text) <= HINT_TEXT_MAX
        and plain.strip() != ""  # joiners alone show nothing
        and text.count("\n") <= HINT_BREAKS_MAX
        and not _has_control(plain)
    )


def _sound(raw: object, pages: set[str], folder: Path) -> Sound | None:
    """A sound still without its clip is kept, only replies leave it out (spec #207, review B2);
    one with neither clip nor words is dropped."""
    sound = _valid_sound(raw, pages)
    name = _first(folder, clip_names(sound["id"])) if sound else None
    if sound is None or (name is None and "say" not in sound):
        return None
    return sound if name is None else {**sound, "file": name}


# -- what each kind shows, keeps from others and leaves behind -----------------------------------


def _whole(item: Placed) -> Mapping[str, object]:
    return item


def _playable(sound: Sound) -> Mapping[str, object] | None:
    """A sound with a clip, never its words."""
    if "file" not in sound:
        return None
    view: SoundView = {
        "id": sound["id"],
        "page": sound["page"],
        "box": sound["box"],
        "side": sound["side"],
        "file": sound["file"],
    }
    return view


def _recordings(folder: Path, recorders: Sequence[Placed]) -> list[Json]:
    """Each recorder's state and recording; a recording without a readable transcript reads as
    failed (spec #113)."""
    found: list[Json] = []
    for spot in recorders:
        name = recording_name(folder, spot["id"])
        record = read_transcript(folder / f"transcript-{spot['id']}.json") if name else None
        if name is None:
            found.append({"state": "none"})
        elif record is None:
            broken = {"file": name, "error": DAMAGED_TRANSCRIPT}
            found.append({"state": "failed", "recording": broken})
        else:
            found.append({"state": record[0], "recording": {"file": name, **record[1]}})
    return found


def _current_recording(folder: Path, recorder_id: str) -> list[str]:
    name = recording_name(folder, recorder_id)
    return [name] if name else []


def _camera_photos(folder: Path, cameras: Sequence[Placed]) -> list[Json]:
    """Each camera's listed photos in upload order."""
    photos = _photos(folder)
    return [{"photos": [p for cam, p in photos if cam == spot["id"]]} for spot in cameras]


def _listed_photos(folder: Path, camera_id: str) -> list[str]:
    return [p["file"] for cam, p in _photos(folder) if cam == camera_id]


def _photos_leave(folder: Path, cameras: Sequence[Placed]) -> Leaving:
    """Every photo file of the cameras, one without a record too, and their records."""
    ids = {c["id"] for c in cameras}
    gone, kept = split_photos(folder, lambda r: r.get("camera") in ids)
    files = [p.name for ident in ids for p in folder.glob(f"photo-{ident}-*.jpg")]
    if not gone:
        return Leaving(files, {}, {})
    return Leaving(files, {"photos": gone}, {"photos.json": {"items": kept}})


class _Own(NamedTuple):
    """The writer's own part of a kind. Only the owner ever gets it: not in the public view, not
    in a copy, not served to another member."""

    files: re.Pattern[str]  # the served ones; group 1 is the item's id
    join: Callable[[Path, Sequence[Placed]], list[Json]]  # the fields it adds, item by item
    current: Callable[[Path, str], list[str]]  # an item's files that are served now


@dataclass(frozen=True)
class _Kind[T: Placed]:
    """One kind of placed item. No field has a default, so a new kind has to answer them all."""

    name: str  # its list file is <name>.json, its key in replies <name>
    cap: int  # items per page
    panel: tuple[float, float] | None  # the room its panel takes, which marks are moved off
    check: Callable[[object, set[str], Path], T | None]  # (raw item, page ids, sheet folder)
    shown: Callable[[T], Mapping[str, object] | None]  # what every reader sees; None: nothing yet
    clips: re.Pattern[str] | None  # the sheet maker's files: served to every reader, and copied
    own: _Own | None  # the writer's part, if the kind takes an answer
    leaves: Callable[[Path, Sequence[T]], Leaving]  # what goes with the page the items are on


_AUDIO = _Kind[AudioItem](
    name="audio",
    cap=PLACED_MAX_PER_PAGE,
    panel=None,
    check=_audio,
    shown=_whole,
    clips=AUDIO_RE,
    own=None,
    leaves=lambda _, items: Leaving([i["file"] for i in items], {}, {}),
)
_RECORDERS = _Kind[RecorderSpot](
    name="recorders",
    cap=PLACED_MAX_PER_PAGE,
    panel=RECORDER_FOOTPRINT,
    check=_recorder,
    shown=_whole,
    clips=None,
    own=_Own(RECORDING_RE, _recordings, _current_recording),
    leaves=lambda _, items: Leaving([n for i in items for n in recording_files(i["id"])], {}, {}),
)
_CAMERAS = _Kind[AudioSpot](
    name="cameras",
    cap=PLACED_MAX_PER_PAGE,
    panel=CAMERA_FOOTPRINT,
    check=lambda raw, pages, _: _spot(raw, pages),
    shown=_whole,
    clips=None,
    own=_Own(PHOTO_RE, _camera_photos, _listed_photos),
    leaves=_photos_leave,
)
_HINTS = _Kind[Hint](
    name="hints",
    cap=HINTS_MAX_PER_PAGE,
    panel=None,
    check=lambda raw, pages, _: _valid_hint(raw, pages),
    shown=_whole,
    clips=None,
    own=None,
    leaves=lambda _, items: Leaving([], {}, {}),
)
_SOUNDS = _Kind[Sound](
    name="sounds",
    cap=SOUNDS_MAX_PER_PAGE,
    panel=None,
    check=_sound,
    shown=_playable,
    clips=SOUND_RE,
    own=None,
    leaves=lambda _, items: Leaving([n for i in items for n in clip_names(i["id"])], {}, {}),
)
# In reply order; marks are moved off the panels in this order too.
_TABLE: tuple[_Kind[Any], ...] = (_AUDIO, _RECORDERS, _CAMERAS, _HINTS, _SOUNDS)
KINDS = tuple(kind.name for kind in _TABLE)
_CLIPS = [kind.clips for kind in _TABLE if kind.clips]
_OWN = [kind.own.files for kind in _TABLE if kind.own]
FILES = "|".join(files.pattern for files in [*_CLIPS, *_OWN])  # every name a reader may ask for


def whose(filename: str) -> Literal["maker", "writer"] | None:
    """Whose file this is by its name: a clip is the sheet maker's, a recording or photo the
    writer's own; None when it is no served file of a placed item."""
    if any(files.fullmatch(filename) for files in _OWN):
        return "writer"
    return "maker" if any(files.fullmatch(filename) for files in _CLIPS) else None


def stored(item: Mapping[str, Any]) -> Json:
    """An item as its list file holds it: the file is found by its name, never written there."""
    return {k: v for k, v in item.items() if k != "file"}


class PlacedItems:
    """What is placed on the given pages of a sheet folder. An item on another page is dropped, so
    leaving a page out of `pages` hides what is on it from every answer below.

    One instance is one reading: each list file is read once, when first needed. Make a new one
    after a write or when a page came or went. Hold the store's lock while using it. A missing,
    damaged or non-regular list file means no items (logged), and a bad item is dropped alone.
    """

    def __init__(self, folder: Path, pages: Iterable[str]) -> None:
        self._folder = folder
        self._pages = set(pages)
        self._read: dict[str, list[Any]] = {}

    def owner_view(self) -> OwnerItems:
        """What the sheet's owner sees, the writer's own part included."""
        return cast("OwnerItems", {kind.name: self._owned(kind) for kind in _TABLE})

    def public_view(self) -> dict[str, list[Json]]:
        """What another member sees on a public sheet: never the writer's own part."""
        return {
            kind.name: [dict(v) for i in self._items(kind) if (v := kind.shown(i)) is not None]
            for kind in _TABLE
        }

    def copied(self, ids: Mapping[str, str]) -> Copied:
        """What a copy carries, its items moved to the new page ids (`ids`: old to new): every
        item, one that is not shown yet too, and the clips there are."""
        files: list[str] = []
        lists: dict[str, list[Json]] = {}
        for kind in _TABLE:
            items = self._items(kind)
            if kind.clips:
                files += [i["file"] for i in items if "file" in i]
            if items:
                lists[f"{kind.name}.json"] = [stored(i) | {"page": ids[i["page"]]} for i in items]
        return Copied(files, lists)

    def leaving(self, page: str) -> Leaving:
        """What goes to the trash with a page. Ask while the page is still one of the given; the
        items stay in their list files and are dropped on read once it is gone."""
        all_of = Leaving([], {}, {})
        for kind in _TABLE:
            if here := [i for i in self._items(kind) if i["page"] == page]:
                files, record, lists = kind.leaves(self._folder, here)
                all_of.files.extend(files)
                all_of.record.update(record)
                all_of.lists.update(lists)
        return all_of

    def answered(self) -> set[str]:
        """The pages that hold an answer of the writer's: a recording or a photo."""
        return {
            i["page"]
            for kind in _TABLE
            if kind.own
            for i in self._items(kind)
            if kind.own.current(self._folder, i["id"])
        }

    def panels(self) -> list[tuple[str, float, float, float, float]]:
        """(page, x, y, width, height) of every panel that hides what is under it."""
        return [
            (i["page"], i["x"], i["y"], *kind.panel)
            for kind in _TABLE
            if kind.panel
            for i in self._items(kind)
        ]

    def serves(self, filename: str) -> bool:
        """Whether a file of the writer's belongs to an item still placed and is current."""
        for kind in _TABLE:
            if kind.own and (match := kind.own.files.fullmatch(filename)):
                placed = any(i["id"] == match[1] for i in self._items(kind))
                return placed and filename in kind.own.current(self._folder, match[1])
        return False

    def recorder(self, recorder_id: str) -> RecorderSpot:
        """A recorder still placed, else NotFoundError."""
        return _find(self._items(_RECORDERS), recorder_id)

    def camera(self, camera_id: str) -> Camera:
        """A camera still placed, with its photos, else NotFoundError."""
        return _find(self.cameras(), camera_id)

    def cameras(self) -> list[Camera]:
        """The placed cameras, each with its listed photos in upload order."""
        return cast("list[Camera]", self._owned(_CAMERAS))

    def hints(self) -> list[Hint]:
        return self._items(_HINTS)

    def sounds(self) -> list[Sound]:
        """Every valid sound, those still without a clip too."""
        return self._items(_SOUNDS)

    def _owned(self, kind: _Kind[Any]) -> list[Json]:
        items = self._items(kind)
        more = kind.own.join(self._folder, items) if kind.own else [{} for _ in items]
        pairs = zip(items, more, strict=True)
        return [{**v, **own} for i, own in pairs if (v := kind.shown(i)) is not None]

    def _items[T: Placed](self, kind: _Kind[T]) -> list[T]:
        if kind.name not in self._read:
            self._read[kind.name] = self._load(kind)
        return self._read[kind.name]

    def _load[T: Placed](self, kind: _Kind[T]) -> list[T]:
        """The kind's items in file order. The first item with an id wins, valid or not; items
        past the cap of their page are dropped."""
        path = self._folder / f"{kind.name}.json"
        try:
            data = parse_json(read_regular(path))
        except FileNotFoundError:
            return []
        except (OSError, InvalidError) as exc:
            warn_malformed(path, str(exc))
            return []
        raw_items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(raw_items, list):
            warn_malformed(path, "no items list")
            return []
        kept: list[T] = []
        seen: set[str] = set()
        per_page: dict[str, int] = {}
        for raw in raw_items:
            raw_id = raw.get("id") if isinstance(raw, dict) else None
            if _hex_id(raw_id):
                if raw_id in seen:
                    continue
                seen.add(raw_id)
            item = kind.check(raw, self._pages, self._folder)
            if item is None or per_page.get(item["page"], 0) >= kind.cap:
                continue
            per_page[item["page"]] = per_page.get(item["page"], 0) + 1
            kept.append(item)
        return kept


def _find[T: Placed](items: Iterable[T], ident: str) -> T:
    found = next((i for i in items if i["id"] == ident), None)
    if found is None:
        raise NotFoundError("not found")
    return found
