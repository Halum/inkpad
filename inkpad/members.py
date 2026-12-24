"""Members: the registry, member keys, login sessions and the first start (agent ADR 0032).

The data root holds members.json (one entry per member: id, name, admin flag, key hash) and
sessions.json (the hash of each login's token with its member, expiry and device type). The server
and the terminal command both write them, so every writer takes an exclusive lock on members.lock
and rereads the file before changing it. Each member's data lives in spaces/<member id>, served by
that member's own Store and Agent (agent ADR 0033).
"""

import argparse
import contextlib
import fcntl
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import shutil
import sys
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

from inkpad import speak, transcribe
from inkpad.agent import Agent, LimitError
from inkpad.base import (
    CorruptError,
    InvalidError,
    Json,
    NotFoundError,
    NotRegularError,
    QuotaError,
    StoreError,
    UnauthorizedError,
    _new_id,
)
from inkpad.placed import Photo
from inkpad.store import (
    MB,
    UPDATE_SCAN_SECONDS,
    Limits,
    Store,
    _atomic_write,
    _dump,
    _trash_stamp,
)

log = logging.getLogger("inkpad")

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no i, l, o, 0 or 1: easy to read out and type
KEY_LENGTH = 24
SESSION_SECONDS = 90 * 24 * 3600
REFRESH_SECONDS = 3600  # a session's expiry is moved on at most once an hour
REGISTRY = "members.json"
SESSIONS = "sessions.json"
LOCK = "members.lock"
FIRST_KEY = "first-admin-key.txt"
SPACES = "spaces"
CLAUDE = "claude"  # claude/<member id>: each member's Claude folder, outside every space
MOVED = ("sheets", "trash", "inbox", "folders.json", "order.json")  # into the admin space
COOKIE = "inkpad_session"
# What a page may say its device is (agent ADR 0035): the type only, no browser string or model.
DEVICES = ("iPad", "iPhone", "Android", "Mac", "Windows", "Linux", "Other")
NAME_MAX = 40
ID_NAME = re.compile("[0-9a-f]{12}")
DEBUG = "debug"  # debug logs: data/debug/<member id>/ and its flags/, pruned per member
PRIVATE = 0o600  # the registry and the sessions hold only hashes, still for the server's user only
BERLIN = ZoneInfo("Europe/Berlin")  # Ask Claude's day (spec #87): it resets at Berlin midnight
DAILY_RUNS = 50  # Ask Claude runs per Berlin day of a member who is not the admin
RUNS_AT_ONCE = 10  # Ask Claude runs going on at once on the whole server
WEEK = 7  # Berlin days the registry keeps run counts for: today and the six before
DAILY_REFUSAL = (
    f"You have used your {DAILY_RUNS} Ask Claude runs for today. They start again at midnight,"
    " Berlin time."
)
BUSY_REFUSAL = f"Claude is busy: {RUNS_AT_ONCE} runs are going on right now. Try again in a minute."


class Session(NamedTuple):
    member: str
    refreshed: bool  # the expiry moved on: the cookie is sent again with a fresh Max-Age


def new_key() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(KEY_LENGTH))


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


@contextlib.contextmanager
def _locked(root: Path) -> Iterator[None]:
    """The exclusive lock every writer of the registry or the sessions holds."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / LOCK).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _read(path: Path) -> Json:
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise TypeError(f"{path} is not a JSON object")
    return data


def _members(root: Path) -> list[Json]:
    return list(_read(root / REGISTRY).get("members", []))


def _sessions(root: Path) -> dict[str, Json]:
    return dict(_read(root / SESSIONS).get("sessions", {}))


def _write_sessions(root: Path, sessions: dict[str, Json]) -> None:
    _atomic_write(root / SESSIONS, _dump({"sessions": sessions}), PRIVATE)


def _iso(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _week(now: float) -> list[str]:
    """The Berlin days counted as the last 7, today first, as YYYY-MM-DD."""
    today = datetime.fromtimestamp(now, BERLIN).date()
    return [(today - timedelta(days=back)).isoformat() for back in range(WEEK)]


def _stamp(root: Path, member_id: str, now: float, *, ask: bool = False) -> None:
    """Record a visit, or an Ask Claude run, in the member's trace stats; the lock is held. The
    stats are only these (spec #87): last visit, last Ask Claude, runs per Berlin day (the last 7
    days) and lifetime runs."""
    members = _members(root)
    member = next((m for m in members if m["id"] == member_id), None)
    if member is None:
        return  # removed meanwhile
    if ask:
        week = _week(now)
        runs = {day: int(n) for day, n in dict(member.get("runs", {})).items() if day in week}
        runs[week[0]] = runs.get(week[0], 0) + 1
        member.update(lastAsk=_iso(now), runs=runs, lifetime=int(member.get("lifetime", 0)) + 1)
    else:
        member["lastVisit"] = _iso(now)
    _atomic_write(root / REGISTRY, _dump({"members": members}), PRIVATE)


def stats(root: Path, now: float) -> list[Json]:
    """Every member with the trace stats the admin page shows (never the key hash), and the
    member's live logins in sessions.json: how many (devices) and of which type (deviceTypes)."""
    root = root.resolve()
    week = _week(now)
    devices: dict[str, Counter[str]] = defaultdict(Counter)
    for s in _sessions(root).values():
        if float(s.get("expires", 0)) > now:
            devices[str(s.get("member"))][str(s.get("device", "unknown"))] += 1
    found = []
    for m in _members(root):
        runs = dict(m.get("runs", {}))
        found.append(
            {
                "id": str(m["id"]),
                "name": str(m["name"]),
                "admin": bool(m.get("admin")),
                "lastVisit": m.get("lastVisit"),
                "lastAsk": m.get("lastAsk"),
                "today": int(runs.get(week[0], 0)),
                "week": sum(int(runs.get(day, 0)) for day in week),
                "lifetime": int(m.get("lifetime", 0)),
                "devices": devices[str(m["id"])].total(),
                "deviceTypes": dict(sorted(devices[str(m["id"])].items())),
            }
        )
    return found


def claude_projects(environ: Mapping[str, str]) -> Path:
    """Where Claude Code keeps session transcripts, one folder per working directory."""
    config = environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(config) / "projects"


def _project_dir(projects: Path, cwd: Path) -> Path:
    # ponytail: Claude Code's folder name for a working directory; very long paths (over 200
    # characters) get a hashed name there and are not moved, fine for the paths in use.
    return projects / re.sub("[^A-Za-z0-9]", "-", str(cwd))


def setup(root: Path, environ: Mapping[str, str] = os.environ) -> str | None:
    """First start: make the admin, move the existing data into the admin's space, write the
    first key to a file only the server's user can read, and return it. With a registry present
    it does nothing and returns None."""
    root = root.resolve()
    with _locked(root):
        if (root / REGISTRY).exists():
            return None
        spaces = root / SPACES
        found = [p for p in spaces.iterdir() if p.is_dir()] if spaces.is_dir() else []
        member_id = found[0].name if len(found) == 1 else _new_id()  # resumes a cut-off start
        space = spaces / member_id
        space.mkdir(parents=True, exist_ok=True)
        for name in MOVED:
            if (root / name).exists():
                (root / name).rename(space / name)
        projects = claude_projects(environ)
        sheets = space / "sheets"
        for sheet in sorted(sheets.iterdir()) if sheets.is_dir() else []:
            old = _project_dir(projects, root / "sheets" / sheet.name)
            new = _project_dir(projects, sheet)
            if old.is_dir() and not new.exists():
                old.rename(new)  # the sheet's Claude session keeps resuming
        if (root / "agent-tokens.json").exists():  # retired with the agent key
            (root / "trash").mkdir(exist_ok=True)
            (root / "agent-tokens.json").rename(
                root / "trash" / f"{_trash_stamp()}-agent-tokens.json"
            )
        key = new_key()
        fd = os.open(root / FIRST_KEY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (key + "\n").encode())
        finally:
            os.close(fd)
        admin = {"id": member_id, "name": "Admin", "admin": True, "keyHash": _hash(key)}
        _atomic_write(root / REGISTRY, _dump({"members": [admin]}), PRIVATE)
        return key


def _move_transcripts(sheets: Path, config: Path, environ: Mapping[str, str] = os.environ) -> None:
    """Sheets' Claude transcripts still in the server user's own Claude folder move into the
    member's, where walled runs keep them, so the sheets' sessions keep resuming (ADR 0036)."""
    old, new = claude_projects(environ), config / "projects"
    for sheet in sorted(sheets.iterdir()) if sheets.is_dir() else []:
        here, there = _project_dir(old, sheet), _project_dir(new, sheet)
        if here.is_dir() and not there.exists():
            new.mkdir(parents=True, exist_ok=True)
            shutil.move(here, there)


def admin_space(root: Path) -> Path:
    root = root.resolve()
    admin = next(m for m in _members(root) if m.get("admin"))
    return root / SPACES / str(admin["id"])


def _find(members: list[Json], who: str | None) -> Json:
    """A member by id, else by name (any case); the admin when who is None."""
    if who is None:
        return next(m for m in members if m.get("admin"))
    wanted = who.strip().casefold()
    for field in ("id", "name"):  # ids first, so a name can never hide another member's id
        for member in members:
            if str(member[field]).casefold() == wanted:
                return member
    raise LookupError(f"no member {who!r}")


def _drop_sessions(root: Path, member_id: str) -> None:
    """End every login of the member; open sockets close at their next check (0.5 s)."""
    sessions = {h: s for h, s in _sessions(root).items() if s.get("member") != member_id}
    _write_sessions(root, sessions)


def add_member(root: Path, name: str) -> str:
    """A new member with an empty space; returns the key, shown once."""
    return str(new_member(root, name)["key"])


def _clean_name(name: object) -> str:
    """A member's name with its spaces collapsed, refused unless 1 to NAME_MAX characters and
    unlike a member id."""
    clean = " ".join(name.split()) if isinstance(name, str) else ""
    if not clean or len(clean) > NAME_MAX:
        raise ValueError(f"a name is 1 to {NAME_MAX} characters")
    if ID_NAME.fullmatch(clean.casefold()):
        raise ValueError("a name may not look like a member id (12 hex characters)")
    return clean


def _refuse_taken(members: list[Json], name: str, member_id: str | None = None) -> None:
    """Names are unique ignoring case; the member member_id may keep its own."""
    if any(str(m["name"]).casefold() == name.casefold() and m["id"] != member_id for m in members):
        raise ValueError(f"there is already a member named {name!r}")


def new_member(root: Path, name: object) -> Json:
    """A new member with an empty space: its id, name and key (the key is shown once)."""
    root = root.resolve()
    clean = _clean_name(name)
    with _locked(root):
        members = _members(root)
        _refuse_taken(members, clean)
        key = new_key()
        member = {"id": _new_id(), "name": clean, "admin": False, "keyHash": _hash(key)}
        (root / SPACES / str(member["id"]) / "inbox").mkdir(parents=True)  # ready for drops
        _atomic_write(root / REGISTRY, _dump({"members": [*members, member]}), PRIVATE)
        return {"id": member["id"], "name": clean, "key": key}


def rename_member(root: Path, who: str, name: object) -> Json:
    """Give the member (by id or name) a new name under the Add member rules; only the name
    changes: key, sessions, space and stats stay. Returns the member's id, name and admin flag."""
    root = root.resolve()
    clean = _clean_name(name)
    with _locked(root):
        members = _members(root)
        member = _find(members, who)
        _refuse_taken(members, clean, str(member["id"]))
        member["name"] = clean
        _atomic_write(root / REGISTRY, _dump({"members": members}), PRIVATE)
        return {"id": str(member["id"]), "name": clean, "admin": bool(member.get("admin"))}


def replace_key(root: Path, who: str | None = None) -> str:
    """A new key for the member (by id or name, the admin by default); the old key and every
    session of that member end."""
    root = root.resolve()
    with _locked(root):
        members = _members(root)
        member = _find(members, who)
        key = new_key()
        member["keyHash"] = _hash(key)
        _atomic_write(root / REGISTRY, _dump({"members": members}), PRIVATE)
        _drop_sessions(root, str(member["id"]))
        return key


def remove_member(root: Path, who: str) -> Path:
    """Remove a member (never the admin): sessions end, the space and the member's Claude folder
    move to the data root's trash (named by id, never by name). Returns where the space went."""
    root = root.resolve()
    with _locked(root):
        members = _members(root)
        member = _find(members, who)
        if member.get("admin"):
            raise ValueError("the admin cannot be removed")
        member_id = str(member["id"])
        _atomic_write(
            root / REGISTRY,
            _dump({"members": [m for m in members if m is not member]}),
            PRIVATE,
        )
        _drop_sessions(root, member_id)
        (root / "trash").mkdir(exist_ok=True)
        stamp = _trash_stamp()
        moved = root / "trash" / f"{stamp}-space-{member_id}"
        space = root / SPACES / member_id
        if space.exists():
            space.rename(moved)
        claude = root / CLAUDE / member_id  # their session transcripts (agent ADR 0036)
        if claude.exists():
            claude.rename(root / "trash" / f"{stamp}-claude-{member_id}")
        return moved


def registry(root: Path) -> list[Json]:
    """Every member: id, name and admin flag (never the key hash)."""
    return [
        {"id": str(m["id"]), "name": str(m["name"]), "admin": bool(m.get("admin"))}
        for m in _members(root.resolve())
    ]


def limits_from_env(environ: Mapping[str, str]) -> Limits:
    """The size cap on every member's space but the admin's, from INKPAD_MEMBER_SPACE_MB
    (agent ADR 0039)."""
    return Limits(int(environ.get("INKPAD_MEMBER_SPACE_MB", Limits().space_mb)))


def _hidden[T](
    read: Callable[[], T], hide: tuple[type[Exception], ...] = (StoreError, OSError)
) -> T:
    """Read from the admin's public set: any failure there (a damaged sheet.json, a file gone
    meanwhile) is a plain not found, so nothing tells a member that an id exists. A cap of the
    member's own space is theirs to see."""
    try:
        return read()
    except QuotaError:
        raise
    except hide as exc:
        raise NotFoundError("not found") from exc


# A copy hides only what can go wrong on the admin's side: a write error in the member's own
# space (a full disk, a permission) is a server error, never a missing sheet (issue #97).
SOURCE_GONE = (NotFoundError, CorruptError, FileNotFoundError, NotRegularError)


class Spaces:
    """One Store and one Agent per member, each rooted at spaces/<member id>. A watcher rereads
    the registry every update_scan seconds: a member added meanwhile gets their space opened (so
    their inbox and update drops are scanned), a removed member's runs are cancelled and their
    store closed."""

    def __init__(
        self,
        root: Path,
        *,
        command: list[str] | None = None,
        timeout: float = 900.0,
        pdftoppm: str | None = None,
        pdf_timeout: float = 120.0,
        update_scan: float = UPDATE_SCAN_SECONDS,
        clock: Callable[[], float] = time.time,
        env_file: Path | None = None,
        limits: Limits = Limits(),  # noqa: B008  # an immutable tuple
        transcribe_command: list[str] | None = None,
        transcribe_model: Path = transcribe.MODEL,
        transcribe_timeout: float = 900.0,
        speech_command: list[str] | None = None,
        speech_timeout: float = speak.TIMEOUT,
        speech_pause: float = speak.PAUSE,
    ) -> None:
        self.root = root.resolve()
        self.limits = limits  # the caps on every space but the admin's (agent ADR 0039)
        self.env_file = env_file  # the server's .env, where Ask Claude's login token is
        self.clock = clock  # Ask Claude's Berlin day and the stats; tests move it
        self._asking = threading.Lock()  # one limit check and start at a time
        self._camera_news = threading.Lock()  # one camera message read and sent at a time
        self._sound_news = threading.Lock()  # and one sounds message
        self.command = command
        self.timeout = timeout
        self.pdftoppm, self.pdf_timeout, self.update_scan = pdftoppm, pdf_timeout, update_scan
        # (member id, sheet id, state, reply), called with no lock held; the socket sets it
        self.listener: Callable[[str, str, str, Json | None], None] | None = None
        # (member id, sheet id, recorder, camera, hints or sounds message), called with no lock
        # held but _camera_news or _sound_news, so it must only queue; the socket sets it
        self.recorder_listener: Callable[[str, str, Json], None] | None = None
        self.transcriber = transcribe.Transcriber(
            transcribe_command, model=transcribe_model, timeout=transcribe_timeout
        )
        self.transcriber.listener = self._recorder_changed
        # None: speech is off, no clip is made and no words leave the server (agent ADR 0073)
        self.speaker = speak.Speaker(speech_command, timeout=speech_timeout, pause=speech_pause)
        self.speaker.listener = self._sounds_changed
        self._lock = threading.Lock()
        self._open: dict[str, tuple[Store, Agent]] = {}
        self._members: dict[str, Json] = {}
        self._stamp: tuple[int, int] | None = None
        self._move_admin_debug_logs()
        with self._lock:
            self._current()
            opened = dict(self._open)
        for member_id, (store, _) in opened.items():
            self._resume(member_id, store)
        self._stop = threading.Event()
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()

    def store(self, member_id: str) -> Store:
        return self._get(member_id)[0]

    def agent(self, member_id: str) -> Agent:
        return self._get(member_id)[1]

    def ask(self, member_id: str, sheet_id: str, body: object) -> str:
        """Start an Ask Claude run within the limits (spec #87): at most RUNS_AT_ONCE runs on the
        server and DAILY_RUNS per Berlin day for a member who is not the admin. Past either the
        ask is refused at once (LimitError) and nothing is queued; a started run is counted."""
        agent = self.agent(member_id)
        self.store(member_id).check_room()  # a full space takes no run: Claude writes there
        with self._asking:
            with self._lock:
                agents = [a for _, a in self._open.values()]
            if sum(a.running() for a in agents) >= RUNS_AT_ONCE:
                raise LimitError(BUSY_REFUSAL)
            now = self.clock()
            if not self.profile(member_id)["admin"]:
                entry = next((m for m in _members(self.root) if m["id"] == member_id), {})
                if int(dict(entry.get("runs", {})).get(_week(now)[0], 0)) >= DAILY_RUNS:
                    raise LimitError(DAILY_REFUSAL)
            state = agent.ask(sheet_id, body)
            with _locked(self.root):
                _stamp(self.root, member_id, now, ask=True)
        return state

    def save_recording(
        self,
        member_id: str,
        sheet_id: str,
        recorder_id: str,
        *,
        lang: str,
        ext: str,
        body: io.BufferedIOBase,
        length: int,
    ) -> str:
        """Store an uploaded recording and queue its transcription; past the member's pending
        transcriptions the upload is refused (LimitError) and nothing is kept (spec #113)."""
        store = self.store(member_id)
        self.transcriber.reserve(member_id)
        try:
            record = store.save_recording(
                sheet_id, recorder_id, lang=lang, ext=ext, body=body, length=length
            )
        except BaseException:
            self.transcriber.release(member_id)
            raise
        job = transcribe.Job(member_id, store, sheet_id, recorder_id, str(record["recorded"]))
        news = transcribe.message(sheet_id, recorder_id, record)
        self._recorder_changed(member_id, sheet_id, news)  # before the job can end and say so
        self.transcriber.add(job)
        return str(record["state"])

    def save_photo(
        self,
        member_id: str,
        sheet_id: str,
        camera_id: str,
        *,
        kind: str,
        body: io.BufferedIOBase,
        length: int,
    ) -> Photo:
        """Store an uploaded photo and tell the member's devices on the sheet the camera's photos
        (the socket's camera message, review S10); it starts nothing else (story 19)."""
        photo = self.store(member_id).save_photo(
            sheet_id, camera_id, kind=kind, body=body, length=length
        )
        self._camera_changed(member_id, sheet_id, camera_id)
        return photo

    def delete_photo(self, member_id: str, sheet_id: str, camera_id: str, photo_id: str) -> None:
        """Move a photo to the trash and tell the member's devices on the sheet."""
        self.store(member_id).delete_photo(sheet_id, camera_id, photo_id)
        self._camera_changed(member_id, sheet_id, camera_id)

    def _camera_changed(self, member_id: str, sheet_id: str, camera_id: str) -> None:
        """Send the camera's photos as they are now. Read and sent under one lock, so an upload
        and a delete at the same time cannot leave a device with the older list."""
        with self._camera_news, contextlib.suppress(NotFoundError):  # gone meanwhile: no news
            photos = self.store(member_id).camera_photos(sheet_id, camera_id)
            message: Json = {"type": "camera", "id": camera_id, "photos": photos}
            self._recorder_changed(member_id, sheet_id, message)

    def _hints_changed(self, member_id: str, store: Store, sheet_id: str) -> None:
        """Send the sheet's whole hint list after an Ask AI run changed it. Only a run writes it,
        one at a time per sheet, so the last message carries the newest list."""
        with contextlib.suppress(StoreError):  # deleted or damaged meanwhile: no news
            hints = store.get_sheet(sheet_id)["hints"]
            self._recorder_changed(member_id, sheet_id, {"type": "hints", "hints": hints})

    def _sounds_changed(self, member_id: str, store: Store, sheet_id: str) -> None:
        """Send the sheet's whole list of sounds that can play. Read and sent under one lock, so
        an older list never arrives last (spec #207, review B4)."""
        with self._sound_news, contextlib.suppress(StoreError):  # gone or damaged: no news
            sounds = store.get_sheet(sheet_id)["sounds"]
            self._recorder_changed(member_id, sheet_id, {"type": "sounds", "sounds": sounds})

    def _sounds_written(self, member_id: str, store: Store, sheet_id: str) -> None:
        """After an Ask AI run changed the sheet's sounds: tell its devices, then have the voice
        make the clips that are missing."""
        self._sounds_changed(member_id, store, sheet_id)
        self.speaker.add(member_id, store, sheet_id)

    def _resume(self, member_id: str, store: Store) -> None:
        """At start, a transcription a restart cut off runs again once; cut off again, it fails."""
        for sheet_id, recorder_id, recorded, retried in store.transcribing():
            if retried:
                fields: Json = {"state": "failed", "error": transcribe.CUT_OFF}
                store.finish_transcript(sheet_id, recorder_id, recorded, fields)
                continue
            fields = {"state": "transcribing", "retry": True}
            store.finish_transcript(sheet_id, recorder_id, recorded, fields)
            job = transcribe.Job(member_id, store, sheet_id, recorder_id, recorded)
            self.transcriber.add(job, reserved=False)

    def _recorder_changed(self, member_id: str, sheet_id: str, message: Json) -> None:
        if self.recorder_listener:
            self.recorder_listener(member_id, sheet_id, message)

    # -- the admin's public sheets, as other members see them (agent ADR 0034) -------------

    def _public_source(self, member_id: str) -> Store | None:
        """The admin's store, where a non-admin member may read public sheets."""
        admin = self.admin()
        return None if member_id == admin else self.store(admin)

    def store_if_admin(self, member_id: str) -> Store:
        """The admin's own store, for what only the admin may do (the public switch); any other
        member gets not found, like a missing id (spec #87)."""
        if self._public_source(member_id) is not None:
            raise NotFoundError("not found")
        return self.store(member_id)

    def sheet_list(self, member_id: str, notebook: object = None) -> Json:
        """A notebook's list (None: the open one); the admin's public section in every one."""
        own, source = self.store(member_id), self._public_source(member_id)
        public = source.public_list() if source else {"folders": [], "sheets": []}
        sheets, answered = own.list_sheets(notebook)
        order = own.get_order(answered)
        return {"sheets": sheets, "order": order, "public": public, "notebook": answered}

    def sheet(self, member_id: str, sheet_id: str) -> Json:
        """The member's own sheet, else the admin's public sheet read-only, else not found. Only
        the owner's own read queues the sheet for the clips its sounds miss."""
        store = self.store(member_id)
        try:
            sheet = dict(store.get_sheet(sheet_id))
        except NotFoundError:
            if (source := self._public_source(member_id)) is None:
                raise
            return _hidden(lambda: source.public_view(sheet_id))
        self.speaker.add(member_id, store, sheet_id)
        return sheet

    def file(self, member_id: str, sheet_id: str, name: str) -> Path:
        """A background, audio file or sound clip of the member's own sheet, else of a public
        one."""
        try:
            return self.store(member_id).media_path(sheet_id, name)
        except NotFoundError:
            if (source := self._public_source(member_id)) is None:
                raise
            return _hidden(lambda: source.public_file(sheet_id, name))

    def copy_sheet(self, member_id: str, sheet_id: str, notebook: object = None) -> Json:
        """Copy the admin's public sheet into a notebook of the member's space (None: the open
        one)."""
        source, own = self.store(self.admin()), self.store(member_id)
        return dict(
            _hidden(lambda: source.copy_public(sheet_id, own, notebook=notebook), SOURCE_GONE)
        )

    def copy_folder(self, member_id: str, folder_id: str, notebook: object = None) -> Json:
        """The public folder's whole tree as a new top-level folder in the member's space
        (agent ADR 0056), at the top of `notebook` (None: the open one): the top named like the
        original ("Name (2)" when that notebook's top level has the name), its subfolders made
        first, top down, then its sheets in tree order; each level's saved order is mapped to
        the new ids. A sheet that stops being public meanwhile is skipped. The size cap may stop
        it part way, keeping what it made."""
        source, own = self.store(self.admin()), self.store(member_id)
        tree = source.public_tree(folder_id)
        with own.filling:
            top = own.create_folder(tree.name, notebook=notebook, numbered=True)
            new_id = {tree.id: top["id"]}  # each original folder or sheet id to its copy's
            folders: list[Json] = []
            copies: list[Json] = []
            try:
                for old, parent, name in tree.folders:
                    # numbered only meets duplicates made before unique names (agent ADR 0051)
                    folder = own.create_folder(name, parent=new_id[parent], numbered=True)
                    new_id[old] = folder["id"]
                    folders.append(dict(folder))
                for sheet_id, at in tree.sheets:
                    with contextlib.suppress(*SOURCE_GONE):  # no longer public, damaged, or gone
                        copy = dict(source.copy_public(sheet_id, own, new_id[at]))
                        new_id[sheet_id] = str(copy["id"])
                        copies.append(copy)
            finally:  # what was made keeps its order, also after a size stop
                for old, ids in tree.order.items():
                    mapped = [new_id[i] for i in ids if i in new_id]
                    if old in new_id and mapped:
                        try:
                            own.set_order(new_id[old], mapped)
                        except (StoreError, OSError) as exc:  # the first error is the answer
                            log.error("copied folder %s: order not saved: %s", new_id[old], exc)  # noqa: TRY400
        return {"folder": top, "folders": folders, "sheets": copies}

    def member_stats(self) -> list[Json]:
        """The Members page's rows: the trace stats plus each space's size and its cap."""
        rows = stats(self.root, self.clock())
        for row in rows:
            store = self.store(str(row["id"]))
            row["space"] = store.used()
            row["spaceLimit"] = None if store.limits is None else store.limits.space_mb * MB
        return rows

    def admin(self) -> str:
        """The admin's member id."""
        with self._lock:
            return next(m for m, entry in self._current().items() if entry["admin"])

    def profile(self, member_id: str) -> Json:
        """The member's name and admin flag."""
        with self._lock:
            found = self._current().get(member_id)
        if found is None:
            raise NotFoundError("not found")
        return {"name": found["name"], "admin": found["admin"]}

    def close(self) -> None:
        self._stop.set()
        self._watcher.join(timeout=10)
        self.transcriber.close()
        self.speaker.close()
        with self._lock:
            opened, self._open = list(self._open.values()), {}
        for store, _ in opened:
            store.close()

    def _watch(self) -> None:
        while not self._stop.wait(self.update_scan):
            try:
                with self._lock:
                    self._current()
            except Exception:
                log.exception("could not reread the members registry")

    def _get(self, member_id: str) -> tuple[Store, Agent]:
        with self._lock:
            self._current()
            found = self._open.get(member_id)
        if found is None:
            raise UnauthorizedError("no such member")  # removed meanwhile
        return found

    def _make(self, member_id: str) -> None:
        """Open a member's space; self._lock is held."""
        store = Store(
            self.root / SPACES / member_id,
            debug=self.root / DEBUG / member_id,
            limits=None if self._members[member_id]["admin"] else self.limits,
            pdftoppm=self.pdftoppm,
            pdf_timeout=self.pdf_timeout,
            update_scan=self.update_scan,
        )
        config = self.root / CLAUDE / member_id
        config.mkdir(mode=0o700, parents=True, exist_ok=True)
        _move_transcripts(store.sheets, config)
        agent = Agent(
            store,
            self.command,
            config=config,
            timeout=self.timeout,
            env_file=self.env_file,
            speech=self.speaker.command is not None,
        )
        agent.listener = lambda sheet, state, reply: self._announce(member_id, sheet, state, reply)
        store.hints_listener = lambda sheet: self._hints_changed(member_id, store, sheet)
        store.sounds_listener = lambda sheet: self._sounds_written(member_id, store, sheet)
        self._open[member_id] = (store, agent)

    def _announce(self, member_id: str, sheet: str, state: str, reply: Json | None) -> None:
        if self.listener:
            self.listener(member_id, sheet, state, reply)

    def _current(self) -> dict[str, Json]:
        """The registry, reread when it changed: new members' spaces open, a removed member's
        runs are cancelled and their store closed (in the background: closing waits for a render
        in progress). self._lock is held."""
        try:
            st = (self.root / REGISTRY).stat()
            stamp: tuple[int, int] | None = (st.st_mtime_ns, st.st_ino)
        except FileNotFoundError:
            stamp = None
        if stamp != self._stamp:
            self._members = {m["id"]: m for m in registry(self.root)}
            self._stamp = stamp
            for gone in set(self._open) - set(self._members):
                store, agent = self._open.pop(gone)
                agent.cancel()
                threading.Thread(target=store.close, daemon=True).start()
            for new in set(self._members) - set(self._open):
                self._make(new)
        return self._members

    def _move_admin_debug_logs(self) -> None:
        """Logs saved before debug logs were kept per member move into the admin's folder."""
        admin = next((m["id"] for m in registry(self.root) if m["admin"]), None)
        old = self.root / DEBUG
        if admin is None or not old.is_dir():
            return
        for folder in (old, old / "flags"):
            target = old / admin / folder.relative_to(old)
            for log_file in sorted(folder.glob("*.json")) if folder.is_dir() else []:
                target.mkdir(parents=True, exist_ok=True)
                log_file.rename(target / log_file.name)


class Members:
    """Logins and sessions for the server; the files on disk are the truth, cached by stamp."""

    def __init__(
        self,
        root: Path,
        *,
        fail_delay: float = 0.25,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.root = root.resolve()
        self.fail_delay = fail_delay  # how long a wrong key waits before its answer
        self.clock = clock
        self._lock = threading.Lock()
        self._stamp: tuple[int, int] | None = None
        self._cache: dict[str, Json] = {}
        for tmp in self.root.glob(".tmp-*"):  # a write cut off by a crash
            tmp.unlink(missing_ok=True)

    def login(self, key: object) -> str:
        """A new session token for a member's key. A wrong key waits a short fixed delay on its own
        thread, outside any shared lock, so no attempt ever blocks another: a flood of guesses
        cannot lock real members out, and with about 119 bits per key guessing stays hopeless."""
        given = _hash(key.strip().lower()) if isinstance(key, str) else ""
        with _locked(self.root):
            member = next(
                (
                    m
                    for m in _members(self.root)
                    if hmac.compare_digest(given, str(m.get("keyHash", "")))
                ),
                None,
            )
            if member is not None:
                token = secrets.token_hex(32)
                now = self.clock()
                sessions = self._live(_sessions(self.root), now)
                sessions[_hash(token)] = {
                    "member": member["id"],
                    "expires": now + SESSION_SECONDS,
                    "touched": now,
                }
                self._save(sessions)
                _stamp(self.root, str(member["id"]), now)
                if member.get("admin"):
                    (self.root / FIRST_KEY).unlink(missing_ok=True)
                return token
        time.sleep(self.fail_delay)
        raise UnauthorizedError("wrong key")

    def session(self, token: str | None) -> Session | None:
        """The member of a live session; its expiry moves 90 days on, at most once an hour."""
        if not token:
            return None
        digest = _hash(token)
        now = self.clock()
        with self._lock:
            entry = self._current().get(digest)
        if entry is None or float(entry["expires"]) <= now:
            return None
        if now - float(entry.get("touched", 0)) < REFRESH_SECONDS:
            return Session(str(entry["member"]), refreshed=False)
        with _locked(self.root):
            sessions = self._live(_sessions(self.root), now)
            if digest not in sessions:
                return None  # ended meanwhile (key replaced, logged out)
            sessions[digest].update(expires=now + SESSION_SECONDS, touched=now)
            self._save(sessions)
            _stamp(self.root, str(entry["member"]), now)  # the last visit, at most once an hour
        return Session(str(entry["member"]), refreshed=True)

    def member_of(self, token: str | None) -> str | None:
        """The member of a live session, without moving its expiry (the socket's check)."""
        if not token:
            return None
        with self._lock:
            entry = self._current().get(_hash(token))
        if entry is None or float(entry["expires"]) <= self.clock():
            return None
        return str(entry["member"])

    def set_device(self, token: str | None, device: object) -> bool:
        """Keep the device type the page reports with its login, written only when it changed;
        False when the login ended meanwhile."""
        if device not in DEVICES:
            raise InvalidError("device must be one of " + ", ".join(DEVICES))
        with _locked(self.root):
            sessions = _sessions(self.root)
            entry = sessions.get(_hash(token or ""))
            if entry is not None and entry.get("device") != device:
                entry["device"] = device
                self._save(sessions)
        return entry is not None

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with _locked(self.root):
            sessions = _sessions(self.root)
            if sessions.pop(_hash(token), None) is not None:
                self._save(sessions)

    # -- files -----------------------------------------------------------------------------

    @staticmethod
    def _live(sessions: dict[str, Json], now: float) -> dict[str, Json]:
        return {h: s for h, s in sessions.items() if float(s.get("expires", 0)) > now}

    def _save(self, sessions: dict[str, Json]) -> None:
        """Write the sessions; the file lock is held."""
        _write_sessions(self.root, sessions)
        with self._lock:
            self._stamp = None  # reread on next use

    def _current(self) -> dict[str, Json]:
        """The sessions on disk, reread only when the file changed; self._lock is held."""
        try:
            st = (self.root / SESSIONS).stat()
            stamp: tuple[int, int] | None = (st.st_mtime_ns, st.st_ino)
        except FileNotFoundError:
            stamp = None
        if stamp != self._stamp or stamp is None:
            self._cache = _sessions(self.root) if stamp else {}
            self._stamp = stamp
        return self._cache


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m inkpad.members",
        description="Add, list, rekey or remove members; works while the server runs.",
    )
    parser.add_argument(
        "command", choices=["add", "list", "replace-key", "remove", "replace-admin-key"]
    )
    parser.add_argument("who", nargs="?", help="a name (add) or a member's name or id")
    parser.add_argument("--data", default=os.environ.get("INKPAD_DATA", "./data"))
    args = parser.parse_args(argv)
    root = Path(args.data)
    if not (root / REGISTRY).exists():
        print(f"no {REGISTRY} in {root.resolve()}: start the server once first", file=sys.stderr)
        return 1
    if args.command in ("add", "replace-key", "remove") and not args.who:
        print(f"{args.command} needs a member name", file=sys.stderr)
        return 2
    try:
        if args.command == "list":
            for m in registry(root):
                print(m["id"], m["name"], "(admin)" if m["admin"] else "")
        elif args.command == "add":
            key = add_member(root, args.who)
            print(f"{' '.join(args.who.split())}'s key (shown once; hand it over in person):")
            print(key)
        elif args.command == "remove":
            moved = remove_member(root, args.who)
            print(f"Removed; every device of theirs is logged out and the space is in {moved}")
        else:
            key = replace_key(root, args.who if args.command == "replace-key" else None)
            print("The new key (shown once; every device of that member is logged out):")
            print(key)
    except (LookupError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
