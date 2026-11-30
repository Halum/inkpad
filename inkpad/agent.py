"""Ask Claude: the agent key, device tokens, and one background run per sheet.

A request is a file under the sheet's requests/ folder; the POST handler starts the agent command
as a background subprocess in the sheet folder and a watcher thread records how it ended.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import shlex
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from inkpad.store import (
    ConflictError,
    DisabledError,
    InvalidError,
    Json,
    NotFoundError,
    Store,
    UnauthorizedError,
    _atomic_write,
    _dump,
    _now,
)

log = logging.getLogger("inkpad")

KEY_NAME = "INKPAD_AGENT_KEY"
TOKEN_SECONDS = 3 * 24 * 3600
NOTE_MAX = 1000
MAX_DELAY = 5.0  # longest wait imposed on an unlock attempt after wrong keys
MIN_KEY = 16  # shorter keys are refused: guessing is only slowed, not stopped
STDERR_KEPT = 4000
KINDS = ("check",)


def read_key(environ: Mapping[str, str], env_file: Path) -> str | None:
    """The agent key: the environment wins, else a KEY=value line of the .env file."""
    if key := environ.get(KEY_NAME):
        return key
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and name.strip() == KEY_NAME:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None


def command_from_env(environ: Mapping[str, str]) -> list[str] | None:
    """INKPAD_AGENT_COMMAND, split like a shell would; tests point it at a fake script."""
    raw = environ.get("INKPAD_AGENT_COMMAND")
    return shlex.split(raw) if raw else None


def default_command() -> list[str]:
    """claude -p, allowed to read and to replace this sheet's marks.json, nothing else."""
    # File writes are matched against Edit(path) rules; Write(path) rules would match nothing.
    allowed = "Read,Glob,Grep,Edit(.tmp-marks.json),Bash(mv .tmp-marks.json marks.json)"
    return [
        "claude",
        "-p",
        "--permission-mode",
        "dontAsk",
        # Ignore the owner's own Claude Code settings (their allowed commands, hooks), confine the
        # file tools to the sheet folder and offer only the tools the allow list below names.
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "Read,Glob,Grep,Write,Edit,Bash",
        "--allowedTools",
        allowed,
        "--no-session-persistence",
    ]


class Agent:
    """Device tokens, the per-sheet lock and the status each sheet's devices are told."""

    def __init__(
        self,
        store: Store,
        key: str | None,
        command: list[str] | None = None,
        *,
        fail_delay: float = 0.25,
        timeout: float = 900.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.key = key if key and len(key) >= MIN_KEY else None
        self.key_too_short = bool(key) and self.key is None  # for the start-up message
        self.command = command or default_command()
        self.fail_delay = fail_delay  # first wait after a wrong key; it doubles per failure
        self.timeout = timeout
        self.clock = clock
        self.listener: Callable[[str, str], None] | None = None  # (sheet id, state), no lock held
        self._lock = threading.Lock()
        self._states: dict[str, str] = {}
        self._unlocking = threading.Lock()  # one unlock attempt at a time, delay included
        self._failures = 0  # wrong keys in a row, from any address
        self._tokens_path = store.data / "agent-tokens.json"
        self._tokens: dict[str, float] = {}  # sha256 of a token -> expiry (epoch seconds)
        if self.key:
            try:
                raw = json.loads(self._tokens_path.read_text())
                self._tokens = {str(k): float(v) for k, v in raw.items()}
            except (OSError, ValueError, AttributeError, TypeError):
                self._tokens = {}  # none or damaged: every device asks for the key again

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def state(self, sheet_id: str) -> str:
        with self._lock:
            return self._states.get(sheet_id, "idle")

    # -- access ----------------------------------------------------------------------------

    def _need_key(self) -> str:
        if not self.key:
            raise DisabledError("no agent key is set")
        return self.key

    def unlock(self, key: object) -> str:
        """A new device token for the right key; wrong keys are answered ever more slowly.

        Attempts queue behind one lock held across the wait, so sending many at once guesses no
        faster than one at a time. The count is global, not per address: behind a proxy every
        client looks the same anyway (agent ADR 0018).
        """
        secret = self._need_key()
        with self._unlocking:
            if self._failures:
                time.sleep(min(self.fail_delay * 2 ** min(self._failures - 1, 6), MAX_DELAY))
            right = isinstance(key, str) and hmac.compare_digest(key.encode(), secret.encode())
            if not right:
                self._failures += 1
                raise UnauthorizedError("wrong key")
            self._failures = 0
            with self._lock:
                token = secrets.token_hex(32)
                self._tokens[_hash(token)] = self.clock() + TOKEN_SECONDS
                self._save_tokens()
            return token

    def _check_token(self, token: str | None) -> None:
        """Accept a live token and slide its expiry three days from now."""
        now = self.clock()
        with self._lock:
            digest = _hash(token or "")
            expiry = self._tokens.get(digest)
            if expiry is None or expiry <= now:
                if expiry is not None:
                    del self._tokens[digest]
                    self._save_tokens()
                raise UnauthorizedError("unlock with the agent key")
            self._tokens[digest] = now + TOKEN_SECONDS
            self._save_tokens()

    def _save_tokens(self) -> None:
        now = self.clock()
        self._tokens = {h: e for h, e in self._tokens.items() if e > now}
        _atomic_write(self._tokens_path, _dump(self._tokens))

    # -- requests --------------------------------------------------------------------------

    def ask(self, sheet_id: str, token: str | None, body: object) -> str:
        """Record the request and start the agent on it; the sheet must not be running one."""
        self._need_key()
        self._check_token(token)
        if not isinstance(body, dict):
            raise InvalidError("body must be a JSON object")
        request = self._parse(sheet_id, body)
        folder = self.store.sheets / sheet_id
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        path = folder / "requests" / f"{stamp}.json"
        with self._lock:
            if self._states.get(sheet_id) == "working":
                raise ConflictError("Claude is already working on this sheet")
            path.parent.mkdir(exist_ok=True)
            _atomic_write(path, _dump({**request, "created": _now()}))
            self._states[sheet_id] = "working"
        self._announce(sheet_id, "working")
        self._start(sheet_id, path, request)
        return "working"

    def _parse(self, sheet_id: str, body: Json) -> Json:
        if body.get("kind") not in KINDS:
            raise InvalidError("kind must be check")
        note = body.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > NOTE_MAX):
            raise InvalidError(f"note must be text of at most {NOTE_MAX} characters")
        page = body.get("page")
        pages = [p["id"] for p in self.store.page_list(sheet_id)]  # 404 for an unknown sheet
        if page is not None and page not in pages:
            raise NotFoundError("not found")
        request: Json = {"kind": "check"}
        if page is not None:
            request["page"] = page
        if note:
            request["note"] = note
        return request

    def prompt(self, sheet_id: str, request: Json) -> str:
        """What the agent is told: the request, where it works and how to answer."""
        page = request.get("page")
        lines = [
            f"You are checking handwriting on an Ink Pad sheet (sheet id {sheet_id}).",
            "Your working folder is that sheet's folder; sheet.json lists its pages in order.",
            "Each page has a PNG named <pageId>.png: the page as it was written, without marks.",
            f"Request: {request['kind']} "
            + (f"page {page}." if page else "every page of the sheet."),
        ]
        if note := request.get("note"):
            lines.append(f"Note from the writer: {note}")
        if (self.store.sheets / sheet_id / "instructions.md").is_file():
            lines.append("Read instructions.md in this folder first and follow it.")
        lines += [
            "Give your feedback only as marks: write marks.json in this folder, in the format",
            '{"pages": {"<pageId>": [{"kind": "stroke", "points": [[x, y], [x, y]], "width": 4},'
            ' {"kind": "label", "x": 300, "y": 500, "text": "der Tisch", "size": 32}]}}',
            "(page size 1240 x 1754, origin top left; a label is at most 200 characters).",
            "Write it to .tmp-marks.json first, then run: mv .tmp-marks.json marks.json",
            "marks.json is replaced as a whole: keep the existing marks of pages you do not check.",
            "Write nothing else and never touch ink or page PNGs.",
        ]
        return "\n".join(lines)

    # -- running ---------------------------------------------------------------------------

    def _start(self, sheet_id: str, request_path: Path, request: Json) -> None:
        folder = self.store.sheets / sheet_id
        env = {k: v for k, v in os.environ.items() if k != KEY_NAME}  # the agent never sees it
        env.update(INKPAD_SHEET=sheet_id, INKPAD_REQUEST=str(request_path))
        try:
            proc = subprocess.Popen(  # noqa: S603 - the command comes from the server's own setting
                [*self.command, self.prompt(sheet_id, request)],
                cwd=folder,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as exc:
            self._finish(sheet_id, request_path, None, f"could not start: {exc}")
            return
        threading.Thread(
            target=self._watch, args=(sheet_id, request_path, proc), daemon=True
        ).start()

    def _watch(self, sheet_id: str, request_path: Path, proc: subprocess.Popen[str]) -> None:
        try:
            _, stderr = proc.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, stderr = proc.communicate()
            self._finish(
                sheet_id, request_path, None, f"timed out after {self.timeout} s\n{stderr}"
            )
            return
        self._finish(sheet_id, request_path, proc.returncode, stderr)

    def _finish(self, sheet_id: str, request_path: Path, code: int | None, stderr: str) -> None:
        ok = code == 0
        result = {
            "state": "done" if ok else "failed",
            "exit": code,
            "stderr": stderr[-STDERR_KEPT:],
            "finished": _now(),
        }
        if not ok:
            log.error("agent run failed on sheet %s: exit %s, stderr: %s", sheet_id, code, stderr)
        try:
            _atomic_write(request_path.with_suffix(".result.json"), _dump(result))
        except OSError:
            log.exception("could not record the result of %s", request_path)  # sheet deleted?
        state = "idle" if ok else "failed"
        with self._lock:
            self._states[sheet_id] = state
        self._announce(sheet_id, state)

    def _announce(self, sheet_id: str, state: str) -> None:
        if self.listener:
            self.listener(sheet_id, state)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
