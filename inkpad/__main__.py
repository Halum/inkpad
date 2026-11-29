"""Start Ink Pad: the HTTP server plus the WebSocket push, in one process."""

import logging
import os
import threading
from pathlib import Path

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
live = LiveServer(store, host, ws_port, allowed_host_names(extra), http_port=port)
server = make_server(store, host, port, allowed_hosts=extra, ws_port=live.port)
threading.Thread(target=live.serve_forever, daemon=True).start()
print(f"Ink Pad on http://{host}:{port}/, ws {live.port} (data: {data.resolve()})", flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    live.shutdown()
    server.server_close()
