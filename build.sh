#!/bin/sh
set -eu
cd "$(dirname "$0")"
root=$PWD
python=${RELAY_PYTHON_BIN:-/opt/homebrew/bin/python3}
usage() { echo "Usage: $0 [--beta]" >&2; exit 2; }
test "$#" -le 1 || usage
case "${1-}" in
    "") beta=false; runtime="$root"; name="Agent 语音转接" ;;
    --beta) beta=true; runtime="$root/.relay-beta"; name="Agent 语音转接 Beta" ;;
    *) usage ;;
esac
app="$runtime/$name.app"
if "$beta"; then
    test ! -e "$runtime" && test ! -L "$runtime" || {
        echo 'Beta output already exists. Keep it or use a fresh checkout.' >&2
        exit 1
    }
else
    test ! -e "$app" && test ! -L "$app" || {
        echo 'App already exists. Move it aside or build from a fresh checkout.' >&2
        exit 1
    }
fi
stage=$(mktemp -d "$root/.build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT HUP INT TERM
bundle="$stage/$name.app"
mkdir -p "$bundle/Contents/MacOS"
cp Info.plist "$bundle/Contents/Info.plist"
if "$beta"; then
    "$python" - "$bundle/Contents/Info.plist" "$name" <<'PY'
import plistlib
from pathlib import Path
import sys

path = Path(sys.argv[1])
info = plistlib.loads(path.read_bytes())
info["CFBundleIdentifier"] += ".beta"
info["CFBundleName"] = sys.argv[2]
path.write_bytes(plistlib.dumps(info))
PY
    cp broker.py "$stage/broker.py"
    mkdir "$stage/workspace"
fi
export PYTHONDONTWRITEBYTECODE=1
"$python" -m unittest -q
xcrun clang -target arm64-apple-macosx26.0 -c RelayTiming.c -o "$stage/RelayTiming.o"
xcrun swiftc -import-objc-header RelayTiming.h -target arm64-apple-macosx26.0 Logic.swift WindowCloseRules.swift Voice.swift LocalChat.swift RelayJobs.swift StatusItem.swift "$stage/RelayTiming.o" -o "$bundle/Contents/MacOS/LocalVoice"
codesign --sign - --force "$bundle"
codesign --verify --strict "$bundle"
"$bundle/Contents/MacOS/LocalVoice" --test-relay
if "$beta"; then
    mkdir -m 700 "$runtime"
    mv "$stage/broker.py" "$stage/workspace" "$runtime/"
else
    mkdir -p "$runtime/workspace"
fi
mv "$bundle" "$app"
echo "Built: $app"
