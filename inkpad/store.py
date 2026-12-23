"""The store owns the data folder: sheets, pages, ink, page PNGs, marks, trash, inbox.

Pure filesystem, no HTTP. One global lock guards every read-modify-write.
"""

import contextlib
import errno
import hashlib
import io
import json
import logging
import math
import os
import re
import secrets
import shutil
import stat
import struct
import subprocess
import tempfile
import threading
import time
import unicodedata
import warnings
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Literal, NamedTuple, NotRequired, TypedDict, TypeGuard, cast

from PIL import Image, ImageOps, PngImagePlugin

from inkpad.render import (
    HEX_RE,
    draw_layout,
    draw_page,
    fit_background,
    layout_color,
    recolor,
    text_extent,
)

log = logging.getLogger("inkpad")

Json = dict[str, Any]


class PublicTree(NamedTuple):
    """A public folder tree as a copy reads it (agent ADR 0056)."""

    id: str
    name: str
    folders: list[tuple[str, str, str]]  # (folder id, parent id, name), top down
    sheets: list[tuple[str, str]]  # (sheet id, folder id), in tree order
    order: dict[str, list[str]]  # each level's saved order


class Page(TypedDict):
    id: str
    background: str | None  # sheet.json from before the server PNG may also hold pngStale
    photo: NotRequired[bool]  # its background holds a photo, the writer's own (agent ADR 0061)


class Sheet(TypedDict):
    id: str
    name: str
    created: str
    updated: str
    pages: list[Page]
    folder: NotRequired[str | None]  # id in folders.json; absent or None means no folder
    public: NotRequired[bool]  # the admin's switch (agent ADR 0034); absent means not public
    notebook: NotRequired[object]  # as stored, maybe dangling: read it through _Lists.of


class Notebook(TypedDict):
    id: str
    name: str
    created: str


class Folder(TypedDict):
    id: str
    name: str
    created: str
    public: NotRequired[bool]  # the admin's switch: every sheet in it is public (agent ADR 0034)
    parent: NotRequired[object]  # as stored, maybe damaged: read it through effective_parents
    notebook: NotRequired[object]  # as stored on a top folder: read it through effective_notebooks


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


class SheetView(Sheet):
    marks: dict[str, list[Json]]
    audio: list[AudioItem]  # only in replies, read from audio.json and the disk (agent ADR 0027)
    recorders: list[Recorder]  # only in replies, read from recorders.json at request time
    cameras: list[Camera]  # only in replies, read from cameras.json and photos.json (spec #164)
    hints: list[Hint]  # only in replies, read from hints.json at request time (spec #200)
    sounds: list[SoundView]  # only in replies, read from sounds.json and the disk (spec #207)
    position: Json | None  # only in replies: { page, y } from position.json (agent ADR 0029)


class Stroke(TypedDict):
    id: str
    color: str
    width: float
    points: list[list[float]]


class TextItem(TypedDict):
    """A typed answer (agent ADR 0024): ink like a stroke, anchored at its baseline-left."""

    id: str
    kind: Literal["text"]
    color: str
    size: int
    x: float
    y: float
    text: str


Item = Stroke | TextItem  # one entry of the ink's `strokes` list; no `kind` means a stroke


class Ink(TypedDict):
    """ink.json: items in drawing order, erased item ids, applied op ids, revision."""

    strokes: list[Item]
    erased: list[str]
    ops: list[str]
    rev: int


class InkView(TypedDict):
    strokes: list[Item]
    erased: list[str]
    rev: int


ID_RE = re.compile(r"[0-9a-f]{12}")
NAME_MAX = 120
ORDER_MAX = 2000  # ids in one saved list order
MAX_DEPTH = 10  # folder levels; a safety limit (agent ADR 0053)
NOTEBOOKS_MAX = 50  # per space (agent ADR 0065)
MIGRATED_NOTEBOOK = "Deutschkurs"  # holds what a space had before notebooks
FIRST_NOTEBOOK = "Notebook"  # an empty space's first notebook
DEBUG_KEEP = 50  # debug log files kept in data/debug
DEBUG_FLAGS_KEEP = 200  # flagged logs kept in data/debug/flags
DEBUG_MAX_FLAGS = 50
PAGE_W, PAGE_H = 1240, 1754
BG_RE = re.compile(r"bg-[0-9a-f]{12}\.(png|jpg)")
AUDIO_EXTS = ("mp3", "m4a")  # mp3 wins when an item has both
PLACED_MAX_PER_PAGE = 20  # audio items, recorders or cameras
SOUNDS_MAX_PER_PAGE = 60  # with or without a clip
SOUND_SAY_MAX = 300
SOUND_RE = re.compile(r"sound-[0-9a-f]{12}\.(mp3|m4a)")
HINTS_MAX_PER_PAGE = 60
HINT_BOXES_MAX = 6  # per hint: one box per line of its words
HINT_BOX_MIN = 8  # page units, the least width and height
HINT_TEXT_MAX = 300
HINT_BREAKS_MAX = 6  # line breaks in one hint's text
HINT_GROUP_MAX = 20  # characters of the name that joins hints of one layout
AUDIO_LABEL_MAX = 60
RECORDER_DEFAULT_LANG = "de"
RECORDING_EXTS = ("m4a", "webm", "ogg")  # one recording per recorder; m4a wins, then webm, ogg
RECORDING_RE = re.compile(r"recording-([0-9a-f]{12})\.(m4a|webm|ogg)")
TRANSCRIPT_STATES = ("transcribing", "done", "failed")
RECORDING_CHUNK = 64 * 1024
DAMAGED_TRANSCRIPT = "the transcript is damaged"
AUDIO_RE = re.compile(r"audio-[0-9a-f]{12}\.(mp3|m4a)")
PHOTO_RE = re.compile(r"photo-([0-9a-f]{12})-([0-9a-f]{12})\.jpg")
MAX_PHOTOS = 5  # per camera
PHOTO_SIDE = 2400  # px: the long side of a stored photo, at most
PHOTO_QUALITY = 85
COLORS = ("black", "blue", "red")
MAX_STROKES = 20000
MAX_POINTS_PER_STROKE = 5000
MAX_POINTS_TOTAL = 1_000_000
MAX_LABEL = 200
ZWJ = chr(0x200D)  # the one format character allowed in text: it joins emoji sequences
TEXT_SIZES = (24, 32, 44)  # the three pen sizes
MAX_TEXT = 300  # Unicode code points in one typed answer
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMPORT_EXTS = (".pdf", ".png", ".jpg", ".jpeg")
FRESH_SECONDS = 2
MAX_PDF_PAGES = 200
MAX_PIXELS = 25_000_000
MAX_IMAGE_BYTES = 20 * 1024 * 1024
UPDATE_DIR = re.compile(r"update-([0-9a-f]{12})-([A-Za-z0-9-]{1,40})")  # inbox update folder
UPDATE_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")  # a file an update names
UPDATE_JSON_MAX = 256 * 1024
UPDATE_FILE_MAX = 50 * 1024 * 1024
UPDATE_SCAN_SECONDS = 2.0  # how often the server looks for update folders
SIDECAR = ".instructions.md"  # <file name>.instructions.md beside an inbox file (agent ADR 0052)
SIDECAR_MAX = 256 * 1024
# The guide goes into the agent's prompt, one argv argument, which Linux caps at 128 KiB
# (MAX_ARG_STRLEN): 100 KiB leaves room for the rest of the prompt (agent ADR 0068).
GUIDE_MAX = 100 * 1024
GUIDE = "guide.md"  # the Ask AI guide a public copy carries in its sheet folder (ticket #188)
RESERVED_DROPS = ("failed", ".processing")  # inbox folders that are never folder drops
PDFTOPPM_OUT = re.compile(r"p-(\d+)\.png")
MAX_REMEMBERED = 10_000  # erased ids and applied op ids kept per page; the oldest are dropped
OP_TYPES = ("add", "erase", "restore")
DRAW_MAX_POINTS = 32  # new points in one draw message: a frame of coalesced pen samples
REV_KEY = "inkpad-rev"  # tEXt chunk in each page PNG: the ink rev it shows
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class StoreError(Exception):
    """Base class for errors the server maps to HTTP statuses."""


class NotFoundError(StoreError):
    pass


class ConflictError(StoreError):
    pass


class InvalidError(StoreError):
    pass


class UnauthorizedError(StoreError):
    """No live login session, or a wrong member key."""


class CorruptError(StoreError):
    """A stored file is damaged; surfaced as a loud 500, never papered over."""


class QuotaError(StoreError):
    """A write would pass one of the space's caps (agent ADR 0039); the server answers 413."""


class UnsupportedError(StoreError):
    """A body of a type the route does not take; the server answers 415."""


class Limits(NamedTuple):
    """The caps on the space of every member but the admin (agent ADR 0039)."""

    space_mb: int = 500  # everything in the space: sheets, trash and inbox


MB = 1024 * 1024
SPACE_RECOUNT = 1.0  # seconds a space's measured size is trusted before it is walked again
NEAR_FULL = 0.9  # past this share of the size cap an ink op measures the space again


def _folder_bytes(folder: Path) -> int:
    """The disk a folder takes: the allocated blocks of everything under it, folders included,
    so a flood of tiny files (a sheet made and deleted, again and again) counts what it fills."""
    total = 0
    for top, dirs, files in os.walk(folder):
        for name in (*dirs, *files):
            with contextlib.suppress(OSError):  # gone meanwhile
                total += (Path(top) / name).lstat().st_blocks * 512
    return total


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_id() -> str:
    return secrets.token_hex(6)


def _atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
    """Write temp file, fsync it, rename over path, fsync the directory (survives power loss).
    With a mode the file gets it before it takes the path's name."""
    tmp = path.with_name(f".tmp-{secrets.token_hex(6)}")
    with tmp.open("wb") as handle:
        if mode is not None:
            os.fchmod(handle.fileno(), mode)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)
    _fsync_dir(path.parent)


class NotRegularError(OSError):
    """An entry in a sheet folder that is not a regular file: a link, FIFO, socket or device."""


_refused: dict[str, tuple[int, int]] = {}  # path -> (inode, mtime) of the entry last logged


def _refuse(path: Path, st: os.stat_result) -> NotRegularError:
    """The error for a non-regular entry, logged once per entry (agent ADR 0038)."""
    if _refused.get(str(path)) != (st.st_ino, st.st_mtime_ns):
        _refused[str(path)] = (st.st_ino, st.st_mtime_ns)
        log.warning("refusing %s: not a regular file", path)
    return NotRegularError(f"{path.name} is not a regular file")


def regular(path: Path) -> bool:
    """True when path is itself a regular file: not a link to one, a FIFO, socket or device."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        _refuse(path, st)
        return False
    return True


def open_regular(path: Path) -> BinaryIO:
    """Open a regular file to read, never through a link and never blocking on a FIFO (agent ADR
    0038). A missing file raises FileNotFoundError, anything else NotRegularError."""
    st = os.lstat(path)  # a device or FIFO is never opened at all
    if not stat.S_ISREG(st.st_mode):
        raise _refuse(path, st)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        if exc.errno == errno.ELOOP:  # swapped for a link since the lstat
            raise _refuse(path, os.lstat(path)) from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):  # swapped since the lstat
            raise _refuse(path, st)
        os.set_blocking(fd, True)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_regular(path: Path) -> bytes:
    """The bytes of a regular file, read as open_regular opens it."""
    with open_regular(path) as handle:
        return handle.read()


def _fsync_dir(folder: Path) -> None:
    """Make a create, rename or delete inside folder durable."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _dump(obj: object) -> bytes:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _reject_constant(token: str) -> float:
    raise ValueError(f"{token} is not valid JSON")


def parse_json(raw: bytes) -> object:
    """Parse JSON, rejecting NaN and Infinity; any failure is an InvalidError."""
    try:
        return json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise InvalidError("invalid JSON") from exc


def _valid_flags(flags: object) -> bool:
    """A debug flag is { n: whole number >= 1, t: number >= 0, at: string }; extra keys are kept."""
    if not isinstance(flags, list) or len(flags) > DEBUG_MAX_FLAGS:
        return False
    return all(
        isinstance(f, dict)
        and _is_number(f.get("n"))
        and f["n"] >= 1
        and f["n"] == int(f["n"])
        and _is_number(f.get("t"))
        and f["t"] >= 0
        and isinstance(f.get("at"), str)
        for f in flags
    )


def _clean_name(name: object) -> str:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= NAME_MAX:
        raise InvalidError(f"name must be 1..{NAME_MAX} characters")
    return name.strip()


def _same_name(a: str, b: str) -> bool:
    """Folder names match ignoring case, surrounding spaces and Unicode composition, so a
    decomposed Übungen from a macOS tool matches a composed one (agent ADRs 0051, 0057)."""
    return _name_key(a) == _name_key(b)


def _name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).casefold()


def effective_parents(folders: list[Folder]) -> dict[str, str | None]:
    """Each folder's parent as every rule reads it (agent ADR 0053): the stored `parent` when
    it names a listed folder that may hold it; None (top level) when it is absent, wrong-typed
    or unknown, when the folder is on a loop, or when it would sit below level MAX_DEPTH."""
    stored = {f["id"]: f.get("parent") for f in folders}
    parents: dict[str, str | None] = {}
    level: dict[str, int] = {}
    for start in stored:
        path: list[str] = []  # this folder and its ancestors not yet settled
        seen: set[str] = set()
        node: object = start
        while isinstance(node, str) and node in stored and node not in level:
            if node in seen:  # a loop: every folder on it is top level
                first = path.index(node)
                for looped in path[first:]:
                    parents[looped], level[looped] = None, 1
                del path[first:]
                break
            path.append(node)
            seen.add(node)
            node = stored[node]
        for child in reversed(path):  # nearest the top first
            up = stored[child]
            if isinstance(up, str) and up in level and level[up] < MAX_DEPTH:
                parents[child], level[child] = up, level[up] + 1
            else:
                parents[child], level[child] = None, 1
    return parents


def effective_notebooks(
    folders: list[Folder], parents: dict[str, str | None], listed: set[str], default: str
) -> dict[str, str]:
    """Each folder's notebook as every rule reads it (agent ADR 0065): its top folder's stored
    `notebook` when it names a listed notebook, else the default notebook. A folder below the
    top ignores its own value; a value that does not count is kept, never rewritten."""
    stored = {f["id"]: f.get("notebook") for f in folders}
    found: dict[str, str] = {}
    for folder in stored:
        top = folder
        while (up := parents[top]) is not None:
            top = up
        found[folder] = _listed_or(stored[top], listed, default)
    return found


def _listed_or(value: object, listed: set[str], default: str) -> str:
    return value if isinstance(value, str) and value in listed else default


def _oldest(notebooks: list[Notebook]) -> str:
    """The default notebook: the oldest, the first listed on a tie."""
    return min(notebooks, key=lambda n: n["created"])["id"]


def _valid_notebooks(data: object) -> bool:
    rows = data.get("notebooks") if isinstance(data, dict) else None
    return (
        isinstance(data, dict)
        and isinstance(rows, list)
        and 0 < len(rows) <= NOTEBOOKS_MAX
        and all(
            isinstance(row, dict)
            and all(isinstance(row.get(key), str) for key in ("id", "name", "created"))
            and ID_RE.fullmatch(row["id"])
            for row in rows
        )
        and len({row["id"] for row in rows}) == len(rows)
        and isinstance(data.get("open"), str)
    )


class _Lists(NamedTuple):
    """Where everything sits now, read once under the lock. With a damaged notebooks.json
    (registry None) every item is in notebook "", so nothing hides."""

    folders: list[Folder]
    parents: dict[str, str | None]
    sheets: list[Sheet]  # the readable ones
    of: dict[str, str]  # each folder's and sheet's notebook, at any depth
    tops: dict[str, set[str]]  # each notebook's top-level folders and sheets
    inside: dict[str, set[str]]  # each folder's direct subfolders and sheets
    registry: tuple[list[Notebook], str] | None  # (notebooks, the open one)
    default: str


def _subtree(folders: list[Folder], parents: dict[str, str | None], folder_id: str) -> list[Folder]:
    """The folder and every folder below it, level by level."""
    below = [f for f in folders if f["id"] == folder_id]
    for folder in below:  # grows as it is read
        below += [f for f in folders if parents[f["id"]] == folder["id"]]
    return below


def _level(parents: dict[str, str | None], folder_id: str | None) -> int:
    """How deep a folder sits: 1 at the top, 0 for the main list itself."""
    level = 0
    while folder_id is not None:
        folder_id, level = parents[folder_id], level + 1
    return level


def _siblings(folders: list[Folder], parent: str | None) -> list[Folder]:
    parents = effective_parents(folders)
    return [f for f in folders if parents[f["id"]] == parent]


def _reply_record(folder: Folder, parent: str | None) -> Folder:
    """The record as replies carry it: `parent` is the effective one, absent at the top."""
    record = folder.copy()
    record.pop("parent", None)
    if parent is not None:
        record["parent"] = parent
    return record


def _refuse_clash(siblings: list[Folder], name: str, keep: str | None = None) -> None:
    """ConflictError when a sibling other than `keep` already has the name."""
    if any(f["id"] != keep and _same_name(f["name"], name) for f in siblings):
        raise ConflictError(f'A folder named "{name}" already exists.')


def _free_name(folders: list[Folder], name: str) -> str:
    """The name, or "<name> (n)" with the first n from 2 no folder has (agent ADR 0051)."""
    taken = {_name_key(f["name"]) for f in folders}
    found, number = name, 1
    while _name_key(found) in taken:
        number += 1
        suffix = f" ({number})"
        found = name[: NAME_MAX - len(suffix)].rstrip() + suffix
    return found


def _public_flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise InvalidError("public must be true or false")
    return value


def _check_id(ident: str) -> None:
    if not ID_RE.fullmatch(ident):
        raise NotFoundError("not found")


class Store:
    def __init__(
        self,
        data: Path,
        *,
        pdftoppm: str | None = None,
        pdf_timeout: float = 120.0,
        update_scan: float = UPDATE_SCAN_SECONDS,
        debug: Path | None = None,
        limits: Limits | None = None,
    ) -> None:
        self.data = data.resolve()
        self.limits = limits  # None: no caps (the admin's space)
        self.filling = threading.RLock()  # one copy into this space at a time, its room checked
        self._size: tuple[float, int] | None = None  # (when measured, bytes) of the space
        self.debug = debug.resolve() if debug else self.data / "debug"  # data/debug/<member id>
        self.sheets = self.data / "sheets"
        self.trash = self.data / "trash"
        self.inbox = self.data / "inbox"
        self.failed = self.inbox / "failed"
        self.processing = self.inbox / ".processing"
        self.pdftoppm = pdftoppm
        self.pdf_timeout = pdf_timeout
        for folder in (self.sheets, self.trash, self.failed, self.processing):
            folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        # (sheet id) after a changes file changed the sheet's hints or sounds, called with no lock
        # held
        self.hints_listener: Callable[[str], None] | None = None
        self.sounds_listener: Callable[[str], None] | None = None
        self._bad_marks: dict[Path, int] = {}  # last malformed marks.json mtime logged, per file
        for tmp in list(self.data.rglob(".tmp-*")):
            if tmp.is_dir() and not tmp.is_symlink():
                shutil.rmtree(tmp, ignore_errors=True)
            else:
                tmp.unlink(missing_ok=True)
        for stuck in self.processing.iterdir():
            if stuck.is_symlink() or not stuck.is_dir():  # a crash mid-import: try again
                stuck.rename(_unique(self.inbox, stuck.name))
            elif UPDATE_DIR.fullmatch(stuck.name):  # may be half applied: never rerun it
                self._fail_update(stuck, "interrupted by a restart")
            else:  # a folder drop: what is left was not imported yet, and never runs twice
                _fail_leftovers(_Failed(self.failed, stuck.name, stuck), stuck)
        self._migrate_notebooks()
        self._wake = threading.Condition(self._lock)
        self._dirty: dict[tuple[str, str], None] = {}  # pages to render, oldest first
        self._closed = False
        self._mark_stale_pages()
        self._renderer = threading.Thread(target=self._render_loop, daemon=True)
        self._renderer.start()
        self._stop = threading.Event()
        self._scan_every = update_scan
        self._scanner = threading.Thread(target=self._scan_loop, daemon=True)
        self._scanner.start()

    def close(self) -> None:
        """Stop the render worker after the render in progress, and the update scan."""
        self._stop.set()
        self._scanner.join(timeout=130)
        with self._lock:
            self._closed = True
            self._wake.notify()
        self._renderer.join(timeout=60)

    # -- sheet.json ---------------------------------------------------------

    def _sheet_dir(self, sheet_id: str) -> Path:
        _check_id(sheet_id)
        return self.sheets / sheet_id

    def _read_sheet(self, sheet_id: str) -> Sheet:
        path = self._sheet_dir(sheet_id) / "sheet.json"
        try:
            sheet = json.loads(read_regular(path).decode("utf-8"))
        except FileNotFoundError as exc:
            raise NotFoundError("not found") from exc
        except (OSError, ValueError) as exc:
            # Not 404: the spec makes a client drop its unsaved copy on 404, and a damaged
            # sheet may be repaired later.
            log.error("unreadable %s: %s", path, exc)  # noqa: TRY400
            raise CorruptError("sheet.json is damaged") from exc
        if not _valid_sheet(sheet):
            log.error("damaged %s: missing or wrong-typed fields", path)
            raise CorruptError("sheet.json is damaged")
        sheet["id"] = sheet_id  # the folder name is the truth, never the file's own claim
        return sheet

    def _write_sheet(self, sheet: Sheet) -> None:
        _atomic_write(self.sheets / sheet["id"] / "sheet.json", _dump(sheet))

    def _full(self, sheet: Sheet) -> SheetView:
        folder = self._folder_of(sheet, self._known_folders())
        recorders = self._load_recorders(sheet)
        cameras = self._cameras(sheet)
        panels = [(r["page"], r["x"], r["y"], *RECORDER_FOOTPRINT) for r in recorders]
        panels += [(c["page"], c["x"], c["y"], *CAMERA_FOOTPRINT) for c in cameras]
        return {
            **sheet,
            "folder": folder,
            "public": sheet.get("public") is True,
            "marks": _clear_panels(self._load_marks(sheet), panels),
            "audio": self._load_audio(sheet),
            "recorders": [self._recorder_view(sheet["id"], r) for r in recorders],
            "cameras": cameras,
            "hints": self._load_hints(sheet),
            "sounds": _playable(self._load_sounds(sheet)),
            "position": self._load_position(sheet),
        }

    def _load_position(self, sheet: Sheet) -> Json | None:
        """position.json as { page, y }; none when missing, malformed or its page is gone."""
        path = self.sheets / sheet["id"] / "position.json"
        try:
            data = parse_json(read_regular(path))
        except FileNotFoundError:
            return None
        except (OSError, InvalidError) as exc:
            self._warn_malformed(path, str(exc))
            return None
        page = data.get("page") if isinstance(data, dict) else None
        y = data.get("y") if isinstance(data, dict) else None
        if not _hex_id(page) or not _fraction(y):
            self._warn_malformed(path, "bad page or y")
            return None
        if all(p["id"] != page for p in sheet["pages"]):
            return None
        return {"page": page, "y": y}

    def set_position(self, sheet_id: str, page: object, y: object) -> None:
        """Save where the writer is in a sheet; leaves the sheet's `updated` alone."""
        if not _hex_id(page) or not _fraction(y):
            raise InvalidError("page must be a page id and y a number from 0 to 1")
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            self._find_page(sheet, page)
            body = {"page": page, "y": y, "updated": _now()}
            _atomic_write(self.sheets / sheet_id / "position.json", _dump(body))

    @staticmethod
    def _audio_name(folder: Path, item_id: str, kind: str = "audio") -> str | None:
        """The item's file name (audio-<itemId>.mp3 or .m4a, or sound-) if it is on disk."""
        for ext in AUDIO_EXTS:
            name = f"{kind}-{item_id}.{ext}"
            if regular(folder / name):
                return name
        return None

    def _load_audio(self, sheet: Sheet) -> list[AudioItem]:
        """The sheet's audio.json; an item without its file on disk is dropped (agent ADR 0027)."""
        folder = self.sheets / sheet["id"]

        def with_file(raw: object, pages: set[str]) -> AudioItem | None:
            spot = _valid_audio_item(raw, pages)
            name = self._audio_name(folder, spot["id"]) if spot else None
            return None if spot is None or name is None else {**spot, "file": name}

        return self._load_placed(sheet, "audio.json", with_file)

    def _load_recorders(self, sheet: Sheet) -> list[RecorderSpot]:
        """The sheet's recorders.json; lang is `de` or `en`, default `de` (spec #113). A
        dropped recorder's recording and transcript stay on disk."""

        def with_lang(raw: object, pages: set[str]) -> RecorderSpot | None:
            spot = _valid_audio_item(raw, pages)
            lang = raw.get("lang", RECORDER_DEFAULT_LANG) if isinstance(raw, dict) else None
            if spot is None or lang not in ("de", "en"):
                return None
            return {**spot, "lang": "en" if lang == "en" else "de"}  # narrows to the Literal

        return self._load_placed(sheet, "recorders.json", with_lang)

    def _cameras(self, sheet: Sheet) -> list[Camera]:
        """The sheet's placed cameras, each with its listed photos in upload order."""
        photos = self._photos(sheet["id"])
        return [
            {**spot, "photos": [p for cam, p in photos if cam == spot["id"]]}
            for spot in self._load_camera_spots(sheet)
        ]

    def _load_camera_spots(self, sheet: Sheet) -> list[AudioSpot]:
        """The sheet's cameras.json placements, without photos."""
        return self._load_placed(sheet, "cameras.json", _valid_audio_item)

    def _load_hints(self, sheet: Sheet) -> list[Hint]:
        """The sheet's hints.json (spec #200)."""
        return self._load_placed(sheet, "hints.json", _valid_hint, HINTS_MAX_PER_PAGE)

    def _load_sounds(self, sheet: Sheet) -> list[Sound]:
        """Every valid item of the sheet's sounds.json, with its clip or still without one; only
        the replies leave out what cannot play (spec #207, review B2)."""
        folder = self.sheets / sheet["id"]

        def with_clip(raw: object, pages: set[str]) -> Sound | None:
            sound = _valid_sound(raw, pages)
            name = self._audio_name(folder, sound["id"], "sound") if sound else None
            if sound is None or (name is None and "say" not in sound):
                return None
            return sound if name is None else {**sound, "file": name}

        return self._load_placed(sheet, "sounds.json", with_clip, SOUNDS_MAX_PER_PAGE)

    def sounds(self, sheet_id: str) -> list[Sound]:
        """Every valid sound of the sheet, those still without a clip too."""
        with self._lock:
            return self._load_sounds(self._read_sheet(sheet_id))

    def unspoken(self, sheet_id: str) -> list[Sound]:
        """The sheet's sounds that have words but no clip yet, for the voice (spec #207)."""
        with self._lock:
            return self._unspoken(sheet_id)

    def _unspoken(self, sheet_id: str) -> list[Sound]:
        """unspoken with the lock held; a link or FIFO under a clip's name is left alone."""
        folder = self._sheet_dir(sheet_id)
        return [
            s
            for s in self._load_sounds(self._read_sheet(sheet_id))
            if not any(os.path.lexists(folder / f"sound-{s['id']}.{ext}") for ext in AUDIO_EXTS)
        ]

    def save_clip(self, sheet_id: str, sound: Sound, clip: bytes) -> bool:
        """Keep a clip the voice made, and say whether it was kept: only while its sound is still
        there with the same page, words and language, and has no clip (spec #207, review B3)."""

        def asked(s: Sound) -> tuple[str, str, str, str]:
            return s["id"], s["page"], s["say"], s["lang"]

        # Not `filling`: an upload holds it while it reads the client's body, and the one worker
        # that calls this serves every member. Clips kept beside one may take the space over its
        # cap, by at most that upload's size.
        with self._lock:
            if asked(sound) not in map(asked, self._unspoken(sheet_id)):
                return False
            self._room(size=len(clip))
            _atomic_write(self._sheet_dir(sheet_id) / f"sound-{sound['id']}.mp3", clip)
            return True

    def _camera(self, sheet_id: str, camera_id: str) -> Camera:
        """A camera still placed in the sheet's cameras.json, with its photos; the lock is held."""
        sheet = self._read_sheet(sheet_id)
        found = next((c for c in self._cameras(sheet) if c["id"] == camera_id), None)
        if found is None:
            raise NotFoundError("not found")
        return found

    def _photo_records(self, sheet_id: str) -> list[Json]:
        """photos.json's items as written (only the server writes it); malformed means none."""
        path = self.sheets / sheet_id / "photos.json"
        try:
            data = parse_json(read_regular(path))
        except FileNotFoundError:
            return []
        except (OSError, InvalidError) as exc:
            self._warn_malformed(path, str(exc))
            return []
        items = data.get("items") if isinstance(data, dict) else None
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    def _split_records(
        self, sheet_id: str, going: Callable[[Json], bool]
    ) -> tuple[list[Json], list[Json]]:
        """photos.json's records that go to the trash, and the ones that stay."""
        records = self._photo_records(sheet_id)
        return [r for r in records if going(r)], [r for r in records if not going(r)]

    def _photos(self, sheet_id: str) -> list[tuple[str, Photo]]:
        """(camera id, photo) for each record whose JPEG is on disk as a regular file: a record
        without its file, or a file without a record, is not listed (spec #164, review S1)."""
        folder = self.sheets / sheet_id
        found: list[tuple[str, Photo]] = []
        for r in self._photo_records(sheet_id):
            cam, pid, uploaded, w, h = (r.get(k) for k in ("camera", "id", "uploaded", "w", "h"))
            if not (_hex_id(cam) and _hex_id(pid) and isinstance(uploaded, str)):
                continue
            if not (type(w) is int and type(h) is int and w > 0 and h > 0):
                continue
            name = photo_name(str(cam), str(pid))
            if regular(folder / name):
                found.append(
                    (str(cam), {"id": str(pid), "file": name, "uploaded": uploaded, "w": w, "h": h})
                )
        return found

    def _recorder_view(self, sheet_id: str, spot: RecorderSpot) -> Recorder:
        """A recorder with its recording's state; a recording without a readable transcript
        reads as failed (spec #113)."""
        folder = self.sheets / sheet_id
        view = cast("Recorder", {**spot, "state": "none"})
        name = _recording_name(folder, spot["id"])
        if name is None:
            return view
        record = _read_transcript(folder / f"transcript-{spot['id']}.json")
        if record is None:
            view["state"] = "failed"
            view["recording"] = {"file": name, "error": DAMAGED_TRANSCRIPT}
        else:
            view["state"], rest = record
            view["recording"] = cast("Recording", {"file": name, **rest})
        return view

    def _recorder(self, sheet_id: str, recorder_id: str) -> RecorderSpot:
        """A recorder still placed in the sheet's recorders.json; the lock is held."""
        sheet = self._read_sheet(sheet_id)
        found = next((r for r in self._load_recorders(sheet) if r["id"] == recorder_id), None)
        if found is None:
            raise NotFoundError("not found")
        return found

    def save_recording(
        self,
        sheet_id: str,
        recorder_id: str,
        *,
        lang: str,
        ext: str,
        body: io.BufferedIOBase,
        length: int,
    ) -> Json:
        """Take an uploaded recording of `length` bytes from `body`: streamed to a dotfile in
        the sheet folder, checked by its first bytes against `ext` (UnsupportedError), then
        renamed into place with a transcribing transcript, which it returns. A recording it
        replaces moves to the trash with its transcript. A member's space cap is checked first
        (agent ADR 0039)."""
        _check_id(recorder_id)
        folder = self._sheet_dir(sheet_id)
        with self.filling:  # one growing write into this space at a time, its room checked
            with self._lock:
                self._recorder(sheet_id, recorder_id)
                self._room(size=length)
            tmp = folder / f".tmp-{secrets.token_hex(6)}"
            try:
                head = _receive(body, length, tmp, "the recording was cut short")
                if sniff_recording(head) != ext:
                    raise UnsupportedError("the body is not audio/mp4, audio/webm or audio/ogg")
                with self._lock:
                    self._recorder(sheet_id, recorder_id)  # the page may have gone meanwhile
                    self._trash_recording(sheet_id, recorder_id)
                    tmp.replace(folder / f"recording-{recorder_id}.{ext}")
                    record = {"lang": lang, "state": "transcribing", "recorded": _now()}
                    _atomic_write(folder / f"transcript-{recorder_id}.json", _dump(record))
            finally:
                tmp.unlink(missing_ok=True)  # an upload refused part way leaves nothing behind
        return record

    def save_photo(
        self, sheet_id: str, camera_id: str, *, kind: str, body: io.BufferedIOBase, length: int
    ) -> Photo:
        """Take an uploaded picture of `length` bytes (agent ADR 0058): streamed to a dotfile,
        checked by its first bytes against `kind` (UnsupportedError), decoded by Pillow
        (InvalidError when it cannot be or is over MAX_PIXELS), turned upright, scaled to at most
        PHOTO_SIDE and written as a fresh JPEG without metadata, then listed in photos.json.
        A full camera (ConflictError) is refused before the body and again under the lock at the
        rename."""
        _check_id(camera_id)
        folder = self._sheet_dir(sheet_id)
        with self.filling:  # one upload and one decode into this space at a time (review S4)
            with self._lock:
                _room_on(self._camera(sheet_id, camera_id))
                self._room(size=length)
            tmp = folder / f".tmp-{secrets.token_hex(6)}"
            jpg = folder / f".tmp-{secrets.token_hex(6)}"
            try:
                head = _receive(body, length, tmp, "the photo was cut short")
                if sniff_photo(head) != kind:
                    raise UnsupportedError("the body is not image/jpeg, image/png or image/webp")
                w, h = _photo_jpeg(tmp, jpg)
                with self._lock:
                    _room_on(self._camera(sheet_id, camera_id))  # it may have gone meanwhile
                    pid = _new_id()
                    photo: Photo = {
                        "id": pid,
                        "file": photo_name(camera_id, pid),
                        "uploaded": _now(),
                        "w": w,
                        "h": h,
                    }
                    jpg.replace(folder / photo["file"])
                    record = {
                        "camera": camera_id,
                        **{k: photo[k] for k in ("id", "uploaded", "w", "h")},
                    }
                    items = [*self._photo_records(sheet_id), record]
                    _atomic_write(folder / "photos.json", _dump({"items": items}))
            finally:
                tmp.unlink(missing_ok=True)  # an upload refused part way leaves nothing behind
                jpg.unlink(missing_ok=True)
        return photo

    def camera_photos(self, sheet_id: str, camera_id: str) -> list[Photo]:
        """A placed camera's photos as they are now, in upload order."""
        with self._lock:
            return self._camera(sheet_id, camera_id)["photos"]

    def delete_photo(self, sheet_id: str, camera_id: str, photo_id: str) -> None:
        """Move a listed photo of a placed camera to its own trash folder, with its record as
        photo.json (spec #164, review S7)."""
        with self._lock:
            photos = self._camera(sheet_id, camera_id)["photos"]
            photo = next((p for p in photos if p["id"] == photo_id), None)
            if photo is None:
                raise NotFoundError("not found")
            gone, kept = self._split_records(
                sheet_id, lambda r: r.get("camera") == camera_id and r.get("id") == photo_id
            )
            folder = self.sheets / sheet_id
            dest = self.trash / f"{_trash_stamp()}-{sheet_id}-photo-{photo_id}"
            dest.mkdir()
            _atomic_write(dest / "photo.json", _dump(gone[0]))
            (folder / photo["file"]).replace(dest / photo["file"])
            _atomic_write(folder / "photos.json", _dump({"items": kept}))

    def pending_transcript(
        self, sheet_id: str, recorder_id: str, recorded: str
    ) -> tuple[Path, str] | None:
        """A placed recorder's recording and its language while its transcript is still
        transcribing with that upload stamp (a transcription job's generation, agent ADR 0042)."""
        with self._lock:
            return self._pending(sheet_id, recorder_id, recorded)

    def _pending(self, sheet_id: str, recorder_id: str, recorded: str) -> tuple[Path, str] | None:
        try:
            self._recorder(sheet_id, recorder_id)
        except StoreError:  # the sheet, page, recorder or the whole space has gone
            return None
        folder = self.sheets / sheet_id
        name = _recording_name(folder, recorder_id)
        found = _read_transcript(folder / f"transcript-{recorder_id}.json")
        if name is None or found is None:
            return None
        state, rest = found
        if state != "transcribing" or rest["recorded"] != recorded:
            return None
        return folder / name, str(rest["lang"])

    def finish_transcript(
        self, sheet_id: str, recorder_id: str, recorded: str, fields: Json
    ) -> Json | None:
        """Write a transcript's new state over a transcribing one of the same upload stamp, and
        return the new record; None, writing nothing, when the job is no longer current."""
        with self._lock:
            found = self._pending(sheet_id, recorder_id, recorded)
            if found is None:
                return None
            record = {"lang": found[1], "recorded": recorded, **fields}
            _atomic_write(self.sheets / sheet_id / f"transcript-{recorder_id}.json", _dump(record))
            return record

    def transcribing(self) -> list[tuple[str, str, str, bool]]:
        """Every placed recorder whose transcript is still transcribing: (sheet id, recorder id,
        upload stamp, whether it was already retried after a restart)."""
        found = []
        with self._lock:
            for folder in sorted(self.sheets.glob("*/transcript-*.json")):
                sheet_id, recorder_id = folder.parent.name, folder.stem.removeprefix("transcript-")
                try:
                    record = parse_json(read_regular(folder))
                except (OSError, StoreError):
                    continue
                if not isinstance(record, dict) or not isinstance(record.get("recorded"), str):
                    continue
                if self._pending(sheet_id, recorder_id, record["recorded"]):
                    retried = record.get("retry") is True
                    found.append((sheet_id, recorder_id, record["recorded"], retried))
        return found

    def _trash_recording(self, sheet_id: str, recorder_id: str) -> None:
        """Move a recorder's recording and transcript to the trash; the lock is held."""
        folder = self.sheets / sheet_id
        found = [n for n in _recording_files(recorder_id) if os.path.lexists(folder / n)]
        if not found:
            return
        dest = self.trash / f"{_trash_stamp()}-{sheet_id}-{recorder_id}-recording"
        dest.mkdir()
        for name in found:  # a link moves as itself, never followed
            (folder / name).replace(dest / name)

    def _load_placed[T: Placed](
        self,
        sheet: Sheet,
        name: str,
        check: Callable[[object, set[str]], T | None],
        cap: int = PLACED_MAX_PER_PAGE,
    ) -> list[T]:
        """Items placed on pages (audio.json, recorders.json and the like), each kept
        as `check` returns it for the raw item and the sheet's page ids, or dropped alone on None
        or a duplicate id (the first item with an id wins, valid or not); at most `cap` per page,
        file order kept. A malformed file means no items (logged)."""
        path = self.sheets / sheet["id"] / name
        try:
            data = parse_json(read_regular(path))
        except FileNotFoundError:
            return []
        except (OSError, InvalidError) as exc:
            self._warn_malformed(path, str(exc))
            return []
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            self._warn_malformed(path, "no items list")
            return []
        known = {page["id"] for page in sheet["pages"]}
        kept: list[T] = []
        seen: set[str] = set()
        per_page: dict[str, int] = {}
        for raw in items:
            raw_id = raw.get("id") if isinstance(raw, dict) else None
            if isinstance(raw_id, str) and ID_RE.fullmatch(raw_id):
                if raw_id in seen:
                    continue
                seen.add(raw_id)
            item = check(raw, known)
            if item is None or per_page.get(item["page"], 0) >= cap:
                continue
            per_page[item["page"]] = per_page.get(item["page"], 0) + 1
            kept.append(item)
        return kept

    def _known_folders(self) -> set[str]:
        """Folder ids that exist. A damaged folders.json (logged) must not fail a sheet request."""
        try:
            return {f["id"] for f in self._read_folders()}
        except CorruptError:
            return set()

    @staticmethod
    def _folder_of(sheet: Sheet, known: set[str]) -> str | None:
        """The sheet's folder id, or None when it has none or the folder no longer exists."""
        folder = sheet.get("folder")
        return folder if isinstance(folder, str) and folder in known else None

    # -- folders.json -------------------------------------------------------

    def _read_folders(self) -> list[Folder]:
        path = self.data / "folders.json"
        try:
            data = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            log.error("unreadable %s: %s", path, exc)  # noqa: TRY400
            raise CorruptError("folders.json is damaged") from exc
        rows = data.get("folders") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not all(_valid_folder(row) for row in rows):
            log.error("damaged %s: missing or wrong-typed fields", path)
            raise CorruptError("folders.json is damaged")
        folders: list[Folder] = rows
        return folders

    def _write_folders(self, folders: list[Folder]) -> None:
        _atomic_write(self.data / "folders.json", _dump({"folders": folders}))

    def _find_page(self, sheet: Sheet, page_id: str) -> tuple[int, Page]:
        _check_id(page_id)
        for index, page in enumerate(sheet["pages"]):
            if page["id"] == page_id:
                return index, page
        raise NotFoundError("not found")

    def _load_marks(self, sheet: Sheet) -> dict[str, list[Json]]:
        """Claude's marks.json, validated item by item; any damage means fewer or no marks."""
        path = self.sheets / sheet["id"] / "marks.json"
        try:
            data = parse_json(read_regular(path))
        except FileNotFoundError:
            return {}
        except (OSError, InvalidError) as exc:
            self._warn_malformed(path, str(exc))
            return {}
        pages = data.get("pages") if isinstance(data, dict) else None
        if not isinstance(pages, dict):
            self._warn_malformed(path, "no pages object")
            return {}
        known = {page["id"] for page in sheet["pages"]}
        marks: dict[str, list[Json]] = {}
        for page_id, items in pages.items():
            if page_id in known and isinstance(items, list):
                kept = [mark for item in items if (mark := _valid_mark(item)) is not None]
                if kept:
                    marks[page_id] = kept
        return marks

    def _warn_malformed(self, path: Path, why: str) -> None:
        """Log a malformed marks or audio file once per version; the live push rereads it."""
        try:
            mtime = os.lstat(path).st_mtime_ns
        except OSError:
            mtime = -1
        if self._bad_marks.get(path) != mtime:
            self._bad_marks[path] = mtime
            log.warning("ignoring malformed marks %s: %s", path, why)

    # -- sheets -------------------------------------------------------------

    def create_sheet(self, name: object = None, notebook: object = None) -> SheetView:
        """A new top-level sheet in `notebook` (None: the open one)."""
        clean = _clean_name(name) if name is not None else datetime.now(UTC).date().isoformat()
        with self.filling, self._lock:  # never beside a copy that has checked the same room
            landing = self._landing(notebook)
            self._room()
            sheet_id = _new_id()
            now = _now()
            sheet: Sheet = {
                "id": sheet_id,
                "name": clean,
                "created": now,
                "updated": now,
                "pages": [{"id": _new_id(), "background": None}],
            }
            if landing is not None:
                sheet["notebook"] = landing
            (self.sheets / sheet_id).mkdir()
            _fsync_dir(self.sheets)
            self._write_sheet(sheet)
            return self._full(sheet)

    # -- caps on a member's space (agent ADR 0039) ---------------------------

    def used(self, *, fresh: bool = False) -> int:
        """Bytes in this space: sheets, trash and inbox, everything under its folder."""
        # shortcut: walks the whole space, trusted for SPACE_RECOUNT s; fine for spaces of a few
        # thousand files, keep a running count if spaces grow far past that.
        now = time.monotonic()
        if fresh or self._size is None or now - self._size[0] > SPACE_RECOUNT:
            self._size = (now, _folder_bytes(self.data))
        return self._size[1]

    def check_room(self, *, size: int = 0) -> None:
        """Refuse (QuotaError) a write of so many bytes past the size cap."""
        with self._lock:
            self._room(size=size)

    def _room(self, *, size: int = 0, fresh: bool = True) -> None:
        """check_room with the lock held; a space without limits takes anything. An ink op, the
        one frequent write, takes a size up to SPACE_RECOUNT s old (fresh False)."""
        limits = self.limits
        if limits is None:
            return
        cap = limits.space_mb * MB
        used = self.used(fresh=fresh)
        if not fresh and used + size > cap * NEAR_FULL:  # near the cap: measure again
            used = self.used(fresh=True)
        if used + max(size, 1) > cap:
            raise QuotaError(
                f"Your space is full: it can hold {limits.space_mb} MB, the trash included."
                " Ask the admin to make room."
            )
        if self._size is not None:  # counted until the next measure
            self._size = (self._size[0], self._size[1] + size)

    # -- debug log ----------------------------------------------------------

    def save_debug_log(self, body: object) -> dict[str, str]:
        """Write the page's input log to <debug>/<UTC stamp>.json; keep the newest 50. The
        browser string (ua) is optional: the server leaves it out of a member's save."""
        if not isinstance(body, dict):
            raise InvalidError("body must be a JSON object")
        if (
            not isinstance(body.get("log"), list)
            or not isinstance(body.get("ua", ""), str)
            or not isinstance(body.get("viewport"), dict)
        ):
            raise InvalidError("log, ua and viewport are required")
        flags = body.get("flags", [])
        if not isinstance(body.get("started", ""), str) or not _valid_flags(flags):
            raise InvalidError("started must be a string and flags a list of at most 50 flags")
        keep = DEBUG_FLAGS_KEEP if flags else DEBUG_KEEP
        folder = self.debug / "flags" if flags else self.debug
        with self._lock:
            folder.mkdir(parents=True, exist_ok=True)
            name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".json"
            _atomic_write(folder / name, _dump(body))
            for old in sorted(folder.glob("*.json"))[:-keep]:
                old.unlink(missing_ok=True)
            return {"file": name}

    # -- folders ------------------------------------------------------------

    def list_folders(self, notebook: object = None) -> list[Folder]:
        """The folders of a notebook (None: the open one) at any depth; every folder when
        notebooks.json is damaged."""
        with self._lock:
            folders = self._read_folders()
            lists = self._lists()
            target = self._target(lists, notebook)
        parents = effective_parents(folders)
        return [
            _reply_record(f, parents[f["id"]])
            for f in folders
            if target is None or lists.of.get(f["id"]) == target
        ]

    def create_folder(
        self,
        name: object,
        *,
        parent: object = None,
        notebook: object = None,
        numbered: bool = False,
    ) -> Folder:
        """A new folder in `parent`, or at the top of `notebook` (None: the open one; ignored
        with a parent). A name a sibling uses is refused (ConflictError), or with `numbered`
        made free as "Name (2)", "(3)", the first free number, the name cut so it fits NAME_MAX."""
        clean = _clean_name(name)
        if parent is not None and not _hex_id(parent):
            raise InvalidError("parent must be a folder id or null")
        with self._lock:
            self._room()
            folders = self._read_folders()
            above = None
            parents = effective_parents(folders)
            if parent is not None:
                above = self._find_folder(folders, str(parent))["id"]
                if _level(parents, above) >= MAX_DEPTH:
                    raise InvalidError(f"folders nest at most {MAX_DEPTH} levels deep")
            landing = None if above is not None else self._landing(notebook)
            if above is None:
                siblings = self._top_siblings(folders, parents, landing)
            else:
                siblings = [f for f in folders if parents[f["id"]] == above]
            if numbered:
                clean = _free_name(siblings, clean)
            _refuse_clash(siblings, clean)
            folder: Folder = {"id": _new_id(), "name": clean, "created": _now()}
            if above is not None:
                folder["parent"] = above
            elif landing is not None:
                folder["notebook"] = landing
            self._write_folders([*folders, folder])
            return folder

    def _top_siblings(
        self, folders: list[Folder], parents: dict[str, str | None], notebook: object
    ) -> list[Folder]:
        """The top-level folders of `notebook` as the read rule places them (a stored value
        that names no listed notebook reads as the default, `notebook` too), whose names a new
        or renamed top-level folder there must not take; every top-level folder with
        notebooks.json damaged. The lock is held."""
        tops = [f for f in folders if parents[f["id"]] is None]
        try:
            notebooks, _ = self._read_notebooks()
        except CorruptError:
            return tops
        listed, default = {n["id"] for n in notebooks}, _oldest(notebooks)
        mine = _listed_or(notebook, listed, default)
        return [f for f in tops if _listed_or(f.get("notebook"), listed, default) == mine]

    def _find_folder(self, folders: list[Folder], folder_id: str) -> Folder:
        _check_id(folder_id)
        for folder in folders:
            if folder["id"] == folder_id:
                return folder
        raise NotFoundError("not found")

    def rename_folder(self, folder_id: str, name: object) -> Folder:
        clean = _clean_name(name)
        with self._lock:
            folders = self._read_folders()
            folder = self._find_folder(folders, folder_id)
            parents = effective_parents(folders)
            if parents[folder_id] is None:
                siblings = self._top_siblings(folders, parents, folder.get("notebook"))
            else:
                siblings = _siblings(folders, parents[folder_id])
            _refuse_clash(siblings, clean, keep=folder_id)
            folder["name"] = clean
            self._write_folders(folders)
            return _reply_record(folder, parents[folder_id])

    def move_folder(self, folder_id: str, parent: object, notebook: object = None) -> Folder:
        """Put a folder in another one, or at the top of `notebook` when `parent` is None (None:
        its current notebook; see _move_notebook), its contents and order with it. The parent
        and notebook it already has change nothing."""
        if parent is not None and not _hex_id(parent):
            raise InvalidError("parent must be a folder id or null")
        with self._lock:
            self._read_folders()  # a damaged folders.json fails the move
            lists = self._lists()
            folders, parents = lists.folders, lists.parents
            folder = self._find_folder(folders, folder_id)
            above = None if parent is None else self._find_folder(folders, str(parent))["id"]
            landing = self._move_notebook(lists, folder_id, above, notebook)
            if above == parents[folder_id] and landing in (None, lists.of[folder_id]):
                return _reply_record(folder, above)
            height = 1  # levels in the moved subtree
            for ident in parents:
                chain = [ident]
                while (up := parents[chain[-1]]) is not None:
                    chain.append(up)
                if folder_id in chain:
                    if ident == above:
                        raise InvalidError("a folder cannot move into itself or below it")
                    height = max(height, chain.index(folder_id) + 1)
            if _level(parents, above) + height > MAX_DEPTH:
                raise InvalidError(f"folders nest at most {MAX_DEPTH} levels deep")
            if above is None:  # the top level of the notebook it lands in (agent ADR 0069)
                there = lists.of[folder_id] if landing is None else landing
                siblings = [f for f in folders if f["id"] in lists.tops[there]]
            else:
                siblings = [f for f in folders if parents[f["id"]] == above]
            _refuse_clash(siblings, folder["name"], keep=folder_id)
            if above is None:
                folder.pop("parent", None)
                if landing is not None:
                    folder["notebook"] = landing
            else:
                folder["parent"] = above
            self._write_folders(folders)
            self._forget_place(folder_id)
            return _reply_record(folder, above)

    def folder_contents(self, folder_id: str) -> Json:
        """The folder's record with `folders` and `sheets`: how many sit below it at any depth."""
        with self._lock:
            folders = self._read_folders()
            folder = self._find_folder(folders, folder_id)
            parents = effective_parents(folders)
            below = _subtree(folders, parents, folder_id)
            lists = self._lists()
            return {
                **_reply_record(folder, parents[folder_id]),
                "folders": len(below) - 1,
                "sheets": len(self._sheets_in(below)),
                "notebook": lists.of[folder_id] if lists.registry else None,
            }

    def _sheets_in(self, folders: list[Folder]) -> list[tuple[str, str]]:
        """(sheet id, folder id) of each readable sheet filed in one of these folders."""
        ids = {f["id"] for f in folders}
        found = []
        for entry in self.sheets.iterdir():
            if not ID_RE.fullmatch(entry.name):
                continue
            try:
                folder = self._folder_of(self._read_sheet(entry.name), ids)
            except StoreError:
                continue
            if folder is not None:
                found.append((entry.name, folder))
        return found

    def delete_folder(self, folder_id: str) -> None:
        """Move the folder, the folders below it and their sheets to the trash (agent ADR 0054).
        Sheets go first, deepest folder first, then the records' file, then folders.json: a
        delete stopped part way leaves the folders, and repeating it finishes."""
        with self._lock:
            folders = self._read_folders()
            self._find_folder(folders, folder_id)
            below = _subtree(folders, effective_parents(folders), folder_id)
            rank = {folder["id"]: i for i, folder in enumerate(below)}  # parents before children
            sheets = sorted(self._sheets_in(below), key=lambda s: -rank[s[1]])
            stamp = _trash_stamp()
            for sheet_id, _ in sheets:
                self._trash_sheet(sheet_id, stamp)
            tree = {"folders": below, "sheets": [sheet_id for sheet_id, _ in sheets]}
            _atomic_write(self.trash / f"{stamp}-{folder_id}.tree.json", _dump(tree))
            self._write_folders([f for f in folders if f["id"] not in rank])

    def set_sheet_folder(self, sheet_id: str, folder: object, notebook: object = None) -> SheetView:
        """Put a sheet in a folder, or at the top of `notebook` when `folder` is None (None: its
        current notebook); see _move_notebook."""
        if folder is not None and not _hex_id(folder):
            raise InvalidError("folder must be a folder id or null")
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            if folder is not None:
                self._find_folder(self._read_folders(), folder)
            lists = self._lists()
            landing = self._move_notebook(lists, sheet_id, folder, notebook)
            moved = self._folder_of(sheet, set(lists.parents)) != folder or landing not in (
                None,
                lists.of[sheet_id],
            )
            if not moved:  # a stored value that does not count is kept (agent ADR 0065)
                return self._full(sheet)
            sheet["folder"] = folder
            if folder is None and landing is not None:
                sheet["notebook"] = landing
            self._write_sheet(sheet)
            self._forget_place(sheet_id)
            return self._full(sheet)

    # -- public sheets and folders (agent ADR 0034) ---------------------------

    def set_public(self, sheet_id: str, public: object) -> SheetView:
        """Switch a sheet's own public flag; sharing is not an edit, so `updated` stays."""
        flag = _public_flag(public)
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            sheet["public"] = flag
            self._write_sheet(sheet)
            return self._full(sheet)

    def set_folder_public(self, folder_id: str, public: object) -> Folder:
        flag = _public_flag(public)
        with self._lock:
            folders = self._read_folders()
            folder = self._find_folder(folders, folder_id)
            folder["public"] = flag
            self._write_folders(folders)
            return _reply_record(folder, effective_parents(folders)[folder_id])

    def _each_sheet(self) -> Iterator[Sheet]:
        """Every readable sheet in id order; damaged ones are skipped (and logged on read)."""
        for entry in sorted(self.sheets.iterdir(), key=lambda e: e.name):
            if ID_RE.fullmatch(entry.name):
                with contextlib.suppress(StoreError):
                    yield self._read_sheet(entry.name)

    def _public_scope(self) -> tuple[list[Folder], dict[str, str | None], set[str]]:
        """The folders, their effective parents, and the ids of the folders that are public:
        flagged themselves or below a flagged one (agent ADR 0056)."""
        try:
            folders = self._read_folders()
        except CorruptError:
            return [], {}, set()
        parents = effective_parents(folders)
        flagged = {f["id"] for f in folders if f.get("public") is True}
        public: set[str] = set()
        for folder in folders:
            node: str | None = folder["id"]
            while node is not None and node not in flagged:  # effective parents never loop
                node = parents[node]
            if node is not None:
                public.add(folder["id"])
        return folders, parents, public

    def _public_sheet(self, sheet_id: str) -> Sheet:
        """A sheet that is public now: flagged itself or in a public folder; else not found. It
        comes without its photo pages, the writer's own (agent ADR 0061), so nothing placed on
        them is listed either; a sheet with nothing else is not found."""
        sheet = _without_photo_pages(self._read_sheet(sheet_id))
        _, _, public = self._public_scope()
        if sheet.get("public") is not True and self._folder_of(sheet, public) is None:
            raise NotFoundError("not found")
        if not sheet["pages"]:
            raise NotFoundError("not found")
        return sheet

    def public_list(self) -> Json:
        """The Public section: the top public folders (no public folder above them), each with
        its subfolders, sheets and saved order, and public sheets outside public folders. A
        folder that is not public is never named, not even as a parent."""
        with self._lock:
            folders, parents, public = self._public_scope()
            _, order = self._clean_order(self._lists())
            inside: dict[str, list[Json]] = {f: [] for f in public}
            alone: list[Json] = []
            for sheet in map(_without_photo_pages, self._each_sheet()):
                if not sheet["pages"]:
                    continue
                row = {
                    "id": sheet["id"],
                    "name": sheet["name"],
                    "created": sheet["created"],
                    "updated": sheet["updated"],
                    "pageCount": len(sheet["pages"]),
                }
                folder = self._folder_of(sheet, public)
                if folder is not None:
                    inside[folder].append(row)
                elif sheet.get("public") is True:
                    alone.append(row)

        def newest(rows: list[Json]) -> list[Json]:
            return sorted(rows, key=lambda r: str(r["updated"]), reverse=True)

        shared = sorted(
            (f for f in folders if f["id"] in public), key=lambda f: f["created"], reverse=True
        )

        def node(folder: Folder) -> Json:
            return {
                "id": folder["id"],
                "name": folder["name"],
                "created": folder["created"],
                "order": order.get(folder["id"], []),
                "folders": [node(f) for f in shared if parents[f["id"]] == folder["id"]],
                "sheets": newest(inside[folder["id"]]),
            }

        return {
            "folders": [node(f) for f in shared if parents[f["id"]] not in public],
            "sheets": newest(alone),
        }

    def public_view(self, sheet_id: str) -> Json:
        """A public sheet as a member sees it: pages, backgrounds, audio, hints and sounds,
        nothing written."""
        with self._lock:
            sheet = self._public_sheet(sheet_id)
            return {
                "id": sheet["id"],
                "name": sheet["name"],
                "created": sheet["created"],
                "updated": sheet["updated"],
                "pages": [{"id": p["id"], "background": p["background"]} for p in sheet["pages"]],
                "folder": None,
                "public": True,
                "readOnly": True,
                "marks": {},
                "audio": self._load_audio(sheet),
                "recorders": self._load_recorders(sheet),  # placements only, never a recording
                "cameras": self._load_camera_spots(sheet),  # placements only, never a photo
                "hints": self._load_hints(sheet),
                "sounds": _playable(self._load_sounds(sheet)),
                "position": None,
            }

    def copy_public(
        self, sheet_id: str, target: "Store", folder: str | None = None, notebook: object = None
    ) -> SheetView:
        """Copy a public sheet into another space as a snapshot: new sheet and page ids,
        backgrounds, audio items and files, sounds with the clips there are, recorders.json,
        cameras.json, hints.json and instructions.md with page ids mapped, and the sheet's Ask
        AI guide as guide.md; nothing written on it (ink, marks, requests, session, position,
        recordings, transcripts, photos) and no source file. Only the reading of sheet.json, the
        placement files, instructions.md and the guide holds this store's lock: the files are
        copied after it, so a copy never stalls the admin's saves; a file gone meanwhile (the
        page was replaced or deleted) fails the copy with OSError. Without a folder the copy
        lands at the top of `notebook` in the target (None: its open notebook)."""
        landing = target.landing(notebook) if folder is None else None
        with self._lock:
            sheet = self._public_sheet(sheet_id)
            origin = self.sheets / sheet_id
            ids = {p["id"]: _new_id() for p in sheet["pages"]}
            items = self._load_audio(sheet)
            sounds = self._load_sounds(sheet)
            # placements only: recordings, transcripts and photos are the writer's own
            placed: dict[str, Sequence[Placed]] = {
                "recorders.json": self._load_recorders(sheet),
                "cameras.json": self._load_camera_spots(sheet),
                "hints.json": self._load_hints(sheet),
                "sounds.json": sounds,
            }
            answers = origin / "instructions.md"
            try:
                text: str | None = read_regular(answers).decode("utf-8")
            except (FileNotFoundError, NotRegularError):  # a link or FIFO is never carried over
                text = None
            guide = self._sheet_guide(sheet_id).encode("utf-8")  # a snapshot (ticket #188)
        clips = [item["file"] for item in items] + [s["file"] for s in sounds if "file" in s]
        files: list[tuple[str, str]] = [(name, name) for name in clips]
        pages: list[Page] = []
        for page in sheet["pages"]:
            new_page, background = ids[page["id"]], page["background"]
            if background is not None:
                files.append((background, f"bg-{new_page}{Path(background).suffix}"))
                background = files[-1][1]
            pages.append({"id": new_page, "background": background})
        with target.filling:  # copies into one space go one at a time, each checked first
            size = sum((origin / source).lstat().st_size for source, _ in files) + len(guide)
            target.check_room(size=size)
            new_id = _new_id()
            building = target.sheets / f".tmp-{new_id}"  # a crash leaves it for the target to clear
            building.mkdir()
            try:
                for source, name in files:
                    with open_regular(origin / source) as src, (building / name).open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                _write_copy_texts(building, text, guide, ids)
                spots = [
                    {k: v for k, v in item.items() if k != "file"} | {"page": ids[item["page"]]}
                    for item in items
                ]
                if spots:
                    _atomic_write(building / "audio.json", _dump({"items": spots}))
                for name, rows in placed.items():
                    mapped = [
                        {k: v for k, v in row.items() if k != "file"} | {"page": ids[row["page"]]}
                        for row in rows
                    ]
                    if mapped:
                        _atomic_write(building / name, _dump({"items": mapped}))
                now = _now()
                copy: Sheet = {
                    "id": new_id,
                    "name": sheet["name"],
                    "created": now,
                    "updated": now,
                    "pages": pages,
                    "folder": folder,
                }
                if landing is not None:
                    copy["notebook"] = landing
                _atomic_write(building / "sheet.json", _dump(copy))
                return target.adopt(building, copy)
            except Exception:
                shutil.rmtree(building, ignore_errors=True)
                raise

    def adopt(self, building: Path, sheet: Sheet) -> SheetView:
        """Move a sheet folder built in this store's sheets/ (a `.tmp-` folder) into place."""
        with self._lock:
            building.rename(self.sheets / sheet["id"])
            _fsync_dir(self.sheets)
            self._size = None  # measured again at the next check
            return self._full(sheet)

    def public_tree(self, folder_id: str) -> "PublicTree":
        """A public folder's tree for a copy, read once under the lock: its subfolders top
        down and its sheets, both in tree order (each level as the list shows it, depth first),
        and each level's saved order."""
        with self._lock:
            folders, parents, public = self._public_scope()
            top = self._find_folder([f for f in folders if f["id"] in public], folder_id)
            _, order = self._clean_order(self._lists())
            sheets = [(s, self._folder_of(s, public)) for s in self._each_sheet()]
        names = {f["id"]: f["name"] for f in folders}
        level: dict[str, list[tuple[str, str, bool]]] = {f: [] for f in public}
        for f in folders:
            above = parents[f["id"]]
            if f["id"] in public and above in level:
                level[above].append((f["id"], f["created"], True))
        for s, at in sheets:
            if at is not None:
                level[at].append((s["id"], s["updated"], False))
        tree = PublicTree(top["id"], top["name"], [], [], {})

        def walk(at: str) -> None:
            saved = order.get(at, [])
            tree.order[at] = saved
            items = sorted(sorted(level[at]), key=lambda i: i[1], reverse=True)  # ties by id
            ranked = {i: n for n, i in enumerate(saved)}  # unordered items first, newest first
            for item, _, is_folder in sorted(items, key=lambda i: ranked.get(i[0], -1)):
                if is_folder:
                    tree.folders.append((item, at, names[item]))
                    walk(item)
                else:
                    tree.sheets.append((item, at))

        walk(top["id"])
        return tree

    def is_public(self, sheet_id: str) -> bool:
        with self._lock:
            try:
                self._public_sheet(sheet_id)
            except StoreError:
                return False
            return True

    def public_file(self, sheet_id: str, filename: str) -> Path:
        """A public sheet's background, audio file or sound clip; a recording or a photo is
        only ever its owner's."""
        if RECORDING_RE.fullmatch(filename) or PHOTO_RE.fullmatch(filename):
            raise NotFoundError("not found")
        with self._lock:
            sheet = self._public_sheet(sheet_id)
        if BG_RE.fullmatch(filename) and all(p["background"] != filename for p in sheet["pages"]):
            raise NotFoundError("not found")  # a photo page's background is the owner's only
        return self.media_path(sheet_id, filename)

    # -- notebooks.json (agent ADR 0065) ------------------------------------

    def _migrate_notebooks(self) -> None:
        """Give a space opened without a registry its first notebook: "Deutschkurs" holding
        everything when it has sheets or folders, else "Notebook". The main list's order moves
        into it. An existing registry, damaged or not, is never replaced; a damaged one is
        logged."""
        path = self.data / "notebooks.json"
        if path.exists() or path.is_symlink():
            with contextlib.suppress(CorruptError):  # logged on read; the lists show everything
                self._read_notebooks()
            return
        try:
            filled = bool(self._read_folders())
        except CorruptError:
            filled = True
        filled = filled or any(ID_RE.fullmatch(e.name) for e in self.sheets.iterdir())
        name = MIGRATED_NOTEBOOK if filled else FIRST_NOTEBOOK
        first: Notebook = {"id": _new_id(), "name": name, "created": _now()}
        self._write_notebooks([first], first["id"])
        if (self.data / "order.json").exists():  # main is read as the default's until then
            self._write_order(*self._clean_order(self._lists()))

    def _read_notebooks(self) -> tuple[list[Notebook], str]:
        """(notebooks, the open one); an open id no notebook has reads as the default."""
        path = self.data / "notebooks.json"
        try:
            data = json.loads(read_regular(path).decode("utf-8"))
        except (OSError, ValueError) as exc:
            log.error("unreadable %s: %s", path, exc)  # noqa: TRY400
            raise CorruptError("notebooks.json is damaged") from exc
        if not _valid_notebooks(data):
            log.error("damaged %s: missing or wrong-typed fields", path)
            raise CorruptError("notebooks.json is damaged")
        notebooks: list[Notebook] = [
            {"id": n["id"], "name": n["name"], "created": n["created"]} for n in data["notebooks"]
        ]
        listed = {n["id"] for n in notebooks}
        return notebooks, _listed_or(data["open"], listed, _oldest(notebooks))

    def _write_notebooks(self, notebooks: list[Notebook], open_id: str) -> None:
        data = {"notebooks": notebooks, "open": open_id}
        _atomic_write(self.data / "notebooks.json", _dump(data))

    def list_notebooks(self) -> Json:
        with self._lock:
            notebooks, open_id = self._read_notebooks()
        return {"notebooks": notebooks, "open": open_id}

    def create_notebook(self, name: object) -> Notebook:
        """A new notebook; the open one stays. A name another notebook has (ignoring case) and
        more than NOTEBOOKS_MAX notebooks are refused (ConflictError)."""
        clean = _clean_name(name)
        with self._lock:
            self._room()
            notebooks, open_id = self._read_notebooks()
            if len(notebooks) >= NOTEBOOKS_MAX:
                raise ConflictError(f"A space holds at most {NOTEBOOKS_MAX} notebooks.")
            if any(_same_name(n["name"], clean) for n in notebooks):
                raise ConflictError(f'A notebook named "{clean}" already exists.')
            notebook: Notebook = {"id": _new_id(), "name": clean, "created": _now()}
            self._write_notebooks([*notebooks, notebook], open_id)
            return notebook

    def landing(self, notebook: object) -> str | None:
        """_landing, taking the lock."""
        with self._lock:
            return self._landing(notebook)

    def _landing(self, notebook: object) -> str | None:
        """The notebook a new top-level item is stamped with: the named one (NotFoundError when
        no notebook has the id), else the open one; None (no stamp, so the read rule places it)
        when notebooks.json is damaged. The lock is held."""
        try:
            notebooks, open_id = self._read_notebooks()
        except CorruptError:
            return None
        if notebook is None:
            return open_id
        if not any(n["id"] == notebook for n in notebooks):
            raise NotFoundError("not found")
        return str(notebook)

    def rename_notebook(self, notebook_id: str, name: object) -> Notebook:
        """A new name, 1 to 120 characters; another notebook's name (ignoring case) is refused
        (ConflictError)."""
        clean = _clean_name(name)
        with self._lock:
            notebooks, open_id = self._read_notebooks()
            notebook = next((n for n in notebooks if n["id"] == notebook_id), None)
            if notebook is None:
                raise NotFoundError("not found")
            if any(_same_name(n["name"], clean) for n in notebooks if n is not notebook):
                raise ConflictError(f'A notebook named "{clean}" already exists.')
            notebook["name"] = clean
            self._write_notebooks(notebooks, open_id)
            return notebook

    def delete_notebook(self, notebook_id: str) -> None:
        """Move an empty notebook and its folders to the trash (ticket #186). Refused while a sheet
        sits in it at any depth and for the last notebook (ConflictError). Under the lock, so an
        import or move meanwhile is counted or lands elsewhere. The trash file is written first,
        then folders.json, then the registry: a delete cut off part way leaves the notebook, and
        repeating it finishes (as agent ADR 0054). Deleting the open notebook opens the default."""
        with self._lock:
            notebooks, open_id = self._read_notebooks()
            notebook = next((n for n in notebooks if n["id"] == notebook_id), None)
            if notebook is None:
                raise NotFoundError("not found")
            if len(notebooks) == 1:
                raise ConflictError("A space keeps at least one notebook: this is the last.")
            self._read_folders()  # damaged: CorruptError, since _lists would hide filed sheets
            lists = self._lists()
            held = sum(1 for s in lists.sheets if lists.of[s["id"]] == notebook_id)
            if held:
                many = "sheet" if held == 1 else "sheets"
                raise ConflictError(
                    f'"{notebook["name"]}" still holds {held} {many}: move or delete them first.'
                )
            tops, _ = self._clean_order(lists)
            gone = [f for f in lists.folders if lists.of[f["id"]] == notebook_id]
            guide = self._guide_text(self._guide_path(notebook_id)) or None
            saved = {"notebook": notebook, "order": tops.get(notebook_id, []), "guide": guide}
            trash = self.trash / f"{_trash_stamp()}-{notebook_id}.notebook.json"
            _atomic_write(trash, _dump(saved | {"folders": gone}))
            if gone:
                self._write_folders([f for f in lists.folders if f not in gone])
            left = [n for n in notebooks if n is not notebook]
            self._write_notebooks(left, _oldest(left) if open_id == notebook_id else open_id)
            self._guide_path(notebook_id).unlink(missing_ok=True)  # its text is in the trash file

    # -- the Ask AI guide per notebook (ticket #188, agent ADR 0068) ------------

    def _guide_path(self, notebook_id: str) -> Path:
        return self.data / "guides" / f"{notebook_id}.md"

    @staticmethod
    def _guide_text(path: Path) -> str:
        """A guide file's text; "" when there is none, and when it is not a regular file, over
        GUIDE_MAX or not UTF-8 (logged)."""
        data, bad = _read_sidecar(path, GUIDE_MAX)
        if data and b"\x00" in data:  # the prompt is an argv argument: a NUL fails every run
            data, bad = None, "holds a NUL character"
        if bad:
            log.warning("guide %s skipped: %s", path, bad)
        return data.decode("utf-8") if data else ""

    def _known_notebook(self, notebook_id: str) -> None:
        notebooks, _ = self._read_notebooks()
        if not any(n["id"] == notebook_id for n in notebooks):
            raise NotFoundError("not found")

    def read_guide(self, notebook_id: str) -> Json:
        with self._lock:
            self._known_notebook(notebook_id)
            return {"guide": self._guide_text(self._guide_path(notebook_id))}

    def write_guide(self, notebook_id: str, guide: object) -> Json:
        """Save a notebook's guide, UTF-8 text of at most GUIDE_MAX bytes; "" is no guide. A
        member's space cap applies (QuotaError)."""
        if not isinstance(guide, str):
            raise InvalidError("guide must be text")
        data = guide.encode("utf-8")
        if len(data) > GUIDE_MAX:
            raise InvalidError(f"A guide is at most {GUIDE_MAX // 1024} KiB.")
        if b"\x00" in data:
            raise InvalidError("A guide cannot hold a NUL character.")
        with self._lock:
            self._known_notebook(notebook_id)
            path = self._guide_path(notebook_id)
            try:  # the file it replaces is freed: its blocks, as used() counts them
                old = path.lstat().st_blocks * 512
            except FileNotFoundError:
                old = 0
            self._room(size=max(len(data) - old, 0))
            path.parent.mkdir(exist_ok=True)
            _atomic_write(path, data)
            return {"guide": guide}

    def guide_for(self, sheet_id: str) -> str:
        """The guide an Ask AI run on this sheet reads: the guide its copy carries when it has
        one, else its notebook's; "" for none."""
        with self._lock:
            return self._sheet_guide(sheet_id)

    def _sheet_guide(self, sheet_id: str) -> str:
        """guide_for with the lock held."""
        carried = self.sheets / sheet_id / GUIDE
        if os.path.lexists(carried):  # a copy's carried guide wins, even a broken one
            return self._guide_text(carried)
        lists = self._lists()
        notebook = lists.of.get(sheet_id)
        if lists.registry is None or notebook is None:
            return ""
        return self._guide_text(self._guide_path(notebook))

    def open_notebook(self, notebook: object) -> Json:
        """Make a notebook the open one: the list every device shows on its next load."""
        with self._lock:
            notebooks, _ = self._read_notebooks()
            if not any(n["id"] == notebook for n in notebooks):
                raise NotFoundError("not found")
            self._write_notebooks(notebooks, str(notebook))
            return {"open": notebook}

    def _lists(self) -> _Lists:
        """Every folder and readable sheet with its list and notebook; the lock is held."""
        try:
            folders = self._read_folders()
        except CorruptError:
            folders = []
        parents = effective_parents(folders)
        try:
            registry: tuple[list[Notebook], str] | None = self._read_notebooks()
        except CorruptError:
            registry = None
        listed = {n["id"] for n in registry[0]} if registry else set()
        default = _oldest(registry[0]) if registry else ""
        of = effective_notebooks(folders, parents, listed, default)
        tops: dict[str, set[str]] = {notebook: set() for notebook in listed or {""}}
        inside: dict[str, set[str]] = {folder: set() for folder in parents}
        for folder, parent in parents.items():
            (inside[parent] if parent else tops[of[folder]]).add(folder)
        sheets = list(self._each_sheet())
        for sheet in sheets:
            filed = self._folder_of(sheet, set(parents))
            if filed is None:
                of[sheet["id"]] = _listed_or(sheet.get("notebook"), listed, default)
                tops[of[sheet["id"]]].add(sheet["id"])
            else:
                of[sheet["id"]] = of[filed]
                inside[filed].add(sheet["id"])
        return _Lists(folders, parents, sheets, of, tops, inside, registry, default)

    @staticmethod
    def _move_notebook(
        lists: _Lists, item: str, parent: str | None, notebook: object
    ) -> str | None:
        """The notebook a moved item lands in (ticket #187): its new folder's, where a `notebook`
        that differs is refused (InvalidError); at the top level the named one, else the item's
        current one. NotFoundError when no notebook has the id; None when notebooks.json is
        damaged (nothing is stamped, as for a create, agent ADR 0066)."""
        if lists.registry is None:
            return None
        if notebook is not None and not any(n["id"] == notebook for n in lists.registry[0]):
            raise NotFoundError("not found")
        if parent is not None:
            if notebook not in (None, lists.of[parent]):
                raise InvalidError("notebook must be the folder's notebook")
            return lists.of[parent]
        return str(notebook) if notebook is not None else lists.of[item]

    @staticmethod
    def _target(lists: _Lists, notebook: object) -> str | None:
        """The notebook a list answers for: the named one (NotFoundError when no notebook has
        the id), else the open one; None when notebooks.json is damaged (the list is whole)."""
        if lists.registry is None:
            return None
        notebooks, open_id = lists.registry
        if notebook is None:
            return open_id
        if not any(n["id"] == notebook for n in notebooks):
            raise NotFoundError("not found")
        return str(notebook)

    # -- order.json (agent ADR 0028) ----------------------------------------

    def _read_order(self) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """The saved order as (per notebook, per folder); a missing or malformed file means
        none. A main list from before notebooks is kept under "" (agent ADR 0065)."""
        path = self.data / "order.json"
        try:
            data = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return {}, {}
        except (OSError, ValueError) as exc:
            log.error("unreadable %s: %s", path, exc)  # noqa: TRY400
            return {}, {}
        if not isinstance(data, dict):
            log.error("damaged %s: no custom order", path)
            return {}, {}
        main = data.get("main", [])
        tops = data.get("notebooks", {})
        folders = data.get("folders", {})
        if not (
            _is_ids(main)
            and isinstance(tops, dict)
            and isinstance(folders, dict)
            and all(_hex_id(k) and _is_ids(v) for k, v in [*tops.items(), *folders.items()])
        ):
            log.error("damaged %s: no custom order", path)
            return {}, {}
        lists = {k: list(v) for k, v in tops.items()}
        if main:
            lists[""] = list(main)
        return lists, {k: list(v) for k, v in folders.items()}

    def _clean_order(self, lists: _Lists) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """The saved order cleaned of ids that no longer belong to their list; a main list
        from before notebooks becomes the default notebook's."""
        tops, folders = self._read_order()
        if "" in tops and lists.registry is not None:
            tops.setdefault(lists.default, tops.pop(""))
        kept = {k: [i for i in v if i in lists.tops.get(k, ())] for k, v in tops.items()}
        inside = {k: [i for i in v if i in lists.inside.get(k, ())] for k, v in folders.items()}
        return {k: v for k, v in kept.items() if v}, {k: v for k, v in inside.items() if v}

    def get_order(self, notebook: str | None) -> Json:
        """The saved order of a notebook's main list and of every folder."""
        with self._lock:
            tops, folders = self._clean_order(self._lists())
            return {"main": tops.get(notebook or "", []), "folders": folders}

    def set_order(self, list_id: object, ids: object, notebook: object = None) -> None:
        """Save the full order of one list ("main" of `notebook`, or a folder id), keeping the
        other lists. `notebook` is required with "main", so a tab from before notebooks cannot
        overwrite another notebook's order; with notebooks.json damaged "main" is the one list."""
        if not (list_id == "main" or _hex_id(list_id)):
            raise InvalidError('list must be "main" or a folder id')
        if not _is_ids(ids) or len(ids) > ORDER_MAX or len(set(ids)) != len(ids):
            raise InvalidError(f"ids must be a list of at most {ORDER_MAX} different ids")
        with self._lock:
            lists = self._lists()
            tops, folders = self._clean_order(lists)
            if list_id == "main":
                if notebook is None and lists.registry is not None:
                    raise InvalidError('notebook is required with "main"')
                target = self._target(lists, notebook) or ""
                tops[target] = [i for i in ids if i in lists.tops[target]]
            else:
                self._find_folder(lists.folders, list_id)
                folders[list_id] = [i for i in ids if i in lists.inside[list_id]]
            self._write_order(tops, folders)

    def _write_order(self, tops: dict[str, list[str]], folders: dict[str, list[str]]) -> None:
        """A main list still under "" (notebooks.json damaged) is written back as "main"."""
        data: Json = {"notebooks": {k: v for k, v in tops.items() if k}, "folders": folders}
        if "" in tops:
            data = {"main": tops[""], **data}
        _atomic_write(self.data / "order.json", _dump(data))

    def _forget_place(self, ident: str) -> None:
        """A moved sheet or folder has no saved place in any list: the page shows it on top."""
        if not (self.data / "order.json").exists():
            return
        tops, folders = self._read_order()
        if any(ident in ids for ids in [*tops.values(), *folders.values()]):
            self._write_order(
                {k: [i for i in v if i != ident] for k, v in tops.items()},
                {k: [i for i in v if i != ident] for k, v in folders.items()},
            )

    def list_sheets(self, notebook: object = None) -> tuple[list[Json], str | None]:
        """The sheets of a notebook (None: the open one) at any depth, newest first, and the
        notebook answered for; every sheet and None when notebooks.json is damaged."""
        with self._lock:
            self._import_inbox()
            lists = self._lists()
            target = self._target(lists, notebook)
            known = set(lists.parents)
            rows: list[Json] = [
                {
                    "id": sheet["id"],
                    "name": sheet["name"],
                    "created": sheet["created"],
                    "updated": sheet["updated"],
                    "pageCount": len(sheet["pages"]),
                    "folder": self._folder_of(sheet, known),
                    "public": sheet.get("public") is True,
                }
                for sheet in lists.sheets
                if target is None or lists.of[sheet["id"]] == target
            ]
        rows.sort(key=lambda r: r["id"])
        rows.sort(key=lambda r: r["created"], reverse=True)
        rows.sort(key=lambda r: r["updated"], reverse=True)
        return rows, target

    def get_sheet(self, sheet_id: str) -> SheetView:
        with self._lock:
            return self._full(self._read_sheet(sheet_id))

    def rename_sheet(self, sheet_id: str, name: object) -> SheetView:
        clean = _clean_name(name)
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            sheet["name"] = clean
            sheet["updated"] = _now()
            self._write_sheet(sheet)
            return self._full(sheet)

    def add_page(self, sheet_id: str, after: object = None) -> SheetView:
        """Add a blank page right after page `after`, or at the end when `after` is None."""
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            self._room()
            self._insert_page(sheet, after)
            return self._full(sheet)

    def _insert_page(self, sheet: Sheet, after: object, image: Path | None = None) -> Page:
        """Add a page (blank, or with the image as background) and write sheet.json; lock held."""
        if after is None:
            at = len(sheet["pages"])
        elif isinstance(after, str):
            at = self._find_page(sheet, after)[0] + 1
        else:
            raise NotFoundError("not found")
        page: Page = {"id": _new_id(), "background": None}
        if image is not None:  # the file is in place before any device can list the page
            filename = f"bg-{page['id']}{image.suffix}"
            shutil.move(image, self._sheet_dir(sheet["id"]) / filename)
            page["background"] = filename
        sheet["pages"].insert(at, page)
        sheet["updated"] = _now()
        self._write_sheet(sheet)
        if image is not None:
            self._dirty[(sheet["id"], page["id"])] = None
            self._wake.notify()
        return page

    def page_list(self, sheet_id: str) -> list[Json]:
        """The sheet's pages as devices list them: id and background, in order."""
        with self._lock:
            pages = self._read_sheet(sheet_id)["pages"]
            return [{"id": p["id"], "background": p["background"]} for p in pages]

    def delete_page(self, sheet_id: str, page_id: str) -> SheetView:
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            self._remove_page(sheet, page_id)
            return self._full(sheet)

    def _remove_page(self, sheet: Sheet, page_id: str) -> None:
        """Move a page and its files to the trash and write sheet.json; the lock is held."""
        sheet_id = sheet["id"]
        index, page = self._find_page(sheet, page_id)
        if len(sheet["pages"]) == 1:
            raise ConflictError("a sheet needs at least one page")
        folder = self._sheet_dir(sheet_id)
        dest = self.trash / f"{_trash_stamp()}-{sheet_id}-{page_id}"
        dest.mkdir()
        marks = self._load_marks(sheet).get(page_id, [])
        page_json = {"sheetId": sheet_id, "index": index, "page": page, "marks": marks}
        cameras = {c["id"] for c in self._cameras(sheet) if c["page"] == page_id}
        photos, kept = self._split_records(sheet_id, lambda r: r.get("camera") in cameras)
        if photos:
            page_json["photos"] = photos
        _atomic_write(dest / "page.json", _dump(page_json))
        names = [f"{page_id}.ink.json", f"{page_id}.png"]
        if isinstance(page["background"], str) and BG_RE.fullmatch(page["background"]):
            names.append(page["background"])
        names.extend(i["file"] for i in self._load_audio(sheet) if i["page"] == page_id)
        for sound in self._load_sounds(sheet):
            if sound["page"] == page_id:
                names.extend(f"sound-{sound['id']}.{ext}" for ext in AUDIO_EXTS)
        for spot in self._load_recorders(sheet):
            if spot["page"] == page_id:
                names.extend(_recording_files(spot["id"]))
        for camera in cameras:
            names.extend(p.name for p in folder.glob(f"photo-{camera}-*.jpg"))
        for name in names:
            if os.path.lexists(folder / name):  # a link moves as itself, never followed
                (folder / name).replace(dest / name)
        if photos:
            _atomic_write(folder / "photos.json", _dump({"items": kept}))
        del sheet["pages"][index]
        sheet["updated"] = _now()
        self._write_sheet(sheet)

    # -- changes made by an Ask Claude run (agent ADR 0020) ------------------

    def apply_changes(self, sheet_id: str, raw: bytes) -> int:
        """Apply a run's changes.json to its own sheet, all or nothing; returns how many ops.

        The whole file is checked first (shape, limits, page ids of this sheet, the last page
        staying); an invalid file raises InvalidError and changes nothing. Ink is never touched.
        When the sheet's hints or sounds changed, their listener is told once the lock is free.
        """
        with self._lock:
            sheet = self._read_sheet(sheet_id)
            ops = _parse_changes(raw, [p["id"] for p in sheet["pages"]])
            self._room_for_changes()
            # Every background is drawn first: a drawing that fails changes nothing. A page's
            # working image carries one op's result into the next op on that page.
            hints = self._plan_hints(sheet, ops)
            sounds = self._plan_sounds(sheet, ops)
            drawn = self._draw_changes(sheet, ops)
            added: dict[str, str] = {}  # an add_page op's stand-in page id -> the new page's
            for n, (op, (image, photo)) in enumerate(zip(ops, drawn, strict=True)):
                match op["op"]:
                    case "add_page":
                        page = self._insert_page(sheet, op.get("after"))
                        added[_new_page(n)] = page["id"]
                        if image is not None:
                            self._set_background(sheet, page, image, photo=photo)
                    case "set_background" | "draw_on" | "recolor":
                        page = self._find_page(sheet, op["page"])[1]
                        self._set_background(sheet, page, image, photo=photo)
                    case "delete_page":
                        self._remove_page(sheet, op["page"])
            if hints is not None:
                for hint in hints:
                    hint["page"] = added.get(hint["page"], hint["page"])
                self._replace_placed(sheet, "hints", hints)
            if sounds is not None:
                for sound in sounds:
                    sound["page"] = added.get(sound["page"], sound["page"])
                self._write_sounds(sheet, sounds)
        if hints is not None and self.hints_listener:
            self.hints_listener(sheet_id)
        if sounds is not None and self.sounds_listener:
            self.sounds_listener(sheet_id)
        return len(ops)

    def _plan_hints(self, sheet: Sheet, ops: list[Json]) -> list[Hint] | None:
        """The sheet's hints as the ops leave them, None when no op changes them (spec #200); a
        breach fails the file. The hints of a page this file adds carry its stand-in id."""
        shown = self._load_hints(sheet)
        changed = False
        for n, op in enumerate(ops):
            kind, page = op["op"], op.get("page", _new_page(n))
            if kind not in (*LAYOUT_OPS, "set_hints"):  # a deleted page's are dropped on read
                continue
            with _at(f"op {n + 1}"):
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
                raise _fail(f"op {n + 1}: at most {HINTS_MAX_PER_PAGE} hints per page")
            if after != here:
                shown = [h for h in shown if h["page"] != page] + after
                changed = True
        return shown if changed else None

    def _plan_sounds(self, sheet: Sheet, ops: list[Json]) -> list[Sound] | None:
        """The sheet's sounds as the ops leave them, by the rules of _plan_hints (spec #207)."""
        shown = self._load_sounds(sheet)
        changed = False
        for n, op in enumerate(ops):
            kind, page = op["op"], op.get("page", _new_page(n))
            if kind not in (*LAYOUT_OPS, "set_sounds"):
                continue
            here = [s for s in shown if s["page"] == page]
            with _at(f"op {n + 1}"):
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

    def _write_sounds(self, sheet: Sheet, sounds: list[Sound]) -> None:
        """Replace sounds.json, then move the clips no sound uses any more beside the old file in
        the trash; the clips of a page that is gone went with it. The lock is held."""
        kept = {s["id"] for s in sounds}
        dropped = [s["id"] for s in self._load_sounds(sheet) if s["id"] not in kept]
        dest = self._replace_placed(sheet, "sounds", sounds)
        folder = self._sheet_dir(sheet["id"])
        for name in (f"sound-{ident}.{ext}" for ident in dropped for ext in AUDIO_EXTS):
            if os.path.lexists(folder / name):  # a link moves as itself, never followed
                (folder / name).replace(dest / name)

    def _replace_placed(self, sheet: Sheet, kind: str, items: Sequence[Placed]) -> Path:
        """Replace hints.json or sounds.json, without the items of pages that are gone; the old
        file goes to the trash folder returned, so what a run dropped is never lost, and stays in
        place until the new one is on disk. The lock is held."""
        path = self._sheet_dir(sheet["id"]) / f"{kind}.json"
        dest = self.trash / f"{_trash_stamp()}-{sheet['id']}-{kind}"
        if os.path.lexists(path):
            dest.mkdir()
            if regular(path):
                os.link(path, dest / path.name)
            else:  # it never held an item: it moves as itself, never followed (agent ADR 0038)
                path.replace(dest / path.name)
        pages = {p["id"] for p in sheet["pages"]}
        rows = [
            {k: v for k, v in item.items() if k != "file"}
            for item in items
            if item["page"] in pages
        ]
        _atomic_write(path, _dump({"items": rows}))
        return dest

    def _room_for_changes(self) -> None:
        """A run's changes keep to the size cap too: past it the whole file is refused."""
        try:
            self._room()
        except QuotaError as exc:
            raise InvalidError(str(exc)) from exc

    def _draw_changes(self, sheet: Sheet, ops: list[Json]) -> list[tuple[bytes | None, bool]]:
        """Each op's new background, encoded, and whether it holds a photo (None for an op that
        makes none). Image sources are read first, as this file found them (agent ADR 0061)."""
        working: dict[str, Image.Image] = {}  # page id -> its background as the ops so far leave it
        photo = {p["id"]: p.get("photo") is True for p in sheet["pages"]}  # the same, for the mark
        size = (PAGE_W, PAGE_H)
        pictures = self._image_sources(sheet, ops)

        def current(page_id: str) -> Image.Image | None:
            if page_id not in working:
                name = self._find_page(sheet, page_id)[1]["background"]
                if not name:
                    return None
                try:
                    with open_regular(self._sheet_dir(sheet["id"]) / name) as handle:
                        working[page_id] = fit_background(size, handle)
                except (FileNotFoundError, NotRegularError):
                    return None
            return working[page_id]

        def carries(layout: list[Json]) -> bool:
            return any(i["kind"] == "image" and pictures[_source_key(i)][1] for i in layout)

        def encode(page_id: str) -> tuple[bytes | None, bool]:
            return _encode(working[page_id], photo=photo[page_id]), photo[page_id]

        drawn: list[tuple[bytes | None, bool]] = []
        for op in ops:
            kind = op["op"]
            layout = [
                i | {"picture": pictures[_source_key(i)][0]} if i["kind"] == "image" else i
                for i in op.get("layout", [])
            ]
            if kind == "add_page":
                if "layout" in op:
                    marked = carries(layout)
                    drawn.append((_encode(draw_layout(size, layout), photo=marked), marked))
                else:
                    drawn.append((None, False))
            elif kind == "set_background":
                working[op["page"]] = draw_layout(size, layout)
                photo[op["page"]] = carries(layout)
                drawn.append(encode(op["page"]))
            elif kind == "draw_on":
                base = current(op["page"]) or Image.new("RGB", size, "white")
                working[op["page"]] = draw_layout(size, layout, base)
                photo[op["page"]] = photo[op["page"]] or carries(layout)
                drawn.append(encode(op["page"]))
            elif kind == "recolor":
                image = current(op["page"])
                if image is None:
                    raise _fail("nothing to recolor: the page has no background")
                image = image.copy()
                if not recolor(image, op["boxes"], op["from"], op["to"]):
                    raise _fail("nothing to recolor: no pixel in the boxes has that colour")
                working[op["page"]] = image
                drawn.append(encode(op["page"]))
            else:
                drawn.append((None, False))
        return drawn

    def _image_sources(self, sheet: Sheet, ops: list[Json]) -> dict[str, tuple[Image.Image, bool]]:
        """Every image item's source, cropped, and whether it carries a photo: each read once,
        before any op applies, so a file never reads its own half-made result; a source that
        is not there, or a crop outside it, fails the file. The lock is held."""
        found: dict[str, tuple[Image.Image, bool]] = {}
        whole: dict[str, tuple[Image.Image, bool]] = {}
        cameras = None
        for op in ops:
            for item in op.get("layout", []):
                if item["kind"] != "image" or _source_key(item) in found:
                    continue
                source = item["source"]
                base = json.dumps(source, sort_keys=True)
                if base not in whole:
                    if "page" in source:
                        page = self._find_page(sheet, source["page"])[1]
                        whole[base] = (
                            self._shown_background(sheet, page),
                            page.get("photo") is True,
                        )
                    else:
                        if cameras is None:
                            cameras = self._cameras(sheet)
                        whole[base] = (self._photo_picture(sheet, cameras, source), True)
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

    def _shown_background(self, sheet: Sheet, page: Page) -> Image.Image:
        """A page's background as the page shows it, 1240 x 1754 (white when it has none)."""
        size = (PAGE_W, PAGE_H)
        name = page["background"]
        if not name:
            return fit_background(size, None)
        try:
            with open_regular(self._sheet_dir(sheet["id"]) / name) as handle:
                return fit_background(size, handle)
        except (FileNotFoundError, NotRegularError):
            return fit_background(size, None)

    def _photo_picture(self, sheet: Sheet, cameras: list[Camera], source: Json) -> Image.Image:
        """A listed photo of a camera placed on a page of this sheet, decoded like an upload."""
        camera = next((c for c in cameras if c["id"] == source["camera"]), None)
        if camera is None:
            raise _fail("an image's camera is not a camera on a page of this sheet")
        listed = next((p for p in camera["photos"] if p["id"] == source["photo"]), None)
        if listed is None:
            raise _fail("an image's photo is not a photo of that camera")
        try:
            return _decode_picture(self._sheet_dir(sheet["id"]) / listed["file"])
        except InvalidError as exc:
            raise _fail(f"photo {listed['id']}: {exc}") from exc

    def _set_background(
        self, sheet: Sheet, page: Page, image: bytes | None, *, photo: bool = False
    ) -> None:
        """Make the picture the page's background (JPEG when it holds a photo, else PNG); the
        replaced file goes to the trash.

        Every background gets a new name, so a device that shows the page sees the list change
        and loads the new picture (a reused name would change nothing it can notice).
        """
        sheet_id, folder = sheet["id"], self._sheet_dir(sheet["id"])
        name = f"bg-{_new_id()}.{'jpg' if photo else 'png'}"
        old = page["background"]
        if isinstance(old, str) and BG_RE.fullmatch(old) and os.path.lexists(folder / old):
            dest = self.trash / f"{_trash_stamp()}-{sheet_id}-{page['id']}-background"
            dest.mkdir()
            (folder / old).replace(dest / old)  # moved as it is: a link is never followed
        _atomic_write(folder / name, image or b"")
        page["background"] = name
        if photo:
            page["photo"] = True
        else:
            page.pop("photo", None)
        sheet["updated"] = _now()
        self._write_sheet(sheet)
        self._dirty[(sheet_id, page["id"])] = None  # the page PNG shows the new background
        self._wake.notify()

    # -- ink and page PNGs --------------------------------------------------

    def _read_ink(self, sheet_id: str, page_id: str) -> Ink:
        """The page's ink, under the lock; old strokes get ids (file rewritten)."""
        path = self._sheet_dir(sheet_id) / f"{page_id}.ink.json"
        try:
            raw = json.loads(read_regular(path).decode("utf-8"))
            ink = _validate_ink(raw)  # same rules as on write, ranges excepted
        except FileNotFoundError:
            return {"strokes": [], "erased": [], "ops": [], "rev": 0}
        except (OSError, ValueError, InvalidError) as exc:
            log.error("corrupt ink file %s: %s", path, exc)  # noqa: TRY400
            raise CorruptError("ink file for this page is corrupt") from exc
        if any("id" not in stroke for stroke in raw["strokes"]):
            _atomic_write(path, _dump(ink))
        return ink

    def get_ink(self, sheet_id: str, page_id: str) -> InkView:
        with self._lock:
            self._find_page(self._read_sheet(sheet_id), page_id)
            ink = self._read_ink(sheet_id, page_id)
            self._mark_if_stale(sheet_id, page_id, ink["rev"])
            return {"strokes": ink["strokes"], "erased": ink["erased"], "rev": ink["rev"]}

    def apply_op(self, sheet_id: str, msg: object, forward: Callable[[Json], None]) -> str:
        """Apply one add, erase or restore; returns the op id to ack.

        forward gets the op for the other devices, under the lock and after ink.json is written,
        so every device receives ops in the order they were applied.
        """
        _check_id(sheet_id)
        op_id, op = _parse_op(msg)
        page_id = op["page"]
        with self._lock:
            try:
                sheet = self._read_sheet(sheet_id)
                self._find_page(sheet, page_id)
            except NotFoundError:
                if op["type"] == "erase":
                    raise
                self._room(size=len(_dump(op)), fresh=False)
                self._keep_late(sheet_id, op)  # offline ink for a deleted page: never the void
                return op_id
            ink = self._read_ink(sheet_id, page_id)
            if op_id in ink["ops"]:
                return op_id  # a resend after a lost ack
            if op["type"] != "erase":
                self._room(size=len(_dump(op)), fresh=False)
            changed = _apply(ink, op)
            ink["ops"] = [*ink["ops"], op_id][-MAX_REMEMBERED:]
            if changed:
                ink["rev"] += 1
            _atomic_write(self._sheet_dir(sheet_id) / f"{page_id}.ink.json", _dump(ink))
            if changed:
                sheet["updated"] = _now()
                self._write_sheet(sheet)
                forward(op)
                self._dirty[(sheet_id, page_id)] = None
                self._wake.notify()
        return op_id

    # -- page PNGs, drawn by one worker thread --------------------------------

    def _png_rev(self, sheet_id: str, page_id: str) -> str | None:
        try:
            path = self.sheets / sheet_id / f"{page_id}.png"
            with open_regular(path) as handle, Image.open(handle) as im:
                rev = im.info.get(REV_KEY)
        except (OSError, ValueError, SyntaxError):
            return None  # missing or unreadable: stale
        return rev if isinstance(rev, str) else None

    def _mark_if_stale(self, sheet_id: str, page_id: str, rev: int) -> None:
        if self._png_rev(sheet_id, page_id) != str(rev):
            self._dirty[(sheet_id, page_id)] = None
            self._wake.notify()

    def _mark_stale_pages(self) -> None:
        """At start: every page whose PNG is missing or shows another rev is queued, not drawn."""
        for folder in sorted(self.sheets.iterdir()):
            if not ID_RE.fullmatch(folder.name):
                continue
            with self._lock:
                try:
                    sheet = self._read_sheet(folder.name)
                    for page in sheet["pages"]:
                        rev = self._read_ink(folder.name, page["id"])["rev"]
                        self._mark_if_stale(folder.name, page["id"], rev)
                except StoreError:
                    continue  # logged by the reader; a damaged page stays as it is

    def _render_loop(self) -> None:
        while True:
            with self._lock:
                while not self._dirty and not self._closed:
                    self._wake.wait()
                if self._closed:
                    return
                sheet_id, page_id = next(iter(self._dirty))
                del self._dirty[(sheet_id, page_id)]
                try:
                    _, page = self._find_page(self._read_sheet(sheet_id), page_id)
                    ink = self._read_ink(sheet_id, page_id)
                except StoreError:
                    continue  # deleted meanwhile, or damaged (logged)
                bg = page["background"]
                background = self.sheets / sheet_id / bg if bg else None
            try:  # outside the lock: ops keep flowing while a page is drawn
                opened = open_regular(background) if background else contextlib.nullcontext()
                with opened as bg_file:
                    image = draw_page((PAGE_W, PAGE_H), bg_file, ink["strokes"])
                info = PngImagePlugin.PngInfo()
                info.add_text(REV_KEY, str(ink["rev"]))
                out = io.BytesIO()
                image.save(out, "PNG", pnginfo=info)
            except NotRegularError:
                continue  # logged once by open_regular; the old PNG stays
            except Exception:
                log.exception("render failed for page %s/%s; the old PNG stays", sheet_id, page_id)
                continue
            with self._lock:
                try:
                    self._find_page(self._read_sheet(sheet_id), page_id)
                except StoreError:
                    continue  # deleted while drawing: nothing is written back
                _atomic_write(self.sheets / sheet_id / f"{page_id}.png", out.getvalue())

    def _keep_late(self, sheet_id: str, op: Json) -> None:
        """Append an add or restore for a deleted page or sheet to late-ops.json in its trash."""
        folders = sorted(self.trash.glob(f"*-{sheet_id}-{op['page']}")) or sorted(
            self.trash.glob(f"*-{sheet_id}")
        )
        if not folders:
            raise NotFoundError("not found")
        path = folders[-1] / "late-ops.json"
        try:
            late = json.loads(read_regular(path).decode("utf-8"))
        except FileNotFoundError:
            late = []
        except NotRegularError:  # carried into the trash with its sheet: set aside unread
            path.replace(path.with_name(f"{_trash_stamp()}.refused.late-ops.json"))
            late = []
        except (OSError, ValueError) as exc:
            raise CorruptError("late-ops.json is damaged") from exc
        if not isinstance(late, list):
            raise CorruptError("late-ops.json is damaged")
        _atomic_write(path, _dump([*late, op]))

    def background_path(self, sheet_id: str, filename: str) -> Path:
        _check_id(sheet_id)
        path = self.sheets / sheet_id / filename
        if not BG_RE.fullmatch(filename) or not regular(path):
            raise NotFoundError("not found")
        return path

    def media_path(self, sheet_id: str, filename: str) -> Path:
        """A sheet's background, audio file, sound clip or recording, by its name."""
        if filename.startswith("recording-"):
            return self.recording_path(sheet_id, filename)
        if filename.startswith("photo-"):
            return self.photo_path(sheet_id, filename)
        if filename.startswith(("audio-", "sound-")):
            return self.audio_path(sheet_id, filename)
        return self.background_path(sheet_id, filename)

    def audio_path(self, sheet_id: str, filename: str) -> Path:
        _check_id(sheet_id)
        path = self.sheets / sheet_id / filename
        known = AUDIO_RE.fullmatch(filename) or SOUND_RE.fullmatch(filename)
        if not known or not regular(path):
            raise NotFoundError("not found")
        return path

    def recording_path(self, sheet_id: str, filename: str) -> Path:
        """A placed recorder's current recording, a regular file (agent ADR 0038)."""
        match = RECORDING_RE.fullmatch(filename)
        if match is None:
            raise NotFoundError("not found")
        with self._lock:
            self._recorder(sheet_id, match[1])
        folder = self.sheets / sheet_id
        if _recording_name(folder, match[1]) != filename:
            raise NotFoundError("not found")
        return folder / filename

    def photo_path(self, sheet_id: str, filename: str) -> Path:
        """A photo listed for a camera still placed (photos.json and cameras.json)."""
        match = PHOTO_RE.fullmatch(filename)
        if match is None:
            raise NotFoundError("not found")
        with self._lock:
            camera = self._camera(sheet_id, match[1])
        if filename not in {p["file"] for p in camera["photos"]}:
            raise NotFoundError("not found")
        return self.sheets / sheet_id / filename

    # -- inbox import -------------------------------------------------------

    def _import_inbox(self) -> None:
        """Import every settled file in the inbox. Runs under the lock; never raises."""
        for entry in sorted(self.inbox.iterdir()):
            if entry.name.startswith("."):
                continue
            try:
                if entry.name.endswith(SIDECAR):
                    self._orphan_sidecar(entry)
                    continue
                if entry.suffix.lower() not in IMPORT_EXTS:
                    continue
                if entry.is_symlink() or not entry.is_file() or _young(entry):
                    continue
                sidecar = entry.with_name(entry.name + SIDECAR)
                if os.path.lexists(sidecar) and _young(sidecar):  # written first, wait for it
                    continue
                self._import_one(entry, sidecar)
            except OSError as exc:
                log.warning("skipping inbox file %s: %s", entry, exc)

    def _orphan_sidecar(self, sidecar: Path) -> None:
        """A settled root sidecar whose file is not in the inbox moves to failed/ with a reason."""
        if not os.path.lexists(sidecar) or _young(sidecar):  # gone with its file, or still new
            return
        base = sidecar.name.removesuffix(SIDECAR)
        if Path(base).suffix.lower() in IMPORT_EXTS and os.path.lexists(self.inbox / base):
            return  # its file waits; the import takes both
        self._fail_root_sidecar(sidecar, f"no file named {base} in the inbox")

    def _fail_root_sidecar(self, sidecar: Path, reason: str) -> None:
        """Move it to failed/ with <name>.reason.txt beside it, both under names not yet taken;
        the reason file is made new, never written through a link left in failed/."""
        name = sidecar.name.removeprefix(".")
        dest = self.failed / name
        while os.path.lexists(dest) or not _write_new(
            self.failed / f"{dest.name}.reason.txt", reason + "\n"
        ):
            dest = self.failed / f"{Path(name).stem}-{secrets.token_hex(3)}{Path(name).suffix}"
        sidecar.rename(dest)

    def _import_one(self, entry: Path, sidecar: Path) -> None:
        claimed = _unique(self.processing, entry.name)
        entry.rename(claimed)
        claimed_side: Path | None = None
        if os.path.lexists(sidecar):  # claimed with its file, so a restart puts both back
            claimed_side = _unique(self.processing, sidecar.name)
            sidecar.rename(claimed_side)
        instructions, bad = _read_sidecar(claimed_side) if claimed_side else (None, None)
        work = Path(tempfile.mkdtemp(prefix=".tmp-", dir=self.data))
        name = entry.stem[:NAME_MAX].strip() or "Untitled"
        try:
            if entry.suffix.lower() == ".pdf":
                backgrounds = self._rasterise(claimed, work)
            else:
                backgrounds = [_image_background(claimed, work)]
            self._build_sheet(
                name,
                backgrounds,
                claimed,
                entry.suffix.lower(),
                notebook=self._landing(None),  # the open notebook (spec #183)
                instructions=instructions,
            )
            claimed.unlink()
        except Exception:
            log.exception("inbox import failed: %s", entry.name)
            claimed.rename(_unique(self.failed, entry.name))
            if claimed_side:  # beside its file
                claimed_side.rename(_unique(self.failed, sidecar.name))
            return
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if claimed_side and bad:
            self._fail_root_sidecar(claimed_side, bad)
        elif claimed_side:
            claimed_side.unlink()

    def _rasterise(
        self, pdf: Path, work: Path, first: int = 1, last: int = MAX_PDF_PAGES + 1
    ) -> list[Path]:
        exe = self.pdftoppm or shutil.which("pdftoppm")
        if exe is None:
            raise StoreError("pdftoppm not found")
        # -l 201: never rasterise more than one page past the limit.
        cmd = [
            exe,
            "-png",
            "-scale-to",
            str(PAGE_H),
            "-f",
            str(first),
            "-l",
            str(last),
            str(pdf),
            str(work / "p"),
        ]
        try:
            done = subprocess.run(cmd, capture_output=True, timeout=self.pdf_timeout, check=False)  # noqa: S603
        except subprocess.TimeoutExpired as exc:
            raise StoreError("pdftoppm timed out") from exc
        if done.returncode != 0:
            raise StoreError(f"pdftoppm failed: {done.stderr[-200:]!r}")
        numbered = [(int(m[1]), f) for f in work.iterdir() if (m := PDFTOPPM_OUT.fullmatch(f.name))]
        if not numbered or len(numbered) > MAX_PDF_PAGES:
            raise StoreError(f"PDF has {len(numbered)} usable pages")
        return [f for _, f in sorted(numbered)]

    def _build_sheet(
        self,
        name: str,
        backgrounds: list[Path],
        source: Path,
        ext: str,
        *,
        folder: str | None = None,
        notebook: str | None = None,
        instructions: bytes | None = None,
        caller_holds_lock: bool = True,
    ) -> None:
        """Build the sheet in a .tmp- folder, then rename it into sheets/ (taking the lock for
        that rename unless the caller holds it), so a sheet never shows half made."""
        sheet_id = _new_id()
        building = self.sheets / f".tmp-{sheet_id}"
        building.mkdir()
        try:
            pages: list[Page] = []
            for bg in backgrounds:
                page_id = _new_id()
                filename = f"bg-{page_id}{bg.suffix}"
                shutil.move(bg, building / filename)
                pages.append({"id": page_id, "background": filename})
            shutil.copyfile(source, building / f"source{ext}")
            if instructions is not None:
                (building / "instructions.md").write_bytes(instructions)
            now = _now()
            sheet: Sheet = {
                "id": sheet_id,
                "name": name,
                "created": now,
                "updated": now,
                "pages": pages,
            }
            if folder is not None:
                sheet["folder"] = folder
            elif notebook is not None:
                sheet["notebook"] = notebook
            _atomic_write(building / "sheet.json", _dump(sheet))
            with contextlib.nullcontext() if caller_holds_lock else self._lock:
                building.rename(self.sheets / sheet_id)
                _fsync_dir(self.sheets)
        except Exception:
            shutil.rmtree(building, ignore_errors=True)
            raise

    # -- update a sheet in place from the inbox (agent ADR 0031) --------------

    def _scan_loop(self) -> None:
        while not self._stop.wait(self._scan_every):
            self.scan_updates()

    def scan_updates(self) -> None:
        """Apply every settled update folder and folder drop in the inbox, in name order;
        never raises."""
        try:
            entries = sorted(self.inbox.iterdir())
        except OSError:
            return
        damaged = False  # folders.json: logged once per scan, the drops wait
        for entry in entries:
            if not UPDATE_DIR.fullmatch(entry.name):
                if damaged or _reserved_drop(entry.name):
                    continue
                try:
                    drop = self._claim_drop(entry)
                except CorruptError:
                    damaged = True
                    log.warning("folders.json is damaged: folder drops wait in the inbox")
                    continue
                except OSError as exc:
                    log.warning("skipping inbox folder drop %s: %s", entry, exc)
                    continue
                if drop is not None:
                    self._import_drop(entry.name, *drop)
                continue
            try:
                if entry.is_symlink() or not entry.is_dir():
                    continue
                if time.time() - entry.stat().st_mtime < FRESH_SECONDS:
                    continue
                claimed = _unique(self.processing, entry.name)
                entry.rename(claimed)  # claimed first, so nothing applies twice
            except OSError as exc:
                log.warning("skipping inbox update %s: %s", entry, exc)
                continue
            self._update_one(claimed)

    # -- folder drops: new sheets into a named folder (agent ADR 0052) ---------

    def _claim_drop(self, entry: Path) -> tuple[Path, dict[Path, str]] | None:
        """Claim a settled folder drop into .processing/ and find or make the folder of each of
        its directory levels, under the lock so an HTTP create cannot make a duplicate. None
        when it waits or failed whole; then no folder was made."""
        if entry.is_symlink() or not entry.is_dir() or not _settled(entry):
            return None
        with self._lock:
            folders = self._read_folders()  # CorruptError: the drop stays untouched
            claimed = _unique_dir(self.processing, entry.name)
            entry.rename(claimed)
            if not stat.S_ISDIR(os.lstat(claimed).st_mode):  # swapped for a link since the check
                why = "not a regular folder"
            else:
                landing = self._landing(None)  # the open notebook (spec #183)
                tops = self._top_siblings(folders, effective_parents(folders), landing)
                try:
                    plan, made = _plan_drop(folders, claimed, tops, landing)
                except InvalidError as exc:
                    why = str(exc)
                else:  # folder drops are not capped, like root imports (agent ADR 0039)
                    if made:
                        self._write_folders([*folders, *made])
                    return claimed, plan
        log.warning("inbox folder drop %s failed: %s", entry.name, why)
        if stat.S_ISDIR(os.lstat(claimed).st_mode):
            _Failed(self.failed, entry.name).whole(claimed, why)
        else:  # moved as it is, never listed through
            _Failed(self.failed, entry.name).put(claimed, why)
        return None

    def _import_drop(self, drop: str, claimed: Path, plan: dict[Path, str]) -> None:
        """Import each file of a claimed drop on its own, level by level in name order, into
        its level's folder; each leaves the drop once its sheet is in sheets/ or it moved to
        failed, and each emptied level is removed."""
        self._import_level(drop, claimed, plan, _Failed(self.failed, drop, claimed))

    def _import_level(
        self, drop: str, level: Path, plan: dict[Path, str], failed: "_Failed"
    ) -> None:
        folder_id = plan[level]
        for entry in sorted(level.iterdir()):
            try:
                if not os.path.lexists(entry):  # a sidecar that went with its file
                    continue
                mode = os.lstat(entry).st_mode
                if entry in plan and stat.S_ISDIR(mode):
                    self._import_level(drop, entry, plan, failed)
                elif stat.S_ISDIR(mode) or _dot_entry(entry):
                    failed.put(entry, "not a sheet file", with_sidecar=True)
                elif not stat.S_ISREG(mode):
                    failed.put(entry, "not a regular file", with_sidecar=True)
                elif entry.name.endswith(SIDECAR):  # its file came first in name order
                    failed.put(entry, f"no file named {entry.name.removesuffix(SIDECAR)}")
                elif entry.suffix.lower() not in IMPORT_EXTS:
                    failed.put(entry, "not a sheet file", with_sidecar=True)
                else:
                    self._import_drop_file(entry, folder_id, failed)
            except OSError:
                log.exception("inbox folder drop %s: could not handle %s", drop, entry.name)
        try:
            level.rmdir()
        except OSError:
            log.exception("inbox folder drop %s: could not remove %s", drop, level)

    def _import_drop_file(self, entry: Path, folder_id: str, failed: "_Failed") -> None:
        sidecar = entry.with_name(entry.name + SIDECAR)
        instructions, bad = _read_sidecar(sidecar)
        work = Path(tempfile.mkdtemp(prefix=".tmp-", dir=self.data))
        name = entry.stem[:NAME_MAX].strip() or "Untitled"
        try:  # picture work outside the lock; only the final rename takes it
            if entry.suffix.lower() == ".pdf":
                backgrounds = self._rasterise(entry, work)
            else:
                backgrounds = [_image_background(entry, work)]
            self._build_sheet(
                name,
                backgrounds,
                entry,
                entry.suffix.lower(),
                folder=folder_id,
                instructions=instructions,
                caller_holds_lock=False,
            )
        except Exception as exc:
            log.warning("inbox folder drop: %s failed: %s", entry.name, exc)
            why = str(exc) if isinstance(exc, StoreError | OSError) else "internal error"
            failed.put(entry, why, with_sidecar=True)
            return
        finally:
            shutil.rmtree(work, ignore_errors=True)
        entry.unlink()
        if bad:
            failed.put(sidecar, bad)
        elif instructions is not None:
            sidecar.unlink()

    def _update_one(self, claimed: Path) -> None:
        match = UPDATE_DIR.fullmatch(claimed.name)
        assert match is not None  # noqa: S101
        sheet_id, tag = match[1], match[2]
        work = Path(tempfile.mkdtemp(prefix=".tmp-", dir=self.data))
        try:
            ops = _read_update(claimed)
            with self._lock:
                _plan_update(self._read_sheet(sheet_id), ops)
            images = self._prepare_update(claimed, ops, work)  # slow work, no lock
            with self._lock:
                new_ids = self._apply_update(sheet_id, ops, images)
            done = self.trash / f"{_trash_stamp()}-{sheet_id}-update-{tag}"
            shutil.move(claimed, _unique(self.trash, done.name))
            log.info("inbox update %s: %d ops applied, new pages %s", sheet_id, len(ops), new_ids)
        except (StoreError, OSError) as exc:
            log.warning("inbox update %s failed: %s", claimed.name, exc)
            self._fail_update(claimed, str(exc))
        except Exception:
            log.exception("inbox update %s failed", claimed.name)
            self._fail_update(claimed, "internal error")
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _fail_update(self, folder: Path, reason: str) -> None:
        """Move an update folder to inbox/failed/ with the reason inside it as reason.txt."""
        try:
            dest = _unique(self.failed, folder.name.removeprefix("."))
            shutil.move(folder, dest)
            while not _write_new(
                _unique_dir(dest, "reason.txt"), reason + "\n"
            ):  # never via a link
                pass
        except OSError:
            log.exception("could not move %s to failed", folder)

    def _prepare_update(self, folder: Path, ops: list[Json], work: Path) -> dict[int, Path]:
        """Rasterise or decode the picture of every add and replace op, outside the lock."""
        images: dict[int, Path] = {}
        for i, op in enumerate(ops):
            if "file" not in op:
                continue
            src, out = folder / op["file"], work / str(i)
            out.mkdir()
            if src.suffix.lower() == ".pdf":
                page = op.get("pdfPage", 1)
                images[i] = self._rasterise(src, out, page, page)[0]
            else:
                images[i] = _image_background(src, out)
        return images

    def _apply_update(self, sheet_id: str, ops: list[Json], images: dict[int, Path]) -> list[str]:
        """Apply the ops in order; the lock is held. Returns the new page ids."""
        sheet = self._read_sheet(sheet_id)
        _plan_update(sheet, ops)  # a page may have gone since the first check
        new_ids: list[str] = []
        for i, op in enumerate(ops):
            match op["op"]:
                case "add":
                    new_ids.append(self._insert_page(sheet, op.get("after"), images[i])["id"])
                case "replace":
                    new = self._insert_page(sheet, op["page"], images[i])
                    self._remove_page(sheet, op["page"])
                    self._move_position(sheet_id, op["page"], new["id"])
                    new_ids.append(new["id"])
                case _:
                    self._remove_page(sheet, op["page"])
        return new_ids

    def _move_position(self, sheet_id: str, old: str, new: str) -> None:
        """A saved position on a replaced page follows to the new page, same y."""
        path = self.sheets / sheet_id / "position.json"
        try:
            data = parse_json(read_regular(path))
        except (OSError, InvalidError):  # missing, damaged, or not a regular file
            return
        if isinstance(data, dict) and data.get("page") == old:
            _atomic_write(path, _dump({**data, "page": new}))

    def delete_sheet(self, sheet_id: str) -> None:
        with self._lock:
            if not self._sheet_dir(sheet_id).is_dir():  # even a damaged sheet can be deleted
                raise NotFoundError("not found")
            self._trash_sheet(sheet_id, _trash_stamp())

    def _trash_sheet(self, sheet_id: str, stamp: str) -> None:
        self._sheet_dir(sheet_id).rename(self.trash / f"{stamp}-{sheet_id}")


def _read_update(folder: Path) -> list[Json]:
    """Read and check the shape of an update folder's update.json; returns its ops."""
    path = folder / "update.json"
    if path.is_symlink() or not path.is_file():
        raise InvalidError("update.json is missing")
    if path.stat().st_size > UPDATE_JSON_MAX:
        raise InvalidError("update.json is over 256 KiB")
    body = parse_json(path.read_bytes())
    raw = body.get("ops") if isinstance(body, dict) else None
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_OPS:
        raise InvalidError(f"ops must be a list of 1 to {MAX_OPS}")
    return [_update_op(folder, op) for op in raw]


def _update_op(folder: Path, op: object) -> Json:
    if not isinstance(op, dict):
        raise InvalidError("an op must be an object")
    kind = op.get("op")
    out: Json = {"op": kind}
    if kind not in ("add", "replace", "delete"):
        raise InvalidError("op must be add, replace or delete")
    if kind != "add":
        if not _hex_id(op.get("page")):
            raise InvalidError("page must be a page id")
        out["page"] = op["page"]
    elif op.get("after") is not None:
        if not _hex_id(op["after"]):
            raise InvalidError("after must be a page id")
        out["after"] = op["after"]
    if kind == "delete":
        return out
    name = op.get("file")
    if not isinstance(name, str) or not UPDATE_FILE.fullmatch(name):
        raise InvalidError("file must be a plain file name")
    src = folder / name
    if src.suffix.lower() not in IMPORT_EXTS or src.is_symlink() or not src.is_file():
        raise InvalidError(f"{name} is not a .pdf, .png or .jpg file in the folder")
    if src.stat().st_size > UPDATE_FILE_MAX:
        raise InvalidError(f"{name} is over 50 MB")
    out["file"] = name
    if "pdfPage" in op:
        number = op["pdfPage"]
        if src.suffix.lower() != ".pdf" or not _is_int(number) or not 1 <= number <= MAX_PDF_PAGES:
            raise InvalidError("pdfPage must be a page number of a PDF file")
        out["pdfPage"] = number
    return out


def _plan_update(sheet: Sheet, ops: list[Json]) -> None:
    """Run the ops on the list of page ids alone: unknown pages and an empty sheet raise."""
    ids = [p["id"] for p in sheet["pages"]]
    for n, op in enumerate(ops):
        target = op.get("page", op.get("after"))
        if target is not None and target not in ids:
            raise InvalidError("page not in this sheet")
        at = ids.index(target) if target is not None else len(ids) - 1
        match op["op"]:
            case "add":
                ids.insert(at + 1, f"new{n}")
            case "replace":
                ids[at] = f"new{n}"
            case _:
                if len(ids) == 1:
                    raise InvalidError("a sheet needs at least one page")
                del ids[at]


def _young(path: Path) -> bool:
    """Modified less than FRESH_SECONDS ago: an agent may still be writing it."""
    return time.time() - os.lstat(path).st_mtime < FRESH_SECONDS


def _settled(folder: Path) -> bool:
    """A folder drop is settled when it and every entry at any depth are FRESH_SECONDS or
    older; links are not followed."""
    if _young(folder):
        return False
    for root, dirs, files in os.walk(folder):  # os.walk lists links but never enters them
        if any(_young(Path(root) / name) for name in [*dirs, *files]):
            return False
    return True


def _plan_drop(
    folders: list[Folder], claimed: Path, tops: list[Folder], notebook: str | None
) -> tuple[dict[Path, str], list[Folder]]:
    """The folder of each directory level of a claimed drop (its dot directories left out:
    they fail as entries), and the folders to make, top down (agent ADR 0057). The top level
    matches only `tops` (the open notebook's top-level folders) and a top folder made is
    stamped with `notebook`. Checks the whole tree first; InvalidError names the first level
    that cannot be placed."""
    parents = effective_parents(folders)
    top_ids = {f["id"] for f in tops}
    plan: dict[Path, str] = {}
    made: list[Folder] = []

    def place(path: Path, parent: str | None, level: int) -> None:
        name = path.name.strip()
        where = "" if level == 1 else f"{path.relative_to(claimed).as_posix()}: "
        if level > MAX_DEPTH:
            raise InvalidError(f"{where}folders nest at most {MAX_DEPTH} levels deep")
        if not 1 <= len(name) <= NAME_MAX:
            raise InvalidError(f"{where}a folder name must be 1..{NAME_MAX} characters")
        matches = [
            f
            for f in folders
            if parents[f["id"]] == parent
            and (parent is not None or f["id"] in top_ids)
            and _same_name(f["name"], name)
        ] + [f for f in made if f.get("parent") == parent and _same_name(f["name"], name)]
        if len(matches) > 1:
            raise InvalidError(
                f'{where}{len(matches)} folders are named "{name}"; rename one first'
            )
        if matches:
            folder = matches[0]
        else:
            folder = {"id": _new_id(), "name": name, "created": _now()}
            if parent is not None:
                folder["parent"] = parent
            elif notebook is not None:
                folder["notebook"] = notebook
            made.append(folder)
        plan[path] = folder["id"]
        for entry in sorted(path.iterdir()):
            if not _dot_entry(entry) and stat.S_ISDIR(os.lstat(entry).st_mode):
                place(entry, folder["id"], level + 1)

    place(claimed, None, 1)
    return plan, made


def _fail_leftovers(failed: "_Failed", drop: Path) -> None:
    """At start: every entry a claimed folder drop still holds, at any depth, goes to failed
    with its relative path; emptied levels are removed, deepest first, without recursion
    (agent ADR 0057)."""
    for root, dirs, files in os.walk(drop, topdown=False):  # links are listed, never entered
        level = Path(root)
        for name in sorted(files):
            failed.put(level / name, "interrupted by a restart")
        for name in sorted(dirs):
            if (level / name).is_symlink():  # a link to a folder is an entry, not a level
                failed.put(level / name, "interrupted by a restart")
        level.rmdir()


def _dot_entry(entry: Path) -> bool:
    """A dot name inside a drop, compared after trim as at the inbox root: never a level."""
    return entry.name.strip().startswith(".")


def _reserved_drop(name: str) -> bool:
    """failed, .processing and dot names keep their meaning: never a folder drop."""
    clean = name.strip().casefold()
    return clean.startswith(".") or clean in RESERVED_DROPS


def _write_copy_texts(building: Path, text: str | None, guide: bytes, ids: dict[str, str]) -> None:
    """A copy's instructions.md with its page ids mapped, and its carried guide when it has one."""
    if text is not None:
        for old, new in ids.items():
            text = text.replace(old, new)
        _atomic_write(building / "instructions.md", text.encode("utf-8"))
    if guide.strip():
        _atomic_write(building / GUIDE, guide)


def _read_sidecar(path: Path, cap: int = SIDECAR_MAX) -> tuple[bytes | None, str | None]:
    """(instructions, None) for a valid sidecar, (None, reason) for an invalid one, (None, None)
    when there is none. Valid: a regular file, at most cap bytes, UTF-8. A guide reads the same."""
    too_big = f"over {cap // 1024} KB"
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, None
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    if st.st_size > cap:
        return None, too_big
    try:
        data = read_regular(path)
        data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "not valid UTF-8"
    except OSError as exc:
        return None, str(exc)
    if len(data) > cap:  # grew since the lstat
        return None, too_big
    return data, None


def _write_new(path: Path, text: str) -> bool:
    """Create path and write text; False when anything, a link included, already has the name."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return True


def _unique_dir(folder: Path, name: str) -> Path:
    """folder/name, or folder/name-<6 hex> when that is taken (a dot in name is not a suffix)."""
    path = folder / name
    while os.path.lexists(path):
        path = folder / f"{name}-{secrets.token_hex(3)}"
    return path


class _Failed:
    """failed/<drop name>/ of one run of a folder drop, made at its first failed entry, with
    reason.txt holding one line per failed entry (agent ADR 0052). An entry below `base`, the
    claimed drop, keeps its path relative to it (agent ADR 0057)."""

    def __init__(self, root: Path, drop: str, base: Path | None = None) -> None:
        self.root, self.drop, self.base = root, drop, base
        self.folder: Path | None = None

    def _open(self, line: str) -> Path:
        """The run's failed folder with line added to its reason.txt, which is made first, new
        and never through a link, so no entry can take its name."""
        if self.folder is None:
            self.folder = _unique_dir(self.root, self.drop)
            self.folder.mkdir()
            if not _write_new(self.folder / "reason.txt", line):
                raise FileExistsError(self.folder / "reason.txt")
        else:
            fd = os.open(self.folder / "reason.txt", os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
            with os.fdopen(fd, "w", encoding="utf-8") as reasons:
                reasons.write(line)
        return self.folder

    def put(self, entry: Path, reason: str, *, with_sidecar: bool = False) -> None:
        """Move one entry here; with_sidecar moves the entry's sidecar too, as its file failed."""
        rel = entry.relative_to(self.base) if self.base else Path(entry.name)
        folder = self._open(f"{rel.as_posix()}: {reason}\n")
        if rel.parent.parts:  # levels made here by this run, never through a link
            for part in range(1, len(rel.parent.parts) + 1):
                level = folder.joinpath(*rel.parent.parts[:part])
                if not os.path.lexists(level):
                    level.mkdir()
                elif not stat.S_ISDIR(os.lstat(level).st_mode):
                    raise NotADirectoryError(level)
            folder = folder / rel.parent
        entry.rename(_unique(folder, entry.name))
        sidecar = entry.with_name(entry.name + SIDECAR)
        if with_sidecar and os.path.lexists(sidecar):
            self.put(sidecar, f"its file {entry.name} failed")

    def whole(self, claimed: Path, reason: str) -> None:
        """The whole drop failed: every entry moves, reason.txt has the one line."""
        folder = self._open(reason + "\n")
        for entry in claimed.iterdir():
            entry.rename(_unique(folder, entry.name))
        claimed.rmdir()


def _unique(folder: Path, name: str) -> Path:
    path = folder / name
    if path.exists():
        path = folder / f"{path.stem}-{secrets.token_hex(3)}{path.suffix}"
    return path


def _image_info(data: bytes) -> tuple[str, int, int]:
    """Return (extension, width, height) of a PNG or JPEG, reading only the headers."""
    if data.startswith(PNG_SIGNATURE) and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return "png", width, height
    if data.startswith(b"\xff\xd8"):
        i = 2
        while i + 9 <= len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker == 0xFF:
                i += 1
            elif marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD9:
                i += 2
            elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[i + 5 : i + 9])
                return "jpg", width, height
            else:
                i += 2 + struct.unpack(">H", data[i + 2 : i + 4])[0]
    raise StoreError("not a readable PNG or JPEG")


def _image_background(src: Path, work: Path) -> Path:
    if src.stat().st_size > MAX_IMAGE_BYTES:
        raise StoreError("image over 20 MB")
    data = src.read_bytes()
    ext, width, height = _image_info(data)
    if not 0 < width * height <= MAX_PIXELS:
        raise StoreError(f"image size {width}x{height} out of range")
    out = work / f"bg.{ext}"
    out.write_bytes(data)
    return out


MAX_OPS = 50
LAYOUT_OPS = ("add_page", "set_background", "draw_on")  # these may carry a layout
# On one page there is:
PAGE_OPS = ("set_background", "draw_on", "recolor", "set_hints", "set_sounds", "delete_page")
MAX_LAYOUT_ITEMS = 200
MAX_BOXES = 50
MAX_RECOLOR_AREA = 2 * 1240 * 1754  # per file: the pixel loop runs under the store lock
MAX_LINE_POINTS = 500
TEXT_MAX = 200
MAX_MEASURED_HINTS = 600  # hints on text items per changes file: each lays its line out again
MAX_SOUNDS = 600  # per changes file, set_sounds entries too: each may be a request to the voice
MAX_IMAGES = 10  # image items per changes file: each source is decoded under the store lock


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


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
        if not _is_int(size) or not 8 <= size <= 200:
            raise _fail("text size must be a whole number from 8 to 200")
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
        if not isinstance(points, list) or not 2 <= len(points) <= MAX_LINE_POINTS:
            raise _fail(f"a line needs 2 to {MAX_LINE_POINTS} points")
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
    if not isinstance(value, str) or not _valid_hint_text(value):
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
        if not all(map(_valid_box, boxes)):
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
    if not isinstance(say, str) or not _valid_say(say):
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
    if ("box" in sound or not keeps) and not _valid_box(sound.get("box")):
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


def _new_page(n: int) -> str:
    """Stands for the page the n-th op adds until it has an id; no page id looks like it."""
    return f"new page {n}"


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


def _without_photo_pages(sheet: Sheet) -> Sheet:
    """The sheet as other members may see it: its photo pages left out (agent ADR 0061)."""
    return {**sheet, "pages": [p for p in sheet["pages"] if p.get("photo") is not True]}


def _encode(image: Image.Image, *, photo: bool) -> bytes:
    """A drawn background as JPEG when it holds a photo (review N2), else PNG."""
    out = io.BytesIO()
    if photo:
        image.save(out, "JPEG", quality=PHOTO_QUALITY)
    else:
        image.save(out, "PNG")
    return out.getvalue()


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


def sniff_recording(head: bytes) -> str | None:
    """The recording extension the first bytes show: mp4 (ftyp box), webm (EBML) or ogg."""
    if head[4:8] == b"ftyp":
        return "m4a"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if head[:4] == b"OggS":
        return "ogg"
    return None


def photo_name(camera_id: str, photo_id: str) -> str:
    """A photo's file in the sheet folder; PHOTO_RE matches exactly these."""
    return f"photo-{camera_id}-{photo_id}.jpg"


def sniff_photo(head: bytes) -> str | None:
    """The picture type the first bytes show: jpeg, png or webp (review B3)."""
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == PNG_SIGNATURE:
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def _room_on(camera: Camera) -> None:
    if len(camera["photos"]) >= MAX_PHOTOS:
        raise ConflictError(f"This camera already holds {MAX_PHOTOS} photos: delete one first.")


def _receive(body: io.BufferedIOBase, length: int, tmp: Path, short: str) -> bytes:
    """Stream `length` bytes of an upload to a new dotfile; return its first 12 bytes."""
    with open(tmp, "xb") as out:  # noqa: PTH123  # exclusive: never through a link
        left, head = length, b""
        while left > 0:
            chunk = body.read(min(RECORDING_CHUNK, left))
            if not chunk:
                raise InvalidError(short)
            if len(head) < 12:
                head += chunk[: 12 - len(head)]
            out.write(chunk)
            left -= len(chunk)
        out.flush()
        os.fsync(out.fileno())
    return head


def _decode_picture(src: Path) -> Image.Image:
    """A picture decoded safely, upright: its size is checked against MAX_PIXELS before a pixel
    is decoded and a big JPEG decodes smaller (review S4). InvalidError when it cannot be read."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(src) as im:
                if im.width * im.height > MAX_PIXELS:
                    raise InvalidError(f"a photo can have at most {MAX_PIXELS} pixels")
                if im.format == "JPEG":
                    im.draft("RGB", (PHOTO_SIDE, PHOTO_SIDE))
                return ImageOps.exif_transpose(im)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Warning) as exc:
        raise InvalidError("the photo could not be read") from exc


def _photo_jpeg(src: Path, out: Path) -> tuple[int, int]:
    """Decode an uploaded picture and write it upright, at most PHOTO_SIDE on its long side, as a
    JPEG with no EXIF, GPS, XMP or ICC data (review S4); its size."""
    unreadable = "the photo could not be read"
    pic = _decode_picture(src)
    try:
        alpha = "A" in pic.mode or "transparency" in pic.info
        pic = pic.convert("RGBA" if alpha else "RGB")
        pic.thumbnail((PHOTO_SIDE, PHOTO_SIDE))  # never scales up
        if alpha:
            flat = Image.new("RGB", pic.size, "white")
            flat.paste(pic, mask=pic.getchannel("A"))
            pic = flat
        pic.info = {}  # Pillow carries a JPEG comment (and the like) through to save otherwise
        pic.save(out, "JPEG", quality=PHOTO_QUALITY)  # no exif, icc_profile or xmp passed
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Warning) as exc:
        raise InvalidError(unreadable) from exc
    return pic.size


def _recording_files(recorder_id: str) -> list[str]:
    """Every file a recorder's recording may leave in the sheet folder."""
    return [
        *(f"recording-{recorder_id}.{ext}" for ext in RECORDING_EXTS),
        f"transcript-{recorder_id}.json",
    ]


def _recording_name(folder: Path, recorder_id: str) -> str | None:
    """The recorder's recording on disk, a regular file; m4a wins, then webm, then ogg."""
    for ext in RECORDING_EXTS:
        if regular(folder / f"recording-{recorder_id}.{ext}"):
            return f"recording-{recorder_id}.{ext}"
    return None


def _read_transcript(path: Path) -> tuple[RecorderState, dict[str, Any]] | None:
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


def _trash_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _is_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _valid_page(page: object) -> bool:
    if not isinstance(page, dict):
        return False
    page_id, background = page.get("id"), page.get("background")
    return (
        isinstance(page_id, str)
        and bool(ID_RE.fullmatch(page_id))
        and (
            background is None
            or (isinstance(background, str) and bool(BG_RE.fullmatch(background)))
        )
        and isinstance(page.get("pngStale", False), bool)
    )


def _valid_sheet(sheet: object) -> TypeGuard[Sheet]:
    if not isinstance(sheet, dict):
        return False
    pages = sheet.get("pages")
    return (
        all(isinstance(sheet.get(key), str) for key in ("name", "created", "updated"))
        and isinstance(pages, list)
        and len(pages) > 0
        and all(_valid_page(page) for page in pages)
    )


def _valid_folder(folder: object) -> bool:
    return (
        isinstance(folder, dict)
        and all(isinstance(folder.get(key), str) for key in ("id", "name", "created"))
        and bool(ID_RE.fullmatch(folder["id"]))
    )


def _in_range(value: object, low: float, high: float) -> bool:
    return isinstance(value, int | float) and _is_number(value) and low <= value <= high


def _valid_points(points: object, width: int) -> TypeGuard[list[list[float]]]:
    return (
        isinstance(points, list)
        and 1 <= len(points) <= MAX_POINTS_PER_STROKE
        and all(isinstance(p, list) and len(p) == width and all(map(_is_number, p)) for p in points)
    )


def _has_control(text: str) -> bool:
    """A control, format, surrogate or line or paragraph separator character: not plain text."""
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def _in_page(v: object, top: int) -> TypeGuard[float]:
    return isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= top


def _valid_audio_item(item: object, pages: set[str]) -> AudioSpot | None:
    """One audio.json item without its file, or None when any field is wrong (agent ADR 0027)."""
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


def _valid_hint(item: object, pages: set[str]) -> Hint | None:
    """One hints.json item, its text trimmed, or None when any field is wrong (spec #200)."""
    if not isinstance(item, dict):
        return None
    item_id, page, boxes, text = (item.get(k) for k in ("id", "page", "boxes", "text"))
    if not (_hex_id(item_id) and isinstance(page, str) and page in pages):
        return None
    if not (isinstance(boxes, list) and 1 <= len(boxes) <= HINT_BOXES_MAX):
        return None
    if not (all(map(_valid_box, boxes)) and isinstance(text, str) and _valid_hint_text(text)):
        return None
    return {"id": item_id, "page": page, "boxes": boxes, "text": text.strip()}


def _valid_sound(item: object, pages: set[str]) -> Sound | None:
    """One sounds.json item without its clip, its words trimmed, or None when any field is wrong
    (spec #207)."""
    if not isinstance(item, dict):
        return None
    item_id, page, box, say = (item.get(k) for k in ("id", "page", "box", "say"))
    lang, side = item.get("lang", "de"), item.get("side", "right")
    if not (_hex_id(item_id) and isinstance(page, str) and page in pages and _valid_box(box)):
        return None
    if lang not in ("de", "en") or side not in ("left", "right"):
        return None
    sound: Sound = {"id": item_id, "page": page, "box": box, "lang": lang, "side": side}
    if say is not None:
        if not (isinstance(say, str) and _valid_say(say)):
            return None
        sound["say"] = say.strip()
    return sound


def _valid_say(say: str) -> bool:
    """1 to 300 characters once trimmed, on one line, with a letter or digit to speak, and no
    control or format character but the joiners. Code points that are no character (Cn) are out
    too: the voice's request is XML, which forbids some, and the service's answer to a broken
    one could count as an outage and pause the voice for everyone."""
    say = say.strip()
    plain = re.sub("[\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}]", "", say)
    if any(unicodedata.category(c) == "Cn" for c in plain):
        return False
    return len(say) <= SOUND_SAY_MAX and any(map(str.isalnum, plain)) and not _has_control(plain)


def _playable(sounds: list[Sound]) -> list[SoundView]:
    """The sounds with a clip, as replies carry them."""
    return [
        {"id": s["id"], "page": s["page"], "box": s["box"], "side": s["side"], "file": s["file"]}
        for s in sounds
        if "file" in s
    ]


def _valid_box(box: object) -> TypeGuard[list[float]]:
    """[x, y, w, h] in page units, inside the page and at least 8 by 8."""
    if not (isinstance(box, list) and len(box) == 4 and all(map(_is_number, box))):
        return False
    x, y, w, h = box
    inside = x >= 0 and y >= 0 and x + w <= PAGE_W and y + h <= PAGE_H
    return bool(inside and min(w, h) >= HINT_BOX_MIN)


def _valid_hint_text(text: str) -> bool:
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


# The room a recorder or camera panel takes, in page units right of and below its x, y, at the
# iPad's narrowest page (docs/page-app.md); the page app keeps each panel inside the page.
RECORDER_FOOTPRINT = (560.0, 340.0)
CAMERA_FOOTPRINT = (560.0, 220.0)
PANEL_GAP = 12.0  # between a panel and the marks moved off it
MARK_SIZE_DEFAULT, MARK_WIDTH_DEFAULT = 32.0, 4.0  # what the page app draws when a mark omits them


def _mark_box(mark: Json) -> tuple[float, float, float, float]:
    """A valid mark's bounding box as (left, top, right, bottom) in page units."""
    if mark["kind"] == "label":
        size = float(mark.get("size", MARK_SIZE_DEFAULT))
        # shortcut: 0.6 x size per code point overestimates Bengali (signs add no width), which
        # errs toward moving; measure with the font if that moves labels that sat beside a panel
        width = 0.6 * size * len(mark["text"])
        halo = max(4.0, size / 5) / 2  # the page app outlines labels
        x, y = mark["x"], mark["y"]
        return (x - halo, y - size - halo, x + width + halo, y + 0.3 * size + halo)
    half = float(mark.get("width", MARK_WIDTH_DEFAULT)) / 2
    xs = [p[0] for p in mark["points"]]
    ys = [p[1] for p in mark["points"]]
    return (min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half)


def _shift_mark(mark: Json, dy: float) -> Json:
    if mark["kind"] == "label":
        return {**mark, "y": mark["y"] + dy}
    return {**mark, "points": [[p[0], p[1] + dy, *p[2:]] for p in mark["points"]]}


def _clear_panels(
    marks: dict[str, list[Json]], panels: list[tuple[str, float, float, float, float]]
) -> dict[str, list[Json]]:
    """Marks moved off the opaque recorder and camera panels that would hide them (agent ADR
    0063): the marks under one panel move together, just below it, or above it when the page
    ends first; with room on neither side they stay as written. marks.json is not changed."""
    cleared: dict[str, list[Json]] = {}
    for page, written in marks.items():
        items = list(written)
        for on, px, py, w, h in panels:
            if on != page:
                continue
            left, top = max(0.0, min(px, PAGE_W - w)), max(0.0, min(py, PAGE_H - h))
            right, bottom = left + w, top + h
            under = [
                i
                for i, m in enumerate(items)
                if (b := _mark_box(m))[0] < right and b[2] > left and b[1] < bottom and b[3] > top
            ]
            if not under:
                continue
            boxes = [_mark_box(items[i]) for i in under]
            high, low = min(b[1] for b in boxes), max(b[3] for b in boxes)
            dy = bottom + PANEL_GAP - high
            if low + dy > PAGE_H:
                dy = top - PANEL_GAP - low
            if high + dy < 0:
                continue  # shortcut: no room on either side; a later panel may still overlap
            for i in under:
                items[i] = _shift_mark(items[i], dy)
        cleared[page] = items
    return cleared


def _valid_mark(item: object) -> Json | None:
    """Return a cleaned mark, or None when the item is invalid."""
    if not isinstance(item, dict):
        return None
    if item.get("kind") == "stroke":
        mark: Json = {"kind": "stroke", "points": item.get("points")}
        if not _valid_points(mark["points"], 2):
            return None
        if "width" in item:
            if not _in_range(item["width"], 1, 20):
                return None
            mark["width"] = item["width"]
        return mark
    if item.get("kind") == "label":
        text = item.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_LABEL:
            return None
        if not (_is_number(item.get("x")) and _is_number(item.get("y"))):
            return None
        mark = {"kind": "label", "x": item["x"], "y": item["y"], "text": text}
        if "size" in item:
            if not _in_range(item["size"], 0, MAX_LABEL) or item["size"] == 0:
                return None
            mark["size"] = item["size"]
        return mark
    return None


def _validate_text(item: object) -> TextItem:
    """A text item as stored: shape and values; coordinate ranges are checked on write only."""
    if not isinstance(item, dict) or item.get("color") not in COLORS:
        raise InvalidError("text color must be black, blue or red")
    size = item.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size not in TEXT_SIZES:
        raise InvalidError("text size must be 24, 32 or 44")
    x, y, text = item.get("x"), item.get("y"), item.get("text")
    if not (_is_number(x) and _is_number(y)):
        raise InvalidError("text x and y must be numbers")
    if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT:
        raise InvalidError(f"text must be 1..{MAX_TEXT} characters")
    if _has_control(text.replace(ZWJ, "")):
        raise InvalidError("text must be one line without control, format or separator characters")
    return {
        "id": item.get("id", ""),
        "kind": "text",
        "color": item["color"],
        "size": size,
        "x": item["x"],
        "y": item["y"],
        "text": text,
    }


def _validate_item(item: object) -> Item:
    kind = item.get("kind") if isinstance(item, dict) else None
    if kind == "text":
        return _validate_text(item)
    if kind not in (None, "stroke"):
        raise InvalidError("item kind must be stroke or text")
    return _validate_stroke(item)


def _is_text(item: Item) -> TypeGuard[TextItem]:
    return "text" in item


def _point_count(item: Item) -> int:
    return 0 if _is_text(item) else len(cast(Stroke, item)["points"])


def _validate_stroke(stroke: object) -> Stroke:
    if not isinstance(stroke, dict) or stroke.get("color") not in COLORS:
        raise InvalidError("stroke color must be black, blue or red")
    width = stroke.get("width")
    if not _in_range(width, 1, 20):
        raise InvalidError("stroke width must be a number 1..20")
    points = stroke.get("points")
    if not _valid_points(points, 3):
        raise InvalidError(f"stroke points must be 1..{MAX_POINTS_PER_STROKE} [x, y, pressure]")
    clean: Stroke = {"id": "", "color": stroke["color"], "width": stroke["width"], "points": points}
    if "id" in stroke:
        clean["id"] = stroke["id"]
    return clean


def _validate_strokes(body: object) -> list[Item]:
    strokes = body.get("strokes") if isinstance(body, dict) else None
    if not isinstance(strokes, list) or len(strokes) > MAX_STROKES:
        raise InvalidError(f"strokes must be a list of at most {MAX_STROKES}")
    total = 0
    clean: list[Item] = []
    for stroke in strokes:
        checked = _validate_item(stroke)
        total += _point_count(checked)
        if total > MAX_POINTS_TOTAL:
            raise InvalidError(f"at most {MAX_POINTS_TOTAL} points in total")
        clean.append(checked)
    return clean


def _apply(ink: Ink, op: Json) -> bool:
    """Apply an op to the ink in memory; False when it changes nothing (resend, unknown id)."""
    if op["type"] == "erase":
        index = next((i for i, s in enumerate(ink["strokes"]) if s["id"] == op["id"]), None)
        if index is None:
            return False
        del ink["strokes"][index]
        ink["erased"] = [*ink["erased"], op["id"]][-MAX_REMEMBERED:]
        return True
    stroke: Item = op["stroke"]
    if op["type"] == "restore":
        if stroke["id"] not in ink["erased"]:
            return False
        ink["erased"].remove(stroke["id"])
    elif stroke["id"] in ink["erased"] or any(s["id"] == stroke["id"] for s in ink["strokes"]):
        return False
    total = sum(_point_count(s) for s in ink["strokes"]) + _point_count(stroke)
    if len(ink["strokes"]) >= MAX_STROKES or total > MAX_POINTS_TOTAL:
        raise InvalidError("page is full: erase some ink or start a new page")
    ink["strokes"].append(stroke)  # a restored stroke is drawn last, on every device too
    return True


def _hex_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(ID_RE.fullmatch(value))


def _fraction(value: object) -> bool:
    """A real number from 0 to 1 (a bool is not one)."""
    return isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 1


def _is_ids(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(_hex_id(i) for i in value)


def _parse_op(msg: object) -> tuple[str, Json]:
    """Validate an op from a device; returns (op id, the op as forwarded, fields rebuilt)."""
    if not isinstance(msg, dict) or msg.get("type") not in OP_TYPES:
        raise InvalidError("expected an add, erase or restore op")
    op_id, page_id = msg.get("op"), msg.get("page")
    if not _hex_id(op_id) or not _hex_id(page_id):
        raise InvalidError("op and page must be 12 lowercase hex characters")
    if msg["type"] == "erase":
        if not _hex_id(msg.get("id")):
            raise InvalidError("stroke id must be 12 lowercase hex characters")
        return op_id, {"type": "erase", "page": page_id, "id": msg["id"]}
    return op_id, {"type": msg["type"], "page": page_id, "stroke": _op_item(msg.get("stroke"))}


def _op_item(item: object) -> Item:
    """An item arriving in an op: stored-ink rules plus coordinate ranges."""
    if not isinstance(item, dict) or not _hex_id(item.get("id")):
        raise InvalidError("stroke id must be 12 lowercase hex characters")
    clean = _validate_item(item)
    if _is_text(clean):
        if not (-PAGE_W <= clean["x"] <= 2 * PAGE_W and -PAGE_H <= clean["y"] <= 2 * PAGE_H):
            raise InvalidError("text out of range")
        return clean
    return _check_stroke_range(cast(Stroke, clean))


def _op_stroke(stroke: object) -> Stroke:
    """A stroke arriving in a draw: stroke only, with the op's coordinate and pressure ranges."""
    if not isinstance(stroke, dict) or not _hex_id(stroke.get("id")):
        raise InvalidError("stroke id must be 12 lowercase hex characters")
    return _check_stroke_range(_validate_stroke(stroke))


def _check_stroke_range(clean: Stroke) -> Stroke:
    for x, y, pressure in clean["points"]:
        if not (-PAGE_W <= x <= 2 * PAGE_W and -PAGE_H <= y <= 2 * PAGE_H and 0 <= pressure <= 1):
            raise InvalidError("point out of range")
    return clean


def parse_draw(msg: object) -> Json:
    """Validate a draw (new points of a stroke being written); rebuilt from its fields only."""
    if not isinstance(msg, dict) or msg.get("type") != "draw":
        raise InvalidError("expected a draw message")
    page_id, first, points = msg.get("page"), msg.get("first"), msg.get("points")
    if not _hex_id(page_id):
        raise InvalidError("page must be 12 lowercase hex characters")
    if (
        not isinstance(first, int)
        or isinstance(first, bool)
        or not 0 <= first < MAX_POINTS_PER_STROKE
    ):
        raise InvalidError("first must be a point index")
    if not isinstance(points, list) or len(points) > DRAW_MAX_POINTS:
        raise InvalidError(f"at most {DRAW_MAX_POINTS} points per draw")
    if first + len(points) > MAX_POINTS_PER_STROKE:
        raise InvalidError("stroke too long")
    part = _op_stroke(
        {
            "id": msg.get("id"),
            "color": msg.get("color"),
            "width": msg.get("width"),
            "points": points,
        }
    )
    return {
        "type": "draw",
        "page": page_id,
        "id": part["id"],
        "color": part["color"],
        "width": part["width"],
        "first": first,
        "points": part["points"],
    }


def stroke_id(stroke: Json, occurrence: int) -> str:
    """Deterministic id for a stroke saved before ids existed (also computed by the page app)."""
    key = json.dumps(
        [stroke["color"], stroke["width"], stroke["points"]],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(f"{key}#{occurrence}".encode()).hexdigest()[:12]


def _id_list(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(_hex_id(v) for v in value):
        raise InvalidError("id lists must hold 12-hex ids")
    return value


def _validate_ink(raw: object) -> Ink:
    strokes = _validate_strokes(raw)
    if not isinstance(raw, dict):  # already refused by _validate_strokes; narrows the type
        raise InvalidError("ink must be an object")
    rev = raw.get("rev", 0)
    if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
        raise InvalidError("rev must be a whole number")
    seen: dict[str, int] = {}
    for stroke, given in zip(strokes, raw["strokes"], strict=True):
        if "id" in given:
            if not _hex_id(given["id"]):
                raise InvalidError("stroke id must be 12 lowercase hex characters")
            stroke["id"] = given["id"]
        elif _is_text(stroke):
            raise InvalidError("a text item needs an id")
        else:
            old = cast(Stroke, stroke)
            key = json.dumps([old["color"], old["width"], old["points"]])
            seen[key] = seen.get(key, -1) + 1
            stroke["id"] = stroke_id(dict(old), seen[key])
    return {
        "strokes": strokes,
        "erased": _id_list(raw.get("erased")),
        "ops": _id_list(raw.get("ops")),
        "rev": rev,
    }
