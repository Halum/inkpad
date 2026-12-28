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
# no agent command ever runs in these tests
INKPAD_PORT=$PORT INKPAD_WS_PORT=$WS_PORT INKPAD_DATA=$DATA INKPAD_HOST=127.0.0.1 ./run &
SERVER=$!
trap 'kill $SERVER 2>/dev/null; rm -r "$DATA"' EXIT
until curl -sf "http://127.0.0.1:$PORT/login.js" >/dev/null; do sleep 0.5; done
# the scratch server's admin key and a session for this script's own calls
KEY=$(cat "$DATA/first-admin-key.txt")
JAR="$DATA/.cookies"
curl -sf -c "$JAR" -X POST -H 'Content-Type: application/json' -d "{\"key\":\"$KEY\"}" "http://127.0.0.1:$PORT/api/login" >/dev/null
SPACE=$(ls -d "$DATA"/spaces/*)
# a sheet with an audio item for the audio test
ID=$(curl -s -b "$JAR" -X POST -H 'Content-Type: application/json' -d '{"name":"Audio"}' "http://127.0.0.1:$PORT/api/sheets" | python3 -c 'import sys, json; print(json.load(sys.stdin)["id"])')
PAGE=$(ls "$SPACE/sheets/$ID" | sed -n 's/\.ink\.json$//p;s/\.png$//p' | head -1)
[ -n "$PAGE" ] || PAGE=$(python3 -c "import json; print(json.load(open('$SPACE/sheets/$ID/sheet.json'))['pages'][0]['id'])")
cp tests/fixtures/silence.mp3 "$SPACE/sheets/$ID/audio-a00000000001.mp3"
printf '{"items":[{"id":"a00000000001","page":"%s","x":300,"y":400}]}' "$PAGE" > "$SPACE/sheets/$ID/.tmp-audio.json"
mv "$SPACE/sheets/$ID/.tmp-audio.json" "$SPACE/sheets/$ID/audio.json"
# a recorder on the same page for the recorder test (#118), well below the audio bar
printf '{"items":[{"id":"b00000000001","page":"%s","x":300,"y":700,"label":"Frage 1","lang":"de"}]}' "$PAGE" > "$SPACE/sheets/$ID/.tmp-recorders.json"
mv "$SPACE/sheets/$ID/.tmp-recorders.json" "$SPACE/sheets/$ID/recorders.json"
export TEST_RUNNER_INKPAD_SERVER="http://127.0.0.1:$PORT" TEST_RUNNER_INKPAD_AUDIO_SHEET="$ID" TEST_RUNNER_INKPAD_DATA="$DATA" TEST_RUNNER_INKPAD_KEY="$KEY" TEST_RUNNER_INKPAD_SPACE="$SPACE"
xcodebuild test -project ios/InkPad.xcodeproj -scheme InkPadUITests -sdk iphonesimulator \
  -destination "platform=iOS Simulator,name=$DEVICE" -derivedDataPath ios/build -resultBundlePath "$DATA/result.xcresult" \
  CODE_SIGNING_ALLOWED=NO "$@"
# xcodebuild calls a run with no tests, or with skipped ones, a success
xcrun xcresulttool get test-results summary --path "$DATA/result.xcresult" | python3 -c '
import json, sys
s = json.load(sys.stdin)
print("sim-test:", s["passedTests"], "passed,", s["skippedTests"], "skipped,", s["failedTests"], "failed")
sys.exit("sim-test: FAILED, no test ran or some were skipped" if not s["passedTests"] or s["skippedTests"] else 0)'
