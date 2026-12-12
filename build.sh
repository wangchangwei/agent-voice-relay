#!/bin/sh
set -eu
cd "$(dirname "$0")"
root=$PWD
app="$root/Agent 语音转接.app"
stage=$(mktemp -d "$root/.build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT HUP INT TERM
bundle="$stage/Agent 语音转接.app"
test ! -e "$app" || { echo 'App already exists. Move it aside or build from a fresh checkout.' >&2; exit 1; }
mkdir -p "$bundle/Contents/MacOS" workspace
cp Info.plist "$bundle/Contents/Info.plist"
export PYTHONDONTWRITEBYTECODE=1
/opt/homebrew/bin/python3 -m unittest -q
xcrun swiftc -target arm64-apple-macosx26.0 Logic.swift Voice.swift LocalChat.swift RelayJobs.swift -o "$bundle/Contents/MacOS/LocalVoice"
codesign --sign - --force "$bundle"
codesign --verify --strict "$bundle"
"$bundle/Contents/MacOS/LocalVoice" --test-relay
mv "$bundle" "$app"
echo "Built: $app"
