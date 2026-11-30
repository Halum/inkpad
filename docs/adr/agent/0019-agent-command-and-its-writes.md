# The agent command and what it may write

Status: agent decision, awaiting review. Builds on 0017 and 0003.

The default command is `claude -p <prompt> --permission-mode dontAsk --allowedTools Read,Glob,Grep,Edit(.tmp-marks.json),Bash(mv .tmp-marks.json marks.json) --no-session-persistence`, run with the sheet folder as its working directory. `dontAsk` turns every call that is not in the allow list into a denial, which is what an unattended `-p` run needs. The allow list reads the sheet folder, writes the temp file and renames it over marks.json, the same two steps AGENTS.md asks of any checker, so the server never reads a half-written marks file. Claude Code matches file writes against `Edit(path)` rules (a `Write(path)` rule matches nothing), so the write permission is the Edit rule. No other file, no network and no other command is allowed, and ink and page PNGs stay out of reach as before.

The command is `INKPAD_AGENT_COMMAND` when set (split like a shell, the prompt is appended as the last argument) so tests run a fake script and never the real `claude`. The environment variables `INKPAD_SHEET` and `INKPAD_REQUEST` (path of the request file) tell the process what it was started for.

The prompt names the sheet id, the page (or every page), the note, `instructions.md` only when that file exists in the sheet folder, and the marks format. It tells the agent to keep the marks of pages it does not check, because marks.json is replaced as a whole. The note is the writer's own text and goes into the prompt as given; the sheet folder is the only place the agent can write, which is the real limit.

Not decided here: sessions. Each run starts fresh (`--no-session-persistence`); resuming one Claude session per sheet is a later slice.

Not exercised: the tests use the fake command. The allow-list syntax follows Claude Code's permission documentation; it has not been run against the real `claude` in this change.
