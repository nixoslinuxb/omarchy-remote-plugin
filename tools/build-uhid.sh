#!/usr/bin/env bash
# Builds the fast-input helper (UHID mouse + keyboard) from UhidServer.java.
# The plugin does the same at runtime with the computer's javac + Android SDK
# d8; this script is for testing the helper by hand.
# Usage: tools/build-uhid.sh [output.dex]
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
out="${1:-$here/omarchy-uhid.dex}"
sdk="${ANDROID_HOME:-$HOME/sdk}"
jar="$(ls "$sdk"/platforms/android-*/android.jar | sort -V | tail -1)"
d8="$(ls "$sdk"/build-tools/*/d8 | sort -V | tail -1)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
javac -source 8 -target 8 -nowarn -cp "$jar" -d "$tmp" "$here/UhidServer.java"
"$d8" --output "$tmp" --min-api 36 --lib "$jar" "$tmp"/UhidServer*.class
cp "$tmp/classes.dex" "$out"
echo "built $out ($(stat -c%s "$out") bytes)"
