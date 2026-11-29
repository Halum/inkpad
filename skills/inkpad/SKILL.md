---
name: inkpad
description: Operate an Ink Pad server, the handwriting notebook for the iPad. Use to read or check what someone wrote on a sheet, put a worksheet, PDF or image onto the iPad as a new sheet, write red marks (corrections) on a page, rename, add or delete sheets and pages, or restore from the trash.
---

# Ink Pad (operating it as an agent)

Ink Pad is a notebook web app: the writer uses a pen on the iPad, the server saves every stroke and draws each page as a PNG, and an agent reads those PNGs and answers with **marks**, a red layer the open devices show within about a second. Words (sheet, page, ink, stroke, marks, inbox, trash) are defined in [GLOSSARY.md](../../GLOSSARY.md); the full data layout and socket protocol are in [AGENTS.md](../../AGENTS.md).

Fill in two values for your install before using the steps below:

- `$INK`: the Ink Pad folder on the server machine (its `data/` holds everything). Double-quote it in commands.
- `$API`: the base URL the app is served at, for example `https://ink.example.com` or `http://localhost:8000`. Mutating requests need `-H 'Content-Type: application/json'` (else 415), and the host must be one the server answers to (`INKPAD_ALLOWED_HOSTS`, else 421).

If the data folder is synced to another machine, act on the server machine: that is where the files are current, and the server is their only writer.

## Find a sheet

`curl -s $API/api/sheets` lists sheets, newest change first: `{ sheets: [ { id, name, created, updated, pageCount } ] }`. `curl -s $API/api/sheets/<id>` gives its pages in order (`pages[].id`) and its current marks. Match the sheet the user names by `name` and `updated`; ask when two fit.

## Read a page (check work)

1. Page N is `pages[N-1].id`.
2. Freshness: the server redraws `$INK/data/sheets/<sheetId>/<pageId>.png` after every stroke and stamps it with the ink's `rev`. Compare on the server machine:

   ```bash
   cd "$INK" && .venv/bin/python - <sheetId> <pageId> <<'EOF'
   import json, sys
   from PIL import Image
   d = f"data/sheets/{sys.argv[1]}/{sys.argv[2]}"
   try: ink = json.load(open(d + ".ink.json"))["rev"]
   except FileNotFoundError: ink = 0
   try: png = Image.open(d + ".png").info.get("inkpad-rev")
   except FileNotFoundError: png = None
   print("FRESH" if png == str(ink) else "STALE", png, ink)
   EOF
   ```

   Stale: wait a second and check again. A page that never had ink has no PNG until something asks for its ink: `curl -s $API/api/sheets/<id>/pages/<pageId>/ink` queues the drawing.
3. Read the PNG. It is the background plus the handwriting, never marks. Pixels equal page units: 1240 x 1754 (A4 at 150 dpi), origin top left, so a position you see in the PNG is the position you write a mark at.

Strokes as data: `GET $API/api/sheets/<id>/pages/<pageId>/ink` returns `{ strokes: [ { id, color, width, points: [[x, y, pressure]] } ], erased, rev }`.

## Write marks (corrections)

Marks are per sheet: one `$INK/data/sheets/<sheetId>/marks.json` for all its pages. Each write replaces the whole file, so carry over marks you want to keep (the current ones come back from `GET $API/api/sheets/<id>` as `marks`).

```json
{ "pages": { "<pageId>": [
  { "kind": "stroke", "points": [[x, y], [x, y]], "width": 4 },
  { "kind": "label", "x": 300, "y": 500, "text": "der Tisch", "size": 32 }
] } }
```

- A circle, underline, tick or strike is a `stroke` (2 or more points, width 1..20). A label anchors at its baseline-left, at most 200 characters, size above 0.
- Write atomically: put the file in the sheet folder under a name starting with `.tmp-`, then rename it over `marks.json`.
- Done when `curl -s $API/api/sheets/<id>` returns your marks under `marks`. Invalid items are dropped one by one, so compare counts.
- The app draws marks in bright red (#ff1744); the writer's own red pen is darker (#c00000), so both stay readable.

## Put something on the iPad (new sheet)

- Blank sheet: `curl -s -X POST -H 'Content-Type: application/json' -d '{"name":"<name>"}' $API/api/sheets`.
- From a PDF or image (.pdf, .png, .jpg, .jpeg): copy it into `$INK/data/inbox/` under a name starting with a dot, then rename it to `<Sheet name>.pdf`; the file name becomes the sheet name. Import runs on the next sheet list load and skips files younger than 2 s: wait 3 s, then `curl -s $API/api/sheets` and find the new sheet. A failed import moves to `data/inbox/failed/` and the server log says why. A PDF becomes one page per PDF page (at most 200); A4 portrait fits best.
- Making a worksheet: render it as an A4 portrait PDF with room to write, then import it as above.

## Change sheets and pages

| Action | Request |
|---|---|
| Rename | `PATCH /api/sheets/<id>` body `{"name": "..."}` |
| Add a blank page | `POST /api/sheets/<id>/pages` body `{"after": "<pageId>"}`, or `{}` for the end |
| Delete a page | `DELETE /api/sheets/<id>/pages/<pageId>` (a sheet keeps at least one page) |
| Delete a sheet | `DELETE /api/sheets/<id>` |

Ask the user before any delete. Deleting moves to `data/trash/<stamp>-<sheetId>[-<pageId>]/`; restore a sheet by moving its folder back into `data/sheets/`, and a page by moving its files back and putting its entry (`page.json` holds it and its old index) back into `sheet.json`. Strokes that reached a deleted page later are in `late-ops.json` in its trash folder.

Ink belongs to the writer and changes only through the app: leave `*.ink.json` and page PNGs as the server writes them.
