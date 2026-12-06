# Ask Claude: a request is a file, one run per sheet, status over the socket

Status: agent decision, awaiting review. Builds on 0006 and the proposal in issue 18.

A press of an Ask Claude control posts `{ kind: "check", page?, note? }` to `/api/sheets/<id>/ask`. The server records it as `requests/<timestamp>.json` in the sheet folder, starts the agent command as a background subprocess from the HTTP handler (no separate worker process) and answers 202. A watcher thread waits for the process and writes `<timestamp>.result.json` next to the request: state done or failed, the exit code, the last 4000 characters of stderr. The files are a record and for investigation; nothing reads them back to decide anything.

One run per sheet, from any device, held in memory: a second ask on a busy sheet answers 409 and records nothing. Different sheets run at the same time. A run cut off by a server restart is lost and the lock with it, because the lock is in memory too; the person presses again. A run that exceeds `INKPAD_AGENT_TIMEOUT` (default 900 s) is killed and counts as failed, so a hung agent cannot hold a sheet forever.

Status goes to every device on the sheet as `{ type: "agent", state }` with state idle, working or failed: on every change, and right after `marks` and `pages` on socket open (only when an agent key is set, so a server without one sends nothing new). The page takes the state only from the socket, never from the reply to its own POST: a fast run can finish and broadcast idle before the 202 reaches the device, and a reply-driven working state would then stay on for good. The cost is a short window after a press in which the button is still enabled; the pressed button disables itself while its request is in flight and a second ask gets 409.

Failed stays the state of the sheet until the next ask, so a device that opens later still learns that the last request did not go through. The page shows a notice with a Dismiss button and keeps the controls enabled. Failure is any non-zero exit (a plan limit included), a timeout, or a command that cannot start. The server logs the exit code and stderr and does not try to tell the causes apart.

The glow while working is one fixed, click-through overlay driven by `body[data-agent]`, so it needs no layout and the toolbar cannot shift. With `prefers-reduced-motion` it is a static glow.

Amended by 0032: there is no agent key any more, so the `agent` message is sent on every socket open.
