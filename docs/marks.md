# Writing marks

Marks are Claude's corrections, shown in bright red over the ink. Write `data/spaces/<admin id>/sheets/<sheetId>/marks.json` (the admin's space, see data-layout.md) to a temp file in the same folder (name starting with `.tmp-`), then rename it over `marks.json` so the server never reads a half-written file:

```json
{ "pages": { "<pageId>": [
  { "kind": "stroke", "points": [[x, y], [x, y]], "width": 4 },
  { "kind": "label", "x": 300, "y": 500, "text": "der Tisch", "size": 32 }
] } }
```

Circles, underlines and strikes are all `stroke` marks. Each is drawn as one smooth red shape at its fixed width (the ink's smooth outline, agent ADR 0048), but a point is rounded off only where the line turns less than 60 degrees there and both its neighbours are within 40 page units; every other point stays a sharp corner. So a sparse polyline keeps its vertices: a 3-point tick, a bracket or a strike draws exactly through its points with crisp corners, and a circle needs many close points (about every 30 page units) to look round. The curve stays within 3 page units of the straight line between two points. Marks follow the debug panel's smooth ink switch like the ink. A label anchors at its baseline-left and holds at most 200 characters; Bengali draws in the served Noto Sans Bengali, everything else in the system sans-serif, so write Bengali in its own script. Invalid items are dropped one by one, pageIds not in the sheet are dropped, and a malformed file means no marks (the server logs it, it never crashes). Replace the whole file on each check; marks stay until the next check. An open sheet receives new marks within about a second over the WebSocket; no reopen is needed.
