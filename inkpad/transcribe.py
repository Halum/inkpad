"""Transcription (spec #113): one queue per server, one job at a time, each recording read by
Whisper small in its own bubblewrap wall, with no network at all (agent ADR 0042).

A job is current while its recorder's transcript is still `transcribing` with the job's
generation (the recording's upload stamp). A replaced recording, a removed page, sheet or member
all end that, so the job is dropped when queued, killed when running, and never writes.
"""

import json
import logging
import os
import shutil
import subprocess
import sysconfig
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from inkpad import whisper_run
from inkpad.agent import PYTHON, LimitError
from inkpad.base import Json
from inkpad.store import Store

log = logging.getLogger("inkpad")

PENDING = 5  # queued or running jobs per member
LONGEST = whisper_run.LONGEST
OUTPUT_MAX = 256 * 1024
STDERR_KEPT = 4000
TICK = 0.5  # how often a running job checks it is still current
SCRIPT = Path(whisper_run.__file__).read_text()  # given with -c: nothing of the repo is bound
LIBS = ("/usr/lib", "/usr/lib64", "/lib", "/lib64")  # what the wall sees of the system, read-only
NO_BWRAP = "bubblewrap is not installed: transcription never runs unwalled"
BUSY = f"at most {PENDING} recordings can wait for their transcripts: wait for one to finish"
TIMED_OUT = "transcription timed out"
FAILED = "transcription failed"
TOO_LONG = "longer than 10 minutes"
CUT_OFF = "transcription was cut off twice by a restart"
MODEL = Path("models/faster-whisper-small")  # INKPAD_TRANSCRIBE_MODEL's default


@dataclass(frozen=True)
class Job:
    member: str
    store: Store
    sheet: str
    recorder: str
    recorded: str  # the generation: the recording's upload stamp

    def current(self) -> tuple[Path, str] | None:
        """The recording and its language while this job is still the one to run."""
        return self.store.pending_transcript(self.sheet, self.recorder, self.recorded)


def wall(model: Path, recording: Path, lang: str) -> list[str]:
    """The transcriber walled in by bubblewrap: the system libraries, the Python, its
    site-packages, the model folder and the recording, all read-only, a fresh /tmp, no network."""
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise RuntimeError(NO_BWRAP)
    if not model.is_dir():
        raise RuntimeError(f"the transcription model is not installed in {model}")
    command = [bwrap, "--unshare-all", "--die-with-parent", "--new-session"]
    for path in map(Path, LIBS):
        if path.is_symlink() and path.is_dir():
            command += ["--symlink", str(path.readlink()), str(path)]
        elif path.exists():
            command += ["--ro-bind", str(path.resolve()), str(path)]
    command += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]  # noqa: S108 - a fresh one
    sites = sorted({os.path.realpath(sysconfig.get_path(k)) for k in ("purelib", "platlib")})
    stdlib = os.path.realpath(sysconfig.get_path("stdlib"))
    model, recording = model.resolve(), recording.resolve()
    for part in dict.fromkeys([PYTHON, stdlib, *sites, str(model), str(recording)]):
        command += ["--ro-bind", part, part]
    command += ["--remount-ro", "/", "--chdir", "/tmp", "--"]  # noqa: S108
    return [*command, PYTHON, "-I", "-S", "-c", SCRIPT, str(model), lang, str(recording), *sites]


def _read(stream: IO[bytes], keep: int, into: list[bytes]) -> None:
    """Read a pipe to its end, keeping at most `keep` + 1 bytes: a flood never fills memory."""
    kept = 0
    while chunk := stream.read(65536):
        if kept <= keep:
            into.append(chunk[: keep + 1 - kept])
            kept += len(into[-1])


class Transcriber:
    """The server's one transcription queue and the thread that works it. The walled Popen runs
    on that thread, which lives as long as the server: bubblewrap's --die-with-parent is tied to
    the thread that forked it (issue 109)."""

    def __init__(
        self, command: list[str] | None = None, *, model: Path, timeout: float = 900.0
    ) -> None:
        self.command = command  # None: the walled default; tests give a fake (no wall)
        self.model = model
        self.timeout = timeout
        # (member id, sheet id, recorder message), called with no lock held
        self.listener: Callable[[str, str, Json], None] | None = None
        self._cond = threading.Condition()
        self._queue: list[Job] = []
        self._running: Job | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._reserved: dict[str, int] = {}
        self._stop = False
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def reserve(self, member: str) -> None:
        """Hold one of the member's pending places for an upload, or refuse it (LimitError)."""
        with self._cond:
            self._queue = [job for job in self._queue if job.current()]  # drop the stale
            running = self._running is not None and self._running.member == member
            held = sum(job.member == member for job in self._queue) + running
            if held + self._reserved.get(member, 0) >= PENDING:
                raise LimitError(BUSY)
            self._reserved[member] = self._reserved.get(member, 0) + 1

    def release(self, member: str) -> None:
        with self._cond:
            self._reserved[member] -= 1

    def add(self, job: Job, *, reserved: bool = True) -> None:
        """Queue a job in place of any queued one for the same recorder."""
        key = (job.store, job.sheet, job.recorder)
        with self._cond:
            if reserved:
                self._reserved[job.member] -= 1
            self._queue = [j for j in self._queue if (j.store, j.sheet, j.recorder) != key]
            self._queue.append(job)
            self._cond.notify()

    def close(self) -> None:
        with self._cond:
            self._stop = True
            proc = self._proc
            self._cond.notify()
        if proc:
            proc.kill()
        self._thread.join(timeout=10)

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                job = self._running = self._queue.pop(0)
            try:
                self._run(job)
            except Exception:
                log.exception("transcription of recorder %s failed", job.recorder)
            finally:
                with self._cond:
                    self._running = self._proc = None

    def _run(self, job: Job) -> None:
        found = job.current()
        if found is None:  # replaced, or its page, sheet or member removed, while it waited
            return
        recording, lang = found
        try:
            if self.command:
                command, env = [*self.command, lang, str(recording)], dict(os.environ)
            else:
                command = wall(self.model, recording, lang)
                env = {"HF_HUB_OFFLINE": "1", "LANG": "C.UTF-8", "HOME": "/tmp"}  # noqa: S108
            proc = subprocess.Popen(  # noqa: S603 - the command comes from the server's setting
                command,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except RuntimeError as exc:
            self._end(job, {"state": "failed", "error": str(exc)})
            return
        except OSError:  # the command cannot start: a crash, never a transcript stuck waiting
            log.exception("transcription of recorder %s could not start", job.recorder)
            self._end(job, {"state": "failed", "error": FAILED})
            return
        with self._cond:
            self._proc = proc
            if self._stop:
                proc.kill()
        out: list[bytes] = []
        err: list[bytes] = []
        assert proc.stdout  # noqa: S101 - a pipe
        assert proc.stderr  # noqa: S101 - a pipe
        readers = [
            threading.Thread(target=_read, args=(proc.stdout, OUTPUT_MAX, out), daemon=True),
            threading.Thread(target=_read, args=(proc.stderr, STDERR_KEPT, err), daemon=True),
        ]
        for reader in readers:
            reader.start()
        ended = self._wait(job, proc)
        for reader in readers:
            reader.join()
        if ended == "stale" or self._stop:  # a run the server's stop killed is retried at start
            log.info("transcription of recorder %s dropped: its recording changed", job.recorder)
            return
        if ended == "timeout":
            self._end(job, {"state": "failed", "error": TIMED_OUT})
            return
        stderr = b"".join(err)[-STDERR_KEPT:].decode(errors="replace")
        self._end(job, self._result(proc.returncode, b"".join(out), stderr, job))

    def _wait(self, job: Job, proc: subprocess.Popen[bytes]) -> str:
        """Wait for the run: "done", or "timeout" or "stale" once it has been killed."""
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                proc.wait(timeout=TICK)
            except subprocess.TimeoutExpired:
                pass
            else:
                return "done"
            ended = "timeout" if time.monotonic() > deadline else None
            if ended is None and (self._stop or job.current() is None):
                ended = "stale"
            if ended:
                proc.kill()
                proc.wait()
                return ended

    @staticmethod
    def _result(code: int, out: bytes, stderr: str, job: Job) -> Json:
        """The transcript fields a finished run gives."""
        data = _parse(out) if code == 0 else None
        seconds = data.get("seconds") if data else None
        if data and isinstance(seconds, int | float) and not isinstance(seconds, bool):
            if seconds > LONGEST:
                return {"state": "failed", "error": TOO_LONG, "seconds": seconds}
            if seconds >= 0 and isinstance(text := data.get("text"), str):
                return {"state": "done", "text": text.strip(), "seconds": seconds}
        log.error("transcription of recorder %s failed: exit %s, %s", job.recorder, code, stderr)
        return {"state": "failed", "error": FAILED}

    def _end(self, job: Job, fields: Json) -> None:
        record = job.store.finish_transcript(job.sheet, job.recorder, job.recorded, fields)
        if record is not None and self.listener:
            self.listener(job.member, job.sheet, message(job.sheet, job.recorder, record))


def _parse(out: bytes) -> dict[str, Any] | None:
    """The run's one JSON object, or None for anything else or more than OUTPUT_MAX bytes."""
    if len(out) > OUTPUT_MAX:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def message(sheet: str, recorder: str, record: Json) -> Json:
    """The socket's recorder message for a transcript record."""
    keep = ("state", "recorded", "text", "error", "seconds")
    return {"type": "recorder", "sheet": sheet, "id": recorder} | {
        k: record[k] for k in keep if k in record
    }
