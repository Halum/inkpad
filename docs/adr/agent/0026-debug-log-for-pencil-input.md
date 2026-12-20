# A debug log for Pencil input, saved on the server

Status: agent decision, awaiting review. Spec: GitHub issue 43; amended by issue 50 (quiet view and flags).

The writer sometimes sees a Pencil stroke vanish on the iPad and cannot say why. The page decides in many places not to draw (a finger in pen mode, the text tool, a pointer id that does not match, a scratch-out), and the browser may also drop events before the page sees them. Without a record the two cannot be told apart.

**The log lives in the page.** A Debug button in the toolbar (off by default, saved per device) turns on an in-memory log of 5000 entries (1000 before the flags amendment) and a small corner panel. Each entry is `{ t, msg }`: a time in ms since page load and a one-line message. Pointer events on a page are logged at the document in the capture phase, so they show even when the page's own handlers never run. The page's own decisions, every early return in the input path, log their reason. Pointermove is never logged one by one (an iPad Pencil sends hundreds a second): the stroke's end line carries the counts, so a stroke whose moves were ignored still shows it. Typed text is logged by length only.

**Saving is a plain HTTP POST.** `POST /api/debug-log` writes `data/debug/<UTC stamp>.json` and keeps the newest 50. It needs no agent key, like the rest of the API, and takes at most 256 KiB. Debug files are the one place where the server deletes without the trash: they are scratch evidence, capped by count, and never hold ink or sheet data.

**Cost.** With Debug off the document listeners return at once and no entry is made. The panel sits over the page's bottom-left corner but ignores pointer events except on its buttons, so writing under it still works.

## Amendment: quiet view and flags (issue 50)

Watching a panel and pressing Save at the right moment breaks the writing. Debug now has two views, saved in `inkpad.debug` as `"1"` (panel) and `"quiet"`. Quiet shows no log lines, only a small bar in the same corner with Flag and Show; logging is identical in both. An older build that only knows `"1"` reads quiet as off, which is accepted.

**A flag marks the moment.** Flag logs `flag <n>` (n counts from 1 per page load) and records `{ n, t, at }`. Ten seconds later the page posts the entries from 30 s before to 10 s after the flag, with `ua`, `viewport`, `started` (the page's wall-clock start) and every flag in that window, trimmed to 240 KiB by dropping the oldest entries. A network error or 5xx is retried twice, 10 s apart; a 4xx is not. When the page is hidden or unloaded, every flag still waiting leaves in one `sendBeacon` (60 KiB of JSON, oldest entries dropped first), so a reload right after a flag does not lose it.

**The server keeps flagged logs apart.** A log with a non-empty `flags` list is written to `data/debug/flags/<UTC stamp>.json`, and that folder keeps its newest 200 files, so a busy session of plain saves cannot push a flagged log out. The 50-file cap of `data/debug` is unchanged.

**Known ceiling.** The memory log drops its oldest entries past 5000. In normal use that is far more than 30 s; a long unbroken burst of input could still push the start of the window out, and the file then simply begins later.

A body carries at most the newest 50 flags of its window (the server refuses more). An upload in flight with a body under 60 KiB uses `keepalive` (one at a time, since browsers share a 64 KiB keepalive budget) and is not beaconed again, and the beacon is sized to 60 KiB minus that upload's body, since beacon and keepalive fetches share the browser's 64 KiB budget (issue 55); the quiet bar can cover part of the last page's footer on a short viewport, which is accepted because the spec forbids shifting pages.

## Amendment: tracing palm scrolls (issue 54)

The log could not show whether a vanished stroke began during a native scroll. While Debug is on it now also records: pointer events anywhere in the document (outside a page the line says `outside-page` with client coordinates and the target tag); touchstart, touchend and touchcancel anywhere, with, for each changed touch, touchType, radiusX x radiusY, force and client position; the page list's scroll as `scroll top=<scrollY>`, at most one line per 100 ms, with the last position always logged; every preventDefault the app calls on an input event as `preventDefault <type> <why>`, at most one line per event type per 100 ms (pointermove and touchmove would otherwise flood the log); and `palm guard` lines (agent ADR 0005, amended; the guard's own cancel also logs `preventDefault touchstart palm guard`).

## Amendment: strokes that never reach the page (issue 65)

The flags of 2026-12-05 showed two lost letters with no pointer or touch event at all: the browser never delivered them. Both came right after a palm touch that the palm guard prevented and that WebKit cancelled late (70 and 97 ms), while palms cancelled within about 30 ms were followed by a drawn stroke a few ms later. The cause is below the page, so the log grows to show more of what the browser does there, and the guard gets a switch for an A/B test on the iPad.

While Debug is on, the log also records, each kind at most one line per 100 ms (touchmove per touch, so a palm cannot hide the Pencil): touchmove (the touch line format), `stray pointermove pen` for a pen move with a button pressed while the pen is not down (hover is not logged), the WebKit gesture events (`gesturestart`, `gesturechange`, `gestureend` with scale and rotation), visualViewport `resize` and `scroll`, and `selectionchange`.

The panel and the quiet bar each get a "Palm guard on" / "Palm guard off" button (aria-pressed), stored per device in localStorage `inkpad.palmGuard` (`"off"` turns the guard off; on is the default and removes the key), logged on load, when debug turns on and on every change. Off turns off only the issue 54 document guard; the canvas's own preventDefault of touches while the Pencil is down predates the guard and stays.

## Amendment: script scroll switch (issue 67)

The A/B of 2026-12-05 lost strokes with the palm guard on and off, always while the palm rested on the glass, in Safari and Chrome on the iPad (both WebKit) and never in Freeform. The hypothesis to test: WebKit takes the palm for the start of a native scroll and swallows Pencil input while it decides. The test is to never let WebKit start a native scroll on the pages.

The panel and the quiet bar each get a "Script scroll on" / "Script scroll off" button (aria-pressed, 44 px, next to the palm guard switch), stored per device in localStorage `inkpad.scriptScroll` (`"1"` on, anything else off, off by default), logged as `script scroll on` or `script scroll off` on load, when debug turns on and on every change. The setting works whether debug is on or off.

On, the pages (`.page` and its canvas) get `touch-action: none`; the toolbar, dialogs, footers and other controls keep theirs. One finger dragging on a page scrolls the window from script, 1:1 both ways, with a short momentum glide after a fast release (it decays each frame and stops on any new touch). The palm guard's rule decides which finger may scroll: with the guard on, a finger that lands while the Pencil is down or within 600 ms after it lifts does not scroll, and a finger already scrolling stops moving the page during that time, so a resting palm never nudges it between words. Two or more fingers neither scroll nor zoom, so pinch zoom on the pages is lost in this mode. Text tool taps and audio bar buttons work as before. Each drag logs one line at its end, `script scroll drag dist=<px> ms=<n> glide=yes|no`, at most one per 100 ms. Off is the old behaviour, and pen mode keeps its own plain script scroll.

## Amendment: switches act only while debug is on (issue 71)

On 2026-12-05 script scroll stayed on after debug was turned off and made normal scrolling jittery. The palm guard and script scroll switches now take effect only while debug is on (panel or quiet view). With debug off the page uses the defaults, palm guard on and script scroll off (no `script-scroll` class, native pan and pinch), whatever `inkpad.palmGuard` and `inkpad.scriptScroll` hold. The stored values are kept: turning debug on restores the last A/B setting, shown on the switches. The Debug button applies the defaults or the stored values at once, without a reload. This replaces "working whether debug is on or off" in the script scroll amendment. No other `inkpad.` key is debug-only: `penMode`, `scratchOut` and `penSize` are user settings and stay.

## Amendment: one debug folder per member (issue #89)

With members, every member's device can save debug logs. A shared folder pruned to the newest 50 would let one member's saves push out everyone else's, the admin's included (review of #89). Debug logs stay one global folder outside the spaces, but each member saves into `data/debug/<member id>/` and its `flags/`, and the 50 and 200 caps apply per member. Logs saved before this, in `data/debug/` and `data/debug/flags/`, move into the admin's folder when the server starts. A member's save leaves out the browser string (`ua`), which is now optional (agent ADR 0033).

## Amendment: only the admin has Debug

Members have no Debug button and debug stays off on their devices (agent ADR 0064).
