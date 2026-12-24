"""What every module on a sheet folder shares: the errors, safe reads of its files, JSON and the
checks of plain values. It imports nothing of inkpad."""

import errno
import json
import logging
import math
import os
import re
import secrets
import stat
import unicodedata
from pathlib import Path
from typing import Any, BinaryIO, NotRequired, TypedDict, TypeGuard

log = logging.getLogger("inkpad")

Json = dict[str, Any]

ID_RE = re.compile(r"[0-9a-f]{12}")
PAGE_W, PAGE_H = 1240, 1754


class Page(TypedDict):
    id: str
    background: str | None  # sheet.json from before the server PNG may also hold pngStale
    photo: NotRequired[bool]  # its background holds a photo, the writer's own (agent ADR 0061)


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


_malformed: dict[Path, int] = {}  # path -> mtime of the malformed version last logged


def warn_malformed(path: Path, why: str) -> None:
    """Log a malformed marks or audio file once per version; the live push rereads it."""
    try:
        mtime = os.lstat(path).st_mtime_ns
    except OSError:
        mtime = -1
    if _malformed.get(path) != mtime:
        _malformed[path] = mtime
        log.warning("ignoring malformed marks %s: %s", path, why)


def _reject_constant(token: str) -> float:
    raise ValueError(f"{token} is not valid JSON")


def parse_json(raw: bytes) -> object:
    """Parse JSON, rejecting NaN and Infinity; any failure is an InvalidError."""
    try:
        return json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise InvalidError("invalid JSON") from exc


def _is_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_control(text: str) -> bool:
    """A control, format, surrogate or line or paragraph separator character: not plain text."""
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def _hex_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(ID_RE.fullmatch(value))


def _new_id() -> str:
    return secrets.token_hex(6)
