# The Ask AI guide: a file per notebook, in the prompt, capped at 100 KiB

Status: agent decision, awaiting review. Builds on 0019 (the agent command), 0039 (caps), 0052 (sidecars), 0065 (notebooks) and 0067 (a notebook's trash file); spec #183, ticket #188.

Each notebook's guide is `guides/<notebookId>.md` in the space, so an agent on the server can edit it as a plain file (spec #183). It is read with the sidecar's checks (regular file, UTF-8, 0052); empty or missing is no guide, and a file that fails a check is skipped and logged, never an error (ticket #188). A write past a member's space cap answers 413 (0039, spec #183).

The guide's text goes into the prompt of every check, make and update, before the instructions line, read at each run so resumed sessions see an edit at once (spec #183). The prompt is the command's last argument (0019), and Linux refuses one argument over 128 KiB (MAX_ARG_STRLEN), so the guide is capped at 100 KiB, not the sidecar's 256 KiB: the rest of the prompt stays far below the remaining 28 KiB, since `instructions.md` is read from the sheet folder by the agent and never put in the prompt. Keeping the prompt on argv leaves the agent command and the wall (0036) unchanged (LEAD's ruling on ticket #188, 20 Dec 2026, which also notes a guide is a few paragraphs).

A public copy carries the guide its original would get (its notebook's, or the original's own carried one) as `guide.md` in the copied sheet folder, a snapshot (spec #183). When a sheet has that file, Ask AI reads it instead of the notebook's guide, so the two never both apply; a broken `guide.md` still wins and adds nothing. A copy made with no guide carries no file and reads its own notebook's.

Deleting a notebook writes the guide's text (null when there is none) into its trash file (0067) and removes the guide file after the registry write, so a delete cut off part way keeps the file and repeating it finishes.
