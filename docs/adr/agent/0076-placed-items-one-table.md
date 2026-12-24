# Placed items: one table, a row per kind

Status: agent decision, awaiting review. Spec: GitHub issue #223. Builds on 0027, 0034, 0062, 0070 and 0072 (the kinds and what is public) and 0038 (safe reads).

Audio, recorders, cameras, hints and sounds shared a loader, but the owner's reply, the public view, the copy, page deletion and file serving each named every kind again, so a new kind had to be remembered in each place. Cameras arrived in #165, while moving a deleted page's photos to the trash came in #166. `inkpad/placed.py` now holds the kinds as one table, and the store asks a `PlacedItems` whole questions without naming a kind.

**No field of a row has a default.** A kind that does not say what it shows, whose its files are or what leaves with a page fails the type check and the import, not a user later. A test runs every kind through all five places and fails for one it has no row for.

**The writer's part is stated once per kind.** A row's `own` holds the recordings, transcripts or photos: how they join the owner's view and which files they are. The public view never joins it, a copy never takes it, and the server serves it to the owner only. The pages given to `PlacedItems` decide which items are listed; they do not decide which clips are served by name.

**It reads, the store writes.** The module takes no lock and moves nothing: it names the files that leave or are copied. The lock, the order of writes, the trash and the size cap stay in one place, the store. One `PlacedItems` is one reading, so the panels that marks are moved off and the lists in the same reply always agree.

**Hints and sounds are still planned apart** (0074). Planning an Ask AI run's changes only reads through the module (amended by 0077: it moved from the store to `inkpad/changes.py`).

**A module below both.** `inkpad/base.py` has the errors, the safe reads and the value checks, since `store` imports `placed` and both need them.

## Considered options

- A public class per kind that the store loops over: each of the five places would hold the loop, the merge and the rule about the writer's work again.
- Free functions without an object: a reply would read recorders.json and cameras.json twice, and the sheet maker may rename a new file in between.

Tests: `tests/integration/test_placed_items.py`.
