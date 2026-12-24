"""Shown once on this branch for #218: a failing test turns verify red. Removed in the next commit."""


def test_red_on_purpose() -> None:
    raise AssertionError("red on purpose")
