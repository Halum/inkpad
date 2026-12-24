"""The test run of ./verify: the tests this branch's changes affect, or all of them with --all.

A test is affected when its file changed, or when it names something on the changed lines: a string
such as a route, a label or an id, the Python function they are in, or the CSS selector. Where that
finds nothing (or a shared file changed) it says so and adds a smoke set; CI runs the whole suite.
Agent ADR 0078 has the comparison with a coverage map.
"""

import ast
import fcntl
import inspect
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SMOKE = (
    "tests/integration/test_sheets.py",
    "tests/integration/test_http_rules.py",
    "tests/integration/test_placed_items.py",
    "tests/e2e/test_page_footer.py",
    "tests/e2e/test_live_draw.py",
)
# A name that more test functions than this use ("toggle") says little about what broke.
COMMON = 20
# Every test depends on these, so none can be told apart.
SHARED = {"pyproject.toml", "package.json", "package-lock.json", ".nvmrc"}
QUOTED = re.compile(r"""["'`]([^"'`\n]*)["'`]""")
HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def git(*args: str) -> str:
    command = ["git", "-c", "core.quotePath=false", *args]
    return subprocess.run(
        command, cwd=ROOT, stdout=subprocess.PIPE, check=True, encoding="utf-8", errors="replace"
    ).stdout


def names(path: str, text: str, changed: set[int]) -> set[str]:
    """What a test could call the changed lines (1-based) of a file by."""
    lines = text.split("\n")
    found: set[str] = set()
    for number in changed:
        line = lines[number - 1].strip()
        if line.startswith(("#", "//", "/*", "*")) and not path.endswith(".css"):
            continue
        if path.endswith(".css"):
            rule = next((x for x in reversed(lines[:number]) if "{" in x), "")
            found.update(re.findall(r"[.#]([a-zA-Z][\w-]{2,})", rule.partition("{")[0]))
        else:
            found.update(
                x for x in QUOTED.findall(line) if re.search(r"[A-Za-z]{3}", x) and len(x) < 60
            )
    if path.endswith(".py"):
        found.update(
            node.name
            for node in ast.walk(ast.parse(text))
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and changed.intersection(range(node.lineno, (node.end_lineno or node.lineno) + 1))
        )
    if not path.endswith((".py", ".js", ".css", ".html")):
        found.add(Path(path).name)
    return found


def tests_naming(found: set[str], sources: dict[str, str]) -> tuple[set[str], set[str]]:
    """The tests whose source has one of the names as a whole word, and the names too common."""
    tests: set[str] = set()
    common: set[str] = set()
    for name in found:
        word = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
        hits = {test for test, source in sources.items() if word.search(source)}
        if len(hits) > COMMON:
            common.add(name)
        else:
            tests |= hits
    return tests, common


def changes(base: str) -> dict[str, set[str]]:
    """Every file that differs from the base commit, uncommitted and new ones included, with the
    names on its changed lines, before and after."""
    out: dict[str, set[str]] = {
        path: set() for path in git("diff", "--name-only", "--no-renames", base).splitlines()
    }
    for path in out:
        old: set[int] = set()
        new: set[int] = set()
        diff = git("diff", "-U0", "--no-renames", "--no-ext-diff", base, "--", path)
        for line in diff.split("\n"):
            if hunk := HUNK.match(line):
                a, an, b, bn = (int(x) if x else 1 for x in hunk.groups())
                old.update(range(a, a + an))
                new.update(range(b, b + bn))
        if old:
            out[path] |= names(path, git("show", f"{base}:{path}"), old)
        if new:
            text = (ROOT / path).read_text("utf-8", errors="replace")
            out[path] |= names(path, text, new)
    for path in git("ls-files", "--others", "--exclude-standard").splitlines():
        text = (ROOT / path).read_text("utf-8", errors="replace")
        out[path] = names(path, text, set(range(1, text.count("\n") + 2)))
    return out


class Affected:
    """Pytest plugin: keeps the affected tests of the collected ones."""

    def __init__(self, *, everything: bool) -> None:
        self.everything = everything
        self.total = self.kept = 0
        self.unclear: list[str] = []

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        self.total = self.kept = len(items)
        if self.everything:
            return
        sources = {
            item.nodeid.partition("[")[0]: inspect.getsource(item.function)
            for item in items
            if isinstance(item, pytest.Function)
        }
        wanted, common = self.select(sources)
        kept = [item for item in items if item.nodeid.partition("[")[0] in wanted]
        config.hook.pytest_deselected(items=[item for item in items if item not in kept])
        items[:] = kept
        self.kept = len(kept)
        notes = []
        if common:
            notes.append(f"left to CI, too many tests name them: {', '.join(sorted(common))}")
        if self.unclear:
            unclear = ", ".join(self.unclear)
            notes.append(f"cannot tell which tests these affect: {unclear}; smoke set added")
        config.get_terminal_writer().write("".join(f"\n{note}" for note in notes) + "\n")

    def select(self, sources: dict[str, str]) -> tuple[set[str], set[str]]:
        try:
            base = git("merge-base", "origin/develop", "HEAD").strip()
        except subprocess.CalledProcessError:
            base = "HEAD"
            self.unclear.append("the branch (no origin/develop)")
        wanted: set[str] = set()
        common: set[str] = set()
        for path, found in sorted(changes(base).items()):
            if path.endswith(".md") or path.startswith("docs/"):
                continue
            if re.fullmatch(r"tests/(.+/)?test_\w+\.py", path):
                wanted |= {test for test in sources if test.startswith(f"{path}::")}
                continue
            if path.startswith("tests/") or path in SHARED:
                self.unclear.append(path)
                continue
            tests, many = tests_naming(found, sources)
            wanted |= tests
            common |= many
            if not tests:
                self.unclear.append(path)
        if self.unclear:
            smoke = {test for test in sources if test.partition("::")[0] in SMOKE}
            if not smoke:
                raise pytest.UsageError("the smoke set of tests/affected.py names no test")
            wanted |= smoke
        return wanted, common

    def verdict(self) -> str:
        if self.everything:
            return f"all {self.total} tests"
        if self.unclear:
            why = "a smoke set because it cannot tell, the rest run in CI"
        else:
            why = "the rest run in CI" if self.kept else "no code changed"
        return f"{self.kept} of {self.total} tests, {why}"


@contextmanager
def one_run_at_a_time() -> Iterator[None]:
    """Hold the lock all worktrees of the repository share. The system drops it with the process,
    so a run that died blocks nobody."""
    path = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    with (path / "verify.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            print(f"waiting for the test run of {lock.read().strip()}", flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
        lock.truncate(0)
        branch = git("branch", "--show-current").strip() or "a detached HEAD"
        lock.write(f"{branch} (process {os.getpid()}, since {datetime.now():%H:%M})")
        lock.flush()
        yield


def main(args: list[str]) -> int:
    if args not in ([], ["--all"]):
        sys.exit("usage: python -m tests.affected [--all]")
    everything = bool(args)
    # Part of the suite says nothing about the coverage limit.
    options = [] if everything else ["--no-cov"]
    plugin = Affected(everything=everything)
    os.chdir(ROOT)
    with one_run_at_a_time():
        code = int(pytest.main(options, plugins=[plugin]))
    nothing = code == pytest.ExitCode.NO_TESTS_COLLECTED and plugin.total and not plugin.kept
    if code and not nothing:
        return code
    print(f"VERIFY OK ({plugin.verdict()})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
