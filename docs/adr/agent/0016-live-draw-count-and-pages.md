# Live draw, device count and pages over the socket

Status: agent decision, awaiting review. Builds on 0009 and 0006.

Draw: while the pen moves the device sends the new points of the stroke once per animation frame, at most 32 per message. The server never saves them; it validates them with the stroke rules, rebuilds the message from its fields and forwards it. The rate is about 120 messages per second per connection (a token bucket with a burst of 30): a 60 Hz pen sends about 60, so a normal stroke never hits it and a flooding client loses only the surplus, silently, because a draw is a hint that the following `add` makes true anyway. A full outbound queue drops draws before ops (draws are cheap to lose), and a device is closed with 1013 only when ops alone do not fit.

Provisional strokes: a receiver draws the points it has and replaces them when the `add` with the same stroke id arrives. If no add comes within 4 seconds of the last draw (the writer closed the tab, lost Wi-Fi or cancelled), the stroke is dropped. 4 s is long enough for a writer who pauses mid-word with the pen down, and short enough that a ghost stroke does not stay. The eraser, scratch-out and Undo only know saved strokes, so they cannot touch a provisional one; deleting the page drops it.

Count: the number of open connections on the sheet, sent to all of them after every join and leave. A tab count, not a person count (two tabs on one iPad show 2). The toolbar hides it for 1. On narrow bars only the digit shows (the word stays for screen readers) so the sheet name keeps its 140 px.

Pages: the per-connection watch loop already runs every 0.5 s; it now also compares sheet.json's page list (read only when the file's stamp changed) and sends `pages` when the list differs. Page add and delete stay HTTP-only, and server.py does not know the hub. The list is also sent once on every join (after `marks`), so a reconnecting device, or one whose page load raced a page change, catches up without an extra GET. A page another device deleted therefore disappears quietly on load; the "no longer exists" notice remains only for an ink GET that answers 404.
