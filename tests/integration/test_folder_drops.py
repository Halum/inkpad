"""Folder drops and instructions sidecars in the inbox (spec #140, ticket #142)."""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from inkpad import store as store_module
from tests.conftest import FIXTURES, App, make_png
from tests.integration.test_spaces import _add, _login, _space

TWO_PAGE = (FIXTURES / "two-page.pdf").read_bytes()
PNG = make_png(100, 140)


def age(path: Path, seconds: float = 10.0) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp), follow_symlinks=False)


def drop_folder(app: App, name: str, files: dict[str, bytes], *, old: float = 10.0) -> Path:
    """Write a folder drop as a dot-folder, rename it into place, age it and its entries."""
    hidden = app.data / "inbox" / f".{name}.tmp"
    hidden.mkdir()
    for fname, content in files.items():
        (hidden / fname).write_bytes(content)
        age(hidden / fname, old)
    final = app.data / "inbox" / name
    hidden.rename(final)
    age(final, old)
    return final


def wait_for(check: Callable[[], Any], seconds: float = 8.0) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def done(app: App, *drops: Path) -> bool:
    """Every drop claimed and its run finished: nothing left in .processing/."""
    processing = app.data / "inbox" / ".processing"
    return not any(d.exists() for d in drops) and not any(processing.iterdir())


def folders(app: App) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = app.client.get("/api/folders").json["folders"]
    return rows


def sheets(app: App) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = app.client.get("/api/sheets").json["sheets"]
    return rows


def failed_dir(app: App, name: str) -> Path:
    return app.data / "inbox" / "failed" / name


def test_a_drop_makes_its_folder_and_imports_each_file_into_it(start: Any) -> None:
    app = start(update_scan=0.05)
    drop = drop_folder(app, "Deutsch A1", {"Teil A.pdf": TWO_PAGE, "Teil B.png": PNG})
    wait_for(lambda: done(app, drop))
    (folder,) = folders(app)
    assert folder["name"] == "Deutsch A1"
    rows = sheets(app)
    assert sorted(r["name"] for r in rows) == ["Teil A", "Teil B"]
    assert all(r["folder"] == folder["id"] for r in rows)
    by_name = {r["name"]: r for r in rows}
    assert by_name["Teil A"]["pageCount"] == 2
    assert (app.data / "sheets" / by_name["Teil A"]["id"] / "source.pdf").read_bytes() == TWO_PAGE
    assert (app.data / "sheets" / by_name["Teil B"]["id"] / "source.png").read_bytes() == PNG
    assert list((app.data / "inbox" / ".processing").iterdir()) == []
    assert not failed_dir(app, "Deutsch A1").exists()


def reasons(folder: Path) -> list[str]:
    return (folder / "reason.txt").read_text("utf-8").splitlines()


def write_folders(app: App, names: list[str]) -> list[str]:
    ids = [f"{n:012x}" for n in range(1, len(names) + 1)]
    rows = [
        {"id": i, "name": n, "created": "2026-12-01T00:00:00Z"}
        for i, n in zip(ids, names, strict=True)
    ]
    (app.data / "folders.json").write_text(json.dumps({"folders": rows}), "utf-8")
    return ids


def test_a_drop_finds_its_folder_ignoring_case_and_spaces_and_two_drops_share_it(
    start: Any,
) -> None:
    app = start(update_scan=0.05)
    folder = app.client.post("/api/folders", {"name": "Deutsch A1"}).json
    one = drop_folder(app, " deutsch a1 ", {"Eins.png": PNG})
    two = drop_folder(app, "DEUTSCH A1", {"Zwei.png": PNG})
    wait_for(lambda: done(app, one, two))
    assert [f["id"] for f in folders(app)] == [folder["id"]]
    assert {r["folder"] for r in sheets(app)} == {folder["id"]}


def test_bad_entries_go_to_failed_with_one_reason_line_each_and_good_files_import(
    start: Any, tmp_path: Path
) -> None:
    app = start(update_scan=0.05)
    drop = drop_folder(
        app,
        "Mix",
        {"a good.png": PNG, "broken.pdf": b"not a pdf", "notes.txt": b"hi", ".hidden": b"x"},
    )
    (drop / "inner").mkdir()
    (drop / "inner" / "deep.png").write_bytes(PNG)
    (drop / "link.png").symlink_to(tmp_path / "elsewhere.png")
    (tmp_path / "elsewhere.png").write_bytes(PNG)
    for entry in ("inner", "link.png"):
        age(drop / entry)
    age(drop)
    wait_for(lambda: done(app, drop))
    assert [r["name"] for r in sheets(app)] == ["a good"]
    bad = failed_dir(app, "Mix")
    lines = reasons(bad)
    assert sorted(line.split(":")[0] for line in lines) == [
        ".hidden",
        "broken.pdf",
        "inner",
        "link.png",
        "notes.txt",
    ]
    assert ".hidden: not a sheet file" in lines
    assert "inner: not a sheet file" in lines
    assert "link.png: not a regular file" in lines
    assert "notes.txt: not a sheet file" in lines
    assert (bad / "link.png").is_symlink()
    assert (bad / "inner" / "deep.png").read_bytes() == PNG
    assert (bad / "broken.pdf").read_bytes() == b"not a pdf"


def test_an_old_duplicate_pair_or_a_bad_name_length_fails_the_whole_drop(start: Any) -> None:
    app = start(update_scan=0.05)
    write_folders(app, ["Deutsch", "deutsch"])
    pair = drop_folder(app, "DEUTSCH", {"a.png": PNG})
    long = drop_folder(app, "x" * 121, {"b.png": PNG})
    wait_for(lambda: done(app, pair, long))
    assert sheets(app) == []
    assert reasons(failed_dir(app, "DEUTSCH")) == [
        '2 folders are named "DEUTSCH"; rename one first'
    ]
    assert (failed_dir(app, "DEUTSCH") / "a.png").read_bytes() == PNG
    assert reasons(failed_dir(app, "x" * 121)) == ["a folder name must be 1..120 characters"]
    assert len(folders(app)) == 2


def test_a_failed_name_already_in_failed_gets_a_suffix(start: Any) -> None:
    app = start(update_scan=0.05)
    (app.data / "inbox" / "failed" / "Mr. X").mkdir()
    drop = drop_folder(app, "Mr. X", {"bad.txt": b"x"})
    wait_for(lambda: done(app, drop))
    made = sorted(p.name for p in (app.data / "inbox" / "failed").iterdir())
    assert made[0] == "Mr. X"
    assert made[1].startswith("Mr. X-")
    assert len(made[1]) == len("Mr. X-") + 6
    assert reasons(app.data / "inbox" / "failed" / made[1]) == ["bad.txt: not a sheet file"]


def test_reserved_names_young_drops_and_a_damaged_folders_json_leave_drops_untouched(
    start: Any,
) -> None:
    app = start(update_scan=0.05)
    reserved = drop_folder(app, " .processing", {"a.png": PNG})
    young = drop_folder(app, "Neu", {"b.png": PNG})
    age(young / "b.png", 0)  # one young entry holds back the whole drop
    time.sleep(0.5)
    assert reserved.exists()
    assert (young / "b.png").exists()
    (app.data / "folders.json").write_text("{", "utf-8")
    age(young / "b.png")
    time.sleep(0.5)
    assert (young / "b.png").exists()
    assert list((app.data / "inbox" / "failed").iterdir()) == []
    (app.data / "folders.json").write_text(json.dumps({"folders": []}), "utf-8")
    wait_for(lambda: done(app, young))
    assert [r["name"] for r in sheets(app)] == ["b"]
    assert reserved.exists()


def test_update_named_folders_that_are_not_updates_are_folder_drops(start: Any) -> None:
    app = start(update_scan=0.05)
    drop = drop_folder(app, "update-notes", {"a.png": PNG})
    wait_for(lambda: done(app, drop))
    assert [f["name"] for f in folders(app)] == ["update-notes"]


def test_a_restart_mid_drop_fails_only_what_was_not_imported(
    start: Callable[..., App], tmp_path: Path
) -> None:
    data = tmp_path / "crashed"
    app = start(data)
    claimed = app.data / "inbox" / ".processing" / "Deutsch"
    claimed.mkdir()
    (claimed / "left.png").write_bytes(PNG)
    empty = app.data / "inbox" / ".processing" / "Empty"
    empty.mkdir()
    again = start(data)
    assert sheets(again) == []
    assert not claimed.exists()
    assert not empty.exists()
    assert reasons(failed_dir(again, "Deutsch")) == ["left.png: interrupted by a restart"]
    assert (failed_dir(again, "Deutsch") / "left.png").read_bytes() == PNG
    assert not failed_dir(again, "Empty").exists()


def test_a_sidecar_in_a_drop_becomes_the_sheets_instructions(start: Any) -> None:
    app = start(update_scan=0.05)
    text = "# Teil A\nPage 1: Übung, ä ö ü ß.\n".encode()
    drop = drop_folder(
        app,
        "Hausaufgabe",
        {
            "Teil A.pdf": TWO_PAGE,
            "Teil A.pdf.instructions.md": text,
            "Teil B.png": PNG,
            "Teil B.png.instructions.md": b"\xff\xfe bad",
            "Teil C.pdf": b"broken",
            "Teil C.pdf.instructions.md": b"for C",
            "Tiel D.png.instructions.md": b"typo",
        },
    )
    wait_for(lambda: done(app, drop))
    by_name = {r["name"]: r["id"] for r in sheets(app)}
    assert sorted(by_name) == ["Teil A", "Teil B"]
    assert (app.data / "sheets" / by_name["Teil A"] / "instructions.md").read_bytes() == text
    assert not (app.data / "sheets" / by_name["Teil B"] / "instructions.md").exists()
    bad = failed_dir(app, "Hausaufgabe")
    lines = reasons(bad)
    assert "Teil B.png.instructions.md: not valid UTF-8" in lines
    assert "Teil C.pdf.instructions.md: its file Teil C.pdf failed" in lines
    assert "Tiel D.png.instructions.md: no file named Tiel D.png" in lines
    assert any(line.startswith("Teil C.pdf: ") for line in lines)
    assert (bad / "Teil C.pdf.instructions.md").read_bytes() == b"for C"


@pytest.mark.parametrize(
    ("content", "why"), [(b"x" * (256 * 1024 + 1), "over 256 KB"), (None, "not a regular file")]
)
def test_an_oversized_or_linked_sidecar_fails_and_the_sheet_imports(
    start: Any, tmp_path: Path, content: bytes | None, why: str
) -> None:
    app = start(update_scan=0.05)
    drop = drop_folder(
        app, "S", {"a.png": PNG} | ({"a.png.instructions.md": content} if content else {})
    )
    if content is None:
        (tmp_path / "real.md").write_text("x")
        (drop / "a.png.instructions.md").symlink_to(tmp_path / "real.md")
        age(drop / "a.png.instructions.md")
        age(drop)
    wait_for(lambda: done(app, drop))
    (sheet,) = sheets(app)
    assert not (app.data / "sheets" / sheet["id"] / "instructions.md").exists()
    assert reasons(failed_dir(app, "S")) == [f"a.png.instructions.md: {why}"]


def test_a_root_sidecar_goes_with_its_file(app: App) -> None:
    text = b"Page 2 has the answers.\n"
    app.drop("Blatt.pdf.instructions.md", text)
    app.drop("Blatt.pdf", TWO_PAGE)
    (sheet,) = sheets(app)
    assert sheet["folder"] is None
    assert (app.data / "sheets" / sheet["id"] / "instructions.md").read_bytes() == text
    assert sorted(p.name for p in (app.data / "inbox").iterdir()) == [".processing", "failed"]


def test_a_young_root_sidecar_holds_its_file_back(app: App) -> None:
    app.drop("Blatt.png", PNG)
    side = app.drop("Blatt.png.instructions.md", b"x", age=0)
    assert sheets(app) == []
    age(side)
    (sheet,) = sheets(app)
    assert (app.data / "sheets" / sheet["id"] / "instructions.md").read_bytes() == b"x"


def test_root_sidecar_failures_land_in_failed_with_a_reason(app: App) -> None:
    app.drop("Typo.pdf.instructions.md", b"x")
    app.drop("Bad.png", b"not a png")
    app.drop("Bad.png.instructions.md", b"for bad")
    app.drop("Good.png", PNG)
    app.drop("Good.png.instructions.md", b"\xff")
    (sheet,) = sheets(app)
    assert sheet["name"] == "Good"
    failed = app.data / "inbox" / "failed"
    assert sorted(p.name for p in failed.iterdir()) == [
        "Bad.png",
        "Bad.png.instructions.md",
        "Good.png.instructions.md",
        "Good.png.instructions.md.reason.txt",
        "Typo.pdf.instructions.md",
        "Typo.pdf.instructions.md.reason.txt",
    ]
    assert (failed / "Typo.pdf.instructions.md.reason.txt").read_text() == (
        "no file named Typo.pdf in the inbox\n"
    )
    assert (failed / "Good.png.instructions.md.reason.txt").read_text() == "not valid UTF-8\n"


def test_a_root_sidecar_claimed_at_a_crash_goes_back_with_its_file(
    start: Callable[..., App], tmp_path: Path
) -> None:
    data = tmp_path / "crashed"
    app = start(data)
    for name, content in (("Blatt.png", PNG), ("Blatt.png.instructions.md", b"x")):
        (app.data / "inbox" / ".processing" / name).write_bytes(content)
        age(app.data / "inbox" / ".processing" / name)
    again = start(data)
    (sheet,) = sheets(again)
    assert (again.data / "sheets" / sheet["id"] / "instructions.md").read_bytes() == b"x"


def test_a_members_drop_fills_only_that_members_space(
    start: Callable[..., App], capsys: pytest.CaptureFixture[str]
) -> None:
    app = start(update_scan=0.05)
    dee = _login(app, _add(app, capsys, "Dee"))
    space = _space(app, "Dee")
    wait_for((space / "inbox" / ".processing").is_dir)
    hidden = space / "inbox" / ".Vokabeln"
    hidden.mkdir()
    (hidden / "Liste.png").write_bytes(PNG)
    age(hidden / "Liste.png")
    final = space / "inbox" / "Vokabeln"
    hidden.rename(final)
    age(final)
    wait_for(lambda: not final.exists() and not any((space / "inbox" / ".processing").iterdir()))
    (folder,) = dee.get("/api/folders").json["folders"]
    assert folder["name"] == "Vokabeln"
    assert [r["folder"] for r in dee.get("/api/sheets").json["sheets"]] == [folder["id"]]
    assert folders(app) == []
    assert sheets(app) == []


def test_a_link_planted_at_a_root_reason_file_is_never_written_through(
    app: App, tmp_path: Path
) -> None:
    victim = tmp_path / "victim.json"
    victim.write_text("PRECIOUS")
    failed = app.data / "inbox" / "failed"
    (failed / "x.png.instructions.md.reason.txt").symlink_to(victim)
    app.drop("x.png.instructions.md", b"hi")
    assert sheets(app) == []
    assert victim.read_text() == "PRECIOUS"
    moved = [p for p in failed.iterdir() if not p.is_symlink() and p.name.endswith(".md")]
    (side,) = moved
    assert side.read_bytes() == b"hi"
    reason = failed / f"{side.name}.reason.txt"
    assert reason.read_text() == "no file named x.png in the inbox\n"


@pytest.mark.parametrize("dangling", [False, True])
def test_a_link_named_reason_txt_in_an_update_folder_is_never_written_through(
    start: Any, tmp_path: Path, dangling: bool
) -> None:
    app = start(update_scan=0.05)
    victim = tmp_path / "victim.json"
    if not dangling:
        victim.write_text("PRECIOUS")
    hidden = app.data / "inbox" / ".update-0123456789ab-a"
    hidden.mkdir()
    (hidden / "update.json").write_text("{", "utf-8")
    (hidden / "reason.txt").symlink_to(victim)
    final = app.data / "inbox" / "update-0123456789ab-a"
    hidden.rename(final)
    age(final)
    wait_for(lambda: done(app, final))
    assert victim.exists() != dangling
    assert dangling or victim.read_text() == "PRECIOUS"
    (bad,) = (app.data / "inbox" / "failed").iterdir()
    written = [p for p in bad.iterdir() if p.name.startswith("reason") and not p.is_symlink()]
    assert len(written) == 1


def test_a_drop_swapped_for_a_link_before_its_claim_touches_nothing_behind_the_link(
    start: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = start(update_scan=3600)
    sheet = app.new_sheet("Keep")
    target = app.data / "sheets" / sheet["id"]
    before = sorted(p.name for p in target.iterdir())
    drop = drop_folder(app, "Foo", {"a.png": PNG})
    real = store_module._settled

    def swap(folder: Path) -> bool:  # the race: the folder becomes a link after the checks
        settled = real(folder)
        if folder == drop:
            hide = folder.with_name(".gone")
            folder.rename(hide)
            folder.symlink_to(target)
        return settled

    monkeypatch.setattr(store_module, "_settled", swap)
    app.agent.store.scan_updates()
    assert sorted(p.name for p in target.iterdir()) == before
    assert [f["name"] for f in folders(app)] == []
    bad = failed_dir(app, "Foo")
    assert reasons(bad) == ["Foo: not a regular folder"]
    assert (bad / "Foo").is_symlink()


def test_a_sidecar_whose_file_was_rejected_says_its_file_failed(start: Any) -> None:
    app = start(update_scan=0.05)
    drop = drop_folder(app, "T", {"a.txt": b"x", "a.txt.instructions.md": b"y"})
    wait_for(lambda: done(app, drop))
    assert reasons(failed_dir(app, "T")) == [
        "a.txt: not a sheet file",
        "a.txt.instructions.md: its file a.txt failed",
    ]
