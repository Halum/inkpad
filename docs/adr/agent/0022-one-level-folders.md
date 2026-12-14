# Folders for sheets: one level, a list on disk, the folder id on the sheet

Status: agent decision, awaiting review.

A folder is `{ id, name, created }` (id 12 lowercase hex). The list of folders is one file, `data/folders.json` (`{ "folders": [...] }`, creation order), written as a temp file and renamed over it. A sheet is in at most one folder: its `sheet.json` holds `folder` with the folder id, or no key or null for none. Folders do not nest. Keeping the id on the sheet (and not a list of sheet ids in the folder) means a move writes one sheet and cannot leave two files disagreeing.

A sheet whose `folder` names a folder that no longer exists reads as having none, in the list and in the sheet reply, so a hand-edited or half-finished delete never hides a sheet. A damaged `folders.json` is a loud 500 on the folder endpoints (list, create, rename, delete, move), never silently empty, but it is only logged for sheet replies and the sheet list, which then read every sheet as having no folder: one damaged file must not fail a sheet write that already reached the disk.

Deleting a folder moves its record to `data/trash/<stamp>-<folderId>.folder.json` and clears `folder` on its sheets; no sheet is deleted. Moving a sheet does not change its `updated` time, because the list is sorted by that and a filing action is not an edit. New and imported sheets have no folder.

The list is not live: there is no socket message for folders. A device sees a change on its next list load; the page also loads the folders again on every list or folder screen, and a folder screen whose folder is gone returns to the main list.

The page has its own hash route for a folder, `#/folder/<id>`, so reload and Back work. The main list shows the folders and the sheets in no folder together in one order (amended by 0028: it was folders first, by name, then sheets). "Move" on a sheet opens a dialog with one choice per folder and "No folder".

Superseded in part by 0053: folders nest. Superseded in part by 0054: deleting a folder deletes what is in it (its sheets go to the trash, not back to the main list).

Amended by 0051: folder names are unique per space (casefold after trimming); a clashing create or rename answers 409, and a folder copy into a used name is numbered "Name (2)", "(3)".
