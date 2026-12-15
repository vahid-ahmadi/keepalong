#!/usr/bin/env bash
# keepalong installer (macOS). Run from the repo:  ./install.sh
#
#   --model NAME     Whisper model: base.en (default), small.en, medium.en,
#                    large-v3-turbo (multilingual; set language "auto" in config)
#   --no-service     don't install the launchd background agent
#   --no-claude      don't register the MCP server with Claude Code
#   --dev            install the CLI in editable mode (code runs from this folder)
#
# Installs: whisper.cpp (Homebrew), uv, the keepalong CLI (~/.local/bin, a copy, so
# the background agent never runs code from ~/Documents), the Swift audio helper,
# a Whisper model, a launchd agent, and the MCP server for Claude Code.
# Nothing is recorded until you (or your AI) start a recording.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="${KEEPALONG_HOME:-$HOME/Library/Application Support/keepalong}"
MODEL_NAME="base.en"
SERVICE=1
CLAUDE=1
EDITABLE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL_NAME="$2"; shift ;;
    --no-service) SERVICE=0 ;;
    --no-claude) CLAUDE=0 ;;
    --dev) EDITABLE="--editable" ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unknown option $1"; exit 64 ;;
  esac
  shift
done

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

[ "$(uname)" = "Darwin" ] || die "keepalong currently supports macOS only."
OSV=$(sw_vers -productVersion)
if [ "$(printf '%s\n' 14.4 "$OSV" | sort -V | head -1)" != "14.4" ]; then
  echo "macOS $OSV: call audio without BlackHole needs macOS 14.4+. Mic and BlackHole capture still work."
fi

say "Checking tools"
command -v swiftc >/dev/null || die "Swift compiler missing. Run: xcode-select --install"
if ! command -v whisper-server >/dev/null; then
  command -v brew >/dev/null || die "Install Homebrew (https://brew.sh), then rerun."
  say "Installing whisper.cpp"
  brew install whisper-cpp
fi
if ! command -v uv >/dev/null; then
  if command -v brew >/dev/null; then brew install uv; else die "Install uv (https://docs.astral.sh/uv/), then rerun."; fi
fi

say "Building the audio capture helper"
mkdir -p "$HOME_DIR/bin"
swiftc -O -o "$HOME_DIR/bin/capture" "$REPO/capture/capture.swift" \
  -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$REPO/capture/Info.plist"
codesign -s - -f --identifier local.keepalong.capture "$HOME_DIR/bin/capture" 2>/dev/null

MODEL_DIR="$HOME/.cache/whisper-models"
MODEL="$MODEL_DIR/ggml-$MODEL_NAME.bin"
if [ ! -f "$MODEL" ]; then
  say "Downloading Whisper model $MODEL_NAME"
  mkdir -p "$MODEL_DIR"
  curl -fL --progress-bar -o "$MODEL.part" "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-$MODEL_NAME.bin"
  mv "$MODEL.part" "$MODEL"
fi

say "Installing the keepalong CLI"
uv tool install --force --quiet $EDITABLE "$REPO"
BIN="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
"$BIN/keepalong" init --model "$MODEL" --capture-bin "$HOME_DIR/bin/capture"

if [ "$SERVICE" = 1 ]; then
  say "Installing the background agent (launchd)"
  "$BIN/keepalong" service install
fi

if [ "$CLAUDE" = 1 ] && command -v claude >/dev/null; then
  say "Registering the MCP server with Claude Code (user scope)"
  claude mcp remove -s user keepalong >/dev/null 2>&1 || true
  claude mcp add -s user keepalong -- "$BIN/keepalong-mcp"
fi

cat <<EOF

Done. Try:
  keepalong start "Weekly sync"     # mic + call audio
  keepalong tail                    # watch the transcript
  keepalong stop                    # writes summary.md with Claude
Meetings are saved in ~/Meetings (change in: keepalong config).

On the first recording macOS asks for permission for "capture":
  - Microphone
  - System Audio Recording (Privacy & Security > Screen & System Audio Recording)
Rebuilding the helper (rerunning this script) can make macOS ask again.

Notes: by default headless Claude Code writes them (if installed). To use the
Anthropic or OpenAI API or a local Ollama model, set "summary" in the config;
store keys with: keepalong key set anthropic|openai

Other MCP clients (Claude Desktop, Cursor, Gemini CLI...): use this stdio server:
$("$BIN/keepalong" desktop-config)
URL-only clients: keepalong http enable   (see README for ChatGPT)
EOF
