# Ink Pad

A pencil notebook served to Sajjad's iPad as a web page. He writes German practice by hand with the Apple Pencil; everything is saved on this machine. Claude reads the saved pages from the data folder, gives feedback in the terminal and, when asked, writes marks that appear on the iPad as a red layer. Domain words (sheet, page, ink, stroke, marks, inbox, source, trash, check) are defined in GLOSSARY.md.

## Commands

- `./run` starts the server. Settings: `INKPAD_PORT` (default 8000), `INKPAD_WS_PORT` (default 8001, the two-way WebSocket for marks and ink ops), `INKPAD_DATA` (default `./data`), `INKPAD_HOST` (default 0.0.0.0).
- Ask Claude settings: `INKPAD_AGENT_KEY` (the agent key; also read from a `KEY=value` line in a `.env` file in the server's working directory, the environment wins; `.env` is git-ignored; no key means Ask Claude is off), `INKPAD_AGENT_COMMAND` (replaces the default `claude -p` command, split like a shell, the prompt is appended as the last argument; tests point it at a fake script), `INKPAD_AGENT_TIMEOUT` (seconds before a run is killed, default 900).
- Dev setup on a fresh machine: `python3 -m venv .venv && .venv/bin/pip install websockets Pillow pytest pytest-cov mypy ruff playwright` with the versions pinned in `pyproject.toml` (`dependencies` and `[dependency-groups] dev`), then `.venv/bin/python -m playwright install webkit chromium` and `npm install`. Node is pinned in `.nvmrc` (CI reads it too); `./verify` switches to it through nvm when the shell's default Node is another major, and stops with an error when it cannot.
- `./verify` is the full check: ruff, ruff format, mypy --strict, `tsc --noEmit` (checkJs, strict), pytest with at least 80% coverage on the Python code, integration tests and Playwright e2e on WebKit and Chromium. It must pass before work is called done. The first line to read on failure is the last `==` heading it printed.
- If the iPad reaches the Mac by a name other than its hostname or `.local` name, the server answers 421 until that name is listed in `INKPAD_ALLOWED_HOSTS` (comma separated).
- Open on the iPad over HTTPS (iPad Safari upgrades plain `http://<host>.local:8000` to HTTPS, so that fails). Behind any proxy on 443 the page connects to same-origin `/ws`, so the proxy must send `/ws` to `INKPAD_WS_PORT` and everything else to `INKPAD_PORT`, and `INKPAD_ALLOWED_HOSTS` must list the public name. With Tailscale: `tailscale serve --bg 8000` and `tailscale serve --bg --set-path /ws http://127.0.0.1:8001/ws`, then `INKPAD_ALLOWED_HOSTS=<machine>.<tailnet>.ts.net ./run`. With a Cloudflare Tunnel: one ingress rule with `path: ^/ws` to port 8001 before the hostname rule to port 8000. The server machine must be awake.

## Stack

Python standard library (ThreadingHTTPServer) plus two runtime dependencies pinned in `pyproject.toml`: `websockets` (the live socket) and `Pillow` (the server draws page PNGs), and `pdftoppm` (poppler) for PDFs. The page app is plain HTML, CSS and JavaScript in `web/`, type-checked by tsc, with no build step and no runtime JS dependencies. Server code is `inkpad/store.py` (filesystem, all rules, ink ops, the render worker), `inkpad/render.py` (draws one page with Pillow), `inkpad/server.py` (thin HTTP adapter and static files) and `inkpad/agent.py` (Ask Claude: the agent key, device tokens, the per-sheet lock and the agent subprocess), `inkpad/live.py` (WebSocket server on its own port, same process: each connection's own thread reads its ops and checks the sheet's `marks.json` every 0.5 s of wall-clock time; a second thread per connection drains its outbound queue, so a slow device delays nobody). Tests: `tests/integration/` (HTTP, sockets and files on disk) and `tests/e2e/` (real browsers, two devices on one sheet).

## Data layout (what Claude reads and writes)

Every page is 1240 x 1754 units (A4 at 150 dpi). Ink and marks use these units, origin top left.

- `data/inbox/`: drop PDFs and images here (.pdf, .png, .jpg, .jpeg). Each becomes a sheet on the next list load. Write a dotfile first, then rename it into place; files modified less than 2 s ago and dotfiles are skipped. Failed imports move to `data/inbox/failed/`.
- `data/sheets/<sheetId>/sheet.json`: `{ id, name, created, updated, pages: [ { id, background } ] }`. Ids are 12 lowercase hex characters. Page order is the array order. `POST /api/sheets/<id>/pages` adds a blank page: with body `{ "after": "<pageId>" }` right after that page, otherwise at the end; an unknown `after` answers 404. Older files may still hold `pngStale` per page; it is read and ignored.
- `data/sheets/<sheetId>/<pageId>.ink.json`: `{ strokes: [ { id, color, width, points: [[x, y, pressure], ...] } ], erased: [ids], ops: [op ids], rev }`, colors black, blue, red, strokes in drawing order. `erased` holds erased stroke ids and `ops` applied op ids (the last 10,000 of each), so resent ops change nothing. `rev` rises with every op that changes the page. Ink saved before stroke ids existed gets ids the first time the server reads the page (agent ADR 0009).
- `data/sheets/<sheetId>/<pageId>.png`: the page as Sajjad left it, background plus ink, marks excluded, drawn by the server after every op and at start for any page whose PNG is missing or old. This is what Claude reads to check work. Freshness: the PNG's tEXt chunk `inkpad-rev` holds the rev it shows; it is current when it equals `rev` in ink.json (a page without ink.json has rev 0). Check with `.venv/bin/python -c "from PIL import Image; print(Image.open('<page>.png').info['inkpad-rev'])"`; if it lags, wait a second and read again.
- `data/sheets/<sheetId>/bg-<pageId>.png|jpg` and `source.<ext>`: backgrounds and the moved source file.
- `data/sheets/<sheetId>/instructions.md`: optional, written by whoever set the sheet up (what each page asks, the answer key, how to grade, what to mark); the agent is told to read it when it exists.
- `data/sheets/<sheetId>/requests/<timestamp>.json` and `<timestamp>.result.json`: one Ask Claude request (`{ kind, page?, note?, created }`) and how its run ended (`{ state: done|failed, exit, stderr, finished }`); a record only.
- `data/agent-tokens.json`: SHA-256 of each device token with its expiry; never the tokens themselves.
- `data/trash/`: deleted sheets and pages (page folders hold `page.json` with the page and its marks). Nothing is destroyed; restore by moving files back. An add or restore that reached the server after its page or sheet was deleted is appended to `late-ops.json` in that trash folder (a list of ops as below).

### The socket (ink is written only here)

`ws://<host>:<INKPAD_WS_PORT>/ws?sheet=<sheetId>`, or same-origin `/ws` behind tailscale serve. JSON text messages with a `type`; ids are 12 lowercase hex, points `[x, y, pressure]` with x in -1240..2480, y in -1754..3508, pressure 0..1, at most 5000 points per stroke; one message is at most 256 KiB (`max_size`, larger closes the socket with 1009), `max_queue` 4.

- Server to device, first: `{ type: "marks", sheet, marks }`; the socket is registered before it is sent, so a device reads ink over HTTP only after this message and applies ops that arrive meanwhile on top. Again whenever marks.json changes; `{ type: "gone" }` and a close when the sheet is deleted.
- Device to server: `{ type: "add", op, page, stroke: { id, color, width, points } }`, `{ type: "erase", op, page, id }`, `{ type: "restore", op, page, stroke }`. Replies: `{ type: "ack", op }` once ink.json is written (also for a resent op id, and for an add or restore kept in `late-ops.json`), or `{ type: "error", op?, error }` for a refused op (bad fields, page full, unknown page), which the device drops; `retry: true` marks a good op the server failed to save (damaged sheet.json, a write error), which the device keeps and sends again on the next socket open. An error never echoes the message.
- Server to the sheet's other devices: the op without its `op` field, in the order it was applied. A device whose outbound queue passes 64 messages is closed with 1013 and catches up on reconnect; when the queue is full, waiting `draw` messages are dropped first and only then is the device closed.
- Live drawing: `{ type: "draw", page, id, color, width, first, points }` from a device writing a stroke: `id` is the stroke id, `first` the index of `points[0]` in the stroke, `points` at most 32 new `[x, y, pressure]` points, sent once per animation frame. The server validates it like a stroke (an invalid draw gets `{ type: "error", error }` without an `op`), rebuilds it from those fields only, forwards it to the sheet's other devices and never saves or acks it. Each connection may send about 120 per second (a burst of 30); draws above that are dropped silently. A receiver shows a provisional stroke, replaced by the `add` with the same id and dropped after 4 s without one; the eraser and scratch-out ignore it, and it goes with its page when the page is deleted (agent ADR 0016).
- `{ type: "agent", state }` to every device on the sheet, state `idle`, `working` or `failed`, on each change and right after `marks` and `pages` on socket open; sent only when an agent key is set. While `working` every Ask Claude control on every device is disabled and the page shows a soft moving glow (static under `prefers-reduced-motion`); `failed` shows a notice and the controls work again (agent ADR 0017).
- `{ type: "count", count }` to every device on the sheet whenever a connection joins or leaves (`count` is open connections, so two tabs on one iPad count as two). The toolbar always shows it with a connection dot ("1 device", "2 devices"; at narrow widths just the number): a solid green dot while the socket is live, a hollow grey ring offline, where the last known count stays.
- `{ type: "pages", pages: [{ id, background }] }` when the page list in sheet.json changes (add or delete page over HTTP), found by the same 0.5 s watch that checks marks.json; devices add or remove page elements to match, and read a new page's ink when it comes into view. The server also sends `pages` right after `marks` on every socket open, so a device that was away or loading catches up on page changes.
- The page app reads the ink of the pages it shows again on every socket open and resends its unacked ops, which it keeps in memory and in localStorage, one key `inkpad:op:<sheetId>:<opId>` per op (agent ADR 0015), so they survive a reload. Any page load sends queued ops for every sheet, the list included, and converts old `inkpad:<sheetId>:<pageId>` arrays into add ops. The status is a fixed 30 px icon (check, dots, cloud with a slash, warning) so the toolbar never shifts; its `aria-label` and `title` read Saved (live, nothing waiting), N waiting, Offline or Offline (N waiting) (socket down), or Not saved on this device. A pen down while a stroke is still active (its pointerup never arrived) commits that stroke first; `lostpointercapture` also ends the active stroke.

### Ask Claude (HTTP)

`/api/config` answers `{ wsPort, agent }`; `agent` is false without a key and the page then builds no Ask Claude control. Both endpoints answer 503 without a key.

- `POST /api/agent/unlock` with `{ "key" }`: the right key answers `{ "token" }` (64 hex characters, valid 3 days, kept on the server only as a hash); a wrong one answers 401 after a delay that doubles with each wrong key in a row (agent ADR 0018).
- `POST /api/sheets/<id>/ask` with `{ "kind": "check", "page"?: "<pageId>", "note"?: "<at most 1000 characters>" }` and the header `X-Inkpad-Agent-Token`. Missing, unknown or expired token: 401 (the page then asks for the key again); a valid token's expiry moves to 3 days from now. Bad body: 400; unknown sheet or page: 404; a run already in progress on the sheet: 409; otherwise 202 `{ state: "working" }` and the request is recorded under `requests/`. The handler starts the agent command as a background subprocess in the sheet folder (default `claude -p` with `--permission-mode dontAsk`); a different sheet may run at the same time. A run cut off by a server restart is lost. A non-zero exit, a timeout or a command that cannot start is logged (exit code and stderr), recorded in the result file and broadcast as `failed` (agent ADRs 0017 and 0019).
- What the agent may write: the sheet's `marks.json`, through `.tmp-marks.json` and a rename, and nothing else. It never writes ink or page PNGs, and its environment has no `INKPAD_AGENT_KEY`.
- Page app: an Ask Claude button in each page footer (that page) and one in the toolbar (the whole sheet). The first press without a stored token opens a key dialog; the token is kept in localStorage as `inkpad:agent-token`.

### Writing marks

Marks are Claude's corrections, shown in bright red over the ink. Write `data/sheets/<sheetId>/marks.json` to a temp file in the same folder (name starting with `.tmp-`), then rename it over `marks.json` so the server never reads a half-written file:

```json
{ "pages": { "<pageId>": [
  { "kind": "stroke", "points": [[x, y], [x, y]], "width": 4 },
  { "kind": "label", "x": 300, "y": 500, "text": "der Tisch", "size": 32 }
] } }
```

Circles, underlines and strikes are all `stroke` marks. A label anchors at its baseline-left and holds at most 200 characters. Invalid items are dropped one by one, pageIds not in the sheet are dropped, and a malformed file means no marks (the server logs it, it never crashes). Replace the whole file on each check; marks stay until the next check. An open sheet receives new marks within about a second over the WebSocket; no reopen is needed.

## Hard rules

- Page PNGs never contain marks, and eraser and undo never touch marks.
- Only the Pencil (and the mouse, for tests) draws; fingers scroll.
- Deleting goes to the trash folder, never to the void. Do not remove files from `data/` by hand without asking.
- Ink is written only over the socket, as add, erase and restore ops. `PUT .../ink` and `PUT .../png` answer 405, never 404 (a v1 tab treats 404 as "page deleted"). Claude never writes ink.json or page PNGs.
- No auth and no CORS: the network is the lock, except the agent endpoints, which need the agent key or a device token. The WebSocket handshake is refused (403) unless its Host passes the same allow-list as HTTP and its Origin is the page's own origin: `http://<host>:<INKPAD_PORT>` with host a listed name or the same host as the Host header, or `https://<listed name>` on 443; above 32 open sockets it answers 503. Every mutating request must send `Content-Type: application/json` (DELETE included) or gets 415.
- Render user and Claude text with `textContent` or `fillText`, never `innerHTML`.
- Marks are #ff1744, the red pen is #c00000, so they stay distinguishable.
- Keep the page free of a build step and runtime JS dependencies.
