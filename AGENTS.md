# Ink Pad

A pencil notebook served to Sajjad's iPad as a web page. He writes German practice by hand with the Apple Pencil; everything is saved on this machine. Claude reads the saved pages from the data folder, gives feedback in the terminal and, when asked, writes marks that appear on the iPad as a red layer. Domain words (sheet, page, ink, stroke, marks, inbox, source, trash, check) are defined in GLOSSARY.md.

## Commands

- `./run` starts the server. Settings: `INKPAD_PORT` (default 8000), `INKPAD_WS_PORT` (default 8001, the two-way WebSocket for marks and ink ops), `INKPAD_DATA` (default `./data`), `INKPAD_HOST` (default 0.0.0.0).
- Dev setup on a fresh machine: `python3 -m venv .venv && .venv/bin/pip install websockets Pillow pytest pytest-cov mypy ruff playwright` with the versions pinned in `pyproject.toml` (`dependencies` and `[dependency-groups] dev`), then `.venv/bin/python -m playwright install webkit chromium` and `npm install`. Node is pinned in `.nvmrc` (CI reads it too); `./verify` switches to it through nvm when the shell's default Node is another major, and stops with an error when it cannot.
- `./verify` is the full check: ruff, ruff format, mypy --strict, `tsc --noEmit` (checkJs, strict), pytest with at least 80% coverage on the Python code, integration tests and Playwright e2e on WebKit and Chromium. It must pass before work is called done. It also installs the pre-commit guard (`git config core.hooksPath .githooks`): `.githooks/guard.sh` refuses build folders, `.mobileprovision`/`.p12`/`.cer` files, new `.xcconfig` files and `Local.xcconfig` (tracked ones such as `ios/Config/Shared.xcconfig` may change), more than 200 staged files, files over 1 MB and terms from the git-ignored `.personal-terms`, and `.githooks/pre-commit` adds gitleaks on the staged changes (`brew install gitleaks`); CI runs gitleaks over the full history and `guard.sh range` on the pushed range. Stage files by name, never `git add -A`; bypass only for a reviewed exception with `--no-verify`. The first line to read on failure is the last `==` heading it printed.

## Stack

Python standard library (ThreadingHTTPServer) plus two runtime dependencies pinned in `pyproject.toml`: `websockets` (the live socket) and `Pillow` (the server draws page PNGs), and `pdftoppm` (poppler) for PDFs. The page app is plain HTML, CSS and JavaScript in `web/`, type-checked by tsc, with no build step and no runtime JS dependencies. Server code is `inkpad/store.py` (filesystem, all rules, ink ops, the render worker), `inkpad/render.py` (draws one page, and a text-layout background, with Pillow; the font is `inkpad/fonts/DejaVuSans.ttf`, which has ä ö ü ß, and `server.py` serves that one file at `GET /fonts/DejaVuSans.ttf` as `font/ttf` for the page's canvas; characters it lacks, such as emoji, draw as boxes in the PNG), `inkpad/server.py` (thin HTTP adapter and static files) and `inkpad/agent.py` (Ask Claude: the agent key, device tokens, the per-sheet lock and the agent subprocess), `inkpad/live.py` (WebSocket server on its own port, same process: each connection's own thread reads its ops and checks the sheet's `marks.json` every 0.5 s of wall-clock time; a second thread per connection drains its outbound queue, so a slow device delays nobody). Tests: `tests/integration/` (HTTP, sockets and files on disk) and `tests/e2e/` (real browsers, two devices on one sheet).

## Reference docs

Each topic below lives in its own file under `docs/`; open the one that matches the task before changing or relying on that behaviour.

- [docs/marks.md](docs/marks.md): read before writing `marks.json` (checking a page, correcting work, circles, labels).
- [docs/data-layout.md](docs/data-layout.md): read before reading or writing anything in `data/` (sheet.json, ink.json, page PNGs and their freshness, inbox imports and in-place update folders, folders.json, order.json, audio.json, position.json, requests, debug logs, trash).
- [docs/socket.md](docs/socket.md): read before touching `inkpad/live.py`, the WebSocket messages (add, erase, restore, draw, marks, pages, agent, count) or the page app's op queue and save status.
- [docs/folders.md](docs/folders.md): read before touching folder or list-order endpoints or the list view's drag and Move dialog.
- [docs/ask-claude.md](docs/ask-claude.md): read before touching `inkpad/agent.py`, the agent settings (`INKPAD_AGENT_*`), the unlock or ask endpoints, `changes.json` (make and update), agent sessions or the reply panel.
- [docs/page-app.md](docs/page-app.md): read before touching the audio player, the Text tool (typed answers) or the debug log, palm guard and script scroll switches.
- [docs/deploy.md](docs/deploy.md): read when installing the web app, opening it on the iPad over HTTPS, setting up Tailscale or a Cloudflare Tunnel, or seeing a 421.
- [docs/ios-shell.md](docs/ios-shell.md): read before working in `ios/` (the WKWebView shell, its native Pencil bridge, simulator builds and tests).

## Hard rules

- Page PNGs never contain marks, and eraser and undo never touch marks.
- Only the Pencil (and the mouse, for tests) draws; fingers scroll. The one exception is the Text tool: in Text mode a finger tap (pointerup within 10 px and 300 ms of its pointerdown, no pointercancel) places or edits typed text, and a drag still scrolls (agent ADR 0005, amended). Palm guard (issue 54): a finger touchstart anywhere while the Pencil is down or within 600 ms after it lifts gets preventDefault (non-passive document listener, not on controls such as buttons, fields, dialogs and the toolbar) so it starts no native scroll, and logs `palm guard`, unless debug is on and the debug panel's palm guard switch is off on that device (issues 65 and 71); a pen down for 5 s without a move counts as lifted; any other finger scrolls as usual, natively, or from script when debug is on and the debug panel's script scroll switch is on (issues 67 and 71: no native pan or pinch on the pages, one finger only).
- Deleting goes to the trash folder, never to the void (the one exception: the server prunes `data/debug` to the newest 50 debug logs and `data/debug/flags` to the newest 200, agent ADR 0026). Do not remove files from `data/` by hand without asking.
- Ink is written only over the socket, as add, erase and restore ops. `PUT .../ink` and `PUT .../png` answer 405, never 404 (a v1 tab treats 404 as "page deleted"). Claude never writes ink.json or page PNGs.
- No auth and no CORS: the network is the lock, except the agent endpoints, which need the agent key or a device token. The WebSocket handshake is refused (403) unless its Host passes the same allow-list as HTTP and its Origin is the page's own origin: `http://<host>:<INKPAD_PORT>` with host a listed name or the same host as the Host header, or `https://<listed name>` on 443; above 32 open sockets it answers 503. Every mutating request must send `Content-Type: application/json` (DELETE included) or gets 415.
- Render user and Claude text with `textContent` or `fillText`, never `innerHTML`.
- Marks are #ff1744, the red pen is #c00000, so they stay distinguishable.
- Keep the page free of a build step and runtime JS dependencies.
- Docs travel with the change: a branch that alters behaviour, a command, a file format or a protocol also updates, in the same branch, the `docs/` file that describes it, README.md when a user would notice it (features, setup, how to use), GLOSSARY.md for a new term and skills/inkpad/SKILL.md when an operating agent needs it; the branch is done when they all match the code.
- Pushing to `main` (a release of a green `develop` commit, or a hotfix) needs no separate yes from Sajjad in this repo (Sajjad, 2026-12-03); the release flow itself stays as it is.
