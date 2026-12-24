"""./verify runs the tests a change affects (tests/affected.py), seen from its command line in a
small repository of its own."""

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.affected import SMOKE
from tests.conftest import ROOT_DIR

SUITE = {
    "inkpad/store.py": (
        'LIMIT = 3\n\n\ndef rename():\n    return "/api/rename"\n\n\n'
        "def quiet():\n    return 1\n\n\nclass Box:\n    size = 1\n"
    ),
    "web/app.js": (
        '/**\n * Opens.\n */\nfunction openMenu() {\n  label("Open menu");\n}\n'
        "function closeMenu() {\n  glow(1);\n}\nstart(1);\n"
    ),
    "web/app.css": ".menu {\n  color: red;\n}\n.panel {\n  color: blue;\n}\n",
    "pyproject.toml": "[tool.pytest.ini_options]\n",
    "README.md": "Hello\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "",
    "tests/fixtures/voice.py": "",
    SMOKE[0]: "def test_smoke():\n    pass\n",
    "tests/integration/test_store.py": (
        'def test_rename():\n    assert "/api/rename"\n\n\ndef test_other():\n    pass\n'
    ),
    "tests/e2e/test_menu.py": (
        'def test_open():\n    assert "Open menu"\n\n\ndef test_colour():\n    assert ".menu"\n'
    ),
}
WHOLE = 5


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for name, text in SUITE.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    shutil.copy(ROOT_DIR / "tests" / "affected.py", root / "tests" / "affected.py")
    (root / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    git(root, "init", "-q", "-b", "feature/x")
    commit(root)
    git(root, "update-ref", "refs/remotes/origin/develop", "HEAD")
    return root


def change(repo: Path, name: str, old: str, new: str) -> None:
    path = repo / name
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def start(repo: Path, *args: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", "tests.affected", *args],
        cwd=repo,
        env={**os.environ, "PYTEST_ADDOPTS": "-v"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def run(repo: Path, *args: str) -> tuple[int, str]:
    proc = start(repo, *args)
    out, _ = proc.communicate(timeout=60)
    return proc.returncode, out


def ran(out: str) -> set[str]:
    return {line.split(" ")[0].split("::")[1] for line in out.splitlines() if " PASSED" in line}


def last(out: str) -> str:
    return out.strip().splitlines()[-1]


@pytest.mark.parametrize("committed", [True, False])
def test_a_changed_route_runs_the_tests_that_name_it(repo: Path, committed: bool) -> None:
    change(repo, "inkpad/store.py", 'return "/api/rename"', 'return "/api/rename" + ""')
    if committed:
        commit(repo)
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_rename"}), out
    assert last(out) == f"VERIFY OK (1 of {WHOLE} tests, the rest run in CI)"


def test_a_label_and_a_selector_find_their_tests(repo: Path) -> None:
    change(repo, "web/app.js", 'label("Open menu")', 'title("Open menu")')
    assert ran(run(repo)[1]) == {"test_open"}
    change(repo, "web/app.css", "color: red", "color: blue")
    assert ran(run(repo)[1]) == {"test_open", "test_colour"}


def test_a_label_after_a_short_string_is_found(repo: Path) -> None:
    change(repo, "web/app.js", 'label("Open menu")', 'label("ok", kind, "Open menu", "")')
    change(repo, "web/app.js", "openMenu", "showMenu")
    commit(repo)
    git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    change(repo, "web/app.js", "kind", "sort")
    assert ran(run(repo)[1]) == {"test_open"}


def test_a_changed_or_new_test_file_runs_whole(repo: Path) -> None:
    change(repo, "tests/integration/test_store.py", "    pass\n", "    assert True\n")
    (repo / "tests/integration/test_new.py").write_text("def test_new():\n    pass\n")
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_rename", "test_other", "test_new"}), out


@pytest.mark.parametrize(
    ("name", "old", "new", "place"),
    [
        ("tests/conftest.py", "", "X = 1\n", ""),
        ("tests/fixtures/voice.py", "", "X = 1\n", ""),
        ("pyproject.toml", "[tool", "# pin\n[tool", ""),
        ("inkpad/store.py", "return 1", "return 2", ": quiet"),
        ("inkpad/store.py", "LIMIT = 3", "LIMIT = 2", ": LIMIT"),
        ("inkpad/store.py", "size = 1", "size = 2", ": Box.size"),
        ("web/app.js", "glow(1)", "glow(2)", ": closeMenu"),
        ("web/app.js", "start(1)", "start(2)", ": start(1);, start(2);"),
        ("web/app.css", "color: blue", "color: red", ": .panel"),
    ],
)
def test_a_change_no_test_can_be_told_for_says_so_and_runs_the_smoke_set(
    repo: Path, name: str, old: str, new: str, place: str
) -> None:
    change(repo, name, old, new)
    change(repo, "tests/e2e/test_menu.py", "assert", "assert not not")
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_smoke", "test_open", "test_colour"}), out
    assert f"cannot tell which tests these affect: {name}{place}; smoke set added" in out
    assert last(out) == (
        f"VERIFY OK (3 of {WHOLE} tests, a smoke set because it cannot tell, the rest run in CI)"
    )


def test_an_unnamed_change_beside_a_named_one_is_still_reported(repo: Path) -> None:
    change(repo, "inkpad/store.py", '"/api/rename"', '"/api/rename" + ""')
    change(repo, "inkpad/store.py", "LIMIT = 3", "LIMIT = 2")
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_rename", "test_smoke"}), out
    assert "cannot tell which tests these affect: inkpad/store.py: LIMIT; smoke set added" in out


def test_a_changed_constant_counts_the_functions_that_use_it(repo: Path) -> None:
    (repo / "inkpad/ink.py").write_text(
        "MOST = 9\n\n\nclass Ink:\n    def full(self):\n        return MOST\n\n\n"
        "def room():\n    return MOST\n"
    )
    (repo / "tests/integration/test_ink.py").write_text(
        'def test_patched():\n    assert "inkpad.ink.MOST"\n\n\n'
        'def test_room():\n    assert "room"\n'
    )
    commit(repo)
    git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    change(repo, "inkpad/ink.py", "MOST = 9", "MOST = 2")
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_patched", "test_room", "test_smoke"}), out
    assert "cannot tell which tests these affect: inkpad/ink.py: Ink.full; smoke set added" in out


def test_a_long_list_of_places_is_cut_with_its_count(repo: Path) -> None:
    text = "".join(f"LIMIT_{i:02} = 1\n" for i in range(12))
    (repo / "inkpad/limits.py").write_text(text)
    change(repo, "inkpad/store.py", "LIMIT = 3", "LIMIT = 2")
    out = run(repo)[1]
    assert "LIMIT_06, LIMIT_07 and 4 more; inkpad/store.py: LIMIT; smoke set added" in out


def test_a_changed_helper_runs_the_test_files_that_import_it(repo: Path) -> None:
    helper = "def ask():\n    return 1\n\n\ndef test_helper_file():\n    assert ask()\n"
    (repo / "tests/integration/test_ask.py").write_text(helper)
    (repo / "tests/integration/test_reply.py").write_text(
        "from tests.integration.test_ask import ask\n\n\ndef test_reply():\n    assert ask()\n"
    )
    (repo / "tests/e2e/test_far.py").write_text(
        "from tests.integration import (\n    test_reply,\n)\n\n\n"
        "def test_far():\n    assert test_reply.ask()\n"
    )
    commit(repo)
    git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    change(repo, "tests/integration/test_ask.py", "    assert ask()", "    assert ask() == 1")
    assert ran(run(repo)[1]) == {"test_helper_file"}
    change(repo, "tests/integration/test_ask.py", "return 1", "return 1 + 0")
    assert ran(run(repo)[1]) == {"test_helper_file", "test_reply", "test_far"}


def test_a_changed_comment_or_import_alone_needs_no_tests(repo: Path) -> None:
    change(repo, "inkpad/store.py", "LIMIT = 3", "import os  # noqa: F401\n\n# three\nLIMIT = 3")
    change(repo, "web/app.js", " * Opens.", " * Opens it.")
    code, out = run(repo)
    assert (code, ran(out)) == (0, set()), out
    assert last(out) == f"VERIFY OK (0 of {WHOLE} tests, no code changed)"


def test_a_deleted_test_file_is_a_change(repo: Path) -> None:
    (repo / "tests/e2e/test_menu.py").unlink()
    code, out = run(repo)
    assert (code, ran(out)) == (0, set()), out
    assert last(out) == f"VERIFY OK (0 of {WHOLE - 2} tests, the rest run in CI)"


def test_without_origin_develop_it_cannot_tell(repo: Path) -> None:
    git(repo, "update-ref", "-d", "refs/remotes/origin/develop")
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_smoke"}), out
    assert "cannot tell which tests these affect: the branch (no origin/develop)" in out


def test_a_name_many_tests_use_is_left_to_ci_and_said(repo: Path) -> None:
    many = "".join(f'def test_{i}():\n    assert "Open menu"\n\n\n' for i in range(30))
    (repo / "tests/e2e/test_many.py").write_text(many)
    commit(repo)
    git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    change(repo, "web/app.js", 'label("Open menu")', 'title("Open menu")')
    code, out = run(repo)
    assert (code, ran(out)) == (0, {"test_smoke"}), out
    assert "left to CI, too many tests name them: Open menu" in out


def test_docs_need_no_tests(repo: Path) -> None:
    change(repo, "README.md", "Hello", "Hi")
    code, out = run(repo)
    assert (code, ran(out)) == (0, set()), out
    assert last(out) == f"VERIFY OK (0 of {WHOLE} tests, no code changed)"


def test_a_failing_test_fails_the_run(repo: Path) -> None:
    change(repo, "tests/integration/test_store.py", "    pass\n", "    assert False\n")
    code, out = run(repo)
    assert code == 1
    assert "VERIFY OK" not in out


def test_all_runs_every_test(repo: Path) -> None:
    code, out = run(repo, "--all")
    assert code == 0, out
    assert last(out) == f"VERIFY OK (all {WHOLE} tests)"


def test_the_smoke_files_are_in_the_suite() -> None:
    assert [name for name in SMOKE if not (ROOT_DIR / name).is_file()] == []


SLOW = """
import pathlib, time


def test_slow():
    pathlib.Path("started").touch()
    end = time.monotonic() + 30
    while not pathlib.Path("go").exists() and time.monotonic() < end:
        time.sleep(0.02)
"""


@pytest.fixture
def two(repo: Path) -> Iterator[tuple[Path, subprocess.Popen[str]]]:
    """A second worktree, and a run of the first one that holds the lock."""
    other = repo.parent / "other"
    git(repo, "worktree", "add", "-q", "-b", "feature/y", str(other))
    (repo / "tests/integration/test_slow.py").write_text(SLOW)
    first = start(repo)
    end = time.monotonic() + 30
    while not (repo / "started").exists():
        assert time.monotonic() < end
        time.sleep(0.02)
    yield other, first
    first.kill()
    first.communicate()


def test_a_second_worktree_waits_for_the_first_and_then_runs(
    repo: Path, two: tuple[Path, subprocess.Popen[str]]
) -> None:
    other, first = two
    second = start(other, "--all")
    assert second.stdout is not None
    line = second.stdout.readline()
    assert "waiting for the test run of feature/x" in line
    assert str(first.pid) in line
    assert second.poll() is None
    (repo / "go").touch()
    assert first.wait(30) == 0
    out, _ = second.communicate(timeout=60)
    assert last(out) == f"VERIFY OK (all {WHOLE} tests)"


def test_a_killed_run_leaves_no_lock(two: tuple[Path, subprocess.Popen[str]]) -> None:
    other, first = two
    first.kill()
    first.wait(30)
    code, out = run(other, "--all")
    assert code == 0
    assert "waiting" not in out
