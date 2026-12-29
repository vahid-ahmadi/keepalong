#!/usr/bin/env bash
# keepalong installer (macOS). Run from the repo:  ./install.sh
#
#   --model NAME     Use this Whisper model, downloaded if needed: large-v3-turbo-q5_0 (100 languages, 574 MB),
#                    small-q5_1 (190 MB), or small.en or base.en (English only). Without this option, a first
#                    install uses the speech model built into macOS 26, and an update keeps what you have.
#   --no-service     don't install the launchd background agent
#   --no-claude      don't register the MCP server with Claude Code
#   --no-codex       don't register the MCP server with Codex
#   --no-menubar     don't add the menu bar app and widget
#   --siri           add "Start", "Stop" and "Ask Keepalong" apps for Siri and Spotlight
#   --dev            install the CLI in editable mode (code runs from this folder)
#
# For a ready-made app without any of this, see get.sh. This one builds everything here.
# Installs: whisper.cpp (Homebrew, only for a Whisper model), uv, the keepalong CLI (~/.local/bin, a copy, so
# the background agent never runs code from ~/Documents), the Swift audio helper,
# a Whisper model, a launchd agent, and the MCP server for Claude Code.
# Nothing is recorded until you (or your AI) start a recording.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="${KEEPALONG_HOME:-$HOME/Library/Application Support/keepalong}"
MODEL_NAME=""
SERVICE=1
CLAUDE=1
CODEX=1
MENUBAR=1
SIRI=0
EDITABLE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL_NAME="$2"; shift ;;
    --no-service) SERVICE=0 ;;
    --no-claude) CLAUDE=0 ;;
    --no-codex) CODEX=0 ;;
    --no-menubar) MENUBAR=0 ;;
    --siri) SIRI=1 ;;
    --dev) EDITABLE="--editable" ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "Unknown option $1"; exit 64 ;;
  esac
  shift
done

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
# Installing restarts the recorder, which would cut a recording short, or one that is still being written down.
not_recording() {
  local KA
  KA="$(command -v keepalong || echo "$HOME/.local/bin/keepalong")"  # also when ~/.local/bin is not on the PATH
  [ -x "$KA" ] || return 0
  if "$KA" status 2>/dev/null | grep -Eq '"recording": *true|: *"(finishing|transcribing)'; then
    die "Keepalong is recording, or still writing a recording down. Stop the recording, wait a minute, then run this again."
  fi
}
not_recording

[ "$(uname)" = "Darwin" ] || die "keepalong currently supports macOS only."
OSV=$(sw_vers -productVersion)
if [ "$(printf '%s\n' 14.4 "$OSV" | sort -V | head -1)" != "14.4" ]; then
  echo "macOS $OSV: call audio without BlackHole needs macOS 14.4+. Mic and BlackHole capture still work."
fi

APPLE=0  # macOS 26 on Apple silicon has speech models of its own
[ "${OSV%%.*}" -ge 26 ] && [ "$(uname -m)" = arm64 ] && APPLE=1
if [ -z "$MODEL_NAME" ] && [ ! -f "$HOME_DIR/config.json" ] && [ "$APPLE" = 0 ]; then MODEL_NAME="small-q5_1"; fi

say "Checking tools"
command -v swiftc >/dev/null || die "Swift compiler missing. Run: xcode-select --install"
if [ -n "$MODEL_NAME" ] && ! command -v whisper-server >/dev/null; then
  command -v brew >/dev/null || die "Install Homebrew (https://brew.sh), then rerun."
  say "Installing whisper.cpp"
  brew install whisper-cpp
fi
if ! command -v uv >/dev/null; then
  if command -v brew >/dev/null; then brew install uv; else die "Install uv (https://docs.astral.sh/uv/), then rerun."; fi
fi

mkdir -p "$HOME_DIR/bin"
# Rebuild only when the source changed: a new binary can make macOS ask for permission again.
CAPTURE_SUM="$(cat "$REPO/capture/capture.swift" "$REPO/capture/Info.plist" | shasum -a 256 | cut -d' ' -f1)"
if [ ! -x "$HOME_DIR/bin/capture" ] || [ "$(cat "$HOME_DIR/bin/capture.sha256" 2>/dev/null)" != "$CAPTURE_SUM" ]; then
  say "Building the audio capture helper"
  swiftc -O -o "$HOME_DIR/bin/capture" "$REPO/capture/capture.swift" \
    -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$REPO/capture/Info.plist"
  codesign -s - -f --identifier local.keepalong.capture "$HOME_DIR/bin/capture" 2>/dev/null
  echo "$CAPTURE_SUM" > "$HOME_DIR/bin/capture.sha256"
fi

INIT=()
if [ -n "$MODEL_NAME" ]; then
  MODEL_DIR="$HOME/.cache/whisper-models"
  MODEL="$MODEL_DIR/ggml-$MODEL_NAME.bin"
  if [ ! -f "$MODEL" ]; then
    say "Downloading Whisper model $MODEL_NAME"
    mkdir -p "$MODEL_DIR"
    curl -fL --progress-bar -o "$MODEL.part" "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-$MODEL_NAME.bin"
    mv "$MODEL.part" "$MODEL"
  fi
  INIT=(--model "$MODEL")
fi

# A separate helper, so a change to it never resets the audio permissions.
SCREEN_SUM="$(shasum -a 256 < "$REPO/capture/screen.swift" | cut -d' ' -f1)"
if [ ! -x "$HOME_DIR/bin/screen" ] || [ "$(cat "$HOME_DIR/bin/screen.sha256" 2>/dev/null)" != "$SCREEN_SUM" ]; then
  say "Building the screen notes helper"
  swiftc -O -target "$(uname -m)-apple-macos14.4" -o "$HOME_DIR/bin/screen" "$REPO/capture/screen.swift"
  codesign -s - -f --identifier local.keepalong.screen "$HOME_DIR/bin/screen" 2>/dev/null
  echo "$SCREEN_SUM" > "$HOME_DIR/bin/screen.sha256"
fi

if [ "$APPLE" = 1 ]; then
  SPEECH_SUM="$(shasum -a 256 < "$REPO/capture/speech.swift" | cut -d' ' -f1)"
  if [ ! -x "$HOME_DIR/bin/speech" ] || [ "$(cat "$HOME_DIR/bin/speech.sha256" 2>/dev/null)" != "$SPEECH_SUM" ]; then
    say "Building the speech helper"
    swiftc -O -parse-as-library -target arm64-apple-macos14.4 -o "$HOME_DIR/bin/speech" "$REPO/capture/speech.swift"
    codesign -s - -f --identifier local.keepalong.speech "$HOME_DIR/bin/speech" 2>/dev/null
    echo "$SPEECH_SUM" > "$HOME_DIR/bin/speech.sha256"
  fi
fi

TINY=()
if [ "$(uname -m)" = arm64 ]; then
  TINY=(--tiny-bin "$HOME_DIR/bin/tiny")
  RIGHTS="$REPO/packaging/entitlements/tiny.plist"
  TINY_SUM="$(cat "$REPO/capture/tiny.swift" "$RIGHTS" | shasum -a 256 | cut -d' ' -f1)"
  if [ ! -x "$HOME_DIR/bin/tiny" ] || [ "$(cat "$HOME_DIR/bin/tiny.sha256" 2>/dev/null)" != "$TINY_SUM" ]; then
    say "Building the tinyasr helper"
    swiftc -O -target arm64-apple-macos14.4 -o "$HOME_DIR/bin/tiny" "$REPO/capture/tiny.swift"
    codesign -s - -f --identifier local.keepalong.tiny --entitlements "$RIGHTS" "$HOME_DIR/bin/tiny" 2>/dev/null
    echo "$TINY_SUM" > "$HOME_DIR/bin/tiny.sha256"
  fi
fi

say "Installing the keepalong CLI"
uv tool install --force --quiet $EDITABLE "$REPO"
BIN="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
"$BIN/keepalong" init --fresh ${INIT[@]+"${INIT[@]}"} --capture-bin "$HOME_DIR/bin/capture" \
  --screen-bin "$HOME_DIR/bin/screen" --speech-bin "$HOME_DIR/bin/speech" ${TINY[@]+"${TINY[@]}"}

if [ "$SERVICE" = 1 ]; then
  not_recording  # one may have been started meanwhile
  say "Installing the background agent (launchd)"
  "$BIN/keepalong" service install
fi

if [ "$MENUBAR" = 1 ] && [ "$SERVICE" = 1 ]; then
  say "Building the menu bar app"
  APP="$HOME/Applications/Keepalong.app"
  "$REPO/menubar/build.sh" "$APP"
  # Tells macOS about the widget and keepalong:// links.
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" || true
  "$BIN/keepalong" menubar on
fi
if [ "$SIRI" = 1 ]; then
  "$BIN/keepalong" siri on
fi

if [ "$CLAUDE" = 1 ] && command -v claude >/dev/null; then
  say "Registering the MCP server with Claude Code (user scope)"
  claude mcp remove -s user keepalong >/dev/null 2>&1 || true
  claude mcp add -s user keepalong -- "$BIN/keepalong-mcp"
fi
if [ "$CODEX" = 1 ] && command -v codex >/dev/null; then
  say "Registering the MCP server with Codex"
  codex mcp remove keepalong >/dev/null 2>&1 || true
  codex mcp add keepalong -- "$BIN/keepalong-mcp"
fi

cat <<EOF

Done. Click the Keepalong icon in the menu bar to record, or try:
  keepalong start "Weekly sync"     # mic + call audio
  keepalong tail                    # watch the transcript
  keepalong stop                    # finishes the transcript and writes notes.md
  keepalong ask "What did they decide?"
  keepalong language German         # or "auto" (default); --list shows all 100
Meetings are saved in ~/Meetings (change in: keepalong config).

On the first recording macOS asks for permission for "capture":
  - Microphone
  - System Audio Recording (Privacy & Security > Screen & System Audio Recording)
An update that changes the helper can make macOS ask again.

Notes: by default headless Claude Code writes them (if installed). To use the
Anthropic or OpenAI API or a local Ollama model, set "summary" in the config;
store keys with: keepalong key set anthropic|openai

Other MCP clients (Claude Desktop, Cursor, Gemini CLI...): use this stdio server:
$("$BIN/keepalong" desktop-config)
URL-only clients: keepalong http enable   (see README for ChatGPT)
EOF
