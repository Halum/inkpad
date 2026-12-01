# Pencil draws, fingers scroll

Status: agent decision, awaiting review

Sajjad chose this in the design session: only the Apple Pencil draws (the mouse too, for tests), and fingers scroll and pinch-zoom. This gives palm rejection with no extra code. The Pencil is kept from scrolling the page by cancelling touches whose type is stylus.

## Amendment: the Text tool takes finger taps (typed answers, agent ADR 0024)

A friend without a pen types answers on a phone, so in Text mode a finger tap places or edits text. A tap is a pointerup within 10 CSS pixels and 300 ms of its pointerdown with no pointercancel; a drag (or a slower or longer press) places nothing and still scrolls, in pen mode too, where the script scrolls for the finger. Outside Text mode nothing changes: fingers never draw and never place text. A mouse click and a pen tap place text as well, but without the 300 ms limit, because a slow click is still a click. The palm risk of the rule is small: Text mode is chosen on purpose and a palm resting on the page is a drag or a long press, not a tap, and it never writes ink.
