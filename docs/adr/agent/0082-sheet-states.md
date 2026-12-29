# Sheet states: answers are counted, Done is stored

Status: agent decision, awaiting review. Ticket: GitHub issue #251. Builds on 0024 (typed text is ink), 0034 (public sheets and copies), 0053 (nested folders) and 0076 (placed items).

The list says of each of the member's own sheets whether it is fresh, in progress or done.

**Fresh and in progress are never stored.** Each list request counts the pages that hold an answer now: ink that is not empty, a recording on a placed recorder, a photo on a placed camera. So a sheet from before this change, one whose answers were all erased and one whose page went to the trash or came back by hand are right with no migration and no counter to keep in step.

**The store remembers per page whether its ink file holds anything**, with the file's inode, modification and change times and size, and forgets it when the page or sheet goes to the trash. The list looks at the file's stamp and reads the ink only when it differs. The start reads every page's ink already (to find stale page PNGs), which fills this memory, and every op refreshes its page. Measured on 100 sheets of 5 written pages (150 strokes of 40 points each), median of the list request: 6.2 ms before and 10.0 ms after for the first one after a start, 5.0 ms before and 8.6 ms after for later ones; the start itself 2.51 s and 2.58 s.

**The list only reads, and no ink file can make it fail.** An ink file that cannot be read counts as an answer: something was written there, and Fresh would say the opposite. Strokes from before ids are counted as they are; they get their ids when the page is next opened, not from the list.

**Done is `done: true` in `sheet.json`**, set with `PUT /api/sheets/<id>/done`, absent otherwise. It leaves `updated` alone. The public list, the public view and a copy are built field by field, so none of them carries it.

**An add takes Done away, a restore does not.** The ticket names new answers. A restore (Undo of an erase) brings back an answer that was on the sheet before, so erasing and undoing on a Done sheet leaves it Done. For a recording or photo, Done goes just before the file is put in place, so a disk error in between can lose the Done, never leave a new answer under it.

**Done tapped while an older stroke is still queued goes back to In progress when the stroke arrives.** The server cannot tell when the stroke was written, only when it came, so it is a new answer like any other.

**The server names the state.** A row carries `state` (`fresh`, `progress`, `done`) and `answeredPages`; the page only draws them and adds up the folder counts, since it has every sheet and folder of the notebook already. An older open page ignores both fields, and a page whose server does not send them yet shows no circle and no state words.

**The list is read again when queued ink has arrived.** A stroke or typed answer written just before Back can reach the server after the list was read. The socket that sends what is still queued already knows when it is through, so the page then reads the list once more and changes the circle and text of the rows on screen. It does not draw the list anew: that dropped the keyboard focus and ended a drag begun meanwhile. A row's place follows on the next list load.

## Considered options

- A stored count or flag per sheet, changed by every op, upload and delete: a second truth that a crash, a restore from the trash or a damaged file can put out of step, and it needs a migration.

Tests: `tests/integration/test_sheet_states.py`, `tests/e2e/test_sheet_states.py`.
