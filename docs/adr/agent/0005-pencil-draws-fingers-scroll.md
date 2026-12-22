# Pencil draws, fingers scroll

Status: agent decision, awaiting review. Amended by 0070: a finger tap also opens and closes a hint, in any tool.

Sajjad chose this in the design session: only the Apple Pencil draws (the mouse too, for tests), and fingers scroll and pinch-zoom. This gives palm rejection with no extra code. The Pencil is kept from scrolling the page by cancelling touches whose type is stylus.

## Amendment: the Text tool takes finger taps (typed answers, agent ADR 0024)

A friend without a pen types answers on a phone, so in Text mode a finger tap places or edits text. A tap is a pointerup within 10 CSS pixels and 300 ms of its pointerdown with no pointercancel; a drag (or a slower or longer press) places nothing and still scrolls, in pen mode too, where the script scrolls for the finger. Outside Text mode nothing changes: fingers never draw and never place text. A mouse click and a pen tap place text as well, but without the 300 ms limit, because a slow click is still a click. The palm risk of the rule is small: Text mode is chosen on purpose and a palm resting on the page is a drag or a long press, not a tap, and it never writes ink.

## Amendment: palm guard (issue 54)

A whole handwritten character sometimes never appeared. Every Pencil stroke that produced a pointerdown was saved intact, so the lost one produced no pointerdown at all, and the logs showed palm touches just before: a palm that starts a native scroll can swallow a Pencil stroke that begins during it. Rule: a direct (finger) touch that starts while the Pencil is down, or within 600 ms after the last Pencil lift, gets preventDefault on its touchstart, so it cannot start a native scroll, and the page logs "palm guard". The listener is on the document (capture, not passive), because palms land in the margins between pages too, but it skips controls (buttons, links, fields, dialogs, the toolbar and the debug and reply panels), so a tap on Undo right after writing still works. A stylus touch is left to the page's own handler. A pen that stays down for 5 s without a move (its pointerup never arrived) no longer counts as down. A finger outside that window scrolls exactly as before, so fingers still scroll. The 600 ms is a first guess; tune it only with evidence from the debug log (agent ADR 0026).
