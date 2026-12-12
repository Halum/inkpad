"""The page PNG draws ink like the page app (spec #130, ticket #134): one smooth outline per
stroke, checked on the shared fixture with the same shape checks (B3 a to c, S8)."""

import pytest

from tests.ink_shape import CASES, dot_shape, gaps, png_mask, spikes, thickness


@pytest.mark.parametrize("case", sorted(CASES))
def test_fixture_ink_in_the_png_has_no_gaps_or_spikes(case: str) -> None:
    strokes = CASES[case]
    mask = png_mask(strokes)
    assert gaps(mask, strokes) == []
    assert spikes(mask, strokes) == 0
    if case == "dot":
        aspect, share = dot_shape(mask)
        assert 0.9 <= aspect <= 1.1
        assert 0.7 <= share <= 0.85


def test_pressure_in_the_png_is_smoothed_and_raw_zero_reads_half() -> None:
    # Pressure 0, 1, 0, 1, ...: averaged over 5 points with 0 read as 0.5 the line is an even
    # 10 x (0.3 + 1.4 x 0.75) = 13.5 thick; drawn per point it jumps between 10 and 17.
    mask = png_mask(CASES["noisy_pressure"])
    widths = [thickness(mask, x) for x in range(300, 900)]
    assert max(widths) - min(widths) <= 3, widths
    assert 12 <= sum(widths) / len(widths) <= 15, widths


def test_a_split_stroke_in_the_png_has_no_step_at_its_seam() -> None:
    split = CASES["seam_step"]
    whole = [{**split[0], "points": split[0]["points"][-60:] + split[1]["points"][1:]}]
    seam = int(split[1]["points"][0][0])
    a, b = png_mask(split), png_mask(whole)
    steps = [thickness(a, x) - thickness(b, x) for x in range(seam - 12, seam + 12)]
    assert max(abs(d) for d in steps) <= 2, steps
