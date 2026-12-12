"""The page PNG matches the screen (spec #130 B2, ticket #134): each shared fixture case drawn by
the page app at 1240 x 1754, DPR 1 to the page unit, and by render.py."""

import pytest
from playwright.sync_api import Browser

from tests.conftest import App
from tests.e2e.conftest import Ink
from tests.e2e.test_sharp_canvas import device
from tests.e2e.test_smooth_ink import UNIT_DPR, WIDE, open_unit, seeded, snap
from tests.ink_shape import CASES, parity, png_mask


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_png_draws_the_fixture_like_the_page_app(browser: Browser, app: App, case: str) -> None:
    strokes = CASES[case]
    with device(browser, app, *WIDE, UNIT_DPR) as page:
        ink = Ink(page, app)
        open_unit(ink, seeded(app, strokes))
        iou, far = parity(snap(page), png_mask(strokes))
        assert iou >= 0.85, iou
        assert far == 0, far
