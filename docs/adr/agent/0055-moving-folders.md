# Moving folders: a call of its own, one Move dialog for sheets and folders

Status: agent decision, awaiting review.

`PUT /api/folders/<id>/parent` moves a folder (spec #151, ticket #153). It requires the `parent` key, as the sheet's folder call requires `folder`, so an empty body never moves anything to the main list. A move to the effective parent (0053) returns before every check and writes nothing, so it leaves the order, and a stored parent that reads as top level, as they are.

The Move dialog for sheets and folders reads the same tree, each level in the order its list shows, so a folder is where the eye expects it.

The drag needs no descendant check of its own: a list shows one folder's direct contents, so no row in it is below the dragged one.
