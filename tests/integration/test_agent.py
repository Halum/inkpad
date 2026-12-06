"""Ask Claude: the agent key, device tokens, one run per sheet, status over the socket."""

import contextlib
import hashlib
import json
import logging
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from inkpad.agent import command_from_env, default_command, read_key
from tests.conftest import App

KEY = "correct horse battery staple"
FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
HEADER = "X-Inkpad-Agent-Token"
DAY = 86400


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY, agent_command=FAKE)


def _unlock(app: App) -> str:
    reply = app.client.post("/api/agent/unlock", {"key": KEY})
    assert reply.status == 200, reply.body
    return str(reply.json["token"])


def _ask(app: App, sheet_id: str, token: str | None, body: dict[str, Any] | None = None) -> Any:
    headers: dict[str, str | None] | None = {HEADER: token} if token else None
    return app.client.request(
        "POST",
        f"/api/sheets/{sheet_id}/ask",
        body if body is not None else {"kind": "check"},
        headers=headers,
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


def _tokens_file(app: App) -> dict[str, float]:
    return dict(json.loads((app.data / "agent-tokens.json").read_text()))


def _connect(app: App, sheet_id: str) -> ClientConnection:
    return connect(
        f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet_id}",
        origin=Origin(f"http://127.0.0.1:{app.port}"),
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


def test_every_reply_says_whether_ask_claude_is_on(app: App, agent_app: App) -> None:
    assert "x-inkpad-agent" not in app.client.get("/api/config").headers
    assert agent_app.client.get("/api/config").headers["x-inkpad-agent"] == "on"
    assert agent_app.client.get("/api/sheets").headers["x-inkpad-agent"] == "on"
    assert agent_app.client.get("/nowhere").headers["x-inkpad-agent"] == "on"


def test_without_a_key_every_agent_endpoint_answers_503(app: App) -> None:
    sheet = app.new_sheet()
    assert app.client.post("/api/agent/unlock", {"key": KEY}).status == 503
    assert _ask(app, sheet["id"], "x" * 64).status == 503


def test_unlock_with_the_right_key_gives_a_token_kept_only_as_a_hash(agent_app: App) -> None:
    token = _unlock(agent_app)
    assert len(token) == 64
    assert int(token, 16) >= 0
    stored = _tokens_file(agent_app)
    assert list(stored) == [hashlib.sha256(token.encode()).hexdigest()]
    assert token not in (agent_app.data / "agent-tokens.json").read_text()
    assert abs(stored[next(iter(stored))] - (time.time() + 3 * DAY)) < 60


@pytest.mark.parametrize("body", [{"key": "wrong"}, {"key": ""}, {"key": 5}, {}])
def test_a_wrong_key_is_401_and_gives_no_token(agent_app: App, body: dict[str, Any]) -> None:
    reply = agent_app.client.post("/api/agent/unlock", body)
    assert reply.status == 401
    assert "token" not in reply.json
    assert not (agent_app.data / "agent-tokens.json").exists()


def test_repeated_wrong_keys_are_slowed_down(start: Callable[..., App]) -> None:
    app = start(agent_key=KEY, agent_command=FAKE, agent_fail_delay=0.1)
    for _ in range(3):
        assert app.client.post("/api/agent/unlock", {"key": "wrong"}).status == 401
    began = time.monotonic()
    assert app.client.post("/api/agent/unlock", {"key": "wrong"}).status == 401
    assert time.monotonic() - began >= 0.35  # 0.1 s doubled twice is 0.4 s


def test_a_right_key_clears_the_slowing(start: Callable[..., App]) -> None:
    app = start(agent_key=KEY, agent_command=FAKE, agent_fail_delay=0.2)
    assert app.client.post("/api/agent/unlock", {"key": "wrong"}).status == 401
    assert app.client.post("/api/agent/unlock", {"key": KEY}).status == 200
    began = time.monotonic()
    assert app.client.post("/api/agent/unlock", {"key": KEY}).status == 200
    assert time.monotonic() - began < 0.15


def test_parallel_wrong_keys_wait_their_turn(start: Callable[..., App]) -> None:
    app = start(agent_key=KEY, agent_command=FAKE, agent_fail_delay=0.1)
    began = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        replies = list(
            pool.map(lambda _: app.client.post("/api/agent/unlock", {"key": "wrong"}), range(4))
        )
    assert [r.status for r in replies] == [401] * 4
    assert time.monotonic() - began >= 0.6  # 0 + 0.1 + 0.2 + 0.4 s one after the other


def test_a_key_shorter_than_16_characters_leaves_ask_claude_off(start: Callable[..., App]) -> None:
    app = start(agent_key="too short", agent_command=FAKE)
    assert app.client.post("/api/agent/unlock", {"key": "too short"}).status == 503
    sheet = app.new_sheet()
    with _connect(app, sheet["id"]) as ws:
        seen = []
        with contextlib.suppress(TimeoutError):  # quiet once it has caught up
            while True:
                seen.append(json.loads(ws.recv(timeout=0.6))["type"])
    assert "marks" in seen
    assert "agent" not in seen


@pytest.mark.parametrize("token", [None, "", "0" * 64, "not a token"])
def test_ask_without_a_valid_token_is_401(agent_app: App, token: str | None) -> None:
    sheet = agent_app.new_sheet()
    assert _ask(agent_app, sheet["id"], token).status == 401
    assert not (agent_app.data / "sheets" / sheet["id"] / "requests").exists()


def test_an_expired_token_is_401(agent_app: App) -> None:
    assert agent_app.agent
    sheet = agent_app.new_sheet()
    token = _unlock(agent_app)
    agent_app.agent.clock = lambda: time.time() + 3 * DAY + 60
    assert _ask(agent_app, sheet["id"], token).status == 401


def test_each_valid_ask_pushes_the_expiry_three_days_out(agent_app: App) -> None:
    assert agent_app.agent
    sheet = agent_app.new_sheet()
    token = _unlock(agent_app)
    later = time.time() + 2 * DAY
    agent_app.agent.clock = lambda: later
    assert _ask(agent_app, sheet["id"], token).status == 202
    _wait_not_working(agent_app, sheet["id"])
    (expiry,) = _tokens_file(agent_app).values()
    assert expiry == pytest.approx(later + 3 * DAY, abs=1)
    # Past the first expiry but inside the slid one: still good.
    agent_app.agent.clock = lambda: later + 2 * DAY
    assert _ask(agent_app, sheet["id"], token).status == 202


def test_a_check_is_recorded_and_answered_with_marks(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    token = _unlock(agent_app)
    reply = _ask(agent_app, sheet["id"], token, {"kind": "check", "page": page, "note": "be kind"})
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
        reply = _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "check", "page": page})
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
    reply = _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "check", "note": "failafter"})
    assert reply.status == 202
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    folder = agent_app.data / "sheets" / sheet["id"]
    assert not (folder / "marks.json").exists()
    assert agent_app.client.get(f"/api/sheets/{sheet['id']}").json["marks"] == {}


def test_a_stale_temp_marks_file_is_not_applied_by_a_later_run_that_writes_none(
    agent_app: App,
) -> None:
    sheet = agent_app.new_sheet()
    token = _unlock(agent_app)
    _ask(agent_app, sheet["id"], token, {"kind": "check", "note": "failafter"})
    assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    folder = agent_app.data / "sheets" / sheet["id"]
    _ask(agent_app, sheet["id"], token, {"kind": "check", "note": "quiet"})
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
    token = _unlock(agent_app)
    assert _ask(agent_app, sheet["id"], token, body).status == status
    assert not (agent_app.data / "sheets" / sheet["id"] / "requests").exists()


def test_ask_on_an_unknown_sheet_is_404(agent_app: App) -> None:
    assert _ask(agent_app, "0" * 12, _unlock(agent_app)).status == 404


def test_a_busy_sheet_answers_409_until_the_run_ends(agent_app: App, tmp_path: Path) -> None:
    sheet = agent_app.new_sheet()
    token = _unlock(agent_app)
    gate = tmp_path / "gate"
    assert (
        _ask(agent_app, sheet["id"], token, {"kind": "check", "note": f"wait:{gate}"}).status == 202
    )
    assert agent_app.agent
    assert agent_app.agent.state(sheet["id"]) == "working"
    other_device = _unlock(agent_app)  # any device is refused while the sheet is busy
    assert _ask(agent_app, sheet["id"], other_device).status == 409
    assert len(list((agent_app.data / "sheets" / sheet["id"] / "requests").glob("*"))) == 1
    gate.write_text("go")
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"
    assert _ask(agent_app, sheet["id"], token).status == 202


def test_two_sheets_run_at_the_same_time(agent_app: App, tmp_path: Path) -> None:
    first, second = agent_app.new_sheet("A"), agent_app.new_sheet("B")
    token = _unlock(agent_app)
    gate = tmp_path / "gate"
    body = {"kind": "check", "note": f"wait:{gate}"}
    assert _ask(agent_app, first["id"], token, body).status == 202
    assert _ask(agent_app, second["id"], token, body).status == 202
    assert agent_app.agent
    assert agent_app.agent.state(first["id"]) == agent_app.agent.state(second["id"]) == "working"
    gate.write_text("go")
    assert _wait_not_working(agent_app, first["id"]) == "idle"
    assert _wait_not_working(agent_app, second["id"]) == "idle"


def test_a_failed_run_is_logged_recorded_and_the_sheet_can_be_asked_again(
    agent_app: App, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = agent_app.new_sheet()
    token = _unlock(agent_app)
    with caplog.at_level(logging.ERROR, logger="inkpad"):
        assert _ask(agent_app, sheet["id"], token, {"kind": "check", "note": "fail"}).status == 202
        assert _wait_not_working(agent_app, sheet["id"]) == "failed"
    assert "exit 3" in caplog.text
    assert "plan limit reached" in caplog.text
    folder = agent_app.data / "sheets" / sheet["id"] / "requests"
    (result,) = folder.glob("*.result.json")
    recorded = json.loads(result.read_text())
    assert recorded["state"] == "failed"
    assert recorded["exit"] == 3
    assert "plan limit reached" in recorded["stderr"]
    assert _ask(agent_app, sheet["id"], token).status == 202
    assert _wait_not_working(agent_app, sheet["id"]) == "idle"


def test_a_run_that_takes_too_long_is_stopped_and_fails(start: Callable[..., App]) -> None:
    app = start(agent_key=KEY, agent_command=FAKE, agent_timeout=0.5)
    sheet = app.new_sheet()
    token = _unlock(app)
    assert _ask(app, sheet["id"], token, {"kind": "check", "note": "hang"}).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"


def test_a_command_that_cannot_start_fails_the_run(start: Callable[..., App]) -> None:
    app = start(agent_key=KEY, agent_command=["/nonexistent/agent"])
    sheet = app.new_sheet()
    assert _ask(app, sheet["id"], _unlock(app)).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"
    assert _ask(app, sheet["id"], _unlock(app)).status == 202  # and the lock was released


def test_a_socket_gets_the_state_on_open_and_every_change(agent_app: App, tmp_path: Path) -> None:
    sheet = agent_app.new_sheet()
    token = _unlock(agent_app)
    gate = tmp_path / "gate"
    with _connect(agent_app, sheet["id"]) as first:
        assert _agent_state(first) == "idle"
        _ask(agent_app, sheet["id"], token, {"kind": "check", "note": f"wait:{gate}"})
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
        _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "check", "note": "fail"})
        assert _agent_state(ws) == "working"
        assert _agent_state(ws) == "failed"
        with pytest.raises(TimeoutError):
            _agent_state(bystander, timeout=0.6)


def test_a_socket_to_a_server_without_a_key_gets_no_agent_message(app: App) -> None:
    sheet = app.new_sheet()
    with _connect(app, sheet["id"]) as ws:
        seen = []
        with contextlib.suppress(TimeoutError):  # the socket stays quiet once it has caught up
            while True:
                seen.append(json.loads(ws.recv(timeout=0.6))["type"])
    assert "agent" not in seen
    assert "marks" in seen


def test_the_key_comes_from_the_environment_or_the_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    assert read_key({}, env_file) is None
    env_file.write_text("# comment\nOTHER=1\nINKPAD_AGENT_KEY=from the file\n")
    assert read_key({}, env_file) == "from the file"
    env_file.write_text('INKPAD_AGENT_KEY="quoted = key"\n')
    assert read_key({}, env_file) == "quoted = key"
    assert read_key({"INKPAD_AGENT_KEY": "from env"}, env_file) == "from env"
    assert read_key({"INKPAD_AGENT_KEY": ""}, tmp_path / "missing.env") is None
    env_file.write_text("INKPAD_AGENT_KEY=\n")
    assert read_key({}, env_file) is None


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
