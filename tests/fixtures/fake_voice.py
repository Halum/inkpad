"""Stand-in for the text-to-speech voice in tests: argv is GATE LANG, the words come on stdin.

Appends { lang, text, argv, env, pid } to GATE.calls as one JSON line, then waits while GATE.hold
exists. What it says decides the rest: "fail" quotes the words on stderr and exits 1, "hang" waits
until it is killed, "silent" and "closed" end like speak_run.py when the service gives no audio
for the words or closes the connection, "empty", "garbage" and "huge" print no usable MP3, "clip"
prints a real one, anything else prints an MP3 header with the language and the words behind it.
"""

import json
import os
import sys
import time
from pathlib import Path

gate, lang = sys.argv[1:3]
text = sys.stdin.buffer.read().decode()
call = {"lang": lang, "text": text, "argv": sys.argv[1:], "env": dict(os.environ)}
with Path(gate + ".calls").open("a") as calls:
    calls.write(json.dumps(call | {"pid": os.getpid()}) + "\n")
while Path(gate + ".hold").exists() or text.startswith("hang"):
    time.sleep(0.02)
if text.startswith("fail"):
    print(f"cannot say {text}", file=sys.stderr)
    sys.exit(1)
for word, kind in (("silent", "NoAudioReceived"), ("closed", "ConnectionClosedBeforeAudio")):
    if text.startswith(word):
        print(f"speak_run failed: {kind}", file=sys.stderr)
        sys.exit(1)
out = b"ID3" + f"{lang} {text}".encode()
if text.startswith("empty"):
    out = b""
elif text.startswith("garbage"):
    out = b"<html>no</html>"
elif text.startswith("huge"):
    out = b"ID3" + bytes(2 * 1024 * 1024)
elif text.startswith("clip"):
    out = (Path(__file__).parent / "silence.mp3").read_bytes()
sys.stdout.buffer.write(out)
