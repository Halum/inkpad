# Notebooks: one registry per space, a read rule like nested folders, a migration on open

Status: agent decision, awaiting review. Builds on 0028 (list order), 0033 (a store per space), 0039 (caps) and 0053 (nested folders); spec #183, ticket #184.

A space's top-level folders and sheets are grouped into notebooks, one open at a time (spec #183). The space keeps them in `notebooks.json`: `{ notebooks: [ { id, name, created } ], open }`, at most 50 per space, names 1 to 120 characters and unique by casefold (spec #183). The open notebook is the one last switched to from any device; only the notebook menu's switch writes it, so a list loaded with `?notebook=` changes nothing (spec #183).

A top-level sheet stores `notebook` in its `sheet.json`, a top-level folder in its `folders.json` record (spec #183). Every rule reads an item's notebook through one function beside `effective_parents`, as 0053 reads parents: an item inside a folder takes its top folder's notebook and its own value is ignored; a top-level item takes its value when it names a listed notebook, else the default notebook, the oldest in the registry; a value that does not count is kept, never rewritten (spec #183). A sheet whose `sheet.json` cannot be read is in the default notebook. A damaged registry is logged and never replaced; the notebook endpoints answer 500 and the two lists show every item as one list, so nothing hides (spec #183).

`order.json` keeps one main list per notebook: `{ notebooks: { <id>: [ids] }, folders }` (spec #183). `GET /api/sheets` still returns `order.main`, the answered notebook's list, so the page's sort code is unchanged (spec #183).

Migration runs when a space is opened (server start and the members watcher, 0033), only when `notebooks.json` is absent: a space with sheets or folders gets one notebook "Deutschkurs" holding everything, open, with the old main order moved into it; an empty space gets "Notebook" (spec #183). The migration writes only `notebooks.json` and then `order.json`: it stamps no `notebook` value on sheets or folders, since the read rule already places every unstamped item in the default notebook, the only one there is. A `main` list still in `order.json` (a migration cut off between its two writes) reads as the default notebook's until the next write. A damaged `folders.json` counts as having folders, so a space is never mistaken for empty.

The registry lives inside the space, so it counts toward a member's size cap (0039, spec #183).

The page app: the list bar's title is the notebook button, opening a dialog that lists the notebooks, switches and makes new ones (spec #183). A folder view shows its folder's own notebook as the first step of its path, in place of the main list's name, and switches nothing (spec #183). The sheet view shows no notebook: its bar stays as is, and opening a sheet never changes the open notebook (LEAD's ruling on ticket #184, 19 Dec 2026).
