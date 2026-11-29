# Sheet toolbar is one row at 820 px, chrome stays quiet

The sheet toolbar must fit one row on an iPad portrait viewport (820 px), so the page stays the bright element and the toolbar does not eat two rows of the screen.

- Pens and sizes are 44 px round buttons (the iPad minimum touch target) with a ring in the accent when selected. Text buttons in the bar use 15 px type and 2 px side padding, the status pill is 13 px, the bar gap is 2 px; the sums only just fit at 820 px, so widening any of these shrinks the sheet name or re-wraps the bar.
- Controls sit in `.group` wrappers separated by a hairline, in the order pens, sizes, Eraser, Undo and Redo, Marks and Pen mode, then the status at the right. Accessible names and `aria-pressed` are unchanged.
- The sheet name takes the remaining width and keeps its full text in a `title` attribute. The back link is a 44 px "‹" glyph (accessible name "Sheets") and Undo and Redo are 44 px "↶" and "↷" glyph buttons (names unchanged), which frees the width for the name: at least 140 px at 820 px, also with a much wider font (e2e tests). With Pen mode shown at 820 px the name is still nearly gone; that state is rare and was accepted over a second row.
- Buttons have a 1 px border at 12 % of the text colour; hover and active take a small surface step. Spacing uses the 4 px grid (sheet list gap 12 px, swatch 24 px); weights are h1 600 and sheet names 500.
- In the sheet list, New sheet sits at the right next to the status. The e2e test `tests/e2e/test_toolbar_layout.py` guards both.
