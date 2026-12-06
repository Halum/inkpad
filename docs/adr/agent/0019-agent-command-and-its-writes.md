# The agent command and what it may write

Status: agent decision, awaiting review. Builds on 0017 and 0003.

The default command is `claude -p <prompt> --permission-mode dontAsk --restricted --model claude-opus-5-5 --effort medium --strict-mcp-config --tools Read,Glob,Grep,Write,Edit,Bash --allowedTools Read,Glob,Grep,Edit(.tmp-marks.json),Bash(mv .tmp-marks.json marks.json) --no-session-persistence`, run with the sheet folder as its working directory. `dontAsk` turns every call that is not in the allow list into a denial, which is what an unattended `-p` run needs. The allow list reads, writes the temp file and renames it over marks.json, the same two steps docs/marks.md asks of any checker, so the server never reads a half-written marks file. Claude Code matches file writes against `Edit(path)` rules (a `Write(path)` rule matches nothing), so the write permission is the Edit rule.

The allow list alone is not a sandbox. Review round 1 probed it: it merges with the owner's own Claude Code settings, so a command the owner allows in their user settings (a `gh` command, say) also ran, bare `Read` reached files outside the sheet folder, and user hooks and plugins loaded. The page is writable without auth, so handwriting on a page is untrusted input to the agent (prompt injection). `--restricted` ignores the user, project and local settings files and confines the file tools to the working directory; `--strict-mcp-config` skips every MCP server; `--tools` offers only the built-in tools the run needs (Write is needed for the temp file). With these, reading outside the sheet folder and running any other command were refused in the reviewer's probes, and the marks path still worked. What the agent can still reach is the sheet folder: it can read that sheet's pages, `requests/` and `instructions.md` and write only the temp file, and the one `mv`. Ink and page PNGs stay out of reach by the allow list, not by the folder.

The command is `INKPAD_AGENT_COMMAND` when set (split like a shell, the prompt is appended as the last argument) so tests run a fake script and never the real `claude`. The environment variables `INKPAD_SHEET` and `INKPAD_REQUEST` (path of the request file) tell the process what it was started for.

The prompt names the sheet id, the page (or every page), the note, `instructions.md` only when that file exists in the sheet folder, and the marks format. It tells the agent to keep the marks of pages it does not check, because marks.json is replaced as a whole. The note is the writer's own text and goes into the prompt as given; the sheet folder is the only place the agent can write, which is the real limit.

Not decided here: sessions. Each run starts fresh (`--no-session-persistence`); resuming one Claude session per sheet is a later slice.

Tests use the fake command and never the real `claude`; a unit test pins the flags above. The real command was probed by hand in a scratch folder during review (see above). A `claude` sign-in that expires makes every run fail (logged, and shown as failed); for a long-lived server use `claude setup-token`.

The model and effort are pinned in the command (`--model claude-opus-5-5 --effort medium`, issue 28): `--restricted` ignores the owner's settings, so without the flags a run would get Claude Code's defaults rather than a chosen model.

Amended by 0020 (the allow list also names the changes.json temp file and its rename, for make and update) and 0021 (sessions: `--no-session-persistence` is gone).
