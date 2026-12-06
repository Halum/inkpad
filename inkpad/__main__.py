"""Start Ink Pad: the HTTP server plus the WebSocket push, in one process."""

import logging
import os
import threading
from pathlib import Path

from inkpad.agent import Agent, command_from_env
from inkpad.live import LiveServer
from inkpad.members import FIRST_KEY, Members, admin_space, setup
from inkpad.server import allowed_host_names, make_server
from inkpad.store import Store

logging.basicConfig(level=logging.INFO)
host = os.environ.get("INKPAD_HOST", "0.0.0.0")  # noqa: S104
port = int(os.environ.get("INKPAD_PORT", "8000"))
ws_port = int(os.environ.get("INKPAD_WS_PORT", "8001"))
data = Path(os.environ.get("INKPAD_DATA", "./data"))
extra = os.environ.get("INKPAD_ALLOWED_HOSTS", "").split(",")
if setup(data):  # first start: the key goes to a private file, never to the log
    print(f"First start: the admin key is in {(data / FIRST_KEY).resolve()}", flush=True)
members = Members(data)
store = Store(admin_space(data), debug=data / "debug")
agent = Agent(
    store,
    command_from_env(os.environ),
    timeout=float(os.environ.get("INKPAD_AGENT_TIMEOUT", "900")),
)
live = LiveServer(
    store, host, ws_port, allowed_host_names(extra), http_port=port, members=members, agent=agent
)
server = make_server(
    store, host, port, allowed_hosts=extra, ws_port=live.port, members=members, agent=agent
)
threading.Thread(target=live.serve_forever, daemon=True).start()
print(f"Ink Pad on http://{host}:{port}/, ws {live.port} (data: {data.resolve()})", flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    live.shutdown()
    server.server_close()
