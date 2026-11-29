# The toolbar must not depend on the font, e2e draws wait for the live canvas

CI runs on Linux, where Avenir Next is missing and the fallback font is wider. ADR 0012 only held at 820 px because the sums just fit with one font.

- `#bar` is `flex-wrap: nowrap; overflow-x: auto`. The sheet name (h1, `min-width: 0`) ellipsizes first, every other child keeps its size (`flex-shrink: 0`), and if they still do not fit the bar scrolls sideways. Touch targets and the one-row look are unchanged. This supersedes the 4em name width and wrapping below 700 px in ADR 0012.
- `tests/e2e/test_toolbar_layout.py` also forces a wider font and letter spacing and still expects one row.
- Only pages near the viewport get a live canvas, so `Ink.draw` in `tests/e2e/conftest.py` scrolls the page into view and waits for its canvas before dispatching pointer events, instead of each test racing it. The race only shows on a slow runner and was not reproducible locally, so there is no red test for it.
- The stalled-device test bounds 100 ops at 60 s: the slow Linux runner needed 23 s, while a real hold-up costs a socket timeout per op.
