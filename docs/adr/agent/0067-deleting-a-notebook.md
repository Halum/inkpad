# Deleting a notebook: trash file, then folders, then the registry

Status: agent decision, awaiting review. Builds on 0054 (a folder delete) and 0065 (the registry); spec #183, ticket #186.

`DELETE /api/notebooks/<id>` is refused (409) while any sheet sits in the notebook at any folder depth, with the count in the error, and for the last notebook (spec #183). Sheets are counted through the same read rule as the lists (0065), so a top-level sheet with a dangling `notebook` counts for the default notebook. A sheet whose `sheet.json` cannot be read is not counted: it is in the default notebook and stays where it is.

An empty notebook is written to `trash/<stamp>-<notebookId>.notebook.json` as `{ notebook, order, guide, folders }` before anything else changes (ticket #186). Then its folders leave `folders.json`, and only then the notebook leaves `notebooks.json`. With the registry written last, a delete cut off at any step still lists the notebook, so repeating it finishes, as a folder delete does (0054). `order.json` is not written: its list for the gone notebook and the gone folders' lists are dropped on its next write, as any stale id is (0028). `guide` is null until notebooks have guides (ticket #188).

Count, trash write and registry write all run under the space's store lock (ticket #186). Deleting the open notebook opens the default one, the oldest left (spec #183).

The page app offers Delete only when the space has another notebook; the server refuses the last one anyway.
