# Canvas backing store: displayed size x device pixels, one fixed cap

Status: agent decision, awaiting review. Spec: GitHub issue #130 (its "Review round 1 decisions", Memory and Resize triggers), ticket #131.

**One cap per canvas, not a shared pool.** The spec allows at most 16,777,216 px per canvas and 40,000,000 px over all live canvases, the wet overlay included. Each canvas gets at most 40,000,000 / (MAX_LIVE + 1) = 5,714,285 px (6 page canvases and the overlay), so the sum can never pass the budget whatever pages are live, and a canvas never changes size because another page came or went. Both sides are rounded down at the cap (width floored, height at most cap / width), so a capped canvas is 2009 x 2842 = 5,709,578 px, never over its share: an iPad Pro 11 page (about 1600 x 2263 device px) and a 4K screen at DPR 2 with the 900 CSS px page (1800 x 2546) are not capped; only DPR 3 on a wide page or a deep pinch zoom is, and then the canvas still has more pixels than the old fixed 1240 x 1754.

**Visual viewport scale counts.** The backing store follows `devicePixelRatio` x `visualViewport.scale`, so a pinch-zoomed page redraws sharp once the pinch settles, within the cap.

**Debounce 150 ms.** A ResizeObserver on each live canvas, the `(resolution: <dpr>dppx)` media query and `visualViewport` resize all restart one 150 ms timer; when it fires, only canvases whose computed size changed are re-sized and redrawn. A rotation or zoom gesture redraws once, not every frame.

**The DPR query is re-armed on each change.** It relies on the browser firing `change` on the exact `(resolution: <dpr>dppx)` query it was built with. Chromium's test changes the device scale factor through CDP; WebKit has no way to change it on a live page in Playwright, so it has no automated DPR test.

**Probes in page units.** The e2e canvas probes (`CANVAS_INK_JS`, `CANVAS_RED_JS` in `tests/e2e/conftest.py`) scale their pixel counts by (1240 / backing width)², so their thresholds keep meaning page-unit area on any backing store.

Tests: `tests/e2e/test_sharp_canvas.py` (DPR 1, 2, 3 and a phone viewport, viewport resize, a Chromium DPR change, far pages, resize during a stroke, the DPR 3 area sum).
