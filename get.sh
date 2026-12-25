#!/usr/bin/env bash
# Installs or updates Keepalong with one line in Terminal:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/vahid-ahmadi/keepalong/main/get.sh)"
# It downloads the ready-made app from GitHub and opens it. Nothing else is needed. To build it yourself, use install.sh.
set -euo pipefail

ZIP="${KEEPALONG_ZIP:-https://github.com/vahid-ahmadi/keepalong/releases/latest/download/Keepalong.zip}"

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

[ "$(uname)" = "Darwin" ] || die "Keepalong is a Mac app."
[ "$(uname -m)" = "arm64" ] || die "The ready-made app needs Apple silicon. On an Intel Mac, build it: see the README."
[ "$(printf '%s\n' 14.4 "$(sw_vers -productVersion)" | sort -V | head -1)" = "14.4" ] || die "Keepalong needs macOS 14.4 or later."

KA="$HOME/.local/bin/keepalong"
if [ -x "$KA" ] && "$KA" status 2>/dev/null | grep -Eq '"recording": *true|: *"(finishing|transcribing|writing)'; then
  die "Keepalong is recording, or still writing a recording down. Stop the recording, wait a minute, then run this again."
fi

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP:?}"' EXIT
say "Downloading Keepalong"
curl -fL --progress-bar -o "$TMP/Keepalong.zip" "$ZIP"
/usr/bin/ditto -xk "$TMP/Keepalong.zip" "$TMP/new"
/usr/bin/codesign --verify --deep "$TMP/new/Keepalong.app" || die "The download was damaged. Try again."

# Where it is now, else Applications.
APPS="${KEEPALONG_APPS:-}"
if [ -z "$APPS" ]; then
  if [ -d "$HOME/Applications/Keepalong.app" ] || [ ! -w /Applications ]; then APPS="$HOME/Applications"; else APPS="/Applications"; fi
fi
mkdir -p "$APPS"
say "Installing in $APPS"
osascript -e 'tell application id "local.keepalong.menubar" to quit' >/dev/null 2>&1 || true
# Until the old one has closed, macOS would send the new one's opening to it.
for _ in $(seq 50); do pgrep -xU "$(id -u)" Keepalong >/dev/null || break; sleep 0.1; done
if [ -d "$APPS/Keepalong.app" ]; then mv "$APPS/Keepalong.app" "$TMP/old.app"; fi
mv "$TMP/new/Keepalong.app" "$APPS/Keepalong.app"
[ -n "${KEEPALONG_NO_OPEN:-}" ] || open "$APPS/Keepalong.app"
say "Done. Keepalong opens its window. No icon in the menu bar? It may be full: open Keepalong from Applications."
