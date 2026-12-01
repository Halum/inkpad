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
import uuid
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

TYPED_LINE = (
    'Typed answers are exact in <pageId>.ink.json: its items with kind "text" hold the typed text'
    " (id, color, size, x, y, text; x and y are the baseline-left in page units). Read the text"
    " from the file and use the PNG to see where it stands."
)

KEY_NAME = "INKPAD_AGENT_KEY"
TOKEN_SECONDS = 3 * 24 * 3600
NOTE_MAX = 1000
MAX_DELAY = 5.0  # longest wait imposed on an unlock attempt after wrong keys
MIN_KEY = 16  # shorter keys are refused: guessing is only slowed, not stopped
STDERR_KEPT = 4000
KINDS = ("check", "make", "update")
SESSION_FILE = "agent-session.json"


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


def default_command(session: str | None = None, resume: bool = False) -> list[str]:
    """claude -p, allowed to read, to replace this sheet's marks.json and changes.json, no more.

    With a session id the run creates that Claude session, or continues it when resume is set.
    """
    # File writes are matched against Edit(path) rules; Write(path) rules would match nothing.
    allowed = ",".join(
        [
            "Read",
            "Glob",
            "Grep",
            "Edit(.tmp-marks.json)",
            "Edit(.tmp-changes.json)",
            "Bash(mv .tmp-marks.json marks.json)",
            "Bash(mv .tmp-changes.json changes.json)",
        ]
    )
    sessions = ["--resume" if resume else "--session-id", session] if session else []
    return [
        "claude",
        "-p",
        "--permission-mode",
        "dontAsk",
        # Ignore the owner's own Claude Code settings (their allowed commands, hooks), confine the
        # file tools to the sheet folder and offer only the tools the allow list below names.
        "--restricted",
        # --restricted also drops the owner's model setting, so the run is pinned here.
        "--model",
        "claude-opus-5-5",
        "--effort",
        "medium",
        "--strict-mcp-config",
        "--tools",
        "Read,Glob,Grep,Write,Edit,Bash",
        "--allowedTools",
        allowed,
        *sessions,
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
        self.command = command  # None: the default claude command, with this sheet's session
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
        kind = body.get("kind")
        if kind not in KINDS:
            raise InvalidError("kind must be check, make or update")
        note = body.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > NOTE_MAX):
            raise InvalidError(f"note must be text of at most {NOTE_MAX} characters")
        page = body.get("page")
        pages = [p["id"] for p in self.store.page_list(sheet_id)]  # 404 for an unknown sheet
        if page is not None and page not in pages:
            raise NotFoundError("not found")
        request: Json = {"kind": kind}
        if page is not None:
            request["page"] = page
        if note:
            request["note"] = note
        return request

    def prompt(self, sheet_id: str, request: Json) -> str:
        """What the agent is told: the request, where it works and how to answer."""
        if request["kind"] != "check":
            return self._changes_prompt(sheet_id, request)
        page = request.get("page")
        lines = [
            f"You are checking handwriting on an Ink Pad sheet (sheet id {sheet_id}).",
            "Your working folder is that sheet's folder; sheet.json lists its pages in order.",
            "Each page has a PNG named <pageId>.png: the page as it was written, without marks.",
            TYPED_LINE,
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

    def _changes_prompt(self, sheet_id: str, request: Json) -> str:
        """The prompt of a make or update: the pages it may change and the changes.json format."""
        page = request.get("page")
        lines = [
            f"You are preparing an Ink Pad sheet (sheet id {sheet_id}) for its writer, who uses it"
            " with an Apple Pencil.",
            "Your working folder is that sheet's folder; sheet.json lists its pages in order.",
            "Each page has a PNG named <pageId>.png: the page as it was written. Read it: the"
            " writer may have written the request on it.",
            TYPED_LINE,
            "Request: "
            + (
                "make the pages this sheet should hold."
                if request["kind"] == "make"
                else "change the sheet, because the result did not suit the writer."
            )
            + (f" It is about page {page}." if page else ""),
        ]
        if note := request.get("note"):
            lines.append(f"Note from the writer: {note}")
        if (self.store.sheets / sheet_id / "instructions.md").is_file():
            lines.append("Read instructions.md in this folder first and follow it.")
        lines += [
            "Make your changes only as a changes.json file in this folder, in the format",
            '{"ops": [{"op": "add_page", "after": "<pageId>", "layout": [...]},'
            ' {"op": "set_background", "page": "<pageId>", "layout": [...]},'
            ' {"op": "delete_page", "page": "<pageId>"}]}',
            '(at most 50 ops; add_page puts the page after "after", or at the end without it,'
            " and layout is optional; a deleted page goes to the trash; the last page stays).",
            "A layout draws the page background, 1240 x 1754 units, origin top left, as a list of"
            " at most 200 items, all inside the page:",
            '{"kind": "text", "x": 120, "y": 200, "text": "Der Tisch", "size": 40} (x, y is the'
            " baseline start, at most 200 characters, size 8 to 200, ä ö ü ß work),",
            '{"kind": "line", "points": [[0, 100], [1240, 100]], "width": 2} (2 to 500 points),',
            '{"kind": "rect", "x": 100, "y": 100, "w": 400, "h": 200, "width": 2, "fill": false}.',
            'Every item may have "color": "black", "grey" or "lightgrey". Leave room to write:'
            " lines of 60 to 80 units apart are comfortable.",
            "If one op is invalid the whole file is refused and nothing changes, so check it.",
            "Write it to .tmp-changes.json first, then run: mv .tmp-changes.json changes.json",
            "Write nothing else. Never write ink (the writer's pen strokes) or page PNGs, and do"
            " not edit marks.json.",
        ]
        return "\n".join(lines)

    # -- running ---------------------------------------------------------------------------

    def _start(self, sheet_id: str, request_path: Path, request: Json) -> None:
        folder = self.store.sheets / sheet_id
        env = {k: v for k, v in os.environ.items() if k != KEY_NAME}  # the agent never sees it
        session, resume = self._session(sheet_id)
        env.update(
            INKPAD_SHEET=sheet_id,
            INKPAD_REQUEST=str(request_path),
            INKPAD_SESSION=session,
            INKPAD_RESUME="1" if resume else "0",
        )
        command = self.command or default_command(session, resume)
        try:
            proc = subprocess.Popen(  # noqa: S603 - the command comes from the server's own setting
                [*command, self.prompt(sheet_id, request)],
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
            target=self._watch, args=(sheet_id, request_path, proc, session, resume), daemon=True
        ).start()

    def _session(self, sheet_id: str) -> tuple[str, bool]:
        """The sheet's Claude session id and whether it already exists (then runs resume it)."""
        path = self.store.sheets / sheet_id / SESSION_FILE
        try:
            return str(uuid.UUID(json.loads(path.read_text())["id"])), True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return str(uuid.uuid4()), False  # saved only after a run that ended well

    def _watch(
        self,
        sheet_id: str,
        request_path: Path,
        proc: subprocess.Popen[str],
        session: str,
        resume: bool,
    ) -> None:
        try:
            _, stderr = proc.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, stderr = proc.communicate()
            self._finish(
                sheet_id, request_path, None, f"timed out after {self.timeout} s\n{stderr}"
            )
            return
        self._finish(
            sheet_id, request_path, proc.returncode, stderr, session=session, resume=resume
        )

    def _finish(
        self,
        sheet_id: str,
        request_path: Path,
        code: int | None,
        stderr: str,
        *,
        session: str | None = None,
        resume: bool = True,
    ) -> None:
        ok = code == 0
        if ok and session and not resume:
            try:
                _atomic_write(self.store.sheets / sheet_id / SESSION_FILE, _dump({"id": session}))
            except OSError:
                log.exception("could not keep the Claude session of sheet %s", sheet_id)
        if ok:
            try:
                self._apply_changes(sheet_id, request_path)
            except Exception as exc:
                log.exception("could not apply the changes of sheet %s", sheet_id)
                ok, stderr = False, f"{stderr}\n{exc}"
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

    def _apply_changes(self, sheet_id: str, request_path: Path) -> None:
        """After a make or update that ended well: apply its changes.json, keep it as a record."""
        folder = self.store.sheets / sheet_id
        changes = folder / "changes.json"
        try:
            raw = changes.read_bytes()
        except FileNotFoundError:
            return
        try:
            if json.loads(request_path.read_text()).get("kind") != "check":
                self.store.apply_changes(sheet_id, raw)
        finally:  # applied or refused, the file is a record next to the request, never re-read
            changes.replace(request_path.with_suffix(".changes.json"))

    def _announce(self, sheet_id: str, state: str) -> None:
        if self.listener:
            self.listener(sheet_id, state)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
