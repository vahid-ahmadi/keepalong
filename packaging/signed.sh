#!/usr/bin/env bash
# Says how a finished app is signed, and fails if a part of it is not right:  packaging/signed.sh Keepalong.app [Keepalong.dmg]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$1"
DMG="${2:-}"
RT="$APP/Contents/Resources/runtime"
BAD=0
bad() { echo "BAD  $*"; BAD=1; }

plutil -lint -s "$HERE"/entitlements/*.plist "$HERE"/../menubar/app.entitlements "$HERE"/../menubar/widget/widget.entitlements
INFO="$(codesign -dvv "$RT/bin/capture" 2>&1)"
TEAM="$(sed -n 's/^TeamIdentifier=//p' <<< "$INFO")"
[ "$TEAM" != "not set" ] || TEAM=""
HARD=""
if grep -Eq 'flags=.*runtime' <<< "$INFO"; then HARD=1; fi
if [ -n "${KEEPALONG_HARDENED:-}" ] && [ -z "$HARD" ]; then bad "the hardened runtime is off"; fi
if [ -n "${KEEPALONG_REQUIRE_NOTARY:-}" ] && [ -z "$TEAM" ]; then bad "not signed with a Developer ID"; fi

N=0
FILES="$("$HERE/sign.sh" --list "$APP")"
while IFS= read -r F; do
  N=$((N + 1))
  codesign --verify --strict "$F" || bad "$F: no valid signature"
  [ -n "$HARD" ] || continue
  INFO="$(codesign -dvv "$F" 2>&1)" || true
  grep -Eq 'flags=.*runtime' <<< "$INFO" || bad "$F: the hardened runtime is off"
  [ -n "$TEAM" ] || continue
  grep -q "^TeamIdentifier=$TEAM\$" <<< "$INFO" || bad "$F: signed by someone else"
  grep -q '^Timestamp=' <<< "$INFO" || bad "$F: no secure timestamp"
done <<< "$FILES"

# Without these macOS gives the recorder silence, and never asks.
SAYS="$(otool -P "$RT/bin/capture")"
for K in NSMicrophoneUsageDescription NSAudioCaptureUsageDescription; do
  grep -q "$K" <<< "$SAYS" || bad "capture: $K is missing"
done
has() { # file, right
  local R
  R="$(codesign -d --entitlements - --xml "$1" 2>/dev/null)" || true
  grep -q "<key>$2</key><true/>" <<< "$R" || bad "$1: $2 is missing"
}
if [ -n "$HARD" ]; then
  has "$RT/bin/capture" com.apple.security.device.audio-input
  has "$RT/python/bin/python3" com.apple.security.device.audio-input
  has "$RT/python/bin/python3" com.apple.security.cs.disable-library-validation
  has "$RT/bin/tiny" com.apple.security.cs.allow-jit
fi

# The words matter, not the exit code: a Mac with these checks turned off accepts everything.
apple() { # file, how to look at it
  local F="$1" R; shift
  R="$(spctl -a "$@" -vv "$F" 2>&1)" || true
  grep -q '^source=Notarized Developer ID' <<< "$R" || bad "macOS would warn: $R"
  xcrun stapler validate "$F" || bad "$F: Apple's answer is not attached"
}
if [ -n "$TEAM" ]; then
  apple "$APP" -t exec
  [ -z "$DMG" ] || apple "$DMG" -t open --context context:primary-signature
else
  echo "NOTE signed only for the Mac that built it: macOS warns people who download it"
fi
[ "$BAD" = 0 ] || exit 1
echo "ok  $N programs and libraries are signed${HARD:+, with the hardened runtime}${TEAM:+, by $TEAM}"
