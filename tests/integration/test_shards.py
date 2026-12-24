"""INKPAD_TEST_SHARD=<part>/<parts> splits the suite over CI's test jobs, each test in one part."""

import os
import subprocess
import sys
from itertools import chain

import pytest

from tests.conftest import ROOT_DIR


def collect(shard: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "--no-cov"],
        cwd=ROOT_DIR,
        env={**os.environ, "INKPAD_TEST_SHARD": shard},
        capture_output=True,
        text=True,
        check=False,
    )


def node_ids(shard: str) -> list[str]:
    done = collect(shard)
    assert done.returncode == 0, done.stdout + done.stderr
    return [line for line in done.stdout.splitlines() if "::" in line]


def test_the_parts_together_are_the_whole_suite_with_no_test_twice() -> None:
    whole = node_ids("")
    parts = [node_ids(f"{part}/3") for part in (1, 2, 3)]
    assert sorted(chain.from_iterable(parts)) == sorted(whole)
    assert max(map(len, parts)) - min(map(len, parts)) <= 1


@pytest.mark.parametrize("shard", ["0/3", "4/3", "3", "a/b"])
def test_a_part_that_does_not_exist_stops_the_run(shard: str) -> None:
    done = collect(shard)
    assert done.returncode != 0
    assert "INKPAD_TEST_SHARD" in done.stderr
