# New version notice: the page compares the hashes index.html links

Status: agent decision, awaiting review. Spec: GitHub issue #221. Builds on the content hashes in `index.html` (docs/deploy.md) and 0023 (no service worker).

A device that keeps the app open runs the old code until it is reloaded. The page now says "New version" when the server has a newer `app.js` or `app.css`.

**What is compared.** The server already links both files as `?v=<hash of the content>` each time it serves `index.html`. The page reads its own two links from its document and, at a check, those in a fresh `/` (`cache: "no-store"`), parsed without running it. No new endpoint, header or socket message, and because the server hashes the files on every request, a change in `web/` counts without a restart.

**Both links together, equal or not.** Reload loads the `index.html` that names what the server has then, so the page runs exactly what it is compared with next. After a half-finished sync (`app.js` new, `app.css` still old) Reload clears the notice, and it comes back once when the other file arrives. A file replaced between `index.html` and its own request leaves new code under an old hash: one needless notice, gone after Reload.

**No answer, no change.** Only a reply that links both files with a hash counts. The login page links `app.css` alone, so an ended session never looks like a release. An older page has no check, and a server without the hashes gets no notice from a newer page.

**Reload loads new code** because `index.html` is sent with `no-cache` and a new hash is a new address, which no browser or proxy cache holds yet.

**In the bar, not over the page.** On an iPad in portrait the page fills the width, so a floating note like the other two would cover paper. The title gives the notice its room, so on a tablet no other control moves. A phone's bar has no room to give: there controls may shift, a folder's bar may take one more row, and a sheet's page still stays where it is.

**Reload asks the server first.** An installed web app has no way back from the browser's error page, so without a good answer nothing is touched, the leave warnings included, and a short note says so (LEAD's ruling on the review of #221).

**Reload asks the leave question itself**, because the iPad shell shows no `beforeunload` question. What was unsent is then forgotten, so browsers that do show one do not ask twice. It also asks when ink could not be stored on the device and lives in memory only: the button invites a reload that would lose it.

**A photo still uploading asks too**, on every reload and on leaving the sheet, not only at this button (LEAD's ruling on #221). The issue took that warning for granted, but only unsent recordings had one, and a button that invites a reload makes the loss likelier.

## Considered options

- An `ETag` on the two files, asked for with HEAD: the page would still have to learn which one it runs, and the hash in its own link already says so.
- A version in the first socket message: a protocol change, and the list view has no socket.

Tests: `tests/e2e/test_new_version.py`.
