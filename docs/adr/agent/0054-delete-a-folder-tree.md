# Deleting a folder deletes what is in it

Status: agent decision, awaiting review.

Supersedes 0022's "deleting a folder sends its sheets back to the main list" (spec #151, ticket #154). It holds for every folder, with or without subfolders.

`DELETE /api/folders/<id>` moves every sheet filed in the folder or below it to `trash/<stamp>-<sheetId>/`, as a sheet delete does, all with one stamp, so late ops and the restore by hand work unchanged. The folder records go to `trash/<stamp>-<folderId>.tree.json` (`{ folders, sheets }`, the deleted folder first, records as stored). The order is: sheets (deepest folder first), the tree file, `folders.json`, so a delete stopped part way leaves the folders and repeating it finishes. The repeated delete's tree file lists only the sheets it moved itself; each sheet in the trash still names its folder. A sheet whose `sheet.json` cannot be read stays where it is: nothing says which folder it is in.

`GET /api/folders/<id>` answers the record with `folders` and `sheets`, the counts below it, for the confirmation "Delete A1? Its 3 folders and 14 sheets go to the trash." (zero parts left out; "It goes to the trash." for an empty folder).

The page keeps each listed folder's parent in memory, so a device showing a gone folder goes to the nearest one left. It learns this at its next list load, and a folder view also asks again when the device comes back to it. After a reload that memory is empty and a gone folder leads to the main list.
