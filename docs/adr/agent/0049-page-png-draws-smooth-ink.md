# The page PNG draws smooth ink like the page app

Status: agent decision, awaiting review. Spec: GitHub issue #130 (its "Review round 1 decisions", B1 and B2), ticket #134. Amends agent ADR 0010.

**Drawing.** `inkpad/render.py` draws each stroke with the page app's smooth ink (agent ADR 0047), ported line for line: raw 0 reads 0.5, pressure averaged over 5 points, a centripetal Catmull-Rom centreline in Bézier form with each handle kept within 3 page units of its chord (less for thin or thick ends), samples about every 2 page units, and at each sample a disc of half-width width x (0.3 + 1.4 p) / 2 joined to the one before by a quad. A stroke that continues one split at 5000 points takes that one's last smoothed pressure as its seed. The ink is still drawn at 2x and scaled down with LANCZOS to 1240 x 1754, and marks are never drawn. Pillow fills each disc and quad on its own; they are one opaque colour on the ink layer, so the union is the same shape as the canvas's one nonzero fill.

**Close, measured (B2).** "Close to the screen, not identical" from ADR 0010 now has numbers. Each case of `tests/fixtures/strokes.json`, drawn by the page app at 1240 x 1754 with one backing pixel per page unit and by render.py, has an ink-mask IoU of at least 0.85 and no ink pixel more than 2 page units from the other's ink (`tests/e2e/test_png_parity.py`, both browsers). Measured on the first green run: IoU 0.904 to 0.998 in WebKit and 0.919 to 0.997 in Chromium, the dot lowest (a small shape, so its anti-aliased rim is a large part of it), and no pixel past 2 units in either.

**Old PNGs (B1, Sajjad).** No render version: a page PNG is redrawn only when its ink changes, as before, so the PNG of a page nobody writes on again keeps the segment drawing. The freshness stamp `inkpad-rev` is unchanged.

**Cost.** Each fixture case drawn alone, the mean of 5 draws on the Mac: before 44 to 57 ms a page, after 45 to 68 ms; the 5600-point cases rose most (57 to 68 ms and 54 to 65 ms), the rest stayed within about 1 ms. Most of a page's time is the 2x canvas and its LANCZOS resize, not the strokes.
