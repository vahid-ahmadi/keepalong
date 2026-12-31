#!/bin/bash
# Runs inside Keepalong.app, on its first launch and after an update. It puts the recorder in
# ~/Library/Application Support/keepalong and starts it. Recordings and settings are never touched.
set -euo pipefail
RES="$(cd "$(dirname "$0")" && pwd)"
APP="$(cd "$RES/../.." && pwd)"
HOME_DIR="${KEEPALONG_HOME:-$HOME/Library/Application Support/keepalong}"
BUILD="$(/usr/libexec/PlistBuddy -c "Print KeepalongBuild" "$APP/Contents/Info.plist")"

KA="$HOME_DIR/runtime/python/bin/keepalong"
[ -x "$KA" ] || KA="$HOME/.local/bin/keepalong"
if [ -x "$KA" ] && "$KA" status 2>/dev/null | grep -Eq '"recording": *true|"job": *"Starting\.|: *"(finishing|transcribing|writing)'; then
  echo "Keepalong is recording, or still writing a recording down. Stop the recording, wait a minute, then open Keepalong again."
  exit 1
fi

mkdir -p "$HOME_DIR/bin" "$HOME/.local/bin"
rm -rf "${HOME_DIR:?}/runtime.new" "${HOME_DIR:?}/runtime.old"
/usr/bin/ditto "$RES/runtime" "$HOME_DIR/runtime.new"
# You allowed the app in System Settings; its parts carry the same mark from the download.
/usr/bin/xattr -dr com.apple.quarantine "$HOME_DIR/runtime.new" 2>/dev/null || true

if [ -d "$HOME_DIR/runtime" ]; then mv "$HOME_DIR/runtime" "$HOME_DIR/runtime.old"; fi
mv "$HOME_DIR/runtime.new" "$HOME_DIR/runtime"

# A helper is replaced only when it changed: a new one makes macOS ask for permission again.
for H in capture screen speech tiny whisper-server; do
  FROM="$HOME_DIR/runtime/bin/$H"
  if [ ! -x "$HOME_DIR/bin/$H" ] || ! cmp -s "$FROM.source" "$HOME_DIR/bin/$H.sha256"; then
    cp "$FROM" "$HOME_DIR/bin/$H.new"
    mv "$HOME_DIR/bin/$H.new" "$HOME_DIR/bin/$H"
    cp "$FROM.source" "$HOME_DIR/bin/$H.sha256"
  fi
done

KA="$HOME_DIR/runtime/python/bin/keepalong"
"$KA" init --fresh --capture-bin "$HOME_DIR/bin/capture" --screen-bin "$HOME_DIR/bin/screen" \
  --speech-bin "$HOME_DIR/bin/speech" --tiny-bin "$HOME_DIR/bin/tiny" --whisper-server "$HOME_DIR/bin/whisper-server"
if [ -z "${KEEPALONG_NO_SERVICE:-}" ]; then # set in tests: leave this Mac's own recorder alone
  ln -sf "$KA" "$HOME/.local/bin/keepalong"
  ln -sf "$KA-mcp" "$HOME/.local/bin/keepalong-mcp"
  "$KA" service install # stops the old recorder first
  "$KA" menubar login --app "$APP"
  PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
  # In the background: the app opens only when this script has ended, and an agent can be slow, or hang.
  # macOS has no timeout command, but an alarm set in perl goes on in the program it becomes.
  limit() { /usr/bin/perl -e 'alarm shift; exec @ARGV' 30 "$@"; }
  {
    command -v claude && { limit claude mcp remove -s user keepalong || true; [ -x "$KA" ] && limit claude mcp add -s user keepalong -- "$KA-mcp"; }
  } >/dev/null 2>&1 &
  {
    command -v codex && { limit codex mcp remove keepalong || true; [ -x "$KA" ] && limit codex mcp add keepalong -- "$KA-mcp"; }
  } >/dev/null 2>&1 &
fi
rm -rf "${HOME_DIR:?}/runtime.old"
echo "$BUILD" > "$HOME_DIR/runtime/version"
