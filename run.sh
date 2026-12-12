#!/bin/sh
# Starts Claude Code in the current folder with the chat-pictures mod, through the
# placeholder wrapper. Extra arguments go to claude.
here=$(cd "$(dirname "$0")" && pwd)
exec python3 "$here/host/placeholders.py" claude --plugin-dir "$here/mod" "$@"
