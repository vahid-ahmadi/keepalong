#!/usr/bin/env bash
# Builds Keepalong.app, with its widget, without Xcode:  menubar/build.sh PATH/Keepalong.app
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$1"
TARGET="$(uname -m)-apple-macos14.4"
W="$APP/Contents/PlugIns/KeepalongWidget.appex/Contents"
rm -rf "$APP/Contents/PlugIns" "$APP/Contents/Resources"  # nothing left over from an older version
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$W/MacOS"
swiftc -O -parse-as-library -target "$TARGET" -o "$APP/Contents/MacOS/Keepalong" "$HERE"/*.swift &
swiftc -O -parse-as-library -application-extension -target "$TARGET" -Xlinker -e -Xlinker _NSExtensionMain \
  -o "$W/MacOS/KeepalongWidget" "$HERE/widget/Widget.swift" &
wait %1; wait %2
cp "$HERE/Info.plist" "$APP/Contents/Info.plist"
cp "$HERE/widget/Info.plist" "$W/Info.plist"
cp "$HERE"/icon/*.svg "$HERE"/icon/*.icns "$APP/Contents/Resources/" 2>/dev/null || true
# macOS 14+ loads a widget only if it says which SDK built it; Xcode normally adds these.
SDK="$(xcrun --show-sdk-version)"
for P in "$APP/Contents/Info.plist" "$W/Info.plist"; do
  for KV in "DTPlatformName macosx" "DTPlatformVersion $SDK" "DTSDKName macosx$SDK"; do
    plutil -replace "${KV% *}" -string "${KV#* }" "$P"
  done
done
codesign -s - -f --options runtime --entitlements "$HERE/widget/widget.entitlements" "$APP/Contents/PlugIns/KeepalongWidget.appex" 2>/dev/null
codesign -s - -f --options runtime --entitlements "$HERE/app.entitlements" "$APP" 2>/dev/null
codesign --verify --deep --strict "$APP"
