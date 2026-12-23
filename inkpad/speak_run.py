"""Say one sound's words with Microsoft's online voices (agent ADR 0073).

Run as `python -I speak_run.py LANG` with the words on stdin; the MP3 goes to stdout. Its stderr
names only the kind of a failure: a library's own message may quote the words.
"""

import importlib
import signal
import sys

VOICES = {"de": "de-DE-ChristophNeural", "en": "en-GB-OliverNeural"}
RATE = "-12%"
LIFE = 25  # seconds; the server kills a run sooner, this ends one whose server died
FAILED = "speak_run failed: "


def main(argv: list[str]) -> int:
    signal.alarm(LIFE)
    try:
        words = sys.stdin.buffer.read().decode()
        edge = importlib.import_module("edge_tts")
        for chunk in edge.Communicate(words, VOICES[argv[0]], rate=RATE).stream_sync():
            if chunk["type"] == "audio":
                sys.stdout.buffer.write(chunk["data"])
        sys.stdout.buffer.flush()
    except Exception as exc:  # whatever it is, only its type may be told
        print(FAILED + type(exc).__name__, file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
