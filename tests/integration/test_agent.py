"""Ask Claude: one run per sheet for a logged-in device, status over the socket."""

import json
import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from inkpad.agent import command_from_env, default_command
from tests.conftest import App

FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
DAY = 86400


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_command=FAKE)


def _ask(app: App, sheet_id: str, body: dict[str, Any] | None = None) -> Any:
    return app.client.request(
        "POST",
        f"/api/sheets/{sheet_id}/ask",
        body if body is not None else {"kind": "check"},
    )


def _wait_not_working(app: App, sheet_id: str, timeout: float = 10.0) -> str:
    assert app.agent
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        state = app.agent.state(sheet_id)
        if state != "working":
            return state
        time.sleep(0.02)
    pytest.fail("the run did not end")


def _connect(app: App, sheet_id: str) -> ClientConnection:
    return connect(
        f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet_id}",
        origin=Origin(f"http://127.0.0.1:{app.port}"),
        additional_headers={"Cookie": app.cookie},
        open_timeout=5,
    )


def _agent_state(ws: ClientConnection, timeout: float = 5.0) -> str:
    """The next agent message's state (other messages are skipped)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msg = json.loads(ws.recv(timeout=timeout))
        if msg["type"] == "agent":
            return str(msg["state"])
    pytest.fail("no agent message")


def test_a_check_is_recorded_and_answered_with_marks(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    reply = _ask(agent_app, sheet["id"], {"kind": "check", "page": page, "note": "be kind"})
    assert reply.status == 202
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"
    folder = agent_app.data / "sheets" / sheet["id"]
    (request,) = [p for p in (folder / "requests").glob("*.json") if "result" not in p.name]
    assert json.loads(request.read_text())["kind"] == "check"
    assert json.loads(request.read_text())["page"] == page
    assert json.loads(request.read_text())["note"] == "be kind"
    marks = agent_app.client.get(f"/api/sheets/{sheet['id']}").json["marks"]
    assert marks[page][0]["text"] == "checked"
    ran = json.loads((folder / "ran.json").read_text())
    assert ran["cwd"] == str(folder.resolve())
    assert sheet["id"] in ran["prompt"]
    assert page in ran["prompt"]
    assert "be kind" in ran["prompt"]
    result = json.loads(request.with_suffix(".result.json").read_text())
    assert result["state"] == "done"
    assert result["exit"] == 0


def test_marks_the_server_renames_after_a_good_run_reach_a_device_over_the_socket(
    agent_app: App,
) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    with _connect(agent_app, sheet["id"]) as ws:
        reply = _ask(agent_app, sheet["id"], {"kind": "check", "page": page})
        assert reply.status == 202
        end = time.monotonic() + 10
        while time.monotonic() < end:
            msg = json.loads(ws.recv(timeout=10))
            if msg["type"] == "marks" and msg["marks"].get(page):
                assert msg["marks"][page][0]["text"] == "checked"
                return
    pytest.fail("the marks never reached the device")


def test_a_failed_run_leaves_its_temp_marks_unapplied(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    reply = _ask(agent_app, sheet["id"], {"kind": "check", "note": "failafter"})
    assert reply.status == 202
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    folder = agent_app.data / "sheets" / sheet["id"]
    assert not (folder / "marks.json").exists()
    assert agent_app.client.get(f"/api/sheets/{sheet['id']}").json["marks"] == {}


def test_a_stale_temp_marks_file_is_not_applied_by_a_later_run_that_writes_none(
    agent_app: App,
) -> None:
    sheet = agent_app.new_sheet()
    _ask(agent_app, sheet["id"], {"kind": "check", "note": "failafter"})
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    folder = agent_app.data / "sheets" / sheet["id"]
    _ask(agent_app, sheet["id"], {"kind": "check", "note": "quiet"})
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"
    assert not (folder / "marks.json").exists()
    (stale,) = (folder / "requests").glob("*.stale.tmp-marks.json")  # set aside, not deleted
    assert json.loads(stale.read_text()) == {"pages": {}}


def test_the_prompt_names_the_sheet_instructions_only_when_they_exist(agent_app: App) -> None:
    assert agent_app.agent
    sheet = agent_app.new_sheet()
    request = {"kind": "check"}
    assert "instructions.md" not in agent_app.agent.prompt(sheet["id"], request)
    (agent_app.data / "sheets" / sheet["id"] / "instructions.md").write_text("grade it")
    assert "instructions.md" in agent_app.agent.prompt(sheet["id"], request)
    assert "marks.json" in agent_app.agent.prompt(sheet["id"], request)


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"kind": "burn"}, 400),
        ({}, 400),
        ({"kind": "check", "note": 5}, 400),
        ({"kind": "check", "note": "x" * 1001}, 400),
        ({"kind": "check", "page": "0" * 12}, 404),
        ({"kind": "check", "page": "nope"}, 404),
    ],
)
def test_a_bad_request_is_refused_and_starts_nothing(
    agent_app: App, body: dict[str, Any], status: int
) -> None:
    sheet = agent_app.new_sheet()
    assert _ask(agent_app, sheet["id"], body).status == status
    assert not (agent_app.data / "sheets" / sheet["id"] / "requests").exists()


def test_ask_on_an_unknown_sheet_is_404(agent_app: App) -> None:
    assert _ask(agent_app, "0" * 12).status == 404


def test_a_busy_sheet_answers_409_until_the_run_ends(agent_app: App, tmp_path: Path) -> None:
    sheet = agent_app.new_sheet()
    gate = tmp_path / "gate"
    assert _ask(agent_app, sheet["id"], {"kind": "check", "note": f"wait:{gate}"}).status == 202
    assert agent_app.agent
    assert agent_app.agent.state(sheet["id"]) == "working"
    assert _ask(agent_app, sheet["id"]).status == 409
    assert len(list((agent_app.data / "sheets" / sheet["id"] / "requests").glob("*"))) == 1
    gate.write_text("go")
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"
    assert _ask(agent_app, sheet["id"]).status == 202


def test_two_sheets_run_at_the_same_time(agent_app: App, tmp_path: Path) -> None:
    first, second = agent_app.new_sheet("A"), agent_app.new_sheet("B")
    gate = tmp_path / "gate"
    body = {"kind": "check", "note": f"wait:{gate}"}
    assert _ask(agent_app, first["id"], body).status == 202
    assert _ask(agent_app, second["id"], body).status == 202
    assert agent_app.agent
    assert agent_app.agent.state(first["id"]) == agent_app.agent.state(second["id"]) == "working"
    gate.write_text("go")
    assert _wait_not_working(agent_app, first["id"]) == "idle"
    assert _wait_not_working(agent_app, second["id"]) == "idle"


def test_a_failed_run_is_logged_recorded_and_the_sheet_can_be_asked_again(
    agent_app: App, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = agent_app.new_sheet()
    with caplog.at_level(logging.ERROR, logger="inkpad"):
        assert _ask(agent_app, sheet["id"], {"kind": "check", "note": "fail"}).status == 202
        assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    assert "exit 3" in caplog.text
    assert "plan limit reached" in caplog.text
    folder = agent_app.data / "sheets" / sheet["id"] / "requests"
    (result,) = folder.glob("*.result.json")
    recorded = json.loads(result.read_text())
    assert recorded["state"] == "failed"
    assert recorded["exit"] == 3
    assert "plan limit reached" in recorded["stderr"]
    assert _ask(agent_app, sheet["id"]).status == 202
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"


def test_a_run_that_takes_too_long_is_stopped_and_fails(start: Callable[..., App]) -> None:
    app = start(agent_command=FAKE, agent_timeout=0.5)
    sheet = app.new_sheet()
    assert _ask(app, sheet["id"], {"kind": "check", "note": "hang"}).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"


def test_a_command_that_cannot_start_fails_the_run(start: Callable[..., App]) -> None:
    app = start(agent_command=["/nonexistent/agent"])
    sheet = app.new_sheet()
    assert _ask(app, sheet["id"]).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"
    assert _ask(app, sheet["id"]).status == 202  # and the lock was released


def test_a_run_started_while_its_member_is_removed_is_killed(
    start: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    app = start(agent_command=[sys.executable, "-c", "import time; time.sleep(30)"])
    sheet = app.new_sheet()
    assert app.agent
    real = subprocess.Popen
    started: list[subprocess.Popen[str]] = []

    def cancel_then_start(*args: Any, **kwargs: Any) -> subprocess.Popen[str]:
        assert app.agent
        app.agent.cancel()  # the member is removed while the run's thread is starting it
        started.append(real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(subprocess, "Popen", cancel_then_start)
    assert _ask(app, sheet["id"]).status == 202
    end = time.monotonic() + 10
    while not started and time.monotonic() < end:
        time.sleep(0.02)
    assert started[0].wait(timeout=10) == -9


def test_a_socket_gets_the_state_on_open_and_every_change(agent_app: App, tmp_path: Path) -> None:
    sheet = agent_app.new_sheet()
    gate = tmp_path / "gate"
    with _connect(agent_app, sheet["id"]) as first:
        assert _agent_state(first) == "idle"
        _ask(agent_app, sheet["id"], {"kind": "check", "note": f"wait:{gate}"})
        assert _agent_state(first) == "working"
        with _connect(agent_app, sheet["id"]) as late:  # a device that opens mid-run
            assert _agent_state(late) == "working"
            gate.write_text("go")
            assert _agent_state(late) == "idle"
        assert _agent_state(first) == "idle"


def test_a_socket_hears_failed_and_other_sheets_hear_nothing(agent_app: App) -> None:
    sheet, other = agent_app.new_sheet("A"), agent_app.new_sheet("B")
    with _connect(agent_app, sheet["id"]) as ws, _connect(agent_app, other["id"]) as bystander:
        assert _agent_state(ws) == "idle"
        assert _agent_state(bystander) == "idle"
        _ask(agent_app, sheet["id"], {"kind": "check", "note": "fail"})
        assert _agent_state(ws) == "working"
        assert _agent_state(ws) == "failed"
        with pytest.raises(TimeoutError):
            _agent_state(bystander, timeout=0.6)


def test_the_command_is_overridable_from_the_environment() -> None:
    assert command_from_env({}) is None
    assert command_from_env({"INKPAD_AGENT_COMMAND": "python3 -u 'a b.py'"}) == [
        "python3",
        "-u",
        "a b.py",
    ]


def test_the_default_command_is_claude_print_limited_to_reading_and_this_sheets_files() -> None:
    command = default_command()
    assert command[:2] == ["claude", "-p"]
    # Isolation: user, project and local settings (their allowed commands, hooks) are ignored and
    # file tools stay inside the sheet folder; only these built-in tools exist at all.
    assert "--restricted" in command
    assert "--strict-mcp-config" in command
    assert command[command.index("--tools") + 1] == "Read,Glob,Grep,Write,Edit"  # no shell
    allowed = command[command.index("--allowedTools") + 1]
    # Claude Code matches file writes against Edit(path) rules, not Write(path); the agent runs no
    # shell: the server renames the temp files after the run (issue 75).
    assert "Bash" not in " ".join(command)
    assert allowed.split(",") == [
        "Read",
        "Glob",
        "Grep",
        "Edit(.tmp-marks.json)",
        "Edit(.tmp-changes.json)",
    ]
    assert command[command.index("--permission-mode") + 1] == "dontAsk"
    # --restricted ignores the owner's settings, so the model and effort are pinned here.
    assert command[command.index("--model") + 1] == "claude-opus-5-5"
    assert command[command.index("--effort") + 1] == "medium"
    assert "--session-id" not in command
    assert "--resume" not in command


def test_the_default_command_creates_or_resumes_the_sheets_session() -> None:
    sid = "11111111-2222-3333-4444-555555555555"
    first, later = default_command(sid, False), default_command(sid, True)
    assert first[first.index("--session-id") + 1] == sid
    assert later[later.index("--resume") + 1] == sid
    assert "--session-id" not in later
    assert "--no-session-persistence" not in first + later
