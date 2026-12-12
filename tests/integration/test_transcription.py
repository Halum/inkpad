"""Recorders 3 (#116): the transcription queue, its wall, restart and the recorder message."""

import importlib
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.client import ClientConnection

from inkpad import members, transcribe
from tests.conftest import FIXTURES, HOLD_TRANSCRIBER, App, wait_past
from tests.integration.test_live import _connect
from tests.integration.test_recorders import REC
from tests.integration.test_recordings import MP4, WEBM, recorder, sheet_with_recorder, upload
from tests.integration.test_sandbox import PYTHON, _bwrap_runs
from tests.integration.test_spaces import _add, _login, _space

FAKE = FIXTURES / "fake_transcriber.py"


def fake(mode: str, gate: Path | None = None) -> list[str]:
    return [sys.executable, str(FAKE), mode, str(gate or "-")]


def next_recorder(ws: ClientConnection) -> dict[str, Any]:
    """The next recorder message on the socket."""
    while (msg := json.loads(ws.recv(timeout=10)))["type"] != "recorder":
        pass
    found: dict[str, Any] = msg
    return found


def settled(app: App, sheet_id: str) -> dict[str, Any]:
    """The recorder once its transcript is no longer transcribing."""
    end = time.monotonic() + 10
    while (got := recorder(app, sheet_id))["state"] == "transcribing":
        assert time.monotonic() < end, got
        time.sleep(0.05)
    return got


def test_a_recording_becomes_a_transcript_that_reaches_every_device_live(
    start: Callable[..., App], tmp_path: Path
) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate))
    sid, _ = sheet_with_recorder(app)
    with _connect(app, f"/ws?sheet={sid}") as one, _connect(app, f"/ws?sheet={sid}") as two:
        assert upload(app.client, sid, query="?lang=en").status == 202
        firsts = [next_recorder(one), next_recorder(two)]
        recorded = firsts[0]["recorded"]
        want = {"type": "recorder", "sheet": sid, "id": REC, "recorded": recorded}
        assert firsts == [{**want, "state": "transcribing"}] * 2
        gate.touch()
        done = {**want, "state": "done", "text": f"en {len(MP4)} bytes", "seconds": 3.5}
        assert [next_recorder(one), next_recorder(two)] == [done] * 2
    got = settled(app, sid)
    assert got["state"] == "done"
    assert got["recording"]["text"] == f"en {len(MP4)} bytes"
    assert got["recording"]["seconds"] == 3.5


def pids(gate: Path, count: int = 1) -> list[int]:
    """The pids of held fake runs, once `count` of them have started."""
    path = Path(f"{gate}.pids")
    end = time.monotonic() + 10
    while len(found := path.read_text().split() if path.exists() else []) < count:
        assert time.monotonic() < end, found
        time.sleep(0.02)
    return [int(p) for p in found]


def gone(pid: int) -> bool:
    end = time.monotonic() + 5
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def transcript(app: App, sheet_id: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        (app.data / "sheets" / sheet_id / f"transcript-{REC}.json").read_text()
    )
    return found


@pytest.mark.parametrize(
    ("mode", "fields"),
    [
        ("fail", {"error": "transcription failed"}),
        ("garbage", {"error": "transcription failed"}),
        ("long", {"error": "longer than 10 minutes", "seconds": 700.0}),
    ],
)
def test_a_run_that_fails_or_is_too_long_ends_failed_with_its_reason(
    start: Callable[..., App], mode: str, fields: dict[str, Any]
) -> None:
    app = start(transcribe_command=fake(mode))
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    got = settled(app, sid)
    assert got["state"] == "failed"
    assert {k: got["recording"].get(k) for k in fields} == fields
    assert "text" not in got["recording"]


def test_a_run_past_the_timeout_is_killed_and_fails(
    start: Callable[..., App], tmp_path: Path
) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate), transcribe_timeout=1.0)
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    (pid,) = pids(gate)
    got = settled(app, sid)
    assert (got["state"], got["recording"]["error"]) == ("failed", "transcription timed out")
    assert gone(pid)


def test_a_member_may_have_five_transcriptions_waiting_and_a_sixth_upload_is_429(
    start: Callable[..., App], tmp_path: Path
) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate))
    sid, page = sheet_with_recorder(app)
    ids = [f"{n:012x}" for n in range(1, 7)]
    items = [{"id": i, "page": page, "x": 10, "y": 20 + 100 * n} for n, i in enumerate(ids)]
    folder = app.data / "sheets" / sid
    (folder / ".tmp-recorders.json").write_text(json.dumps({"items": items}))
    (folder / ".tmp-recorders.json").replace(folder / "recorders.json")
    for rec in ids[:5]:
        assert upload(app.client, sid, recorder=rec).status == 202
    reply = upload(app.client, sid, recorder=ids[5])
    assert reply.status == 429, reply.body
    assert "error" in reply.json
    assert not [p for p in folder.iterdir() if ids[5] in p.name]  # nothing kept
    gate.touch()
    end = time.monotonic() + 10
    while any(
        r["state"] != "done" for r in app.client.get(f"/api/sheets/{sid}").json["recorders"][:5]
    ):
        assert time.monotonic() < end
        time.sleep(0.05)
    assert upload(app.client, sid, recorder=ids[5]).status == 202  # room again


def test_replacing_a_recording_kills_its_running_job_and_only_the_new_one_is_transcribed(
    start: Callable[..., App], tmp_path: Path
) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate))
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    (first,) = pids(gate)
    wait_past(transcript(app, sid)["recorded"])
    assert upload(app.client, sid, body=WEBM, ctype="audio/webm").status == 202
    assert gone(first)
    pids(gate, 2)
    gate.touch()
    got = settled(app, sid)
    assert got["recording"]["text"] == f"de {len(WEBM)} bytes"
    assert got["recording"]["file"] == f"recording-{REC}.webm"
    (old,) = [p for p in (app.data / "trash").iterdir() if p.name.endswith("-recording")]
    assert json.loads((old / f"transcript-{REC}.json").read_text())["state"] == "transcribing"


def test_deleting_the_page_kills_the_job_and_writes_nothing_into_the_trash(
    start: Callable[..., App], tmp_path: Path
) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate))
    sid, page = sheet_with_recorder(app)
    app.client.post(f"/api/sheets/{sid}/pages", {})
    assert upload(app.client, sid).status == 202
    (pid,) = pids(gate)
    assert app.client.delete(f"/api/sheets/{sid}/pages/{page}").status == 200
    assert gone(pid)
    gate.touch()
    time.sleep(0.6)
    (moved,) = (app.data / "trash").rglob(f"transcript-{REC}.json")
    assert json.loads(moved.read_text())["state"] == "transcribing"
    assert not (app.data / "sheets" / sid / f"transcript-{REC}.json").exists()


def test_deleting_the_sheet_drops_its_queued_job(start: Callable[..., App], tmp_path: Path) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate))
    busy, _ = sheet_with_recorder(app)
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, busy).status == 202
    pids(gate)
    assert upload(app.client, sid).status == 202  # queued behind the held one
    assert app.client.delete(f"/api/sheets/{sid}").status == 200
    gate.touch()
    assert settled(app, busy)["state"] == "done"
    time.sleep(0.3)
    assert len(pids(gate)) == 1  # the deleted sheet's job never ran
    (moved,) = (app.data / "trash").rglob(f"transcript-{REC}.json")
    assert json.loads(moved.read_text())["state"] == "transcribing"


def test_removing_the_member_kills_their_running_job(
    start: Callable[..., App], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gate = tmp_path / "go"
    app = start(transcribe_command=fake("hold", gate))
    dee = _login(app, _add(app, capsys, "Dee"))
    sid, _ = sheet_with_recorder(app, dee)
    assert upload(dee, sid).status == 202
    (pid,) = pids(gate)
    space = _space(app, "Dee")
    members.remove_member(app.root, "Dee")
    assert gone(pid)
    gate.touch()
    time.sleep(0.6)
    (moved,) = (app.root / "trash").rglob(f"transcript-{REC}.json")
    assert json.loads(moved.read_text())["state"] == "transcribing"
    assert not space.exists()


def test_a_transcription_cut_off_by_a_restart_runs_again_once(
    start: Callable[..., App], tmp_path: Path
) -> None:
    app = start()  # held, never finishing
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    assert app.live
    app.live.spaces.transcriber.close()  # the server stops mid-run
    again = start(app.root, transcribe_command=fake("ok"))
    got = settled(again, sid)
    assert (got["state"], got["recording"]["text"]) == ("done", f"de {len(MP4)} bytes")


def test_a_retry_cut_off_by_a_second_restart_fails(start: Callable[..., App]) -> None:
    app = start()
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    assert app.live
    app.live.spaces.transcriber.close()
    second = start(app.root)  # retried, held again, cut off again
    assert transcript(second, sid)["retry"] is True
    assert second.live
    second.live.spaces.transcriber.close()
    third = start(app.root, transcribe_command=fake("ok"))
    got = recorder(third, sid)
    assert got["state"] == "failed"
    assert got["recording"]["error"] == "transcription was cut off twice by a restart"


def test_without_bubblewrap_the_default_transcriber_fails_at_once(
    start: Callable[..., App], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))  # no bwrap on it
    model = tmp_path / "model"
    model.mkdir()
    app = start(transcribe_command=None, transcribe_model=model)
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    got = settled(app, sid)
    assert got["state"] == "failed"
    assert got["recording"]["error"] == (
        "bubblewrap is not installed: transcription never runs unwalled"
    )


def test_a_command_that_cannot_start_ends_failed(start: Callable[..., App], tmp_path: Path) -> None:
    app = start(transcribe_command=[str(tmp_path / "no-such-transcriber")])
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid).status == 202
    got = settled(app, sid)
    assert (got["state"], got["recording"]["error"]) == ("failed", "transcription failed")


def test_the_default_test_transcriber_holds(tmp_path: Path) -> None:
    proc = subprocess.Popen([*HOLD_TRANSCRIBER, "de", str(tmp_path / "r.m4a")])
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=1)
    finally:
        proc.kill()
        proc.wait()


FAKE_BWRAP = f"""#!{PYTHON}
import json, os, sys
seen = {{"argv": sys.argv[1:], "env": dict(os.environ)}}
print(json.dumps({{"text": json.dumps(seen), "seconds": 1}}))
"""


def test_the_default_transcriber_runs_walled_with_no_network_and_only_read_only_parts(
    start: Callable[..., App], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "bwrap").write_text(FAKE_BWRAP)
    (tools / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("INKPAD_SERVER_ONLY", "never in a run")
    model = tmp_path / "model"
    model.mkdir()
    app = start(transcribe_command=None, transcribe_model=model)
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid, query="?lang=en").status == 202
    seen = json.loads(settled(app, sid)["recording"]["text"])
    argv, env = seen["argv"], seen["env"]
    recording = str((app.data / "sheets" / sid / f"recording-{REC}.m4a").resolve())
    pairs = list(zip(argv, argv[1:], argv[2:], strict=False))
    for part in (str(model.resolve()), recording, PYTHON):
        assert ("--ro-bind", part, part) in pairs
    assert "--bind" not in argv  # nothing writable but the fresh /tmp
    for flag in ("--unshare-all", "--die-with-parent", "--new-session"):
        assert flag in argv
    assert "--share-net" not in argv
    assert "/run/inkpad-gate" not in argv  # no way out at all
    assert ("--tmpfs", "/tmp") in list(itertools.pairwise(argv))  # noqa: S108
    run = argv[argv.index("--") + 1 :]
    assert run[:4] == [PYTHON, "-I", "-S", "-c"]
    assert run[5:8] == [str(model.resolve()), "en", recording]
    assert env.get("HF_HUB_OFFLINE") == "1"
    assert "INKPAD_SERVER_ONLY" not in env


FAKE_WHISPER = """
import json, os

class WhisperModel:
    def __init__(self, model, **options):
        self.seen = {"model": model, **options}

    def transcribe(self, audio, **options):
        self.seen.update(audio=audio, **options)
        with open(os.environ["FAKE_WHISPER_LOG"], "w") as log:
            json.dump(self.seen, log)
        info = type("Info", (), {"duration": float(os.environ["FAKE_WHISPER_SECONDS"])})

        def segments():
            if info.duration > 605:
                raise AssertionError("a long recording is never decoded")
            for text in (" Ich heiße ", "Sajjad. "):
                yield type("Segment", (), {"text": text})

        return segments(), info
"""


@pytest.mark.parametrize(
    ("seconds", "out"),
    [(4.0, {"text": "Ich heiße Sajjad.", "seconds": 4.0}), (700.0, {"seconds": 700.0})],
)
def test_the_walled_script_forces_the_language_and_prints_one_json_object(
    tmp_path: Path, seconds: float, out: dict[str, Any]
) -> None:
    site = tmp_path / "site"
    (site / "faster_whisper").mkdir(parents=True)
    (site / "faster_whisper" / "__init__.py").write_text(FAKE_WHISPER)
    log = tmp_path / "seen.json"
    env = {"FAKE_WHISPER_LOG": str(log), "FAKE_WHISPER_SECONDS": str(seconds)}
    run = subprocess.run(
        [PYTHON, "-I", "-S", "-c", transcribe.SCRIPT, "/m", "de", "/r.m4a", str(site)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert json.loads(run.stdout) == out
    assert json.loads(log.read_text()) == {
        "model": "/m",
        "device": "cpu",
        "compute_type": "int8",
        "audio": "/r.m4a",
        "language": "de",
        "vad_filter": False,
    }


REAL_MODEL = Path(os.environ.get("INKPAD_TRANSCRIBE_MODEL", str(transcribe.MODEL))).resolve()


def _real_ready() -> bool:
    return (
        _bwrap_runs()
        and REAL_MODEL.is_dir()
        and importlib.util.find_spec("faster_whisper") is not None
    )


@pytest.mark.skipif(not _real_ready(), reason="needs bwrap, faster-whisper and the small model")
def test_the_real_whisper_small_transcribes_through_the_wall(
    start: Callable[..., App], tmp_path: Path
) -> None:
    av: Any = importlib.import_module("av")
    np: Any = importlib.import_module("numpy")
    path = tmp_path / "tone.ogg"
    with av.open(str(path), "w", format="ogg") as box:
        stream = box.add_stream("libopus", rate=48000, layout="mono")
        samples = (np.sin(np.arange(48000 * 2) * 440 * 2 * np.pi / 48000) * 0.1).astype("float32")
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = 48000
        for packet in [*stream.encode(frame), *stream.encode(None)]:
            box.mux(packet)
    app = start(transcribe_command=None, transcribe_model=REAL_MODEL)
    sid, _ = sheet_with_recorder(app)
    assert upload(app.client, sid, body=path.read_bytes(), ctype="audio/ogg").status == 202
    end = time.monotonic() + 300
    while (got := recorder(app, sid))["state"] == "transcribing":
        assert time.monotonic() < end
        time.sleep(0.5)
    assert got["state"] == "done", got
    assert 1.5 < got["recording"]["seconds"] < 2.5
