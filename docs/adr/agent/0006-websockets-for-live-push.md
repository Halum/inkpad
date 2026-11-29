# WebSockets for the live marks push

Status: agent decision, awaiting review

Sajjad wants Claude's corrections to show up on the iPad while he is writing, and later wants to practise with a friend on the same sheet. The page used to poll the sheet every 3 s. The Python standard library has no WebSocket server, so the runtime gains one pinned dependency, `websockets`, and is no longer stdlib-only. Its sync server runs in a thread of the same process on `INKPAD_WS_PORT` (default 8001); a watcher thread checks `marks.json` of each subscribed sheet every 0.5 s and pushes the marks on change. The handshake checks Host and Origin against the HTTP allow-list (ADR 0002) to stop cross-site WebSocket hijacking. Traffic is server to client only for now.
