# Pencil pressure comes from the stylus Touch.force

Status: agent decision, awaiting review

On the iPad (Safari and Chrome, both WebKit) every Pencil point has `PointerEvent.pressure` 0.12, so lines never varied; on a Samsung Fold6 S Pen in Chrome it varies 0 to 0.53. The page therefore keeps the latest `Touch.force` of the touch whose `touchType` is `"stylus"`, clamped to 0.01..1 (a saved 0 means "no pressure" and renders at 0.5), and uses it for pen points while the Pencil touches the screen; everywhere else it keeps `PointerEvent.pressure`. WebKit may fire a pointer event before its touch, so the next stylus touch gives its force to the point just recorded when that point lies at the touch's position (within 1 px) or was recorded with no stylus reading yet (the first point and dots). A pen's `PointerEvent.pressure` above 0 gets the same 0.01 floor. All coalesced samples of one pointer event share one force, since touches carry one per frame.

On 2026-11-29 a device test still saved a flat 0.12 with the new code loaded. Sajjad was using a Baseus stylus, which has no pressure sensor, so 0.12 is all it sends. Pressure can only be checked on a real Apple Pencil 2 (or Pro); the Fold6 S Pen does send real pressure.
