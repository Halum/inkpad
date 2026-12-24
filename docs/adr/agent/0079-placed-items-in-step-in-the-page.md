# Placed items in step: one module in the page app

Status: agent decision, awaiting review. Spec: GitHub issue #225. Builds on 0076 (the kinds on the server). Amends 0044, 0060 and 0071 (the reread and the read for a file name).

An open sheet learns about its placed items from the sheet reply, from a socket message per kind and from a reread after a socket open. Each kind wired these by hand. Recorders were left out of the reread, so a transcript that finished while the tablet slept left the panel on "Transcribing…" until the sheet was opened again, and the read for a new recording's file name could put an older state back over a newer message. `placedItems` in `web/app.js` now takes in all of it.

**One rule for which is newer.** A message, or what this device did itself (an upload answered, a photo deleted), is applied at once and counts as news. A reply is used unless a later read's reply is already shown; if news came while it was read, the sheet is read again. A read that only started later does not make an earlier reply useless, because it may fail or hang. Reads are not merged into one for the same reason: after a sleep the old request may hang, and a new socket open must not wait for it. A message about an item the device does not know counts too, since a reply on its way may hold that item.

**A panel redraws only when its own item changed.** A redraw replaces the panel's buttons, maybe under a finger, and rereads now happen on every socket open. The take, the upload under way and the open viewer live in the panel, which is never rebuilt.

**Panels are added, never removed.** On a socket open the `pages` message comes before the reread's reply, so a page added while the device was away was built without its audio bars, recorders and cameras. The page now gets the panels it does not have when the reply comes. Removing or moving one could end a take.

**One file.** The module stays in `web/app.js`. The server stamps only the scripts named in the HTML with a hash, so a second script would need its import stamped too, or a device could be served a stale one. A closure keeps the lists private just as well.

## Considered options

- A pure function that merges a reply or message into the lists and says what changed: starting reads and counting them, which is the rule itself, would stay with the caller.
- A table with a row per kind for the socket code to loop over: the kinds differ only in their message, and the rule would stand outside the table.

Tests: `tests/e2e/test_in_step.py` and the reread tests in `tests/e2e/test_recorder_panel.py`, `test_camera_panel.py`, `test_hints.py` and `test_sounds.py`.
