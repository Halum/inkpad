# Device actions name their notebook; inbox imports land in the open one

Status: agent decision, awaiting review. Builds on 0065 (notebooks) and 0051 (unique folder names); spec #183, ticket #185.

A new top-level sheet or folder, from a device, a copy or the inbox, stores the notebook it lands in as `notebook`. Creates and copies take an optional `notebook`; without it, and for every inbox import, the open notebook is used (spec #183). With a parent the value is ignored, since a folder inside a folder is in its top folder's notebook.

**The page app sends the notebook it shows.** Creates, copies and main-list order saves carry the notebook the device last loaded, so a device keeps creating where it looks after another device switched (spec #183: "the notebook my device shows"). A device with no loaded list (a public sheet opened by link) sends none and gets the open one.

**An unknown notebook is a 404 and makes nothing,** checked before any folder or file is made, as the notebook endpoints of 0065 answer.

**A damaged `notebooks.json` stamps nothing.** The read rule then places every item in the one list (0065), and an item without a value reads as the default notebook once the file is repaired; nothing is refused for it.

**Top-level names are unique per notebook** (spec #183). A create, a rename and a folder copy's numbering compare against the top-level folders the read rule places in that notebook, a dangling value reading as the default. A folder drop matches its top folder only among the open notebook's top-level folders and stamps the one it makes. Moving a folder to the top level (`PUT /api/folders/<id>/parent`) still compares against every top-level folder; moves across notebooks are ticket #187.

**Replies carry the stored `notebook` as it is,** like every other `sheet.json` and `folders.json` field; the list an item appears in is where the read rule puts it.

Tests: `tests/integration/test_notebook_actions.py`, `tests/e2e/test_notebook_actions.py`.
