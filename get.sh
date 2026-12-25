#!/usr/bin/env bash
# Installs or updates Keepalong with one line in Terminal:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/vahid-ahmadi/keepalong/main/get.sh)"
# It gets what is missing (Apple's command line tools and Homebrew, asking first), downloads the
# source and runs install.sh. Options are passed on:  /bin/bash -c "$(curl ...)" -- --siri
set -euo pipefail

SOURCE="${KEEPALONG_SOURCE:-https://github.com/vahid-ahmadi/keepalong.git}"
BRANCH="${KEEPALONG_BRANCH:-main}"
CODE="$HOME/Library/Application Support/keepalong/source"

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

[ "$(uname)" = "Darwin" ] || die "Keepalong is a Mac app."

if ! xcode-select -p >/dev/null 2>&1; then
  say "Installing Apple's command line tools: click Install in the window that opens"
  xcode-select --install >/dev/null 2>&1 || true
  until xcode-select -p >/dev/null 2>&1; do sleep 5; done
fi

for B in /opt/homebrew/bin /usr/local/bin "$HOME/.local/bin"; do
  case ":$PATH:" in *":$B:"*) ;; *) PATH="$PATH:$B" ;; esac
done
if ! command -v brew >/dev/null && ! { command -v whisper-server >/dev/null && command -v uv >/dev/null; }; then
  printf 'Keepalong needs Homebrew (https://brew.sh). Install it now? It asks for your Mac password. [y/N] '
  read -r YES
  case "$YES" in
    y|Y|yes) /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" ;;
    *) die "Install Homebrew, then run this again." ;;
  esac
fi

if [ -d "$CODE/.git" ]; then
  say "Updating Keepalong"
  git -C "$CODE" fetch --quiet --depth 1 "$SOURCE" "$BRANCH"
  git -C "$CODE" checkout --quiet --force --detach FETCH_HEAD
else
  say "Downloading Keepalong"
  mkdir -p "$(dirname "$CODE")"
  git clone --quiet --depth 1 --branch "$BRANCH" "$SOURCE" "$CODE"
fi
exec "$CODE/install.sh" "$@"
