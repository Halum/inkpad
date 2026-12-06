#!/bin/sh
# Builds the Ink Pad iPad app for the iOS simulator from a clean checkout (agent ADR 0030).
# Settings come from ios/Local.xcconfig when it exists (copy Local.xcconfig.example), else the defaults in Config/Shared.xcconfig.
# Output: ios/build/ (git-ignored). For a real iPad build in Xcode with your Personal Team instead.
set -eu
cd "$(dirname "$0")"
exec xcodebuild -project InkPad.xcodeproj -scheme InkPad -configuration Debug \
  -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath build -quiet CODE_SIGNING_ALLOWED=NO build "$@"
