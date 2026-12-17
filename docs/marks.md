# Writing marks

Marks are Claude's corrections, shown in bright red over the ink. Write `data/spaces/<admin id>/sheets/<sheetId>/marks.json` (the admin's space, see data-layout.md) to a temp file in the same folder (name starting with `.tmp-`), then rename it over `marks.json` so the server never reads a half-written file:

```json
{ "pages": { "<pageId>": [
  { "kind": "stroke", "points": [[x, y], [x, y]], "width": 4 },
  { "kind": "label", "x": 300, "y": 500, "text": "der Tisch", "size": 32 }
] } }
```

Circles, underlines and strikes are all `stroke` marks. A label anchors at its baseline-left and holds at most 200 characters; Bengali draws in the served Noto Sans Bengali, everything else in the system sans-serif, so write Bengali in its own script. Invalid items are dropped one by one, pageIds not in the sheet are dropped, and a malformed file means no marks (the server logs it, it never crashes). Replace the whole file on each check; marks stay until the next check. An open sheet receives new marks within about a second over the WebSocket; no reopen is needed. Recorder and camera panels are opaque: the sheet reply moves the marks under one panel together to just below it (above it when the page ends first), while `marks.json` keeps what was written (agent ADR 0063). Still put marks beside the panel, since the moved marks can land on printed content.
