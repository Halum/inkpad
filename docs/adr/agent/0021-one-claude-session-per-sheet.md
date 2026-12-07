# One Claude session per sheet, resumed by later requests

Status: agent decision, awaiting review. Builds on 0019, which left sessions open.

Each sheet has one Claude session id, kept in `agent-session.json` in the sheet folder (`{ "id": "<uuid>" }`). The first run of a sheet has no file: the server makes a new uuid and starts `claude -p` with `--session-id <uuid>`. The id is written only after a run that ended with exit 0, so a first run that failed leaves nothing behind and the next ask starts clean. Every later run uses `--resume <uuid>`, so "change page 3" has the earlier requests and answers in its context. This replaces `--no-session-persistence`. A resume that fails (for example the session is gone from this machine) makes the run fail like any other; the owner removes `agent-session.json` to start the sheet over.

All three kinds (check, make, update) share the session of their sheet. The id is not a secret and sits where the agent can read it; the agent cannot write it (the allow list names only the two temp files).

A custom `INKPAD_AGENT_COMMAND` gets no session flags; it can read `INKPAD_SESSION` and `INKPAD_RESUME` (`1` when the session already exists) from its environment, which is how tests check the behaviour with the fake command. A unit test pins the flags of the default command.

Amended by 0036 (spec #87): the transcripts live in the member's Claude folder, data/claude/<member id>/ (CLAUDE_CONFIG_DIR of the walled run), not in the server user's own Claude folder; a sheet's folder still there moves in when the member's space opens, so the session keeps resuming. A resume still needs the same sheet path and the same Claude folder.
