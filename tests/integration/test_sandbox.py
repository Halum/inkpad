"""Ask Claude's bubblewrap wall (agent ADR 0036): what a run can reach and what it is given."""

import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from inkpad import agent as agent_module
from inkpad.agent import sandbox
from inkpad.gate import Gate
from inkpad.members import _project_dir, add_member, registry, remove_member
from tests.conftest import ROOT_DIR, App

PYTHON = os.path.realpath(sys.executable)  # a shebang cannot hold the venv path's spaces
FAKE_BWRAP = f"""#!{PYTHON}
import json, os, sys
from pathlib import Path
fd = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR")
token = os.read(int(fd), 1000).decode() if fd else None
seen = {{"argv": sys.argv[1:], "env": dict(os.environ), "token": token}}
Path("wall.json").write_text(json.dumps(seen))
"""


def _bwrap_runs() -> bool:
    found = shutil.which("bwrap")
    if not found:
        return False
    probe = subprocess.run([found, "--ro-bind", "/", "/", "true"], capture_output=True, check=False)
    return probe.returncode == 0


def _tool(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text)
    path.chmod(0o755)
    return path


def _wait_not_working(app: App, sheet_id: str) -> str:
    assert app.agent
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if (state := app.agent.state(sheet_id)) != "working":
            return state
        time.sleep(0.02)
    pytest.fail("the run did not end")


def _bind_python(command: list[str]) -> list[str]:
    """Test only: on a CI runner the test's Python and its libpython live outside SYSTEM
    (/opt/hostedtoolcache), so a stand-in program written in Python needs them bound."""
    prefix = os.path.realpath(sys.base_prefix)
    assert not any(Path(prefix).is_relative_to(p) for p in (Path.home(), ROOT_DIR)), prefix
    at = command.index("--remount-ro")
    return [*command[:at], "--ro-bind", prefix, prefix, *command[at:]]


def test_the_default_run_is_claude_inside_bubblewrap_with_only_its_login_in_the_environment(
    start: Callable[..., App], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    _tool(tools, "bwrap", FAKE_BWRAP)
    claude = _tool(tools, "claude-1.0", "fake claude")
    (tools / "claude").symlink_to(claude)  # the installer's link: the real file is bound
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("INKPAD_SERVER_ONLY", "never in a run")
    env_file = tmp_path / ".env"
    env_file.write_text("OTHER=1\nCLAUDE_CODE_OAUTH_TOKEN=tok-123\n")
    app = start(env_file=env_file)
    sheet = app.new_sheet()
    assert app.client.post(f"/api/sheets/{sheet['id']}/ask", {"kind": "check"}).status == 202
    assert _wait_not_working(app, sheet["id"]) == "idle"
    folder = (app.data / "sheets" / sheet["id"]).resolve()
    wall = json.loads((folder / "wall.json").read_text())
    argv, env = wall["argv"], wall["env"]
    config = str(app.root / "claude" / app.data.name)
    pairs = list(zip(argv, argv[1:], argv[2:], strict=False))
    assert ("--bind", str(folder), str(folder)) in pairs
    assert ("--bind", config, config) in pairs
    assert ("--ro-bind", str(claude.resolve()), str(claude.resolve())) in pairs
    for flag in ("--unshare-all", "--die-with-parent", "--new-session"):
        assert flag in argv
    assert "--share-net" not in argv  # its own empty network: out only through the gate
    gate = argv[argv.index("/run/inkpad-gate") - 1]
    assert argv[argv.index(gate) - 1] == "--bind"
    assert ("--tmpfs", "/tmp") in list(itertools.pairwise(argv))  # noqa: S108 - a fresh one
    assert argv[argv.index("--chdir") + 1] == str(folder)
    run = argv[argv.index("--") + 1 :]
    assert run[1:4] == ["-I", "-S", "-c"]  # the relay, which then starts claude
    assert run[5:8] == ["/run/inkpad-gate", str(claude.resolve()), "-p"]
    assert "--restricted" in run
    assert run[run.index("--tools") + 1] == "Read,Glob,Grep,Write,Edit"
    # On a pipe, never in the environment: /proc/self/environ is readable inside the wall.
    assert wall["token"] == "tok-123"  # noqa: S105 - a stand-in
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["CLAUDE_CONFIG_DIR"] == config
    assert env["HOME"] == config
    assert "INKPAD_SERVER_ONLY" not in env
    assert "OTHER" not in env
    assert env["INKPAD_SHEET"] == sheet["id"]
    assert "tok-123" not in json.dumps(argv) + json.dumps(env)


def test_without_bubblewrap_the_run_fails_and_claude_never_starts(
    start: Callable[..., App],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    _tool(tools, "claude", f"#!{PYTHON}\nopen('ran', 'w').close()\n")
    monkeypatch.setenv("PATH", str(tools))
    app = start()
    sheet = app.new_sheet()
    assert app.client.post(f"/api/sheets/{sheet['id']}/ask", {"kind": "check"}).status == 202
    assert _wait_not_working(app, sheet["id"]) == "failed"
    folder = app.data / "sheets" / sheet["id"]
    assert not (folder / "ran").exists()
    (result,) = (folder / "requests").glob("*.result.json")
    assert "bubblewrap" in json.loads(result.read_text())["stderr"]
    assert any("bubblewrap" in r.getMessage() for r in caplog.records)


def test_a_sheets_claude_transcripts_move_into_its_members_claude_folder(
    start: Callable[..., App], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home-claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    app = start()
    sheet = app.new_sheet()
    folder = (app.data / "sheets" / sheet["id"]).resolve()
    old = _project_dir(home / "projects", folder)
    old.mkdir(parents=True)
    (old / "session.jsonl").write_text("{}")
    again = start(app.root)  # the next start of the server
    moved = _project_dir(again.root / "claude" / app.data.name / "projects", folder)
    assert (moved / "session.jsonl").read_text() == "{}"
    assert not old.exists()


def test_a_removed_members_claude_folder_goes_to_the_trash_with_their_space(
    start: Callable[..., App],
) -> None:
    app = start()
    add_member(app.root, "Bo")
    bo = next(m["id"] for m in registry(app.root) if m["name"] == "Bo")
    start(app.root)  # opens Bo's space and Claude folder
    assert (app.root / "claude" / bo).is_dir()
    remove_member(app.root, "Bo")
    assert not (app.root / "claude" / bo).exists()
    assert len(list((app.root / "trash").glob(f"*-claude-{bo}"))) == 1


@pytest.mark.skipif(
    not _bwrap_runs(),
    reason="bubblewrap cannot run here (macOS, or user namespaces blocked): run on the server",
)
def test_a_walled_run_outlives_the_request_thread_that_asked(
    start: Callable[..., App], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # --die-with-parent kills bwrap when the thread that forked it ends (issue 109): the HTTP
    # handler thread ends right after the 202, so the run must be started by a thread that stays.
    tools = tmp_path / "bin"
    tools.mkdir()
    real = shutil.which("bwrap")
    assert real
    (tools / "bwrap").symlink_to(real)
    fake = f"#!{PYTHON}\nimport time\ntime.sleep(1)\nopen('ran', 'w').write('ok')\n"
    _tool(tools, "claude", fake)
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setattr(agent_module, "sandbox", lambda *a: _bind_python(sandbox(*a)))
    app = start()
    sheet = app.new_sheet()
    assert app.agent

    def ask_then_end() -> None:
        assert app.agent
        app.agent.ask(sheet["id"], {"kind": "check"})
        time.sleep(0.5)  # long enough for bubblewrap to arm its death signal, then the thread ends

    asker = threading.Thread(target=ask_then_end)
    asker.start()
    asker.join()
    assert _wait_not_working(app, sheet["id"]) == "idle"
    assert (app.data / "sheets" / sheet["id"] / "ran").read_text() == "ok"


PROBE = """
import json, os, sys
reads, writes = json.loads(sys.argv[1]), json.loads(sys.argv[2])
seen = {}
for path in reads:
    try:
        if os.path.isdir(path):
            seen[path] = sorted(os.listdir(path))
        else:
            open(path, "rb").read(1)
            seen[path] = "read"
    except OSError:
        seen[path] = "refused"
for path in writes:
    try:
        open(path, "w").write("x")
        seen[path] = "written"
    except OSError:
        seen[path] = "refused"
print(json.dumps(seen))
"""


@pytest.mark.skipif(
    not _bwrap_runs(),
    reason="bubblewrap cannot run here (macOS, or user namespaces blocked): run on the server",
)
def test_a_walled_run_reaches_only_its_sheet_folder_and_its_claude_folder(tmp_path: Path) -> None:
    root = tmp_path / "data"
    sheet = root / "spaces" / "a" / "sheets" / "s1"
    other_sheet = root / "spaces" / "a" / "sheets" / "s2"
    other_space = root / "spaces" / "b" / "sheets" / "s3"
    config = root / "claude" / "a"
    for folder in (sheet, other_sheet, other_space, config):
        folder.mkdir(parents=True)
    for folder in (sheet, other_sheet, other_space):
        (folder / "sheet.json").write_text("{}")
    (root / "members.json").write_text("{}")
    env_file = ROOT_DIR / ".env"
    secrets = [
        str(other_sheet / "sheet.json"),
        str(other_space / "sheet.json"),
        str(root / "members.json"),
        str(Path.home()),
        str(ROOT_DIR),
        str(env_file),
        "/etc/passwd",
        "/etc/hostname",
        "/root",
    ]
    blocked = [
        str(other_sheet / "x"),
        str(other_space / "x"),
        str(root / "x"),
        str(Path.home() / "inkpad-wall-probe"),
        "/etc/inkpad-wall-probe",
    ]
    allowed_reads = [str(sheet / "sheet.json"), "/etc/resolv.conf"]
    listings = [str(root), str(root / "spaces"), str(sheet.parent)]
    allowed_writes = [str(sheet / "x"), str(config / "x"), "/tmp/x"]  # noqa: S108
    gate = Gate()
    command = sandbox(
        [
            PYTHON,
            "-I",
            "-c",
            PROBE,
            json.dumps(secrets + allowed_reads + listings),
            json.dumps(blocked + allowed_writes),
        ],
        sheet,
        config,
        gate.path,
    )
    command = _bind_python(command)
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, check=False, env={}, timeout=30
        )
    finally:
        gate.close()
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert {p: seen[p] for p in secrets} == dict.fromkeys(secrets, "refused")
    # The run's /tmp is its own: a write on the way to a folder bound below it stays in there.
    outside_tmp = [p for p in blocked if not p.startswith("/tmp/")]  # noqa: S108
    assert {p: seen[p] for p in outside_tmp} == dict.fromkeys(outside_tmp, "refused")
    assert {p: seen[p] for p in allowed_reads} == dict.fromkeys(allowed_reads, "read")
    assert {p: seen[p] for p in allowed_writes} == dict.fromkeys(allowed_writes, "written")
    # Bubblewrap makes the folders on the way to a bound one, empty: nothing else is in them.
    assert [seen[p] for p in listings] == [["claude", "spaces"], ["a"], ["s1"]]
    for path in blocked:
        assert not Path(path).exists()
    assert (sheet / "x").read_text() == "x"


NET_PROBE = """
import json, os, socket, ssl, sys
seen = {}
def direct(host, port):
    try:
        socket.create_connection((host, port), timeout=5).close()
        return "connected"
    except OSError:
        return "refused"
def through_gate(target, tls=None):
    proxy = os.environ["HTTPS_PROXY"].removeprefix("http://")
    host, port = proxy.rsplit(":", 1)
    conn = socket.create_connection((host, int(port)), timeout=20)
    conn.sendall(f"CONNECT {target} HTTP/1.1\\r\\nHost: {target}\\r\\n\\r\\n".encode())
    answer = conn.recv(1024).split(b"\\r\\n")[0].decode()
    if tls and " 200 " in answer:
        with ssl.create_default_context().wrap_socket(conn, server_hostname=tls) as wrapped:
            answer += " tls " + wrapped.version()
    conn.close()
    return answer
for name, (host, port) in json.loads(sys.argv[1]).items():
    seen[name] = direct(host, port)
try:
    socket.getaddrinfo("api.anthropic.com", 443)
    seen["dns"] = "resolved"
except OSError:
    seen["dns"] = "refused"
for name, target in json.loads(sys.argv[2]).items():
    seen["gate " + name] = through_gate(target)
seen["gate api"] = through_gate("api.anthropic.com:443", tls="api.anthropic.com")
print(json.dumps(seen))
"""


@pytest.mark.skipif(
    not _bwrap_runs(),
    reason="bubblewrap cannot run here (macOS, or user namespaces blocked): run on the server",
)
def test_a_walled_run_reaches_the_api_through_the_gate_and_nothing_local(tmp_path: Path) -> None:
    sheet, config = tmp_path / "sheet", tmp_path / "claude"
    sheet.mkdir()
    config.mkdir()
    gate = Gate()
    with (
        socket.create_server(("127.0.0.1", 0)) as v4,
        socket.create_server(("::1", 0), family=socket.AF_INET6) as v6,
    ):
        direct = {
            "loopback": ["127.0.0.1", v4.getsockname()[1]],
            "loopback v6": ["::1", v6.getsockname()[1]],
            "private": ["192.168.1.1", 80],
            "tailnet": ["100.100.100.100", 53],
            "api": ["api.anthropic.com", 443],
        }
        via_gate = {
            "loopback": f"127.0.0.1:{v4.getsockname()[1]}",
            "private": "10.0.0.1:443",
            "tailnet": "100.100.100.100:443",
        }
        command = sandbox(
            [PYTHON, "-I", "-c", NET_PROBE, json.dumps(direct), json.dumps(via_gate)],
            sheet,
            config,
            gate.path,
        )
        command = _bind_python(command)
        try:
            done = subprocess.run(
                command, capture_output=True, text=True, check=False, env={}, timeout=60
            )
        finally:
            gate.close()
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert {k: v for k, v in seen.items() if not k.startswith("gate ")} == {
        **dict.fromkeys(direct, "refused"),
        "dns": "refused",
    }
    for name in via_gate:
        assert seen[f"gate {name}"].startswith("HTTP/1.1 403"), seen
    assert seen["gate api"].startswith("HTTP/1.1 200"), seen
    assert " tls TLSv1." in seen["gate api"], seen
