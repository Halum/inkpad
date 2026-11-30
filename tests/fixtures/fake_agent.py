"""Stand-in for the agent command in tests: it obeys the note of the request it was started for."""

import json
import os
import sys
import time
from pathlib import Path

request = json.loads(Path(os.environ["INKPAD_REQUEST"]).read_text())
note = request.get("note") or ""
Path("ran.json").write_text(
    json.dumps({"cwd": str(Path.cwd()), "prompt": sys.argv[1], "sheet": os.environ["INKPAD_SHEET"]})
)
if note.startswith("wait:"):  # hold the run until the test creates this file
    while not Path(note[5:]).exists():
        time.sleep(0.02)
if note == "fail":
    sys.stderr.write("plan limit reached\n")
    sys.exit(3)
if note == "hang":
    time.sleep(60)
page = request.get("page") or json.loads(Path("sheet.json").read_text())["pages"][0]["id"]
label = {"kind": "label", "x": 100, "y": 200, "text": "checked", "size": 32}
Path(".tmp-marks.json").write_text(json.dumps({"pages": {page: [label]}}))
Path(".tmp-marks.json").rename("marks.json")
