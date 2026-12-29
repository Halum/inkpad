# Ink Pad

A pencil notebook served to the iPad as a web page, where Sajjad writes by hand and Claude later reads and corrects the writing.

## Language

### People

**Member**:
A person who may use this Ink Pad, with a name, a member key and a space. Only a person, never a connection: an open socket is a subscriber in the code. _Avoid_: User, account, subscriber

**Admin**:
The one member who runs the server (Sajjad); the admin cannot be removed. _Avoid_: Owner, root

**Member key**:
The secret, 24 characters from an alphabet without look-alike characters, that a member types once per device to log in; the server keeps only its hash. It also lets the device use Ask Claude (it replaced the agent key). _Avoid_: Password, agent key, token

**Members page**:
The admin's page listing every member with their trace stats (last visit, logged-in devices and their types, last Ask Claude, runs today, in the last 7 days and in all) where he adds a member, renames a member (himself too), replaces a key and removes a member. _Avoid_: Admin panel, dashboard

**Daily limit**:
The 50 Ask Claude runs a member who is not the admin may start per Berlin day; it starts again at Berlin midnight. Separate from the server's limit of 10 runs at once. _Avoid_: Quota, credits

**Space**:
One member's own sheets, folders, order, trash, inbox, positions, live sync and Claude runs, a folder of its own under the data root's spaces folder, invisible to every other member, the admin included. _Avoid_: Account, workspace, tenant

**Claude folder**:
A member's own folder for Claude Code, `data/claude/<member id>/`, outside every space: the config folder and home of that member's Ask Claude runs, holding their session transcripts. _Avoid_: Claude home, config dir

**Wall**:
The bubblewrap sandbox every Ask Claude run is started in, so the run sees only its sheet folder, its member's Claude folder and the read-only parts of the system Claude needs; a run without it never starts. _Avoid_: Jail, container

**Gate**:
The wall's only way out to the network: a proxy the server opens for each Ask Claude run that lets through only the Anthropic API and refuses the server, loopback, the tailnet and private networks. _Avoid_: Firewall, proxy server

**Relay**:
The small program a walled Ask Claude run starts first: inside the wall it listens on the run's own loopback, hands each connection to the gate and starts Claude pointed at itself. _Avoid_: Tunnel, forwarder

**Public**:
A sheet or folder of the admin's that every member may open read-only (its backgrounds, audio, hints and sounds, its recorders and cameras as disabled controls, never the admin's ink, marks, recordings or photos) and copy; a sheet or folder is public when switched public itself or when any folder above it is public. Only the admin switches it. _Avoid_: Shared, published

**Copy**:
A snapshot of a public sheet (or of a public folder's whole tree, as a new top-level folder of the same name) made in a member's own space: new ids, the backgrounds, audio, hints, sounds and instructions and the original's notebook Ask AI guide, nothing written on the original. Later changes to the original never reach it. _Avoid_: Clone, fork, import

### Writing

**Sheet**:
One piece of work in the notebook, made of one or more pages in a fixed order. _Avoid_: document, board, worksheet

**Sheet state**:
How far a member is with one of their own sheets, shown in the list: Fresh, In progress or Done. Each member's own: a public sheet never shows it and a copy starts Fresh. An **answer** is ink, a recording or a photo that is on the sheet now; marks, hints, sounds and Ask Claude runs are none. _Avoid_: Status, progress, completion

**Fresh**:
The state of a sheet with no answer on it that is not Done; its row says "Not started". _Avoid_: New, empty, unread

**In progress**:
The state of a sheet with at least one answer on it that is not Done; its row says on how many of its pages. It comes and goes by itself with the answers. _Avoid_: Started, open

**Done**:
The state a member gives a sheet by hand, a Fresh one too, and takes away by hand; a new answer takes it away as well. _Avoid_: Finished, completed, checked (a check is Claude's)

**Page**:
One A4 portrait surface of a sheet, with an optional background and the ink on it. _Avoid_: Canvas, slide

**Background**:
The printed content under a page's ink, taken from a source; blank pages have none. _Avoid_: Template, worksheet

**Ink**:
Everything written on a page, with a pen or typed on a keyboard, by anyone who has the sheet open: strokes and text items. _Avoid_: Drawing, annotation, handwriting

**Stroke**:
One continuous line of ink, from Pencil down to Pencil up; the eraser removes whole strokes. _Avoid_: Path, line

**Text item**:
One typed answer on a page: a single line of text at a spot, in one pen colour and one of the three pen sizes. It is ink, not marks, so it is saved, erased, undone and drawn into the page PNG like a stroke; the eraser removes it whole. _Avoid_: Label (that is a mark), text box, annotation

**Provisional stroke**:
A stroke another device is still writing, drawn from its live draw messages until the saved stroke arrives; the eraser ignores it and it is dropped after a few seconds without the saved stroke. _Avoid_: Ghost stroke

**Scratch-out**:
A zigzag written back and forth over ink without lifting the Pencil; the strokes it covers are erased and the zigzag itself is not kept. One Undo brings them all back. Can be switched off per device. _Avoid_: Scribble, cross-out

**Device**:
One browser on one tablet or phone with a sheet open; its Undo only covers what it did itself. A device logs in once with a member key and keeps that login. _Avoid_: Client, user, session, member

**Folder**:
A named group of sheets and folders, nested to at most 10 levels; a sheet or folder is in one folder or in none (the main list), and deleting a folder deletes the folders and sheets in it. _Avoid_: Directory, collection

**Notebook**:
A named group of a space's top-level folders and sheets (and so everything inside those folders), with its own main list, order and Ask AI guide (a text every Ask AI run on its sheets reads on top of the sheet's instructions). One notebook is open at a time, the same on every device of the space, and the list shows only its folders and sheets. _Avoid_: Workspace, space (the space is the member's storage), subject

**Order**:
The hand-made sequence of rows in a notebook's main list (folders and sheets mixed) or inside one folder (its subfolders and sheets mixed), set by dragging a row's handle and kept in the space's `order.json`; rows with no saved place show above it, newest first. _Avoid_: Sort, ranking

### Getting work in and out

**Inbox**:
The folder where a source waits before it becomes a sheet. _Avoid_: Upload folder, queue

**Folder drop**:
A folder put into the inbox under a folder's name, whose sources become sheets in that folder, which is made when none has the name; its subfolders do the same one level down, so its path is the folder path. _Avoid_: Batch import, upload folder

**Instructions sidecar**:
A file beside a source in the inbox, named after it, that becomes the new sheet's instructions for Ask Claude. _Avoid_: Notes file, metadata file

**Source**:
The PDF or image file a sheet's backgrounds were made from. _Avoid_: Worksheet, original, upload

**Placed item**:
Anything a sheet maker or an Ask AI run puts at a spot of a page from a list file of its own, not drawn into the page: an audio item, a recorder, a camera, a hint or a sound. Its **kind** says which. _Avoid_: widget, element, attachment

**Audio**:
A listening file placed on a page: an item in the sheet's `audio.json` (id, page, x, y, optional label) with its file `audio-<id>.mp3` or `.m4a` in the sheet folder, shown as a small player bar at its spot on the page. A page can hold several. Dropped in by whoever sets the sheet up; not part of sheet.json. _Avoid_: sound (a term of its own)

**Sound**:
A word or a sentence of a page to hear: an item in the sheet's `sounds.json` (id, page, box around the words, what is said, language, side), placed by the sheet maker or by an Ask AI make or update, with its recording `sound-<id>.mp3` or `.m4a`, recorded by the sheet maker or made once by the server's text-to-speech voice when speech is on, shown as a small speaker at the upper corner of the words once the recording is there. A finger tap or mouse click plays it, another stops it, and a repeat within 3 seconds is slow; what was played is recorded nowhere. _Avoid_: audio item, clip, pronunciation

**Recorder**:
A control panel placed on a page for one spoken answer: an item in the sheet's `recorders.json` (id, page, x, y, optional label, default language `de` or `en`), placed by the sheet maker next to its question. A page can hold several. _Avoid_: voice note, dictation

**Recording**:
The audio of a spoken answer submitted on a recorder, kept as `recording-<id>` in the sheet folder; a new one replaces the old, which goes to the trash. Only the server writes it. _Avoid_: voice note, dictation, audio

**Transcript**:
The machine-written text of a recording, made on the server by a local Whisper model in the recorder's chosen language and kept as `transcript-<id>.json`. Only the server writes it. The server makes transcripts one at a time, in its one **transcription queue**; each waiting transcription belongs to one recording, named by that recording's upload time, its **generation**, and is dropped when a newer recording or a removal ends it. _Avoid_: dictation, caption

**Camera**:
A control placed on a page for one answer given as a photo of anything the sheet asks for (paper answers, a map, an object): an item in the sheet's `cameras.json` (id, page, x, y, optional label), placed by the sheet maker next to its question. A page can hold several; each holds up to 5 photos. _Avoid_: upload, attachment

**Photo**:
A picture of the writer's work submitted on a camera, kept as `photo-<cameraId>-<photoId>.jpg` in the sheet folder and listed in `photos.json`: upright, at most 2400 px on its long side, with no metadata. Only the server writes it. _Avoid_: image, scan, attachment

**Hint**:
Hidden text on a word, a phrase or a sentence of a page (a meaning, a tip, an answer): an item in the sheet's `hints.json` (id, page, boxes around the words, text), placed by the sheet maker or by an Ask AI make or update. Closed it is a dotted line under the words; a finger tap or mouse click opens the text in a label above them, and a tap or click anywhere else closes it (the Pencil never does). At most one hint is open on a sheet: opening one closes the other. Every hint is closed when the sheet opens, and which ones were opened is recorded nowhere. _Avoid_: tooltip, popup, note, translation

**Photo page**:
A page whose background an Ask Claude run drew with a photo in it, directly or from another photo page's background; marked `photo: true` in sheet.json and, like ink, the writer's own: never shown to other members on a public sheet and never copied. _Avoid_: scan page

**Trash**:
Where deleted sheets, folders, pages and photos go; nothing is ever removed for good from the iPad. _Avoid_: Bin, archive

### Corrections

**Check**:
Claude reading a sheet's pages and giving feedback on them, in the terminal and optionally as marks. _Avoid_: Review, grading

**Agent request**:
A press of Ask Claude, kept as a file in the sheet's requests folder and answered by one agent run that writes marks; a sheet has at most one run at a time, on any device. _Avoid_: Job, task, prompt

**Changes file**:
What an Ask Claude make or update writes to change its own sheet: a list of ops (add, redraw or delete a page, set its hints or sounds). The server checks it whole and applies all of it or nothing. _Avoid_: patch, diff, update file (that is the inbox's `update.json`)

**Reply**:
What the agent printed as its final answer (stdout of the run, at most 2000 characters), plus the reason when the server refused its changes file; kept in the request's result file and, for a sheet's last run, in memory, and sent to every device on the sheet in the `agent` message until the next request. _Avoid_: Response, output, answer (a typed answer is the writer's)

**Marks**:
Claude's corrections drawn over a page, kept apart from the ink and shown or hidden as one layer. _Avoid_: Annotations, overlay, comments

**Mark**:
One red circle, underline or strike (all drawn as a line), or one short label, within the marks. _Avoid_: Correction, note
