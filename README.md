# Ink Pad

A pencil notebook for the iPad that runs as a web page from a small server you host. You write by hand with the Apple Pencil (or an Android stylus); every stroke is saved on the server, page by page, as JSON and as a PNG. An AI assistant such as Claude (or a teacher, or a script) reads those PNGs, checks the handwriting, and writes corrections back as a red layer that appears on the iPad within a second.

It was built for practising a language by hand: drop a worksheet PDF into the inbox, write the answers on the iPad, ask Claude to check them.

## Features

- Sheets of A4 pages, blank or made from a PDF or image dropped into the inbox (`data/spaces/<admin id>/inbox/`)
- Friends as members: each gets their own key and their own space (sheets, folders, trash, inbox, live sync, Ask Claude), which nobody else sees, the admin included; the list shows who is logged in
- Members page for the admin (tap your own name in the list): who uses it (last visit, how many devices each member is logged in on and their types, such as iPad or Android, last Ask Claude, runs today, in the last 7 days and in all, and how full each space is), add a member (the key shows once), rename a member (yourself too; keys and logins stay), replace a lost key and remove a member. Of a device only its type is kept, with its login: no IP, browser or model
- Ask Claude is rationed: 50 runs per Berlin day for each member except the admin, and at most 10 runs at once on the server; past either the page says why and when to try again
- Locked behind a member key: a stranger who reaches the server sees only a login page; each device types the key once and stays logged in for 90 days after its last use, and Log out (in the list's bar) clears the device
- Pencil draws, fingers scroll; pressure-sensitive black, blue and red pens in three sizes
- Eraser, scratch-out (zigzag over a word to erase it), Undo and Redo; Add page and Delete page under each page, each asking first, and a lock button in the toolbar that keeps a resting palm from pressing the buttons under the pages (they turn grey, ignore touch and still work with the Pencil); deleted things go to a trash folder
- Typed answers: a Text tool for typing a short answer onto the page with the on-screen keyboard, saved like ink; German and Bengali both draw
- Public sheets: the admin switches a sheet or folder Public in the list (the switch fills, the row takes a light tint and a short note confirms it); every member sees it in a Public section, opens it read-only (its pages, backgrounds, audio, hints and sounds, with its recorders and cameras shown as disabled controls, never the admin's ink, marks, recordings or photos) and taps Copy to get their own clean copy to write on; a public folder shares everything below it, a subfolder can be public on its own, and copying a folder copies its whole tree
- Notebooks: the list's title is the open notebook's name; tap it to switch notebooks, start a new one (Maths, Music), rename or delete the open one (only once it holds no sheets), or write its Ask AI guide (how Ask AI should treat that topic; every Check, Make and Update on its sheets reads it), and the list shows only that notebook's folders and sheets, in its own order. Every device of a space shows the same open notebook after its next list load; a new sheet, folder or copy lands in the notebook the device shows, and files dropped into the inbox land in the open one; what you had before the update is in a notebook called Deutschkurs
- Folders inside folders, up to 10 levels, with a tappable path at the top and Back one level up; names are unique within their parent (a name already in use there, in any case, is refused; copying a public folder whose name you have makes "Name (2)"): drag a sheet or folder by its handle into a folder or to a new place in the list, or use its Move button, which shows the folder tree and, when you have more than one notebook, a notebook choice to move it (with everything inside a folder) into another notebook; deleting a folder deletes everything inside it, after a question that names how much that is
- The list shows how far you are: a circle on each sheet is empty when nothing is on it yet, half full once you wrote, typed, recorded or photographed an answer ("Worked on 3 of 5 pages"), and filled with a check when you tap it to say Done; a new answer takes Done away again, and a folder counts the sheets in it and below ("2 done, 3 in progress, 4 fresh"). Each member sees only their own
- Each sheet remembers where you were and opens there again, on any device
- Several devices on one sheet: strokes, erases and marks reach the others live over a WebSocket
- The server draws each page PNG itself, so what the checker reads always matches the saved ink
- Ask Claude: a button per page and one per sheet starts a check on the server (any logged-in device may ask), and the marks appear on every device while a soft glow shows Claude is working. Ask it to make a sheet's pages from a note, or to update them, and its answer shows in a panel at the bottom of the page. A check also grades spoken answers from their machine transcripts (grammar, vocabulary, the task; never pronunciation) and reads the photos on cameras; making or updating pages can use those photos too, for example a new page that shows a photo so the marks land right on the handwriting, or part of another page (such a photo page stays private on a public sheet)
- Audio for listening practice: a small player placed anywhere on a page, with play, pause, skip 5 seconds, stop and a slower playback speed (down to 0.5×)
- Hints: hidden text on a word or a sentence (a meaning, a tip), shown as a dotted line under it; a finger tap or a mouse click opens it in a small label above, a tap or click anywhere closes it, and the Pencil writes over it as if it were not there. Ask Claude adds them where they help when it makes or updates pages (say "no hints" in the note or the guide to have none), and they appear on open devices at once
- Sounds: a small speaker at the corner of a word or a sentence; a tap plays its recording, a tap while it plays stops it, and playing the same one again within 3 seconds is slow. The Pencil writes over it and never starts it. The recording is your own, or the server makes it with an online voice when you switch that on (off by default: with `INKPAD_SPEECH=edge` the words of every sound, on every member's sheets, are sent to Microsoft; no name, sheet id or ink is). With it on, Ask Claude adds sounds where hearing helps when it makes or updates pages (say "no sounds" in the note or the guide to have none)
- Speaking practice: recorders placed next to questions; record (pause, resume, stop, up to 10 minutes), pick EN or DE, listen back, then submit; the server transcribes it on its own machine and the transcript appears under the recorder on every open device, for Ask Claude to grade (recording needs HTTPS)
- Cameras: placed next to questions, each for a photo of anything the sheet asks for (paper answers, a map, an object); Add photo takes a picture with the iPad or phone camera, or picks one from the library or a laptop's files, and up to 5 photos per camera show as thumbnails on every open device. Tap one to see it full size or delete it (it goes to the trash). Photos are stored upright, at most 2400 px, without location or other hidden data
- Update a sheet in place: drop a folder into the inbox to add, replace or delete pages without losing the sheet's place, folder or position
- New sheets straight into a folder: drop a folder named after it into the inbox and each PDF or image in it becomes a sheet there (the folder is made when it does not exist yet), subfolders included, so `inbox/A1/Übungen/` fills A1 > Übungen; a `<file name>.instructions.md` beside any dropped file becomes that sheet's grading instructions for Ask Claude
- After an update of the server's page files, a device that has the app open shows a small "New version" in the bar with a Reload button; it never reloads by itself, and ink still waiting is sent after the reload
- Installs as a web app: Share, Add to Home Screen on the iPad, or Install in Chrome or Edge
- A debug log for Pencil trouble, for the admin only: it records pen and touch input on the page, and a Flag button saves the last 30 seconds to the server. While debug is on, two switches turn the palm guard off and let one finger scroll from script, for testing
- Experimental: a native iPad app shell (in `ios/`) that wraps the same page and keeps strokes alive under a resting palm, with no pinch or double-tap zoom, and recorders and cameras work in it (iOS asks for the microphone and the camera once); still a spike and may change
- Corrections ("marks") are a separate red layer: strokes and text labels, shown or hidden with one button, never touched by the eraser or Undo

## How it fits together

![Devices reach the Ink Pad server through an HTTPS proxy: / goes to the HTTP port, /ws to the WebSocket port; the server saves ink and draws page PNGs into data/, which a checker such as Claude reads and answers with marks](docs/architecture.svg)

The diagram's source is [docs/architecture.excalidraw](docs/architecture.excalidraw); open it on excalidraw.com to edit.

The server is Python (standard library plus `websockets` and `Pillow`); the page app is plain HTML, CSS and JavaScript with no build step. The data layout, the socket protocol and how to write marks are documented in [docs/data-layout.md](docs/data-layout.md), [docs/socket.md](docs/socket.md) and [docs/marks.md](docs/marks.md); words like sheet, page, stroke and marks are defined in [GLOSSARY.md](GLOSSARY.md); design decisions are in [docs/adr/agent/](docs/adr/agent/).

## Requirements

- Python 3.12 or newer
- `pdftoppm` from poppler, for PDF imports (`brew install poppler` or `apt install poppler-utils`)
- For Ask Claude: Linux with bubblewrap (`apt install bubblewrap`) and Claude Code; every run is walled in so it sees only its sheet and reaches only Anthropic's API, and without bubblewrap runs fail rather than run unwalled. Log the server in once: run `claude setup-token` as the server's user and put `CLAUDE_CODE_OAUTH_TOKEN=<token>` in the `.env` of the server's folder ([docs/deploy.md](docs/deploy.md))
- For development only: Node.js at the version in `.nvmrc` (TypeScript check; `./verify` switches to it through nvm when one is installed) and Playwright browsers

## Run it

```bash
git clone https://github.com/Halum/inkpad.git
cd inkpad
python3 -m venv .venv
.venv/bin/pip install websockets==17.4 Pillow==13.0.0
./run
```

The server listens on port 8000 (pages and API) and 8001 (WebSocket) and keeps everything in `./data`. Settings, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `INKPAD_PORT` | 8000 | HTTP port |
| `INKPAD_WS_PORT` | 8001 | WebSocket port |
| `INKPAD_DATA` | `./data` | data folder |
| `INKPAD_HOST` | 0.0.0.0 | address to bind |
| `INKPAD_ALLOWED_HOSTS` | empty | extra host names the server answers to, comma separated (anything else gets 421) |
| `INKPAD_AGENT_COMMAND` | `claude -p` with limited tools | the command an Ask Claude request starts; the prompt is its last argument. The default runs inside bubblewrap and logs in with `CLAUDE_CODE_OAUTH_TOKEN` from `.env` (from `claude setup-token`); a custom command is not walled |
| `INKPAD_AGENT_TIMEOUT` | 900 | seconds before a run is stopped |
| `INKPAD_TRANSCRIBE_MODEL` | `models/faster-whisper-small` | the Whisper small model folder recordings are transcribed with (download once, see [docs/deploy.md](docs/deploy.md)) |
| `INKPAD_TRANSCRIBE_TIMEOUT` | 900 | seconds before a transcription is stopped |
| `INKPAD_TRANSCRIBE_COMMAND` | faster-whisper inside bubblewrap | the transcriber; the language and the recording's path are appended and it prints `{"text", "seconds"}`; a custom command is not walled |
| `INKPAD_SPEECH` | empty (off) | `edge` makes the missing recordings of sounds with Microsoft's online voices and sends their words there; needs the `edge-tts` package (see [docs/deploy.md](docs/deploy.md)) |
| `INKPAD_SPEECH_COMMAND` | empty | another voice, which also switches speech on; the language is appended, the words come on stdin and it prints an MP3 |
| `INKPAD_MEMBER_SPACE_MB` | 500 | most MB in a member's space, trash included (the admin has no caps) |

Past the size cap, the member's New sheet, New folder, Add page, Copy and Ask Claude say why and make nothing (a folder copy may stop part way), and new ink waits on the device; deleting moves things to the trash, so the space only shrinks when its trash is emptied on the server. There is no cap on the number of sheets, folders or pages.

## Log in

On the first start the server makes you the admin member and writes your key, 24 characters, to `data/first-admin-key.txt` (readable only by the server's user; the log only names the file). Open the site and type the key; the file is deleted at that first login. Each device asks once and then stays logged in. Lost the key, or want every device logged out? On the server run `.venv/bin/python -m inkpad.members replace-admin-key` (it works while the server runs) and it prints a new key once. To add a friend, tap your name in the list to open the Members page and use Add member, or run `.venv/bin/python -m inkpad.members add <name>`: either shows their key once. `replace-key <name>` gives them a new key and logs their devices out; `remove <name>` logs them out and moves their space to `data/trash/`; `list` shows who is a member. Upgrading from a release without login: the first start moves your sheets, folders, order, trash and inbox into the admin's space under `data/spaces/`, so take a tarball of `data/` first.

## Open it on the iPad

iPad Safari needs HTTPS, so put a proxy in front that sends `/ws` to port 8001 and everything else to port 8000, and list the name you use in `INKPAD_ALLOWED_HOSTS`.

With Tailscale on the server machine:

```bash
tailscale serve --bg 8000
tailscale serve --bg --set-path /ws http://127.0.0.1:8001/ws
INKPAD_ALLOWED_HOSTS=<machine>.<tailnet>.ts.net ./run
```

With a Cloudflare Tunnel, two ingress rules, the `/ws` one first:

```yaml
ingress:
  - hostname: ink.example.com
    path: ^/ws
    service: http://localhost:8001
  - hostname: ink.example.com
    service: http://localhost:8000
```

then `INKPAD_ALLOWED_HOSTS=ink.example.com ./run`.

## Security

Everything is behind a login: without a session every page address shows the login page, the API and files answer 401 and the WebSocket handshake is refused. Keys are 24 random characters and only their hash is stored; sessions are stored as hashes too, in an HttpOnly, SameSite=Strict cookie (Secure on the HTTPS names in `INKPAD_ALLOWED_HOSTS`). A wrong key waits a quarter of a second before its answer; with about 119 bits per key guessing is hopeless, and no attempt ever blocks another, so a flood of guesses cannot lock you out. The server also refuses foreign Host headers (DNS rebinding) and cross-site WebSocket connections, caps socket counts and message sizes, and never deletes data (deleting moves it to the trash).

## Check a page (for Claude or any checker)

1. Read `data/spaces/<admin id>/sheets/<sheetId>/<pageId>.png`: the background plus the handwriting, without marks.
2. Write `data/spaces/<admin id>/sheets/<sheetId>/marks.json` (write a `.tmp-` file in the same folder, then rename it over), for example:

```json
{ "pages": { "<pageId>": [
  { "kind": "stroke", "points": [[300, 480], [520, 480]], "width": 4 },
  { "kind": "label", "x": 540, "y": 490, "text": "ist (sein)", "size": 32 }
] } }
```

Coordinates are page units, 1240 x 1754 (A4 at 150 dpi), origin top left. Open devices show the marks within about a second. Full rules in [docs/marks.md](docs/marks.md).

## For AI agents

[skills/inkpad/SKILL.md](skills/inkpad/SKILL.md) is an agent skill for operating Ink Pad: finding sheets, checking pages, writing marks, importing worksheets, adding audio, updating sheets in place and managing pages. Copy it into your agent's skills folder and fill in the two values at its top.

## Development

```bash
.venv/bin/pip install websockets==17.4 Pillow==13.0.0 pytest==9.2.0 pytest-cov==7.1.0 ruff==0.17.6 mypy==2.4.1 playwright==1.65.2
.venv/bin/python -m playwright install webkit chromium
npm install
./verify
```

`./verify` runs ruff, ruff format, mypy --strict, `tsc --noEmit`, and the integration and end-to-end tests (WebKit and Chromium) that your changes against `origin/develop` affect; its last line says how many ran. `./verify --all` runs every test, with at least 80% coverage. Only one test run goes at a time per machine; a second one waits. CI runs the same checks with all the tests, split over eight parallel jobs, on every pull request and on pushes to `develop` and `hotfix/**` (not for changes to docs only); its last job, `verify`, is green only when all the others are.

A pre-commit guard (`.githooks/`, installed by `./verify` or with `git config core.hooksPath .githooks`) refuses a commit that stages a build folder (`ios/build*/`, `DerivedData/`), a `.mobileprovision`, `.p12` or `.cer` file, a new `.xcconfig` file (or `Local.xcconfig`; the tracked `Shared.xcconfig` may change), more than 200 files, a file over 1 MB, a secret (gitleaks, `brew install gitleaks`), or a term listed in the git-ignored `.personal-terms` file (one term per line). It prints the rule that fired; for a reviewed exception commit with `git commit --no-verify`. CI runs gitleaks over the full history and the same path and size rules on the pushed range.
