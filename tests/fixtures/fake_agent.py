"""Stand-in for the agent command in tests: it obeys the note of the request it was started for."""

import json
import os
import shutil
import socket
import sys
import time
from pathlib import Path

request = json.loads(Path(os.environ["INKPAD_REQUEST"]).read_text())
note = request.get("note") or ""
Path("ran.json").write_text(
    json.dumps(
        {
            "cwd": str(Path.cwd()),
            "pid": os.getpid(),
            "prompt": sys.argv[1],
            "sheet": os.environ["INKPAD_SHEET"],
            "session": os.environ.get("INKPAD_SESSION"),
            "resume": os.environ.get("INKPAD_RESUME"),
        }
    )
)
if os.environ.get("INKPAD_FAKE_STDOUT"):  # the agent's final answer, as claude -p prints it
    sys.stdout.write(os.environ["INKPAD_FAKE_STDOUT"])
    sys.stdout.flush()
gate = Path(note[5:]) if note.startswith("wait:") else None
if os.environ.get("INKPAD_FAKE_GATE"):  # the page sends no note: the test names the gate here
    gate = Path(os.environ["INKPAD_FAKE_GATE"])
while gate and not gate.exists():  # hold the run until the test creates this file
    time.sleep(0.02)
if note == "failafter":  # writes the temp marks and then fails: the server must not apply them
    Path(".tmp-marks.json").write_text(json.dumps({"pages": {}}))
    sys.stderr.write("died\n")
    sys.exit(3)
if note == "fail" or os.environ.get("INKPAD_FAKE_FAIL"):
    sys.stderr.write("plan limit reached\n")
    sys.exit(3)
if note == "hang":
    time.sleep(60)
if note == "quiet":  # a run that writes nothing
    sys.exit(0)
if note.startswith("plant:"):  # leaves a link, FIFO or socket in its folder and ends well
    kind, name, target = note[6:].split(":", 2)
    if Path(name).is_dir() and not Path(name).is_symlink():
        shutil.rmtree(name)
    if kind in ("link", "member"):
        Path(name).symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(name)
    else:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(name)
    sys.exit(0)
for prefix, code in (("changes:", 0), ("failchanges:", 3)):  # make and update: ask for changes
    if note.startswith(prefix):
        Path(".tmp-changes.json").write_text(Path(note[len(prefix) :]).read_text())
        sys.exit(code)
page = request.get("page") or json.loads(Path("sheet.json").read_text())["pages"][0]["id"]
label = {"kind": "label", "x": 100, "y": 200, "text": "checked", "size": 32}
Path(".tmp-marks.json").write_text(json.dumps({"pages": {page: [label]}}))
