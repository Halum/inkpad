# Moves across notebooks: the landing notebook is stamped at the top level

Status: agent decision, awaiting review. Builds on 0055 (moves), 0065 (notebooks) and 0066 (device actions); spec #183, ticket #187.

`PUT /api/sheets/<id>/folder` and `PUT /api/folders/<id>/parent` keep their required key and take an optional `notebook` (spec #183). The landing notebook is worked out by one rule for both: into a folder, that folder's notebook, a `notebook` that differs answering 400; at the top level, the named notebook, else the item's current one as the read rule places it (0065). An unknown notebook answers 404 and moves nothing.

**A move to a top level stamps the landing notebook,** also when `notebook` is absent. An item taken out of a folder may still store the value it had before it was filed, which would place it in another notebook; stamping the notebook it was in keeps it where the user looked. A move into a folder leaves the stored value alone, since the read rule ignores it there, so only the moved record is written (spec #183).

**The no-change short-cut needs both the parent and the notebook unchanged** (spec #183), so a top-level item moved to another notebook's top level is a move: it drops its saved place, as any move does (0028).

**A top-level name clash counts in the landing notebook only** (spec #183), through the same read rule as the lists, so a folder may move to the top of a notebook while another notebook's top level has its name.

**A damaged `notebooks.json` ignores `notebook`** and stamps nothing, as a create does (0066); the move works on the one list.

The Move dialog shows its Notebook select only when the space has more than one notebook, and loads another notebook's lists without changing the notebook the device shows (0066).

Tests: `tests/integration/test_notebook_moves.py`, `tests/e2e/test_notebook_moves.py`.
