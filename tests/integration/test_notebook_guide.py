"""The Ask AI guide per notebook (spec #183, ticket #188): its endpoints and limits, the guide
in every Ask AI run, the guide a public copy carries, and the guide in a deleted notebook's trash
file, over HTTP with real files on disk."""

import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from inkpad.store import Limits
from tests.conftest import App, Client
from tests.integration.test_spaces import _add, _login, _space

FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
MISSING = "0123456789ab"
INSTRUCTIONS = "Read instructions.md in this folder first and follow it."
KIB = 1024


def _open_id(client: Client) -> str:
    return str(client.get("/api/notebooks").json["open"])


def _guide(client: Client, notebook: str) -> Any:
    return client.get(f"/api/notebooks/{notebook}/guide")


def _save(client: Client, notebook: str, guide: object) -> Any:
    return client.request("PUT", f"/api/notebooks/{notebook}/guide", {"guide": guide})


def test_a_new_notebook_has_no_guide(app: App) -> None:
    reply = _guide(app.client, _open_id(app.client))
    assert reply.status == 200, reply.body
    assert reply.json == {"guide": ""}


def test_a_saved_guide_reads_back_and_is_a_plain_file(app: App) -> None:
    notebook = _open_id(app.client)
    text = "Du bist ein Mathe-Tutor. Grüße auf Deutsch, ß und ä."
    saved = _save(app.client, notebook, text)
    assert saved.status == 200, saved.body
    assert saved.json == {"guide": text}
    assert _guide(app.client, notebook).json == {"guide": text}
    assert (app.data / "guides" / f"{notebook}.md").read_text("utf-8") == text


def test_an_agent_edit_of_the_guide_file_is_what_reads_back(app: App) -> None:
    notebook = _open_id(app.client)
    _save(app.client, notebook, "first")
    (app.data / "guides" / f"{notebook}.md").write_text("set by an agent", "utf-8")
    assert _guide(app.client, notebook).json == {"guide": "set by an agent"}


def test_an_empty_guide_is_no_guide(app: App) -> None:
    notebook = _open_id(app.client)
    _save(app.client, notebook, "something")
    assert _save(app.client, notebook, "").status == 200
    assert _guide(app.client, notebook).json == {"guide": ""}


def test_a_guide_is_at_most_100_kib_of_utf8(app: App) -> None:
    notebook = _open_id(app.client)
    assert _save(app.client, notebook, "a" * (100 * KIB)).status == 200
    over = _save(app.client, notebook, "ä" * (50 * KIB) + "a")  # 2 bytes each
    assert over.status == 400, over.body
    assert "100 KiB" in over.json["error"]
    assert _guide(app.client, notebook).json == {"guide": "a" * (100 * KIB)}


@pytest.mark.parametrize("guide", [None, 5, ["x"], {"text": "x"}])
def test_a_guide_must_be_text(app: App, guide: object) -> None:
    reply = _save(app.client, _open_id(app.client), guide)
    assert reply.status == 400, reply.body


def test_a_guide_with_a_nul_character_is_refused(app: App) -> None:
    notebook = _open_id(app.client)
    _save(app.client, notebook, "kept")
    reply = _save(app.client, notebook, "a\x00b")
    assert reply.status == 400, reply.body
    assert _guide(app.client, notebook).json == {"guide": "kept"}


def test_the_guide_of_an_unknown_notebook_is_not_found(app: App) -> None:
    assert _guide(app.client, MISSING).status == 404
    assert _save(app.client, MISSING, "x").status == 404


def test_a_guide_file_that_is_not_regular_or_not_utf8_reads_as_no_guide(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    notebook = _open_id(app.client)
    _save(app.client, notebook, "first")
    path = app.data / "guides" / f"{notebook}.md"
    path.write_bytes(b"\xff\xfe broken")
    assert _guide(app.client, notebook).json == {"guide": ""}
    path.unlink()
    (app.data / "elsewhere.md").write_text("outside", "utf-8")
    path.symlink_to(app.data / "elsewhere.md")
    assert _guide(app.client, notebook).json == {"guide": ""}
    assert "guide" in caplog.text


def test_a_guide_write_past_a_members_space_cap_answers_413(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(limits=Limits(space_mb=1))
    ann = _login(app, _add(app, capsys, "Ann"))
    notebook = _open_id(ann)
    assert _save(ann, notebook, "fits").status == 200
    held: list[str] = []  # notebooks whose 100 KiB guide was saved
    for n in range(12):  # fill the space with guides of other notebooks until it refuses one
        made = ann.post("/api/notebooks", {"name": f"N{n}"}).json["id"]
        saved = _save(ann, made, "x" * (100 * KIB))
        if saved.status == 413:
            break
        assert saved.status == 200, saved.body
        held.append(made)
    else:
        pytest.fail("the space never filled")
    full = _save(ann, notebook, "y" * (100 * KIB))
    assert full.status == 413, full.body
    assert _guide(ann, notebook).json == {"guide": "fits"}
    same_size = _save(ann, held[-1], "z" * (100 * KIB))  # replacing a guide frees its old size
    assert same_size.status == 200, same_size.body


def _run(app: App, sheet_id: str, body: dict[str, Any]) -> str:
    """One Ask AI run on an admin's sheet: the prompt the agent got."""
    return _run_in(app.client, app.data / "sheets" / sheet_id, body)


def _run_in(client: Client, folder: Path, body: dict[str, Any]) -> str:
    """Start one Ask AI run on the sheet in folder, wait for its result file and return the
    prompt the agent got."""
    (folder / "ran.json").unlink(missing_ok=True)
    done = len(list((folder / "requests").glob("*.result.json")))
    reply = client.post(f"/api/sheets/{folder.name}/ask", body)
    assert reply.status == 202, reply.body
    end = time.monotonic() + 10
    while len(list((folder / "requests").glob("*.result.json"))) == done:
        assert time.monotonic() < end, "the run did not end"
        time.sleep(0.02)
    return str(json.loads((folder / "ran.json").read_text())["prompt"])


@pytest.fixture
def agent_app(start: Callable[..., App]) -> App:
    return start(agent_command=FAKE)


@pytest.mark.parametrize("kind", ["check", "make", "update"])
def test_every_run_puts_the_guide_before_the_instructions_line(agent_app: App, kind: str) -> None:
    sheet = agent_app.new_sheet()
    (agent_app.data / "sheets" / sheet["id"] / "instructions.md").write_text("answers", "utf-8")
    guide = "Du bist ein Mathe-Tutor.\nSchreibe Brüche als a/b."
    _save(agent_app.client, _open_id(agent_app.client), guide)
    prompt = _run(agent_app, sheet["id"], {"kind": kind, "note": "quiet"})
    assert guide in prompt
    assert prompt.index(guide) < prompt.index(INSTRUCTIONS)


def test_an_edited_guide_reaches_the_next_resumed_run(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    notebook = _open_id(agent_app.client)
    _save(agent_app.client, notebook, "first guide")
    assert "first guide" in _run(agent_app, sheet["id"], {"kind": "check"})
    _save(agent_app.client, notebook, "second guide")
    folder = agent_app.data / "sheets" / sheet["id"]
    prompt = _run(agent_app, sheet["id"], {"kind": "check"})
    assert json.loads((folder / "ran.json").read_text())["resume"] == "1"
    assert "second guide" in prompt
    assert "first guide" not in prompt


def test_a_run_without_a_guide_has_no_guide_line(agent_app: App) -> None:
    sheet = agent_app.new_sheet()
    assert "guide" not in _run(agent_app, sheet["id"], {"kind": "check"}).casefold()


def test_a_sheet_reads_its_own_notebooks_guide(agent_app: App) -> None:
    _save(agent_app.client, _open_id(agent_app.client), "German guide")
    maths = agent_app.client.post("/api/notebooks", {"name": "Maths"}).json["id"]
    _save(agent_app.client, maths, "Maths guide")
    sheet = agent_app.new_sheet("Brüche")
    stored = agent_app.data / "sheets" / sheet["id"] / "sheet.json"
    stored.write_text(json.dumps(json.loads(stored.read_text()) | {"notebook": maths}))
    [listed] = agent_app.client.get(f"/api/sheets?notebook={maths}").json["sheets"]
    assert listed["id"] == sheet["id"]
    prompt = _run(agent_app, sheet["id"], {"kind": "check"})
    assert "Maths guide" in prompt
    assert "German guide" not in prompt


def test_a_guide_that_is_not_a_regular_file_is_skipped_and_logged(
    agent_app: App, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = agent_app.new_sheet()
    notebook = _open_id(agent_app.client)
    _save(agent_app.client, notebook, "old")
    path = agent_app.data / "guides" / f"{notebook}.md"
    path.unlink()
    os.mkfifo(path)
    prompt = _run(agent_app, sheet["id"], {"kind": "check"})
    assert "guide" not in prompt.casefold()
    assert "not a regular file" in caplog.text


@pytest.fixture
def ann(agent_app: App, capsys: pytest.CaptureFixture[str]) -> Client:
    return _login(agent_app, _add(agent_app, capsys, "Ann"))


def _public_sheet(app: App, name: str, folder: str | None = None) -> dict[str, Any]:
    sheet = app.new_sheet(name)
    if folder:
        app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder})
    else:
        assert app.client.put(f"/api/sheets/{sheet['id']}/public", {"public": True}).status == 200
    return sheet


def test_a_public_copy_carries_the_admins_guide_and_it_wins_over_the_members(
    agent_app: App, ann: Client
) -> None:
    admin_notebook = _open_id(agent_app.client)
    _save(agent_app.client, admin_notebook, "Admin's German guide")
    _save(ann, _open_id(ann), "Ann's own guide")
    original = _public_sheet(agent_app, "Satzbau")

    copy = ann.post(f"/api/sheets/{original['id']}/copy", {}).json
    folder = _space(agent_app, "Ann") / "sheets" / copy["id"]
    assert (folder / "guide.md").read_text("utf-8") == "Admin's German guide"
    prompt = _run_in(ann, folder, {"kind": "check"})
    assert "Admin's German guide" in prompt
    assert "Ann's own guide" not in prompt

    _save(agent_app.client, admin_notebook, "Edited later")
    assert "Admin's German guide" in _run_in(ann, folder, {"kind": "check"})


def test_a_copy_of_a_sheet_without_a_guide_carries_none(agent_app: App, ann: Client) -> None:
    original = _public_sheet(agent_app, "Plain")
    _save(ann, _open_id(ann), "Ann's own guide")
    copy = ann.post(f"/api/sheets/{original['id']}/copy", {}).json
    folder = _space(agent_app, "Ann") / "sheets" / copy["id"]
    assert not (folder / "guide.md").exists()
    assert "Ann's own guide" in _run_in(ann, folder, {"kind": "check"})


def test_each_sheet_of_a_public_folder_copy_carries_the_guide(agent_app: App, ann: Client) -> None:
    _save(agent_app.client, _open_id(agent_app.client), "Folder guide")
    top = agent_app.client.post("/api/folders", {"name": "Lektion"}).json
    inner = agent_app.client.post("/api/folders", {"name": "Teil", "parent": top["id"]}).json
    _public_sheet(agent_app, "A", top["id"])
    _public_sheet(agent_app, "B", inner["id"])
    assert agent_app.client.put(f"/api/folders/{top['id']}/public", {"public": True}).status == 200

    reply = ann.post(f"/api/folders/{top['id']}/copy", {})
    assert reply.status == 201, reply.body
    sheets = _space(agent_app, "Ann") / "sheets"
    copied = [s["id"] for s in reply.json["sheets"]]
    assert len(copied) == 2
    for sheet_id in copied:
        assert (sheets / sheet_id / "guide.md").read_text("utf-8") == "Folder guide"


def test_a_deleted_notebooks_trash_file_holds_its_guide(app: App) -> None:
    maths = app.client.post("/api/notebooks", {"name": "Maths"}).json["id"]
    _save(app.client, maths, "Maths guide")
    assert app.client.request("DELETE", f"/api/notebooks/{maths}", {}).status == 200
    [trashed] = (app.data / "trash").glob(f"*-{maths}.notebook.json")
    assert json.loads(trashed.read_text("utf-8"))["guide"] == "Maths guide"
    assert not (app.data / "guides" / f"{maths}.md").exists()


def test_a_guide_file_with_a_nul_character_is_skipped_and_the_run_still_starts(
    agent_app: App, caplog: pytest.LogCaptureFixture
) -> None:
    sheet = agent_app.new_sheet()
    notebook = _open_id(agent_app.client)
    _save(agent_app.client, notebook, "old")
    (agent_app.data / "guides" / f"{notebook}.md").write_bytes(b"written by hand\x00oops")
    prompt = _run(agent_app, sheet["id"], {"kind": "check"})
    assert "written by hand" not in prompt
    assert "NUL" in caplog.text
    assert _guide(agent_app.client, notebook).json == {"guide": ""}
