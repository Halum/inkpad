# Marks moved off recorder and camera panels

Sajjad, 16 Dec 2026: a check of a camera answer wrote all four of its marks under the camera panel, which is opaque, so he saw none. The prompt already gave the panel's 560 x 220 footprint and asked for marks beside it; he asked for a guard on the server's side, not only the agent's.

**Where.** The sheet reply (`GET /api/sheets/<id>` and the socket's marks message, which both read it) moves every valid mark whose bounding box overlaps a recorder's 560 x 340 or a camera's 560 x 220 footprint on its page, the footprint first moved inside the page as the page app does. `marks.json` keeps what was written, so the move follows the panel if it is moved, and covers every writer: an Ask Claude run and an agent writing by hand.

**How.** The marks under one panel move together, keeping their layout: down to 12 page units below the panel, or up to 12 above it when the page would end first; with room on neither side they stay as written. A label's box is estimated at 0.6 x size per character wide, from its size above the baseline to 0.3 x size below it; a stroke's is its points padded by half its width. One pass per panel: marks moved off one panel can land on another, or on the page's printed content.

**Not covered.** Audio bars (no footprint in page units is documented) and the page's own printed content.

Tests: `tests/integration/test_marks_clear_panels.py`.
