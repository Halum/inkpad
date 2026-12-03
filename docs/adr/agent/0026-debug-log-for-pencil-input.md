# A debug log for Pencil input, saved on the server

Status: agent decision, awaiting review. Spec: GitHub issue 43.

The writer sometimes sees a Pencil stroke vanish on the iPad and cannot say why. The page decides in many places not to draw (a finger in pen mode, the text tool, a pointer id that does not match, a scratch-out), and the browser may also drop events before the page sees them. Without a record the two cannot be told apart.

**The log lives in the page.** A Debug button in the toolbar (off by default, saved per device) turns on an in-memory log of 1000 entries and a small corner panel. Each entry is `{ t, msg }`: a time in ms since page load and a one-line message. Pointer events on a page are logged at the document in the capture phase, so they show even when the page's own handlers never run. The page's own decisions, every early return in the input path, log their reason. Pointermove is never logged one by one (an iPad Pencil sends hundreds a second): the stroke's end line carries the counts, so a stroke whose moves were ignored still shows it. Typed text is logged by length only.

**Saving is a plain HTTP POST.** `POST /api/debug-log` writes `data/debug/<UTC stamp>.json` and keeps the newest 50. It needs no agent key, like the rest of the API, and takes at most 256 KiB. Debug files are the one place where the server deletes without the trash: they are scratch evidence, capped by count, and never hold ink or sheet data.

**Cost.** With Debug off the document listeners return at once and no entry is made. The panel sits over the page's bottom-left corner but ignores pointer events except on its buttons, so writing under it still works.
