#!/usr/bin/env bash
# Tries a finished Keepalong.zip on this Mac as a new user would, in a home folder of its own:  packaging/check.sh Keepalong.zip [Keepalong.dmg]
# Sets up, draws every window, and writes down a spoken sentence with each speech model this macOS has. Nothing is played.
# KEEPALONG_HARDENED=1 or KEEPALONG_REQUIRE_NOTARY=1, as given to build.sh, makes it fail if the app is not signed that way.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DMG="${2:-}"
ZIP="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
HOME="$(mktemp -d /tmp/ka.XXXXXX)"  # a short path: macOS limits the length of a socket's name
export HOME KEEPALONG_NO_SERVICE=1
unset KEEPALONG_HOME
A="$HOME/Library/Application Support/keepalong"
KA="$A/runtime/python/bin/keepalong"
MAC="$(sw_vers -productVersion)"
DAEMON=""
trap '[ -z "$DAEMON" ] || kill $DAEMON 2>/dev/null || true' EXIT
echo "macOS $MAC, $(uname -m)"

mkdir "$HOME/Applications" "$HOME/pictures"
ditto -xk "$ZIP" "$HOME/Applications"
APP="$HOME/Applications/Keepalong.app"
codesign --verify --deep --strict "$APP"
"$HERE/signed.sh" "$APP" ${DMG:+"$DMG"}
"$APP/Contents/MacOS/Keepalong" --snapshot "$HOME/pictures"
[ -s "$HOME/pictures/ready.png" ]
echo "ok  the app opens and draws its windows"

bash "$APP/Contents/Resources/setup.sh"
"$KA" doctor || true  # no agent and no service here
echo "ok  set up"

# Every helper loads on this macOS. A library or function that is missing ends a program with a signal (128 or more).
for H in capture screen speech tiny whisper-server; do
  CODE=0
  "$A/bin/$H" --help > "$HOME/$H.log" 2>&1 & P=$!
  for _ in $(seq 20); do kill -0 $P 2>/dev/null || break; sleep 0.25; done
  if kill $P 2>/dev/null; then wait $P || true; else wait $P || CODE=$?; fi
  if [ "$CODE" -ge 128 ] || grep -q "dyld" "$HOME/$H.log"; then cat "$HOME/$H.log"; echo "$H does not run on macOS $MAC"; exit 1; fi
done
RIGHTS="$(codesign -d --entitlements - --xml "$A/bin/tiny" 2>/dev/null)" || true
grep -q allow-jit <<< "$RIGHTS" || { echo "tiny may not compile code, so it would be too slow"; exit 1; }
echo "ok  helpers load"

say -o "$HOME/talk.wav" --data-format=LEI16@16000 "The central bank raised interest rates again. Households are saving more than last year."
plutil -replace daemon_port -integer 8797 "$A/config.json" -o "$A/config.json"
plutil -replace auto_summarize -bool false "$A/config.json" -o "$A/config.json"
"$KA" daemon > "$HOME/daemon.log" 2>&1 & DAEMON=$!
sleep 3

heard() { # model
  "$KA" transcribe "$HOME/talk.wav" --title "$1" > /dev/null
  for _ in $(seq 120); do
    if grep -qs "Stopped" "$HOME"/Meetings/*"$1"/transcript.txt; then break; fi
    sleep 1
  done
  cat "$HOME"/Meetings/*"$1"/transcript.txt
  grep -qi "interest rates" "$HOME"/Meetings/*"$1"/transcript.txt || { tail -30 "$HOME/daemon.log"; echo "$1 wrote nothing useful on macOS $MAC"; exit 1; }
  echo "ok  $1"
}
if [ "${MAC%%.*}" -ge 26 ]; then
  [ "$("$KA" model)" = apple ]
  if "$A/bin/speech" get en 2> "$HOME/get.log"; then
    heard apple
  elif [ "$(sysctl -n kern.hv_vmm_present)" = 1 ]; then  # a virtual Mac, as on GitHub, can't always get Apple's models
    cat "$HOME/get.log"
    echo "NOT TESTED: Apple's speech model, which this virtual Mac could not download"
  else
    cat "$HOME/get.log"
    exit 1
  fi
fi
"$KA" model small > /dev/null
for _ in $(seq 180); do [ "$("$KA" model)" = small ] && break; sleep 1; done
heard small
echo "Keepalong works on macOS $MAC"
