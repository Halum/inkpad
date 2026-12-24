"""The test run of ./verify: the tests this branch's changes affect, or all of them with --all.

A test is affected when its file changed, or when it names something on the changed lines: a string
such as a route, a label or an id, the Python function they are in, or the CSS selector. Where that
finds nothing for a changed place, or a shared file changed, it says so and adds a smoke set; CI
runs the whole suite. Agent ADR 0078 has the comparison with a coverage map.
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
DECLARED = re.compile(r"(?:export )?(?:async )?(?:function\*?|const|let|class) (\w+)")
HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def git(*args: str) -> str:
    command = ["git", "-c", "core.quotePath=false", *args]
    return subprocess.run(
        command, cwd=ROOT, stdout=subprocess.PIPE, check=True, encoding="utf-8", errors="replace"
    ).stdout


def comment_lines(path: str, lines: list[str]) -> set[int]:
    """The 1-based numbers of the lines that hold only a comment."""
    if path.endswith(".py"):
        return {i for i, line in enumerate(lines, 1) if line.lstrip().startswith("#")}
    out: set[int] = set()
    if not path.endswith((".js", ".css")):
        return out
    inside = False
    for i, line in enumerate(map(str.strip, lines), 1):
        if inside or line.startswith("/*"):
            if line.endswith("*/") or "*/" not in line:
                out.add(i)
            inside = "*/" not in line
        elif line.startswith("//"):
            out.add(i)
    return out


def python_place(body: list[ast.stmt], number: int, lines: list[str]) -> tuple[str, set[str]]:
    """The function or constant a line of Python is in, and the names it goes by."""
    for node in body:
        first = min([node.lineno, *(x.lineno for x in getattr(node, "decorator_list", []))])
        if not first <= number <= (node.end_lineno or first):
            continue
        # The linters see to imports, and a string on its own is a docstring.
        if isinstance(node, ast.Import | ast.ImportFrom) or (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        ):
            return "", set()
        if isinstance(node, ast.ClassDef):
            place, found = python_place(node.body, number, lines)
            return (f"{node.name}.{place}", found) if place else (node.name, {node.name})
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            inner = {
                x.name
                for x in ast.walk(node)
                if isinstance(x, ast.FunctionDef | ast.AsyncFunctionDef)
                and x.lineno <= number <= (x.end_lineno or x.lineno)
            }
            return node.name, inner | {node.name}
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        found = {x.id for x in targets if isinstance(x, ast.Name)}
        return ", ".join(sorted(found)) or lines[first - 1].strip(), found
    return "", set()


def places(path: str, text: str, changed: set[int]) -> dict[str, set[str]]:
    """The changed places of a file (a function, a constant, a CSS rule; "" is the file itself),
    each with what a test could call it by. Lines that hold no code are left out."""
    lines = text.split("\n")
    body = ast.parse(text).body if path.endswith(".py") else []
    comments = comment_lines(path, lines)
    # A test that patches a constant says nothing about its value: its users count as changed too.
    constants = {
        x.id
        for node in body
        if isinstance(node, ast.Assign | ast.AnnAssign)
        for x in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(x, ast.Name)
    }
    out: dict[str, set[str]] = {}
    for number in sorted(changed):
        line = lines[number - 1].strip()
        if not line or number in comments:
            continue
        place, found = "", {x for x in QUOTED.findall(line) if named(x)}
        if path.endswith(".py"):
            place, more = python_place(body, number, lines)
            if not place:
                continue
            found |= more
            for constant in more & constants:
                word = re.compile(rf"\b{constant}\b")
                for user in (i for i, x in enumerate(lines, 1) if word.search(x)):
                    where, by = python_place(body, user, lines)
                    if where and user not in comments:
                        out.setdefault(where, set()).update(by)
        elif path.endswith(".js"):
            top = (x for x in reversed(lines[:number]) if re.match(r"[^\s})\]/*]", x))
            place = next(top, line)
            if head := DECLARED.match(place):
                place = head[1]
        elif path.endswith(".css"):
            rule = next((x for x in reversed(lines[:number]) if "{" in x), line)
            place = rule.partition("{")[0].strip()
            found = set(re.findall(r"[.#]([a-zA-Z][\w-]{2,})", place))
        elif path.endswith(".html"):
            place = line
        else:
            found.add(Path(path).name)
        out.setdefault(place, set()).update(found)
    return out


def named(text: str) -> bool:
    """Whether a quoted string can serve as a name."""
    return len(text) < 60 and re.search(r"[A-Za-z]{3}", text) is not None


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


def changes(base: str) -> dict[str, dict[str, set[str]]]:
    """Every file that differs from the base commit, uncommitted and new ones included, with its
    changed places before and after."""
    out: dict[str, dict[str, set[str]]] = {}
    for path in git("diff", "--name-only", "--no-renames", base).splitlines():
        old: set[int] = set()
        new: set[int] = set()
        diff = git("diff", "-U0", "--no-renames", "--no-ext-diff", base, "--", path)
        for line in diff.split("\n"):
            if hunk := HUNK.match(line):
                a, an, b, bn = (int(x) if x else 1 for x in hunk.groups())
                old.update(range(a, a + an))
                new.update(range(b, b + bn))
        # Without lines (a binary file, a mode) the file itself is the place.
        out[path] = {} if old or new else {"": set()}
        if old:
            out[path] = places(path, git("show", f"{base}:{path}"), old)
        if new:
            text = (ROOT / path).read_text("utf-8", errors="replace")
            for place, found in places(path, text, new).items():
                out[path].setdefault(place, set()).update(found)
    for path in git("ls-files", "--others", "--exclude-standard").splitlines():
        text = (ROOT / path).read_text("utf-8", errors="replace")
        out[path] = places(path, text, set(range(1, text.count("\n") + 2)))
    return out


def importers(path: str, files: set[str]) -> set[str]:
    """The test files that import this one, or import one that does."""
    out: set[str] = set()
    todo = [path]
    while todo:
        folder, _, name = todo.pop().removesuffix(".py").replace("/", ".").rpartition(".")
        uses = re.compile(
            rf"^\s*from {re.escape(folder)}(\.{name} import\b| import [\w\s,(]*\b{name}\b)",
            re.MULTILINE,
        )
        found = {x for x in files - out - {path} if uses.search((ROOT / x).read_text("utf-8"))}
        out |= found
        todo += found
    return out


def listed(at: list[str]) -> str:
    """ ": a, b and 3 more" for the places of a file, nothing for the whole file."""
    more = f" and {len(at) - 8} more" if len(at) > 8 else ""
    return f": {', '.join(at[:8])}{more}" if at else ""


class Affected:
    """Pytest plugin: keeps the affected tests of the collected ones."""

    def __init__(self, *, everything: bool) -> None:
        self.everything = everything
        self.total = self.kept = 0
        self.touched = False
        self.unclear: dict[str, list[str]] = {}  # the places of a file no test was found for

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
            unclear = "; ".join(f"{path}{listed(at)}" for path, at in self.unclear.items())
            notes.append(f"cannot tell which tests these affect: {unclear}; smoke set added")
        config.get_terminal_writer().write("".join(f"\n{note}" for note in notes) + "\n")

    def select(self, sources: dict[str, str]) -> tuple[set[str], set[str]]:
        try:
            base = git("merge-base", "origin/develop", "HEAD").strip()
        except subprocess.CalledProcessError:
            base = "HEAD"
            self.unclear["the branch (no origin/develop)"] = []
        wanted: set[str] = set()
        common: set[str] = set()
        files = {test.partition("::")[0] for test in sources}
        for path, changed in sorted(changes(base).items()):
            if path.endswith(".md") or path.startswith("docs/"):
                continue
            if re.fullmatch(r"tests/(.+/)?test_\w+\.py", path):
                self.touched = True
                hit = {path}
                if any(not place.startswith("test_") for place in changed):
                    hit |= importers(path, files)
                wanted |= {test for test in sources if test.partition("::")[0] in hit}
                continue
            if path.startswith("tests/") or path in SHARED:
                self.unclear[path] = []
                continue
            for place, found in changed.items():
                self.touched = True
                tests, many = tests_naming(found, sources)
                wanted |= tests
                common |= many
                if not tests:
                    self.unclear.setdefault(path, []).extend([place] if place else [])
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
            why = "the rest run in CI" if self.touched else "no code changed"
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
