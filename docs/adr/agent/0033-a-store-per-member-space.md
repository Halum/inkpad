# A store and an agent per member space

Status: agent decision, awaiting review. Builds on 0032 (member login and the admin's space).

Spec #87 gives every member their own space: sheets, folders, order, trash, inbox, positions, live sync and Ask Claude, invisible to everyone else, the admin included. Ticket #89 makes that true for HTTP, the socket and the agent.

**One Store and one Agent per member.** `Spaces` in `inkpad/members.py` holds, per member id, a `Store` rooted at `data/spaces/<member id>/` and an `Agent` on that store, so every existing rule (sheets, folders, order, inbox, update drops, trash, render worker, audio, position, requests) applies unchanged inside each space. It opens a space for every member in the registry at start and on first use for a member added while the server runs; it rereads `members.json` when its mtime or inode changes and closes the store of a member who was removed. The spec's ceiling holds: one render and one scan thread per member, fine for a handful of friends.

**Every request uses the logged-in member's space.** The HTTP handler picks the store from the session's member on every route; another member's sheet, page, file or folder is simply not in that store, so it answers the same 404 as a missing one, and nothing reveals it exists. The socket picks the store at the handshake, and its hub is keyed by member and sheet, so ops, draws, counts and agent messages never cross members; a socket opened on a sheet outside the member's space gets `gone` and is closed without counting as a device. A socket whose session ends, or now belongs to another member, closes with 4401 at its next 0.5 s check. Each agent run starts in its sheet folder inside the member's space.

**Member commands.** `python -m inkpad.members` gains `add <name>` (prints the key once and makes the space with its inbox, so files can be dropped before the first login), `list`, `replace-key <name or id>` and `remove <name or id>`, next to `replace-admin-key`. Names are 1 to 40 characters, unique in any case, and commands match them in any case. Replace and remove drop every session of that member under the registry lock, which ends their open sockets at the next check. Remove moves the space to `data/trash/<stamp>-space-<member id>` (by id, never by name) and refuses the admin.

**Who is logged in.** `GET /api/me` answers `{ name, admin }`; the list view shows the name beside Log out.

**Debug logs.** They stay one global folder (spec #87); the server leaves the browser string (`ua`) out of a non-admin member's save, so a log holds nothing personal of a member.
