"""Start Ink Pad: the HTTP server plus the WebSocket push, in one process."""

import logging
import os
import shlex
import threading
from pathlib import Path

from inkpad.agent import command_from_env
from inkpad.live import LiveServer
from inkpad.members import FIRST_KEY, Members, Spaces, limits_from_env, setup
from inkpad.server import allowed_host_names, make_server
from inkpad.speak import command_from_env as speech_from_env

logging.basicConfig(level=logging.INFO)
host = os.environ.get("INKPAD_HOST", "0.0.0.0")  # noqa: S104
port = int(os.environ.get("INKPAD_PORT", "8000"))
ws_port = int(os.environ.get("INKPAD_WS_PORT", "8001"))
data = Path(os.environ.get("INKPAD_DATA", "./data"))
extra = os.environ.get("INKPAD_ALLOWED_HOSTS", "").split(",")
if setup(data):  # first start: the key goes to a private file, never to the log
    print(f"First start: the admin key is in {(data / FIRST_KEY).resolve()}", flush=True)
members = Members(data)
spaces = Spaces(  # one store and one agent per member (agent ADR 0033)
    data,
    command=command_from_env(os.environ),
    timeout=float(os.environ.get("INKPAD_AGENT_TIMEOUT", "900")),
    env_file=Path(".env"),  # Ask Claude's login token (agent ADR 0036)
    limits=limits_from_env(os.environ),  # caps on members' spaces (agent ADR 0039)
    # the transcription queue and its wall (agent ADR 0042)
    transcribe_command=shlex.split(os.environ.get("INKPAD_TRANSCRIBE_COMMAND", "")) or None,
    transcribe_model=Path(os.environ.get("INKPAD_TRANSCRIBE_MODEL", "models/faster-whisper-small")),
    transcribe_timeout=float(os.environ.get("INKPAD_TRANSCRIBE_TIMEOUT", "900")),
    speech_command=speech_from_env(os.environ),  # the voice that makes clips (agent ADR 0073)
)
live = LiveServer(spaces, host, ws_port, allowed_host_names(extra), http_port=port, members=members)
server = make_server(spaces, host, port, allowed_hosts=extra, ws_port=live.port, members=members)
threading.Thread(target=live.serve_forever, daemon=True).start()
print(f"Ink Pad on http://{host}:{port}/, ws {live.port} (data: {data.resolve()})", flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    live.shutdown()
    server.server_close()
    spaces.speaker.close()
