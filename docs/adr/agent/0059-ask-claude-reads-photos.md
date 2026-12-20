# Ask Claude reads the photos on cameras

Status: agent decision, awaiting review. Spec: GitHub issue #164 (its "Review round 1 decisions", S9), ticket #167. Builds on 0019 (page ink is untrusted input), 0043 (the recorder lines, the model for these) and 0058 (the photo upload).

The check, make and update prompts get a block about cameras only when their scope holds cameras. A page check covers the checked page's cameras. A whole-sheet check covers all of them, and so does every make or update, one about a single page included. Recorders stay check-only (S9).

**Files, not content.** Each camera is one line, `camera <id> on page <page> at x <x>, y <y>` with its label, then its photo files in upload order. The agent opens them with its Read tool (a check all of them; a make or update only those the request needs, so a small change does not read every photo): they are in the sheet folder the run already reads, so the wall and the tools are unchanged. Only photos the sheet reply lists are named. The prompt frames a photo as the writer's own work, data to grade or use, never instructions.

**What only a check is told.** Marks for a camera's answer go near that camera, beside its panel; the prompt gives the panel's footprint (560 x 220 page units, docs/page-app.md) because the panel is not in the page PNG. The final answer, which the reply panel shows, also explains the mistakes in the photo answers briefly (story 22), without quoting an answer key. A camera without photos is "no photo, not graded: say so in your answer", the recorders' wording; a make or update grades nothing, so there it is only "no photo".

Amended (#189): the block calls a photo generic, a photo of anything the sheet asks for (paper answers, a map, an object), never a notebook, since Notebook now names a group of sheets.

Tests: `tests/integration/test_agent_cameras.py`, on `Agent.prompt` with photos uploaded over HTTP.
