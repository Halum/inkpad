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
    proc = subprocess.Popen([sys.executable, "-m", "inkpad"], cwd=ROOT, env=env)
    try:
        url = f"http://127.0.0.1:{port}/api/sheets"
        for _ in range(100):
            try:
                with urllib.request.urlopen(url, timeout=2) as reply:
                    assert json.load(reply) == {"sheets": []}
                    assert reply.headers["Cache-Control"] == "no-cache"
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("server did not start")
        assert (tmp_path / "mydata" / "inbox").is_dir()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=2) as reply:
            assert json.load(reply)["wsPort"] == ws_port
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as page:
            assert b"Ink Pad" in page.read()
    finally:
        proc.terminate()
        proc.wait(timeout=10)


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
        assert statuses == {"mac.example": 200, "OTHER.example:8000": 200, "evil.example": 421}
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_the_agent_key_from_the_environment_turns_ask_claude_on(tmp_path: Path) -> None:
    port, ws_port = free_port(), free_port()
    env = {
        **os.environ,
        "INKPAD_PORT": str(port),
        "INKPAD_DATA": str(tmp_path / "data"),
        "INKPAD_HOST": "127.0.0.1",
        "INKPAD_WS_PORT": str(ws_port),
        "INKPAD_AGENT_KEY": "a key for this test",
    }
    proc = subprocess.Popen([sys.executable, "-m", "inkpad"], cwd=ROOT, env=env)
    try:
        for _ in range(100):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request(
                    "POST",
                    "/api/agent/unlock",
                    json.dumps({"key": "a key for this test"}),
                    {"Content-Type": "application/json"},
                )
                reply = conn.getresponse()
                assert reply.status == 200
                assert len(json.load(reply)["token"]) == 64
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("server did not start")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=2) as reply:
            assert json.load(reply)["agent"] is True
    finally:
        proc.terminate()
        proc.wait(timeout=10)
