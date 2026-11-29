# 0011: Add page lives under each page and inserts after it

Status: accepted

- The sheet toolbar has no "+ Page". Each page's caption has "Add page" and "Delete page" side by side, so a blank page can go anywhere, not only at the end.
- `POST /api/sheets/<id>/pages` takes an optional body `{ "after": "<pageId>" }`. Without a body or without `after` it appends, as before, so older tabs keep working. An `after` that is not a page of the sheet (wrong format, unknown id, not a string) answers 404, the same as other unknown pages.
- The page app puts the new page element into the matching slot, renumbers and does not scroll, so the page being worked on stays where it is. Other devices see the page when they reopen the sheet; a live page list is a later ticket.
