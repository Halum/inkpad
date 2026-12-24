"""Speech (spec #207): one worker per server makes the missing clips of sounds, one at a time, with
a text-to-speech voice run as a subprocess (agent ADR 0073).

The queue holds sheets, each once, never clips: the worker makes one clip of the first sheet and
moves that sheet to the back, so nobody waits for another member's whole sheet. What is missing is
read from the disk for every clip, so a changed or deleted sound is simply not there any more.
"""

import contextlib
import importlib.util
import logging
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from inkpad import speak_run
from inkpad.base import QuotaError, StoreError
from inkpad.store import MB, Store
from inkpad.transcribe import _read

log = logging.getLogger("inkpad")

CLIP_MAX = 2 * MB
ROOM = MB // 4  # what a space must have free before a voice is asked: 300 characters take less
TIMEOUT = 20.0  # seconds one clip may take
PAUSE = 60.0  # seconds the worker leaves the service alone after a failure
GIVE_UP = 3  # failures in a row that empty the queue; a sheet open or an Ask AI run fills it again
GRACE = 1.0  # seconds a finished voice's output may stay open, held by something it left behind
TRIES = 3  # of one sound while its sheet is queued: words the service fails on never loop
NO_AUDIO = "NoAudioReceived"  # the service answered, but has nothing to say for these words
BUNDLE = 1.0  # seconds between two rounds of messages while clips are being made
STDERR_KEPT = 4000
KIND = re.compile(rf"^{speak_run.FAILED}([A-Za-z_]+)$", re.ASCII | re.MULTILINE)


def command_from_env(environ: Mapping[str, str]) -> list[str] | None:
    """The voice's command, None when speech is off: INKPAD_SPEECH_COMMAND, else speak_run.py for
    INKPAD_SPEECH=edge with edge-tts installed. Anything else is one error in the log and off."""
    if command := shlex.split(environ.get("INKPAD_SPEECH_COMMAND", "")):
        return command
    wanted = environ.get("INKPAD_SPEECH", "")
    if not wanted:
        return None
    if wanted != "edge":
        log.error("speech is off: INKPAD_SPEECH takes only the value edge")
        return None
    if importlib.util.find_spec("edge_tts") is None:
        log.error("speech is off: INKPAD_SPEECH=edge needs the edge-tts package")
        return None
    return [sys.executable, "-I", str(Path(speak_run.__file__).resolve())]


def _is_mp3(data: bytes) -> bool:
    """An ID3 tag, or an MPEG audio frame's sync bits with a layer (AAC has none)."""
    return data[:3] == b"ID3" or (
        len(data) > 1 and data[0] == 0xFF and data[1] >> 5 == 0b111 and data[1] & 0b110 != 0
    )


def _kill(proc: subprocess.Popen[bytes]) -> None:
    """Kill the voice with whatever it started; it leads its own process group."""
    if proc.poll() is None:
        _kill_group(proc.pid)


def _kill_group(pid: int) -> None:
    # PermissionError: macOS, for a process that has just ended and is not reaped yet.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _drain(readers: list[threading.Thread], pid: int) -> None:
    """Wait for the end of an ended voice's output; what it left behind holding it is killed, so
    the one worker never waits for that."""
    end = time.monotonic() + GRACE
    for reader in readers:
        reader.join(max(0, end - time.monotonic()))
    if any(reader.is_alive() for reader in readers):
        _kill_group(pid)
        for reader in readers:
            reader.join(GRACE)


@dataclass
class Job:
    member: str
    store: Store
    sheet: str
    tries: Counter[str] = field(default_factory=Counter)  # by sound id


class Speaker:
    """The server's one queue of sheets with missing clips, the thread that works it, and the
    thread that tells the devices."""

    def __init__(
        self, command: list[str] | None = None, *, timeout: float = TIMEOUT, pause: float = PAUSE
    ) -> None:
        self.command = command  # None: speech is off and nothing is ever queued
        self.timeout = timeout
        self.pause = pause
        # (member id, store, sheet id) after clips were made, called with no lock held
        self.listener: Callable[[str, Store, str], None] | None = None
        self._cond = threading.Condition()
        self._queue: dict[tuple[str, str], Job] = {}  # by member and sheet, the next one first
        self._fresh: dict[tuple[str, str], Job] = {}  # sheets with clips not yet told
        self._proc: subprocess.Popen[bytes] | None = None
        self._failures = 0  # in a row
        self._resume = 0.0  # monotonic time the pause after a failure ends
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=run, daemon=True) for run in (self._work, self._tell)
        ]
        for thread in self._threads if command else ():
            thread.start()

    def add(self, member: str, store: Store, sheet: str) -> None:
        """Queue a sheet whose sounds may miss clips; a queued one keeps its place."""
        if self.command is None:
            return
        with self._cond:
            self._queue.setdefault((member, sheet), Job(member, store, sheet))
            self._cond.notify_all()

    def close(self) -> None:
        self._stop.set()
        with self._cond:
            if self._proc:
                _kill(self._proc)
            self._cond.notify_all()
        for thread in self._threads if self.command else ():
            thread.join(timeout=10)

    def _work(self) -> None:
        while job := self._next():
            try:
                again = self._turn(job)
            except QuotaError:
                log.info("speech: no clip for sheet %s, its space is full", job.sheet)
                again = False
            except StoreError:  # the sheet or its space is gone, or damaged
                again = False
            except OSError as exc:  # a full disk, say
                log.error("speech: a clip for sheet %s could not be kept: %s", job.sheet, exc)  # noqa: TRY400
                again = False
            except Exception:
                log.exception("speech for sheet %s failed", job.sheet)
                again = False
            if again:  # to the back; a sheet opened meanwhile is there already
                with self._cond:
                    self._queue.setdefault((job.member, job.sheet), job)

    def _next(self) -> Job | None:
        """Wait for a sheet, and for the end of a pause; None once the server stops."""
        with self._cond:
            while not self._stop.is_set():
                wait = self._resume - time.monotonic()
                if self._queue and wait <= 0:
                    return self._queue.pop(next(iter(self._queue)))
                self._cond.wait(wait if self._queue else None)
        return None

    def _turn(self, job: Job) -> bool:
        """Make one missing clip of the sheet; whether the sheet stays queued."""
        missing = [s for s in job.store.unspoken(job.sheet) if job.tries[s["id"]] < TRIES]
        if not missing:
            return False
        job.store.check_room(size=ROOM)
        sound = min(missing, key=lambda s: job.tries[s["id"]])
        job.tries[sound["id"]] += 1
        clip, why, outage = self._say(sound["say"], sound["lang"])
        if self._stop.is_set():
            return False
        if clip is None:
            log.error("speech: a clip for sheet %s failed: %s", job.sheet, why)
            if outage:
                return self._failed()
            job.tries[sound["id"]] = TRIES  # only these words: no other sound waits for them
            return True
        self._failures = 0
        if job.store.save_clip(job.sheet, sound, clip):
            with self._cond:
                self._fresh[job.member, job.sheet] = job
                self._cond.notify_all()
        return True

    def _failed(self) -> bool:
        """Leave the service alone for a while; whether the queue is kept."""
        self._failures += 1
        with self._cond:
            self._resume = time.monotonic() + self.pause
            if self._failures < GIVE_UP:
                return True
            self._queue.clear()
        self._failures = 0
        return False

    def _say(self, words: str, lang: str) -> tuple[bytes | None, str, bool]:
        """The MP3 of the words, or None, why not (never quoting them) and whether the service
        failed, not just these words."""
        assert self.command  # noqa: S101 - the worker runs only with one
        # Bare: the server's own environment may hold Ask Claude's login token.
        env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ} | {"LANG": "C.UTF-8"}
        try:
            proc = subprocess.Popen(  # noqa: S603 - the command comes from the server's setting
                [*self.command, lang],
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,  # a group of its own, for _kill
            )
        except OSError as exc:
            return None, f"it could not start ({type(exc).__name__})", True
        with self._cond:
            self._proc = proc
            if self._stop.is_set():
                _kill(proc)
        assert proc.stdin  # noqa: S101 - a pipe
        assert proc.stdout  # noqa: S101 - a pipe
        assert proc.stderr  # noqa: S101 - a pipe
        out: list[bytes] = []
        err: list[bytes] = []
        readers = [
            threading.Thread(target=_read, args=(proc.stdout, CLIP_MAX, out), daemon=True),
            threading.Thread(target=_read, args=(proc.stderr, STDERR_KEPT, err), daemon=True),
        ]
        for reader in readers:
            reader.start()
        # At most 300 characters: they fit the pipe, so a voice that never reads blocks nothing.
        with contextlib.suppress(BrokenPipeError), proc.stdin as stdin:
            stdin.write(words.encode())
        timed_out = False
        try:
            proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(proc)
            proc.wait()
        _drain(readers, proc.pid)
        with self._cond:
            self._proc = None
        if timed_out:
            return None, "timed out", True
        if proc.returncode:
            found = KIND.search(b"".join(err).decode(errors="replace"))
            kind = found[1] if found else "no reason given"
            return None, f"exit {proc.returncode}, {kind}", kind != NO_AUDIO
        clip = b"".join(out)
        if len(clip) > CLIP_MAX or not _is_mp3(clip):
            return None, f"no usable MP3 ({len(clip)} bytes)", False
        return clip, "", False

    def _tell(self) -> None:
        """Announce sheets with new clips, at most once per BUNDLE seconds. A clip made after a
        round was read is in the next one, so the last message always has them all."""
        while not self._stop.is_set():
            with self._cond:
                while not self._fresh and not self._stop.is_set():
                    self._cond.wait()
                fresh, self._fresh = self._fresh, {}
            for job in fresh.values():
                try:
                    if self.listener:
                        self.listener(job.member, job.store, job.sheet)
                except Exception:
                    log.exception("could not announce the sounds of sheet %s", job.sheet)
            self._stop.wait(BUNDLE)
