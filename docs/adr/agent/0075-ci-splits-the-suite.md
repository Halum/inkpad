# CI splits the suite over eight test jobs

Status: agent decision, awaiting review. Ticket: GitHub issue #218.

**Every eighth test, not a list of files.** `INKPAD_TEST_SHARD=2/8` (a hook in `tests/conftest.py`) keeps every 8th collected test from the 2nd on. The tests of a slow file spread over all the jobs, a new file needs no list and no stored durations, and the parts cannot miss or repeat a test because every job counts the same order. Stored durations would balance a little better, but jobs that read different copies of them would drop tests without a word. Each job still runs its tests one after another, so the split adds no load to tests that depend on timing. The job log prints the 15 slowest tests, to see when one job falls behind.

**The number of parts comes from the matrix.** With six test jobs the slowest took 4 min 41 s, too near the 5 minute target. A single test cannot be split, so one that takes much longer than the others is made faster rather than given a job. The jobs compute it, so adding a test job is one more number in the list and nothing else.

**Ubuntu packages come from the cache.** Every test job installs about 140 MB of browser libraries. In one run a runner got them at 227 kB/s and its job took 14 minutes, and eight jobs meet such a runner eight times as often as one. The downloaded packages are cached beside the browsers; apt still checks them and fetches only newer versions.

**Coverage over the whole suite.** Each test job uploads its coverage data and the last job combines them and applies `fail_under` from `pyproject.toml`. One part alone proves nothing about the limit, so the jobs do not apply it.

**`verify` is the last job.** It runs even when another job failed or was cancelled, and is green only when all of them succeeded.

**Each commit is tested once.** Feature branches run through their pull request, `develop` and `hotfix/**` through their push. A hotfix merges without a pull request; one opened anyway tests the commit a second time. Skipping its jobs would show a skipped `verify`, which tools count as passed, and GitHub starts no push run for a branch whose commits it already has, so such a commit could pass untested. The guardrails job checks a hotfix from where it left `main`, not from the last push, because a newer push cancels the run of the one before it.

Tests: `tests/integration/test_shards.py`.
