"""Start Ink Pad: the HTTP server plus the WebSocket push, in one process."""

import logging
import os
import threading
from pathlib import Path

from inkpad.agent import Agent, command_from_env, read_key
from inkpad.live import LiveServer
from inkpad.server import allowed_host_names, make_server
from inkpad.store import Store

logging.basicConfig(level=logging.INFO)
host = os.environ.get("INKPAD_HOST", "0.0.0.0")  # noqa: S104
port = int(os.environ.get("INKPAD_PORT", "8000"))
ws_port = int(os.environ.get("INKPAD_WS_PORT", "8001"))
data = Path(os.environ.get("INKPAD_DATA", "./data"))
extra = os.environ.get("INKPAD_ALLOWED_HOSTS", "").split(",")
store = Store(data)
# The key comes from INKPAD_AGENT_KEY or a .env file in the working directory; none, no Ask Claude.
agent = Agent(
    store,
    read_key(os.environ, Path(".env")),
    command_from_env(os.environ),
    timeout=float(os.environ.get("INKPAD_AGENT_TIMEOUT", "900")),
)
live = LiveServer(store, host, ws_port, allowed_host_names(extra), http_port=port, agent=agent)
server = make_server(store, host, port, allowed_hosts=extra, ws_port=live.port, agent=agent)
threading.Thread(target=live.serve_forever, daemon=True).start()
why = "the key is shorter than 16 characters" if agent.key_too_short else "no INKPAD_AGENT_KEY"
print(f"Ask Claude: {'on' if agent.enabled else 'off (' + why + ')'}", flush=True)
print(f"Ink Pad on http://{host}:{port}/, ws {live.port} (data: {data.resolve()})", flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    live.shutdown()
    server.server_close()
