"""Ask Claude: what the agent prints is kept as the reply and reaches devices (agent ADR 0025)."""

import json
import time
from collections.abc import Callable
from typing import Any

import pytest
from websockets.sync.client import ClientConnection

from tests.conftest import App
from tests.integration.test_agent import FAKE, KEY, _ask, _connect, _unlock, _wait_not_working
from tests.integration.test_agent_make import _note, _run


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_key=KEY, agent_command=FAKE)


def _result(app: App, sheet_id: str, index: int = -1) -> dict[str, Any]:
    folder = app.data / "sheets" / sheet_id / "requests"
    result: dict[str, Any] = json.loads(sorted(folder.glob("*.result.json"))[index].read_text())
    return result


def _ask_wait(app: App, sheet_id: str, body: dict[str, Any]) -> str:
    assert _ask(app, sheet_id, _unlock(app), body).status == 202
    return _wait_not_working(app, sheet_id)


def test_the_stdout_is_kept_trimmed_as_the_reply(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "\n  Ich habe die Artikel gefärbt.  \n\n")
    sheet = agent_app.new_sheet()
    assert _ask_wait(agent_app, sheet["id"], {"kind": "check"}) == "idle"
    assert _result(agent_app, sheet["id"])["reply"] == "Ich habe die Artikel gefärbt."


def test_a_run_that_prints_nothing_has_no_reply(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    assert _ask_wait(agent_app, sheet["id"], {"kind": "check"}) == "idle"
    assert "reply" not in _result(agent_app, sheet["id"])
    assert agent_app.agent
    assert agent_app.agent.status(sheet["id"]) == ("idle", None)


def test_a_failed_run_keeps_what_it_printed(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Plan limit reached, try later.")
    sheet = agent_app.new_sheet()
    assert _ask_wait(agent_app, sheet["id"], {"kind": "check", "note": "fail"}) == "failed"
    assert _result(agent_app, sheet["id"])["reply"] == "Plan limit reached, try later."


def test_a_timed_out_run_keeps_what_it_printed(
    start: Callable[..., App], monkeypatch: pytest.MonkeyPatch
) -> None:
    app = start(agent_key=KEY, agent_command=FAKE, agent_timeout=1.0)
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Still thinking")
    sheet = app.new_sheet()
    assert _ask_wait(app, sheet["id"], {"kind": "check", "note": "hang"}) == "failed"
    assert _result(app, sheet["id"])["reply"] == "Still thinking"


def test_a_long_reply_is_cut_to_2000_characters_with_an_ellipsis(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "x" * 5000)
    sheet = agent_app.new_sheet()
    _ask_wait(agent_app, sheet["id"], {"kind": "check"})
    reply = _result(agent_app, sheet["id"])["reply"]
    assert reply == "x" * 1999 + "…"


def _refuse(app: App, sheet_id: str) -> str:
    note = _note(app, {"ops": [{"op": "delete_page", "page": "0" * 12}]})
    return _ask_wait(app, sheet_id, {"kind": "update", "note": note})


def test_a_refused_changes_file_adds_its_reason_as_the_last_paragraph(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "I changed the colours.")
    sheet = agent_app.new_sheet()
    assert _refuse(agent_app, sheet["id"]) == "failed"
    reply = _result(agent_app, sheet["id"])["reply"]
    why = "changes.json: page is not a page of this sheet"
    assert reply == f"I changed the colours.\n\nChanges refused: {why}"


def test_a_refusal_is_the_whole_reply_when_the_agent_printed_nothing(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    assert _refuse(agent_app, sheet["id"]) == "failed"
    result = _result(agent_app, sheet["id"])
    assert result["reply"] == "Changes refused: changes.json: page is not a page of this sheet"
    assert agent_app.agent
    state, reply = agent_app.agent.status(sheet["id"])
    assert state == "failed"
    assert reply
    assert reply["text"] == result["reply"]
    assert reply["kind"] == "update"
    assert reply["finished"] == result["finished"]


def _messages_until_idle(ws: ClientConnection) -> list[dict[str, Any]]:
    """Every agent message up to the first that is not working."""
    seen = []
    end = time.monotonic() + 10
    while time.monotonic() < end:
        msg = json.loads(ws.recv(timeout=10))
        if msg["type"] == "agent":
            seen.append(msg)
            if msg["state"] != "working":
                return seen
    pytest.fail("no end of the run")


def test_the_socket_carries_the_reply_on_finish_and_on_open(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "Done: Artikel sind farbig.")
    sheet = agent_app.new_sheet()
    with _connect(agent_app, sheet["id"]) as ws:
        first = _messages_until_idle(ws)
        assert first == [{"type": "agent", "state": "idle"}]  # existing shape: no reply field
        assert _ask(agent_app, sheet["id"], _unlock(agent_app), {"kind": "make"}).status == 202
        seen = _messages_until_idle(ws)
    assert seen[0] == {"type": "agent", "state": "working"}
    final = seen[-1]
    assert final["state"] == "idle"
    assert final["reply"]["text"] == "Done: Artikel sind farbig."
    assert final["reply"]["kind"] == "make"
    assert final["reply"]["finished"] == _result(agent_app, sheet["id"])["finished"]
    with _connect(agent_app, sheet["id"]) as late:  # a device that opens afterwards gets it too
        assert _messages_until_idle(late) == [final]


def test_a_new_request_clears_the_last_reply(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "first answer")
    sheet = agent_app.new_sheet()
    _ask_wait(agent_app, sheet["id"], {"kind": "check"})
    assert agent_app.agent
    assert agent_app.agent.status(sheet["id"])[1]
    gate = agent_app.data / "gate"
    monkeypatch.setenv("INKPAD_FAKE_GATE", str(gate))
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "")  # the second run prints nothing
    assert _ask(agent_app, sheet["id"], _unlock(agent_app)).status == 202
    assert agent_app.agent.status(sheet["id"]) == ("working", None)
    with _connect(agent_app, sheet["id"]) as ws:  # a device that opens during the run
        assert json.loads(ws.recv(timeout=5))["type"] == "marks"
        msgs: list[dict[str, Any]] = []
        while len(msgs) < 3:
            msgs.append(json.loads(ws.recv(timeout=5)))
        assert {"type": "agent", "state": "working"} in msgs
    gate.write_text("go")
    _wait_not_working(agent_app, sheet["id"])
    assert agent_app.agent.status(sheet["id"]) == ("idle", None)


def test_deleting_the_sheet_drops_its_reply(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "bye")
    sheet = agent_app.new_sheet()
    _ask_wait(agent_app, sheet["id"], {"kind": "check"})
    assert agent_app.agent
    assert agent_app.agent.status(sheet["id"])[1]
    assert agent_app.client.delete(f"/api/sheets/{sheet['id']}").status == 200
    assert agent_app.agent.status(sheet["id"])[1] is None


def test_recolor_area_is_capped_so_a_file_cannot_hold_the_store_lock(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    page = sheet["pages"][0]["id"]
    full = [0, 0, 1240, 1754]
    op = {"op": "recolor", "page": page, "boxes": [full] * 3, "from": "#000000", "to": "#1a4fd6"}
    _refuse_with(agent_app, sheet["id"], [op])
    assert "recolor area too large" in _result(agent_app, sheet["id"])["reply"]
    two = {**op, "boxes": [full, full]}  # two page areas are the most a file may repaint
    split = {**op, "boxes": [full]}
    _refuse_with(agent_app, sheet["id"], [two, split])
    assert "recolor area too large" in _result(agent_app, sheet["id"])["reply"]


def _refuse_with(app: App, sheet_id: str, ops: list[dict[str, Any]]) -> None:
    assert (
        _ask_wait(app, sheet_id, {"kind": "update", "note": _note(app, {"ops": ops})}) == "failed"
    )


def test_an_unexpected_error_never_reaches_the_reply_or_the_next_prompt(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert agent_app.agent
    sheet = agent_app.new_sheet()

    def boom(*_: object) -> int:
        raise OSError("/Users/someone/secret/path: disk on fire")

    monkeypatch.setattr(agent_app.agent.store, "apply_changes", boom)
    _refuse_with(agent_app, sheet["id"], [{"op": "add_page"}])
    result = _result(agent_app, sheet["id"])
    assert result["reply"] == "Changes refused: could not apply the changes"
    assert "secret" not in json.dumps({k: v for k, v in result.items() if k != "stderr"})
    monkeypatch.undo()
    _run(agent_app, sheet["id"], "update", note="again")
    assert "secret" not in _prompt(agent_app, sheet["id"])
    assert "could not apply the changes" in _prompt(agent_app, sheet["id"])


def test_a_run_that_ends_after_its_sheet_was_deleted_leaves_no_reply(
    agent_app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = agent_app.data / "gate"
    monkeypatch.setenv("INKPAD_FAKE_GATE", str(gate))
    monkeypatch.setenv("INKPAD_FAKE_STDOUT", "too late")
    sheet = agent_app.new_sheet()
    assert _ask(agent_app, sheet["id"], _unlock(agent_app)).status == 202
    ran = agent_app.data / "sheets" / sheet["id"] / "ran.json"
    for _ in range(200):  # the fake agent has started and read its request
        if ran.exists():
            break
        time.sleep(0.02)
    assert ran.exists()
    assert agent_app.client.delete(f"/api/sheets/{sheet['id']}").status == 200
    gate.write_text("go")
    _wait_not_working(agent_app, sheet["id"])
    assert agent_app.agent
    assert agent_app.agent._replies == {}


def test_an_older_refusal_is_not_repeated_after_a_run_that_left_no_result(
    agent_app: App,
) -> None:
    sheet = agent_app.new_sheet()
    assert _refuse(agent_app, sheet["id"]) == "failed"
    folder = agent_app.data / "sheets" / sheet["id"] / "requests"
    cut = folder / "99990101T000000000000Z.json"  # a make cut off by a restart: no result file
    cut.write_text(json.dumps({"kind": "make", "created": "x"}))
    cut.rename(folder / "20990101T000000000000Z.json")
    _run(agent_app, sheet["id"], "update", note="again")
    assert "page is not a page of this sheet" not in _prompt(agent_app, sheet["id"])


def _prompt(app: App, sheet_id: str) -> str:
    ran = json.loads((app.data / "sheets" / sheet_id / "ran.json").read_text())
    return str(ran["prompt"])


def test_the_next_prompt_tells_the_agent_why_its_changes_were_refused(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    _run(agent_app, sheet["id"], "update", note="plain")
    assert "last changes.json was refused" not in _prompt(agent_app, sheet["id"])
    assert _refuse(agent_app, sheet["id"]) == "failed"
    _run(agent_app, sheet["id"], "update", note="again")
    prompt = _prompt(agent_app, sheet["id"])
    assert "page is not a page of this sheet" in prompt
    assert "last changes.json was refused" in prompt
    _run(agent_app, sheet["id"], "update", note="third")  # the last run was not refused
    assert "page is not a page of this sheet" not in _prompt(agent_app, sheet["id"])


def test_a_refusal_is_fed_into_a_make_prompt_too(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    assert _refuse(agent_app, sheet["id"]) == "failed"
    _run(agent_app, sheet["id"], "make", note="plain")
    assert "page is not a page of this sheet" in _prompt(agent_app, sheet["id"])


@pytest.mark.parametrize("kind", ["make", "update"])
def test_the_prompt_teaches_the_new_ops_and_asks_for_a_final_answer(
    agent_app: App, kind: str
) -> None:
    sheet = agent_app.new_sheet()
    _run(agent_app, sheet["id"], kind, note="plain")
    prompt = _prompt(agent_app, sheet["id"])
    for word in ("draw_on", "recolor", "#rrggbb", "white", "blue", "bg-", "boxes", "final answer"):
        assert word in prompt
    assert "never quote" in prompt.lower()


def test_the_check_prompt_asks_for_a_final_answer_too(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    _ask_wait(agent_app, sheet["id"], {"kind": "check"})
    prompt = _prompt(agent_app, sheet["id"])
    assert "final answer" in prompt
    assert "ink.json" in prompt
