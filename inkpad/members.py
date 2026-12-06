"""Members: the registry, member keys, login sessions and the first start (agent ADR 0032).

The data root holds members.json (one entry per member: id, name, admin flag, key hash) and
sessions.json (the hash of each login's token with its member and expiry). The server and the
terminal command both write them, so every writer takes an exclusive lock on members.lock and
rereads the file before changing it. Each member's data lives in spaces/<member id>.
"""

import argparse
import contextlib
import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import NamedTuple

from inkpad.store import (
    Json,
    TooManyError,
    UnauthorizedError,
    _atomic_write,
    _dump,
    _new_id,
    _trash_stamp,
)

log = logging.getLogger("inkpad")

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no i, l, o, 0 or 1: easy to read out and type
KEY_LENGTH = 24
SESSION_SECONDS = 90 * 24 * 3600
REFRESH_SECONDS = 3600  # a session's expiry is moved on at most once an hour
MAX_DELAY = 5.0  # longest wait imposed on a login attempt after wrong keys
REGISTRY = "members.json"
SESSIONS = "sessions.json"
LOCK = "members.lock"
FIRST_KEY = "first-admin-key.txt"
SPACES = "spaces"
MOVED = ("sheets", "trash", "inbox", "folders.json", "order.json")  # into the admin space
COOKIE = "inkpad_session"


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
    _atomic_write(root / SESSIONS, _dump({"sessions": sessions}))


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
        _atomic_write(root / REGISTRY, _dump({"members": [admin]}))
        return key


def admin_space(root: Path) -> Path:
    root = root.resolve()
    admin = next(m for m in _members(root) if m.get("admin"))
    return root / SPACES / str(admin["id"])


def replace_key(root: Path, member_id: str | None = None) -> str:
    """A new key for the member (the admin by default); its old key and every session end."""
    root = root.resolve()
    with _locked(root):
        members = _members(root)
        member = next(
            (m for m in members if (m["id"] == member_id if member_id else m.get("admin"))), None
        )
        if member is None:
            raise LookupError("no such member")
        key = new_key()
        member["keyHash"] = _hash(key)
        _atomic_write(root / REGISTRY, _dump({"members": members}))
        sessions = {h: s for h, s in _sessions(root).items() if s.get("member") != member["id"]}
        _write_sessions(root, sessions)
        return key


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
        self.fail_delay = fail_delay  # first wait after a wrong key; it doubles per failure
        self.clock = clock
        self._lock = threading.Lock()
        self._logging_in = threading.Lock()  # one attempt at a time; another one gets 429
        self._failures = 0  # wrong keys in a row, from any address
        self._stamp: tuple[int, int] | None = None
        self._cache: dict[str, Json] = {}
        for tmp in self.root.glob(".tmp-*"):  # a write cut off by a crash
            tmp.unlink(missing_ok=True)

    def login(self, key: object) -> str:
        """A new session token for a member's key; wrong keys are answered ever more slowly.

        An attempt that arrives while another is in progress (waiting out its delay) is refused
        at once, so a flood of guesses cannot queue up and lock real members out for minutes.
        """
        if not self._logging_in.acquire(blocking=False):
            raise TooManyError("another login attempt is in progress, try again in a moment")
        try:
            if self._failures:
                time.sleep(min(self.fail_delay * 2 ** min(self._failures - 1, 6), MAX_DELAY))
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
                if member is None:
                    self._failures += 1
                    raise UnauthorizedError("wrong key")
                self._failures = 0
                token = secrets.token_hex(32)
                now = self.clock()
                sessions = self._live(_sessions(self.root), now)
                sessions[_hash(token)] = {
                    "member": member["id"],
                    "expires": now + SESSION_SECONDS,
                    "touched": now,
                }
                self._save(sessions)
                if member.get("admin"):
                    (self.root / FIRST_KEY).unlink(missing_ok=True)
            return token
        finally:
            self._logging_in.release()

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
        return Session(str(entry["member"]), refreshed=True)

    def valid(self, token: str | None) -> bool:
        """Whether a session is still live, without moving its expiry (the socket's check)."""
        if not token:
            return False
        with self._lock:
            entry = self._current().get(_hash(token))
        return entry is not None and float(entry["expires"]) > self.clock()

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
    parser = argparse.ArgumentParser(prog="python -m inkpad.members")
    parser.add_argument("command", choices=["replace-admin-key"])
    parser.add_argument("--data", default=os.environ.get("INKPAD_DATA", "./data"))
    args = parser.parse_args(argv)
    root = Path(args.data)
    if not (root / REGISTRY).exists():
        print(f"no {REGISTRY} in {root.resolve()}: start the server once first", file=sys.stderr)
        return 1
    key = replace_key(root)
    print("The admin's new key (shown once; every admin device is logged out):")
    print(key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
