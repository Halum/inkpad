# Hints: how they are placed, shown and tapped

Status: agent decision, awaiting review. Spec: GitHub issue #200 (its "Review decisions"), ticket #201. Amended by 0071: Ask AI writes hints too, and they change live. Amended by 0072: sounds share the layer and the tap handler, and an open label moves off their speakers. Amended by issue #231: at most one hint is open on a sheet, and opening one closes the one that was open, also on another page (before, several could stay open). Builds on 0005 (the Pencil draws, fingers scroll), 0024 (the Text tool's tap) and 0034 (public sheets and Copy).

**A placement file like the others.** `hints.json` sits beside `audio.json`, `recorders.json` and `cameras.json` and goes through the same loader, which now takes the item check and the cap per page as parameters: 60 for hints, 20 for the rest. A hint has boxes instead of a point and a label, so it has its own check. A line break in `text` is `\n` only: a carriage return is a control character and drops the item.

**Between the background and the ink.** Each page with hints has one layer in front of the background and behind the canvas, so ink and marks draw over the dotted line and the open label. The layer has `pointer-events: none`: the canvas stays the target of every press, and the palm guard and the native bridge see no control there. The label is in the page only while its hint is open. It uses the served Bengali font, so Bengali reads the same on a device without one.

**One handler decides, the drawing code draws.** The hint listeners run before the drawing ones, on the normal and the read-only view alike. A finger tap needs all of: at most 10 px (at any time, not only at the end) and 300 ms, no cancel, the pen not busy at its down or its up whatever the palm guard switch says, one finger only, and no scroll of the page in the 100 ms before it (such a touch stops a glide, the browser's own or the script scroll's). "One finger only" is read from touch events, because a finger that scrolls has had its `pointercancel` and would be missed by counting pointers.

**A mouse press on a hint is held, not lost.** With a pen selected, a press inside a box or on an open label keeps its points but shows and sends nothing until it has moved more than 10 px; then the stroke starts from its first point. Released before that, it is a click and leaves no stroke, op, live draw message or Undo step. The hold belongs to that press alone: a finger or pen that lands meanwhile cannot take it over.

**Text mode never types on a hint's words.** A finger tap or mouse click on a hint that is refused as a tap (a second finger, a palm, a stopped glide) opens nothing and also places no text there. The Pencil places and edits text on them as before.

Tests: `tests/integration/test_hints.py`, `tests/e2e/test_hints.py`, `tests/e2e/test_public.py`, and two UI tests in `ios/InkPadUITests/InkPadUITests.swift`.
