"""Sounds 2 (#209): the server makes missing clips with a text-to-speech voice, one at a time."""

import errno
import importlib.util
import io
import json
import logging
import os
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from websockets.sync.client import ClientConnection

from inkpad import members, speak, speak_run
from inkpad.store import Limits
from tests.conftest import FIXTURES, App, Client
from tests.integration.test_live import _connect
from tests.integration.test_recorders import REC
from tests.integration.test_recordings import MP4, sheet_with_recorder
from tests.integration.test_sounds import SOUND, put_clip, shown, sound, write_sounds
from tests.integration.test_spaces import _add, _login, _sheet, _space

ALIVE = 0.4  # seconds in which a clip that must not be made would be


class Voice:
    """The fake voice: what it was asked, and a gate that holds its answers back."""

    def __init__(self, gate: Path) -> None:
        self.command = [sys.executable, str(FIXTURES / "fake_voice.py"), str(gate)]
        self._calls = Path(f"{gate}.calls")
        self._hold = Path(f"{gate}.hold")

    def calls(self, count: int = 0) -> list[dict[str, Any]]:
        """Every call so far, once there are at least `count`."""
        end = time.monotonic() + 10
        while len(found := self._read()) < count:
            assert time.monotonic() < end, found
            time.sleep(0.02)
        return found

    def said(self, count: int = 0) -> list[str]:
        return [call["text"] for call in self.calls(count)]

    def _read(self) -> list[dict[str, Any]]:
        lines = self._calls.read_text().splitlines() if self._calls.exists() else []
        return [json.loads(line) for line in lines]

    def hold(self) -> None:
        self._hold.touch()

    def release(self) -> None:
        self._hold.unlink()


def next_sounds(ws: ClientConnection) -> list[dict[str, Any]]:
    """The list of the next sounds message on the socket."""
    while (msg := json.loads(ws.recv(timeout=10)))["type"] != "sounds":
        pass
    assert set(msg) == {"type", "sounds"}
    found: list[dict[str, Any]] = msg["sounds"]
    return found


def open_sheet(client: Client, sheet_id: str) -> list[str]:
    """Open the sheet as its page app does; the ids of the sounds it can play."""
    reply = client.get(f"/api/sheets/{sheet_id}")
    assert reply.status == 200, reply.body
    return [s["id"] for s in reply.json["sounds"]]


def made(app: App, sheet_id: str, count: int) -> list[str]:
    """The names of the sheet's clips, once there are `count`."""
    folder = app.data / "sheets" / sheet_id
    end = time.monotonic() + 10
    while len(names := sorted(p.name for p in folder.glob("sound-*"))) < count:
        assert time.monotonic() < end, names
        time.sleep(0.02)
    return names


def speaking(app: App, *says: str) -> tuple[str, str]:
    """A new sheet with one sound for each text, none with a clip: its id and its page's."""
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    items = [sound(page, id=f"{n:012x}", say=say) for n, say in enumerate(says)]
    write_sounds(app, sheet["id"], items)
    return sheet["id"], page


@pytest.fixture
def voice(tmp_path: Path) -> Voice:
    return Voice(tmp_path / "voice")


def test_opening_a_sheet_makes_the_missing_clip_and_every_open_device_shows_it(
    start: Callable[..., App], voice: Voice
) -> None:
    app = start(speech_command=voice.command)
    sheet = app.new_sheet()
    sid, page = sheet["id"], sheet["pages"][0]["id"]
    write_sounds(app, sid, [sound(page, lang="en")])
    with _connect(app, f"/ws?sheet={sid}") as one, _connect(app, f"/ws?sheet={sid}") as two:
        assert app.client.get(f"/api/sheets/{sid}").json["sounds"] == []  # it never waits
        assert [next_sounds(one), next_sounds(two)] == [[shown(page)]] * 2
    clip = app.client.get(f"/files/{sid}/sound-{SOUND}.mp3")
    assert (clip.status, clip.body) == (200, b"ID3en der Hund")
    assert app.client.get(f"/api/sheets/{sid}").json["sounds"] == [shown(page)]
    assert voice.said() == ["der Hund"]


# -- off, and how the voice runs ----------------------------------------------------------------


def test_speech_is_off_by_default(start: Callable[..., App]) -> None:
    app = start()
    sid, _ = speaking(app, "der Hund")
    assert open_sheet(app.client, sid) == []
    time.sleep(ALIVE)
    assert made(app, sid, 0) == []


def test_only_edge_with_its_package_or_a_command_switches_speech_on(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    there = True
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if there else None)
    assert speak.command_from_env({}) is None
    assert speak.command_from_env({"INKPAD_SPEECH": ""}) is None
    script = str(Path(speak_run.__file__).resolve())
    edge = {"INKPAD_SPEECH": "edge"}
    assert speak.command_from_env(edge) == [sys.executable, "-I", script]
    assert speak.command_from_env({"INKPAD_SPEECH_COMMAND": "say 'a b'"}) == ["say", "a b"]
    assert caplog.records == []
    assert speak.command_from_env({"INKPAD_SPEECH": "azure"}) is None
    there = False
    assert speak.command_from_env(edge) is None
    assert [r.levelno for r in caplog.records] == [logging.ERROR] * 2
    assert "edge-tts" in caplog.text


def test_the_voice_gets_the_words_on_stdin_and_a_bare_environment(
    start: Callable[..., App], voice: Voice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "secret")
    app = start(speech_command=voice.command)
    sid, _ = speaking(app, "Schöne Grüße")
    open_sheet(app.client, sid)
    (call,) = voice.calls(1)
    assert call["text"] == "Schöne Grüße"
    assert call["argv"][1:] == ["de"]  # behind the fake's own gate
    # What Python and macOS add for themselves in any process is not the server's.
    added = {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
    assert set(call["env"]) - added == {"PATH", "HOME", "LANG"}


@pytest.mark.parametrize(
    "say", ["fail geheim", "silent geheim", "empty geheim", "garbage geheim", "huge geheim"]
)
def test_a_failed_clip_is_not_kept_and_the_log_never_holds_the_words(
    start: Callable[..., App], voice: Voice, caplog: pytest.LogCaptureFixture, say: str
) -> None:
    app = start(speech_command=voice.command)
    sid, _ = speaking(app, say)
    with caplog.at_level(logging.DEBUG):
        open_sheet(app.client, sid)
        voice.calls(1)
        wait_for_log(caplog, "speech: a clip for sheet")
    assert "geheim" not in caplog.text
    assert made(app, sid, 0) == []
    assert list(app.data.rglob(".tmp-*")) == []


def wait_for_log(caplog: pytest.LogCaptureFixture, text: str) -> None:
    end = time.monotonic() + 10
    while text not in caplog.text:
        assert time.monotonic() < end, caplog.text
        time.sleep(0.02)


def gone(pid: int) -> bool:
    end = time.monotonic() + 5
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def test_a_voice_that_hangs_is_killed_after_the_timeout(
    start: Callable[..., App], voice: Voice, caplog: pytest.LogCaptureFixture
) -> None:
    app = start(speech_command=voice.command, speech_timeout=0.5)
    sid, _ = speaking(app, "hang")
    open_sheet(app.client, sid)
    (call,) = voice.calls(1)
    assert gone(call["pid"])
    wait_for_log(caplog, "timed out")


def test_a_wrappers_own_child_is_killed_with_it(
    start: Callable[..., App], voice: Voice, caplog: pytest.LogCaptureFixture
) -> None:
    wrapper = ["sh", "-c", '"$@"; exit $?', "sh", *voice.command]
    app = start(speech_command=wrapper, speech_timeout=0.5)
    sid, _ = speaking(app, "hang")
    open_sheet(app.client, sid)
    (call,) = voice.calls(1)
    assert gone(call["pid"])
    wait_for_log(caplog, "timed out")


def test_a_child_that_outlives_the_voice_holds_no_other_clip_back(
    start: Callable[..., App], voice: Voice, tmp_path: Path
) -> None:
    left = tmp_path / "left"
    wrapper = ["sh", "-c", f'sleep 60 & echo $! >> "{left}"; "$@"', "sh", *voice.command]
    app = start(speech_command=wrapper)
    sid, _ = speaking(app, "eins", "zwei")
    open_sheet(app.client, sid)
    assert len(made(app, sid, 2)) == 2
    assert all(gone(int(pid)) for pid in left.read_text().split())


def test_a_voice_that_ends_as_it_is_killed_stops_nothing(
    start: Callable[..., App], voice: Voice, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = start(speech_command=voice.command)
    voice.hold()
    sid, _ = speaking(app, "eins")
    open_sheet(app.client, sid)
    voice.calls(1)
    real = os.killpg

    def ended(pid: int, sig: int) -> None:
        real(pid, sig)
        raise PermissionError(errno.EPERM, "Operation not permitted")  # macOS, not reaped yet

    monkeypatch.setattr(os, "killpg", ended)
    assert app.live
    speaker = app.live.spaces.speaker
    speaker.close()
    assert not any(t.is_alive() for t in speaker._threads)


def test_a_clip_the_disk_does_not_take_is_logged(
    start: Callable[..., App], voice: Voice, caplog: pytest.LogCaptureFixture
) -> None:
    app = start(speech_command=voice.command)
    sid, _ = speaking(app, "geheim")
    folder = app.data / "sheets" / sid
    voice.hold()
    open_sheet(app.client, sid)
    voice.calls(1)
    folder.chmod(0o500)
    try:
        voice.release()
        wait_for_log(caplog, "could not be kept")
    finally:
        folder.chmod(0o755)
    assert "geheim" not in caplog.text


def test_the_servers_stop_kills_the_voice(start: Callable[..., App], voice: Voice) -> None:
    app = start(speech_command=voice.command)
    sid, _ = speaking(app, "hang")
    open_sheet(app.client, sid)
    (call,) = voice.calls(1)
    assert app.live
    app.live.spaces.speaker.close()
    assert gone(call["pid"])


def test_a_command_that_cannot_start_is_a_failure(
    start: Callable[..., App], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = start(speech_command=[str(tmp_path / "missing")])
    sid, _ = speaking(app, "der Hund")
    open_sheet(app.client, sid)
    wait_for_log(caplog, "could not start (FileNotFoundError)")


# -- the queue ----------------------------------------------------------------------------------


def test_sheets_take_turns_one_clip_at_a_time(start: Callable[..., App], voice: Voice) -> None:
    app = start(speech_command=voice.command)
    voice.hold()
    long, _ = speaking(app, "a1", "a2", "a3")
    short, _ = speaking(app, "b1", "b2")
    open_sheet(app.client, long)
    voice.calls(1)
    open_sheet(app.client, short)
    open_sheet(app.client, short)  # queued once
    assert voice.said() == ["a1"]  # one at a time, and requests are answered meanwhile
    voice.release()
    assert voice.said(5) == ["a1", "b1", "a2", "b2", "a3"]
    made(app, long, 3)
    time.sleep(ALIVE)
    assert len(voice.calls()) == 5  # a clip that is there is never made again
    open_sheet(app.client, long)
    time.sleep(ALIVE)
    assert len(voice.calls()) == 5


def test_a_failure_pauses_the_whole_worker(start: Callable[..., App], voice: Voice) -> None:
    app = start(speech_command=voice.command)
    bad, _ = speaking(app, "fail")
    good, _ = speaking(app, "gut")
    open_sheet(app.client, bad)
    voice.calls(1)
    open_sheet(app.client, good)
    open_sheet(app.client, bad)
    time.sleep(ALIVE)
    assert voice.said() == ["fail"]


def test_three_failures_in_a_row_empty_the_queue_and_the_next_open_fills_it(
    start: Callable[..., App], voice: Voice
) -> None:
    app = start(speech_command=voice.command, speech_pause=0.05)
    voice.hold()
    sheets = [speaking(app, say)[0] for say in ("fail 1", "fail 2", "fail 3", "vier")]
    for sid in sheets:
        open_sheet(app.client, sid)
    voice.calls(1)
    voice.release()
    assert voice.said(3) == ["fail 1", "fail 2", "fail 3"]
    time.sleep(ALIVE)
    assert len(voice.calls()) == 3  # the fourth sheet is off the queue too
    open_sheet(app.client, sheets[3])
    assert len(made(app, sheets[3], 1)) == 1


@pytest.mark.parametrize("say", ["silent", "empty", "garbage", "huge"])
def test_words_that_give_no_audio_fail_alone(
    start: Callable[..., App], voice: Voice, say: str
) -> None:
    app = start(speech_command=voice.command)  # a pause would last 60 s
    voice.hold()
    sheets = [speaking(app, f"{say} {n}", "gut")[0] for n in range(4)]
    for sid in sheets:
        open_sheet(app.client, sid)
    voice.calls(1)
    voice.release()
    for sid in sheets:
        assert made(app, sid, 1) == [f"sound-{1:012x}.mp3"]
    time.sleep(ALIVE)
    assert sorted(voice.said()) == sorted([*(["gut"] * 4), *(f"{say} {n}" for n in range(4))])


def test_a_connection_closed_before_any_audio_is_an_outage(
    start: Callable[..., App], voice: Voice
) -> None:
    app = start(speech_command=voice.command)
    sid, _ = speaking(app, "closed", "gut")
    open_sheet(app.client, sid)
    voice.calls(1)
    time.sleep(ALIVE)
    assert voice.said() == ["closed"]


def test_a_stalled_upload_in_one_space_holds_no_clip_back(
    start: Callable[..., App], voice: Voice, capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(speech_command=voice.command)
    ann = _login(app, _add(app, capsys, "Ann"))
    hers, page = sheet_with_recorder(app, ann)
    folder = _space(app, "Ann") / "sheets" / hers
    (folder / "sounds.json").write_text(json.dumps({"items": [sound(page)]}))
    sid, _ = speaking(app, "der Hund")
    head = f"POST /api/sheets/{hers}/recorders/{REC}/recording?lang=de HTTP/1.0\r\n"
    head += f"Content-Type: audio/mp4\r\nContent-Length: {len(MP4) + 100}\r\n"
    with socket.create_connection(("127.0.0.1", app.port), timeout=30) as sock:
        sock.sendall(f"{head}Cookie: {ann.cookie}\r\n\r\n".encode() + MP4)
        end = time.monotonic() + 10
        while not list(folder.glob(".tmp-*")):  # the server is reading the body
            assert time.monotonic() < end
            time.sleep(0.02)
        open_sheet(ann, hers)
        voice.calls(1)
        open_sheet(app.client, sid)
        assert len(made(app, sid, 1)) == 1
        assert (folder / f"sound-{SOUND}.mp3").exists()


def test_words_the_service_fails_on_hold_no_other_sound_back_and_never_loop(
    start: Callable[..., App], voice: Voice
) -> None:
    app = start(speech_command=voice.command, speech_pause=0.05)
    sid, _ = speaking(app, "fail", "gut", "besser")
    open_sheet(app.client, sid)
    assert len(made(app, sid, 2)) == 2
    assert voice.said(5) == ["fail", "gut", "besser", "fail", "fail"]
    time.sleep(ALIVE)
    assert len(voice.calls()) == 5


@pytest.mark.parametrize("filled", [1_100_000, 1024 * 1024 - 150_000], ids=["full", "nearly"])
def test_a_full_space_makes_no_clip(
    start: Callable[..., App], voice: Voice, capsys: pytest.CaptureFixture[str], filled: int
) -> None:
    app = start(speech_command=voice.command, limits=Limits(space_mb=1))
    ann = _login(app, _add(app, capsys, "Ann"))
    sheet = _sheet(ann)
    folder = _space(app, "Ann") / "sheets" / sheet["id"]
    items = [sound(sheet["pages"][0]["id"])]
    (folder / "sounds.json").write_text(json.dumps({"items": items}))
    filler = folder / "filler"
    filler.write_bytes(b"x" * filled)
    open_sheet(ann, sheet["id"])
    time.sleep(ALIVE)
    assert voice.calls() == []
    filler.unlink()
    open_sheet(ann, sheet["id"])
    voice.calls(1)


# -- when a finished clip may be written (spec #207, review B3) ---------------------------------


def _edit(**fields: Any) -> Callable[[App, str, str], object]:
    return lambda app, sid, page: write_sounds(app, sid, [sound(page) | fields])


def _delete_page(app: App, sid: str, page: str) -> None:
    assert app.client.delete(f"/api/sheets/{sid}/pages/{page}").status == 200


def _delete_sheet(app: App, sid: str, page: str) -> None:
    assert app.client.delete(f"/api/sheets/{sid}").status == 200


@pytest.mark.parametrize(
    ("change", "left"),
    [
        (_edit(say="die Katze"), []),
        (_edit(lang="en"), []),
        (lambda app, sid, page: write_sounds(app, sid, []), []),
        (lambda app, sid, page: put_clip(app, sid, ext="m4a"), [f"sound-{SOUND}.m4a"]),
        (_delete_page, []),
        (_delete_sheet, []),
        (_edit(box=[10, 20, 30, 40], side="left"), [f"sound-{SOUND}.mp3"]),
    ],
    ids=["say", "lang", "removed", "own recording", "page deleted", "sheet deleted", "moved"],
)
def test_a_clip_is_written_only_when_its_sound_is_unchanged_and_has_none(
    start: Callable[..., App],
    voice: Voice,
    change: Callable[[App, str, str], object],
    left: list[str],
) -> None:
    app = start(speech_command=voice.command)
    sheet = app.new_sheet()
    sid, page = sheet["id"], sheet["pages"][0]["id"]
    app.client.post(f"/api/sheets/{sid}/pages", {})
    write_sounds(app, sid, [sound(page)])
    voice.hold()
    open_sheet(app.client, sid)
    voice.calls(1)
    change(app, sid, page)
    other, _ = speaking(app, "danach")  # and the store takes writes while the voice is asked
    open_sheet(app.client, other)
    voice.release()
    made(app, other, 1)  # the held clip has been judged by then
    first = [p.name for p in app.data.rglob("sound-*") if p.read_bytes() == b"ID3de der Hund"]
    kept = [p.name for p in (app.data / "sheets" / sid).glob("sound-*")]
    assert first == [n for n in left if n.endswith(".mp3")]
    if left:
        assert kept == left


def test_removing_the_member_drops_the_clip_being_made(
    start: Callable[..., App], voice: Voice, capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(speech_command=voice.command)
    dee = _login(app, _add(app, capsys, "Dee"))
    sheet = _sheet(dee)
    space = _space(app, "Dee")
    items = [sound(sheet["pages"][0]["id"])]
    (space / "sheets" / sheet["id"] / "sounds.json").write_text(json.dumps({"items": items}))
    voice.hold()
    open_sheet(dee, sheet["id"])
    voice.calls(1)
    members.remove_member(app.root, "Dee")
    voice.release()
    other, _ = speaking(app, "danach")
    open_sheet(app.client, other)
    made(app, other, 1)
    assert not space.exists()
    assert [p.name for p in (app.root / "trash").rglob("sound-*")] == []


@pytest.mark.parametrize("ext", ["mp3", "m4a"])
def test_a_link_under_a_clips_name_is_left_alone(
    start: Callable[..., App], voice: Voice, ext: str
) -> None:
    app = start(speech_command=voice.command)
    sheet = app.new_sheet()
    write_sounds(app, sheet["id"], [sound(sheet["pages"][0]["id"])])
    link = app.data / "sheets" / sheet["id"] / f"sound-{SOUND}.{ext}"
    link.symlink_to(app.data / "elsewhere")
    open_sheet(app.client, sheet["id"])
    time.sleep(ALIVE)
    assert voice.calls() == []
    assert link.is_symlink()


# -- public sheets, copies and the message ------------------------------------------------------


def test_a_public_view_makes_no_clip_and_a_copy_makes_its_own(
    start: Callable[..., App], voice: Voice, capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(speech_command=voice.command)
    ann = _login(app, _add(app, capsys, "Ann"))
    sid, _ = speaking(app, "der Hund")
    app.client.put(f"/api/sheets/{sid}/public", {"public": True})
    assert open_sheet(ann, sid) == []
    time.sleep(ALIVE)
    assert voice.calls() == []
    copy = ann.post(f"/api/sheets/{sid}/copy", {}).json["id"]
    open_sheet(ann, copy)
    end = time.monotonic() + 10
    while open_sheet(ann, copy) != ["0" * 12]:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert made(app, sid, 0) == []


def test_messages_are_bundled_and_the_last_one_has_every_clip(
    start: Callable[..., App], voice: Voice
) -> None:
    app = start(speech_command=voice.command)
    sid, _ = speaking(app, *"abcdefgh")
    with _connect(app, f"/ws?sheet={sid}") as ws:
        asked = time.monotonic()
        open_sheet(app.client, sid)
        lists = [next_sounds(ws)]
        while len(lists[-1]) < 8:
            lists.append(next_sounds(ws))
        took = time.monotonic() - asked
    assert took >= len(lists) - 1  # at most one a second
    assert [len(x) for x in lists] == sorted({len(x) for x in lists})  # each one has more


# -- the script that asks the service -----------------------------------------------------------


class Stdout:
    def __init__(self) -> None:
        self.buffer = io.BytesIO()


def _run_script(
    monkeypatch: pytest.MonkeyPatch, lang: str, words: str, *, fails: bool = False
) -> tuple[int, bytes, list[Any]]:
    """speak_run with a fake edge_tts: its exit code, its stdout and what the library was given."""
    given: list[Any] = []

    class Communicate:
        def __init__(self, text: str, voice: str, *, rate: str) -> None:
            given.extend([text, voice, rate])

        def stream_sync(self) -> Any:
            yield {"type": "audio", "data": b"ID3"}
            if fails:
                raise ValueError(f"cannot say {given[0]}")
            yield {"type": "SentenceBoundary", "text": given[0]}
            yield {"type": "audio", "data": b"more"}

    out = Stdout()
    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=Communicate))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(words.encode())))
    monkeypatch.setattr(sys, "stdout", out)
    return speak_run.main([lang]), out.buffer.getvalue(), given


@pytest.mark.parametrize(
    ("lang", "name"), [("de", "de-DE-ChristophNeural"), ("en", "en-GB-OliverNeural")]
)
def test_the_script_asks_for_the_languages_voice_and_prints_only_audio(
    monkeypatch: pytest.MonkeyPatch, lang: str, name: str
) -> None:
    code, out, given = _run_script(monkeypatch, lang, "schön")
    assert (code, out, given) == (0, b"ID3more", ["schön", name, "-12%"])


def test_the_script_tells_only_the_kind_of_a_failure_and_the_log_shows_it(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    code, _, _ = _run_script(monkeypatch, "de", "geheim", fails=True)
    err = capfd.readouterr().err
    assert (code, err) == (1, "speak_run failed: ValueError\n")
    found = speak.KIND.search(err)
    assert found
    assert found[1] == "ValueError"
