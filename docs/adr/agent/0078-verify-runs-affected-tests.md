# ./verify runs the tests a change names, CI runs all

Status: agent decision, awaiting review. Ticket: GitHub issue #219, which has the full comparison. Builds on 0075 (CI runs the whole suite).

A full local run takes about 12 minutes and loads the machine, and CI is the full gate. `./verify` now runs the static checks and the affected tests (`tests/affected.py`), `./verify --all` everything.

**A test is affected when its file changed or its source names something on a changed line.** When a helper in a test file changed, the test files that import it count as changed too. Names are the quoted strings (routes, labels, ids), the Python function the line is in and the selector of a CSS rule, before and after the change, against the merge base with `origin/develop`, uncommitted and new files included. A name that more than 20 test functions use says little about what broke; it is left to CI and printed.

**A naming rule, not a coverage map.** Both were tried on 53 merged branches and the 13 commits whose tests failed in CI:

| | Changed test files only | Coverage map | Map without functions over 100 tests run | Naming |
|---|---|---|---|---|
| Median test time (CI seconds) | 12 | 881 | 51 | 67 |
| Largest | 109 | 1116 | 220 | 241 |
| Commits whose failed test is selected | 8 | 13 | 9 | 9 |

On a laptop `./verify` took 34 s on a typical branch and 178 s on the one with the largest selection, static checks included.

The full map selects most of the suite. The limited map finds the same failures as naming, and needs a recording job, a stored artifact and a match between that artifact and the branch's base. Both miss the same four commits: one real bug that showed only sometimes (a press on the play button lost while its icon was rebuilt) and three that look like flaky tests. Such failures stay the job of CI.

**It never passes quietly.** This is decided for each changed place: a function, a constant, a CSS rule. When one leads to no test, or a shared file changed (a fixture, `conftest.py`, a dependency list), it names the place and adds a small smoke set, also when another change in the same file did lead to tests. A changed constant counts the functions that use it as changed: a test that patches the constant says nothing about its value. Comments, docstrings and imports are left out: the linters see to imports. One limit: a place is a whole function or top-level block, so a change no test names is not reported when it sits beside a named change in the same one; CI covers it. The last line says how many of how many tests ran.

**One run at a time.** The run holds a file lock (`flock`) on `verify.lock` in the git folder all worktrees share. The system drops the lock with the process, so a killed run blocks nobody. A plain `pytest` call does not take the lock, so a single test can still be run beside it.

Tests: `tests/integration/test_affected.py`.
