# Unique folder names

Status: agent decision, awaiting review. Builds on 0022 (folders) and 0034 (public folders and Copy). Spec #140, ticket #141; amended by 0057 (names also compare after NFC normalisation).

Folders could share a name, which makes "the folder called X" ambiguous, for Sajjad in the list and for agents that name a folder (spec #140, the folder drops of ticket #142).

**Names are unique per space.** Two folder names are the same when their Unicode casefold matches after trimming surrounding spaces. Names stay stored trimmed as before. `POST /api/folders` and `PATCH /api/folders/<id>` with a name another folder of the space already has answer 409 `{ error: 'A folder named "<name>" already exists.' }` and change nothing. A rename clashes only with other folders, so renaming a folder to its own name in another case works.

**Old duplicates stay.** Nothing is renamed at start or later, so a member's folders are never renamed behind their back (spec #140, story 16). Renaming one of an old duplicate pair to the other's name, in any case, answers 409; rename it to something else first.

**Copy numbers the new folder.** Copying a public folder into a space that already has its name makes the folder "Name (2)", or the first free number upward, compared the same way; old duplicates and earlier numbered copies count as taken. Copying stays one tap and the member's own folder is never mixed with the copy (spec #140, story 15). Finding the free name and writing the folder are one store step under the space's lock, so two copies at once get different numbers. When "<name> (n)" would pass 120 characters the name is cut (and trimmed) so the suffix fits.

**The page app shows the server's reason.** The `api` helper passes the `error` text of a 409 through to the error, as it already did for 413 and 429, so a clashing New folder or Rename shows "A folder named … already exists" in the usual alert and the list is unchanged. Other 409s (Ask Claude already busy, which the page handles itself, and deleting a sheet's last page) now show their server text instead of "… failed: 409".

Amended by 0053: names are unique within a parent, not per space.
