# Folders nest: the parent id on the folder, one effective-parent rule

Status: agent decision, awaiting review.

Supersedes 0022's "folders do not nest" (spec #151, ticket #152) and rescopes 0051: folder names are unique within their parent.

A folder record in `folders.json` may hold `parent`, the id of the folder that holds it. The file keeps its shape, so records without `parent` are top level and the upgrade needs no migration. Keeping the parent on the child means a folder move writes one record.

Every rule reads the parent through `effective_parents` in `inkpad/store.py`: the stored value counts only when it names a listed folder, the folder is on no loop and sits at level 10 or less; otherwise the folder reads as top level, so one damaged record never hides folders or makes the file damaged. A write that does not change a record's parent leaves the stored value. Replies carry the effective parent. The limit of 10 levels is a server safety limit, not a product rule. A folder too deep reads as top level and the folders below it keep their parents, as below a loop.

The order file keeps one list per container: `main` holds top-level folders and sheets in no folder, a folder's list its direct subfolders and sheets.
