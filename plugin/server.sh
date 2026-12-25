#!/bin/sh
# Starts the MCP server that the Keepalong app installed on this Mac. This plugin downloads nothing.
if [ ! -x "$HOME/.local/bin/keepalong-mcp" ]; then
  echo "The Keepalong app is not set up on this Mac. Get it at https://vahidahmadi.me/tools/keepalong, open it once, then restart Claude." >&2
  exit 1
fi
exec "$HOME/.local/bin/keepalong-mcp"
