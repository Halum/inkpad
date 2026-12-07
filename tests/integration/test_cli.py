"""python -m inkpad starts the server from environment settings."""

import http.client
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_module_starts_with_env_settings(tmp_path: Path) -> None:
    port, ws_port = free_port(), free_port()
    env = {
        **os.environ,
        "INKPAD_PORT": str(port),
        "INKPAD_DATA": str(tmp_path / "mydata"),
        "INKPAD_HOST": "127.0.0.1",
        "INKPAD_WS_PORT": str(ws_port),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "inkpad"], cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True
    )
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as page:
                    assert b'id="login"' in page.read()  # the login page, nothing else
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("server did not start")
        key = (tmp_path / "mydata" / "first-admin-key.txt").read_text().strip()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        conn.request(
            "POST", "/api/login", json.dumps({"key": key}), {"Content-Type": "application/json"}
        )
        reply = conn.getresponse()
        reply.read()
        cookie = {"Cookie": str(reply.headers["Set-Cookie"]).split(";")[0]}
        conn.request("GET", "/api/sheets", headers=cookie)
        reply = conn.getresponse()
        assert json.load(reply)["sheets"] == []
        assert reply.headers["Cache-Control"] == "no-cache"
        (space,) = (tmp_path / "mydata" / "spaces").iterdir()
        assert (space / "inbox").is_dir()
        conn.request("GET", "/api/config", headers=cookie)
        assert json.load(conn.getresponse())["wsPort"] == ws_port
    finally:
        proc.terminate()
        out, _ = proc.communicate(timeout=10)
    assert "first-admin-key.txt" in out
    assert key not in out  # never in the log


def test_allowed_hosts_come_from_the_environment(tmp_path: Path) -> None:
    port, ws_port = free_port(), free_port()
    env = {
        **os.environ,
        "INKPAD_PORT": str(port),
        "INKPAD_DATA": str(tmp_path / "data"),
        "INKPAD_HOST": "127.0.0.1",
        "INKPAD_WS_PORT": str(ws_port),
        "INKPAD_ALLOWED_HOSTS": " mac.example , other.example ",
    }
    proc = subprocess.Popen([sys.executable, "-m", "inkpad"], cwd=ROOT, env=env)
    try:
        statuses = {}
        for host in ("mac.example", "OTHER.example:8000", "evil.example"):
            for _ in range(100):
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    conn.request("GET", "/api/sheets", headers={"Host": host})
                    statuses[host] = conn.getresponse().status
                    break
                except OSError:
                    time.sleep(0.1)
        # a listed name gets past the Host check to the login wall; any other name gets 421
        assert statuses == {"mac.example": 401, "OTHER.example:8000": 401, "evil.example": 421}
    finally:
        proc.terminate()
        proc.wait(timeout=10)
