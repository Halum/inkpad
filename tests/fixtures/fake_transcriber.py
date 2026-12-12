"""Stand-in for the transcriber in tests: argv is MODE GATE LANG RECORDING.

ok prints a transcript naming the language and the recording's size; fail exits 1; garbage
prints no JSON; long reports 700 s; hold appends its pid to GATE.pids and waits until GATE
exists, then answers like ok; sleep waits until it is killed.
"""

import json
import os
import sys
import time
from pathlib import Path

mode, gate, lang, recording = sys.argv[1:5]
while mode == "sleep":
    time.sleep(1)
if mode == "hold":
    with Path(gate + ".pids").open("a") as pids:
        pids.write(f"{os.getpid()}\n")
    while not Path(gate).exists():
        time.sleep(0.05)
if mode == "fail":
    print("the model crashed", file=sys.stderr)
    sys.exit(1)
if mode == "garbage":
    print("not json")
    sys.exit(0)
seconds = 700.0 if mode == "long" else 3.5
size = Path(recording).stat().st_size
print(json.dumps({"text": f" {lang} {size} bytes ", "seconds": seconds}))
