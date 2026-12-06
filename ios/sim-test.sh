#!/bin/sh
# Runs the shell's UI test matrix on the iPad simulator against a scratch Ink Pad server (agent ADR 0030, docs/ios-shell.md).
# Needs the iOS simulator runtime and the repo's .venv. Never touches a real iPad. Extra arguments go to xcodebuild
# (for example -only-testing:InkPadUITests/InkPadUITests/testFingerSwipeScrollsASheet).
set -eu
cd "$(dirname "$0")/.."
PORT=${SIM_PORT:-18000}
WS_PORT=${SIM_WS_PORT:-18001}
DEVICE=${SIM_DEVICE:-iPad Pro 11-inch (M1)}
DATA=$(mktemp -d)
# a key makes the Ask Claude controls appear; no agent command ever runs in these tests
INKPAD_PORT=$PORT INKPAD_WS_PORT=$WS_PORT INKPAD_DATA=$DATA INKPAD_HOST=127.0.0.1 INKPAD_AGENT_KEY=simulator-test-key-0123456789 ./run &
SERVER=$!
trap 'kill $SERVER 2>/dev/null; rm -r "$DATA"' EXIT
until curl -sf "http://127.0.0.1:$PORT/api/config" >/dev/null; do sleep 0.5; done
# a sheet with an audio item for the audio test
ID=$(curl -s -X POST -H 'Content-Type: application/json' -d '{"name":"Audio"}' "http://127.0.0.1:$PORT/api/sheets" | python3 -c 'import sys, json; print(json.load(sys.stdin)["id"])')
PAGE=$(ls "$DATA/sheets/$ID" | sed -n 's/\.ink\.json$//p;s/\.png$//p' | head -1)
[ -n "$PAGE" ] || PAGE=$(python3 -c "import json; print(json.load(open('$DATA/sheets/$ID/sheet.json'))['pages'][0]['id'])")
cp tests/fixtures/tone.mp3 "$DATA/sheets/$ID/audio-a00000000001.mp3"
printf '{"items":[{"id":"a00000000001","page":"%s","x":300,"y":400}]}' "$PAGE" > "$DATA/sheets/$ID/.tmp-audio.json"
mv "$DATA/sheets/$ID/.tmp-audio.json" "$DATA/sheets/$ID/audio.json"
export TEST_RUNNER_INKPAD_SERVER="http://127.0.0.1:$PORT" TEST_RUNNER_INKPAD_AUDIO_SHEET="$ID" TEST_RUNNER_INKPAD_DATA="$DATA"
xcodebuild test -project ios/InkPad.xcodeproj -scheme InkPadUITests -sdk iphonesimulator \
  -destination "platform=iOS Simulator,name=$DEVICE" -derivedDataPath ios/build CODE_SIGNING_ALLOWED=NO "$@"
