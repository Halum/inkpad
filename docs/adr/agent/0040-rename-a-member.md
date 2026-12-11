# Rename a member

Status: agent decision, awaiting review. Builds on 0035 (the Members page).

Sajjad's decisions (grilled 2026-12-11): the admin renames any member, his own row included, from a Rename button on every row of the Members page. Only the name changes: key, sessions, space and stats stay, and nobody is logged out. Other devices show the new name at their next page load; there is no live push. There is no terminal command.

**The endpoint.** `PATCH /api/members/<id>` with `{"name": ...}`, admin session only like the other Members page routes (404 for anyone else, like a missing route). It answers 200 with `{id, name, admin}`, 400 with the reason for a refused name and 404 for an unknown member.

**One set of name rules.** `rename_member` and `new_member` in `inkpad/members.py` share the same checks: spaces collapsed, 1 to 40 characters, not shaped like a member id, unique ignoring case. The member being renamed may keep its own name in another case. The registry is written under the members lock and atomically, like every other registry change.

**The page.** Rename asks with the browser's prompt, prefilled with the current name, as Add member does; an empty or unchanged answer sends nothing. A refusal shows the server's sentence in an alert. After the admin renames himself, the page forgets its cached `/api/me` answer so this device's list bar shows the new name without a reload.
