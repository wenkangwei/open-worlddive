#!/usr/bin/env bash
# Set up the vision fallback MCP (portable; local OCR is macOS-only).
#
#   scripts/setup_vision.sh          # mcp + pillow (+ ocrmac on macOS)
#   scripts/setup_vision.sh --omni   # + mobile-parser/OmniParser (local, heavy)
#
# The router also supports external OCR URLs, so this venv works on Linux too.
# On macOS, ocrmac provides the optional local Vision OCR last resort.
# Needs `uv` (brew/apt install uv). Override with POCKETMCP_VISION_VENV.
set -euo pipefail

VENV="${POCKETMCP_VISION_VENV:-$HOME/.cache/pocketmcp-vision/.venv}"
HERE="$(cd "$(dirname "$0")" && pwd)"
CONFIG_DIR="$HOME/.config/pocketmcp-vision"
CONFIG="$CONFIG_DIR/router.json"

command -v uv >/dev/null || { echo "missing uv: install uv first" >&2; exit 1; }
command -v python3 >/dev/null || { echo "missing python3" >&2; exit 1; }

uv venv "$VENV" --python 3.12
# mcp 2.x renamed FastMCP; pin the 1.x line this server is written against.
uv pip install --python "$VENV/bin/python" "mcp[cli]<2" pillow

if [ "$(uname -s)" = "Darwin" ]; then
  uv pip install --python "$VENV/bin/python" ocrmac
else
  echo "note: local macOS Vision OCR unavailable here; configure an external OCR provider"
fi

if [ "${1:-}" = "--omni" ]; then
  uv pip install --python "$VENV/bin/python" mobile-parser
  echo "note: first omni parse downloads ~1.5GB of weights from Hugging Face"
fi

mkdir -p "$CONFIG_DIR"
if [ ! -f "$CONFIG" ]; then
  cp "$HERE/vision_router.example.json" "$CONFIG"
  echo "router config created: $CONFIG (external providers disabled by default)"
fi

"$VENV/bin/python" -c "import PIL, mcp; print('vision core ok')"
if [ "$(uname -s)" = "Darwin" ]; then
  "$VENV/bin/python" -c "import ocrmac; print('local macOS OCR ok')"
fi
echo "vision python: $VENV/bin/python"
echo "router config: $CONFIG"
echo "bridge picks it up on restart (or set POCKETMCP_VISION_PYTHON=$VENV/bin/python)"
