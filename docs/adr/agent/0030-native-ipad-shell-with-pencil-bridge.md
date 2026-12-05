# Native iPad shell with a Pencil bridge

Status: agent decision, awaiting review. Spec: GitHub issue 69 (step 1, a spike).

Pencil strokes are lost in Safari and Chrome on the iPad while a palm rests on the glass (the debug flags of 0026 show it), while Freeform loses nothing. The page cannot fix what WebKit never delivers, so the hypothesis is that a native Pencil-only gesture recognizer still receives every Pencil touch WebKit drops. `ios/` builds the smallest app that tests it: one full-screen `WKWebView` loading the same page. The web app, Android and desktop browsers are unchanged; this ADR covers the iPad shell only.

**The recognizer.** A `UIGestureRecognizer` with `allowedTouchTypes` = Pencil sits on the web view with `delaysTouchesBegan` and `cancelsTouchesInView`, so a touch it claims never reaches WebKit, not even as a cancelled touchstart. It claims a Pencil touch only when the touch starts inside a page rectangle; any other Pencil touch (toolbar, audio bar, dialogs, footers) fails the recognizer at once and goes to WebKit as before. Fingers are not allowed: WebKit scrolls and zooms natively. A second recognizer only logs finger touches (began, ended, cancelled, radius) and never recognizes, cancels or delays, so the debug log shows both layers.

**The page tells native where its pages are.** The native side cannot know the layout, so the page posts `{ type: "pages", rects: [{ x, y, w, h }] }` through `window.webkit.messageHandlers.inkpad` on layout, scroll and resize (once per frame, only when the rectangles changed), in the web view's coordinates (the visual viewport: client coordinates minus its offset, times its scale). Until the first report every Pencil touch goes to WebKit, so a failed bridge degrades to today's behaviour.

**Native feeds the existing stroke code.** `window.inkpadNative.pen(phase, points)`, phase down, move, up or cancel, points `[x, y, force]` in the same view coordinates (force 0..1, coalesced touches included, batched once per frame). The page turns each call into synthetic pen `PointerEvent`s (a fixed pointer id) dispatched on the page element, so stroke start and commit, op send, live draw, eraser, scratch-out, the Text tap and the palm window run the one code path of a real Pencil stroke and nothing is drawn twice. Synthetic events cannot capture the pointer (logged, harmless), and a cancel never turns pen mode on, because a native Pencil is a stylus. `window.inkpadNative.log(msg)` adds a `native ...` line to the debug log.

**Detection.** The whole native path (`inkpadNative`, rectangle reports) exists only when `window.webkit?.messageHandlers?.inkpad` does, which only the shell's web view defines. In every browser nothing changes.

**Build and settings.** A hand-written Xcode project (no generator dependency). The server address, team id and bundle id come from `ios/Local.xcconfig` (git-ignored; `Local.xcconfig.example` holds placeholders) because the repo is public. Free Personal Team, automatic signing, so an install lasts 7 days.

**Known limits of the spike.** The rectangles are whole pages: a fixed toolbar that covers a page edge is still claimed natively. Scribble and pencil hover are not handled. Whether the hypothesis holds is decided by Sajjad writing with the palm resting and flagging any loss.
