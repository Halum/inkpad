"""Transcribe one recording inside the transcriber's wall (agent ADR 0042).

Run as `python -I -S -c <this file> MODEL LANG RECORDING SITE...`: nothing of the repo is bound,
the SITE folders (the server venv's site-packages) are added by hand. Prints one JSON object,
`{text, seconds}`, or only `{seconds}` for a recording longer than the server takes.
"""

import importlib
import json
import os
import resource
import site
import sys

MEMORY = 4 * 1024**3  # RLIMIT_AS: 3 GB in spec #113 failed in mkl_malloc (agent ADR 0042)
LONGEST = 605.0  # seconds; the server fails a longer recording, so it is never transcribed


def main(argv: list[str]) -> None:
    if sys.platform == "linux":  # set before any audio is read; a run cannot raise it again
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    os.nice(10)
    model, lang, recording, *sites = argv
    for folder in sites:
        site.addsitedir(folder)
    whisper = importlib.import_module("faster_whisper")
    engine = whisper.WhisperModel(model, device="cpu", compute_type="int8")
    segments, info = engine.transcribe(recording, language=lang, vad_filter=False)
    seconds = round(float(info.duration), 2)
    if seconds > LONGEST:  # decoded to measure it, but never transcribed
        print(json.dumps({"seconds": seconds}))
        return
    text = " ".join(part.text.strip() for part in segments)
    print(json.dumps({"text": text.strip(), "seconds": seconds}))


if __name__ == "__main__":
    main(sys.argv[1:])
