#!/bin/bash
# Install the animation tools for every project on this Mac.
#   bash tools/install_mac.sh           the essentials (FFmpeg, Node, HyperFrames and its Claude skills)
#   bash tools/install_mac.sh --with-3d also Blender and the add-on that lets Claude control it
#   bash tools/install_mac.sh --check   only report what is installed; change nothing
# Safe to run again: anything already installed is skipped.
set -euo pipefail

HYPERFRAMES_VERSION="0.10.59"   # keep the same as animated-shorts/package.json
export HYPERFRAMES_NO_TELEMETRY=1

# Print whether one command works. $1 = name shown, the rest = the command to try.
report() {
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then echo "  OK       $name"; else echo "  MISSING  $name"; fi
}

# Return success when Node is at least 22.19, which HyperFrames needs.
node_is_new_enough() {
  node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>22||(a===22&&b>=19)?0:1)'
}

# List every tool and whether it is ready.
check_all() {
  echo "Installed tools:"
  report "FFmpeg" ffmpeg -version
  report "Node 22.19 or newer" node_is_new_enough
  report "HyperFrames" hyperframes --version
  report "HyperFrames skills for Claude" test -f "$HOME/.claude/skills/hyperframes/SKILL.md"
  report "Blender (optional)" test -d /Applications/Blender.app
  report "Blender control for Claude (optional)" claude mcp get blender
}

if [ "${1:-}" = "--check" ]; then check_all; exit 0; fi
if [ "$(uname)" != "Darwin" ]; then echo "This installer is for a Mac."; exit 1; fi
if ! command -v brew >/dev/null; then echo "Install Homebrew first: https://brew.sh"; exit 1; fi

command -v ffmpeg >/dev/null || brew install ffmpeg
if ! node_is_new_enough 2>/dev/null; then brew install node || brew upgrade node; fi
npm install --global "hyperframes@$HYPERFRAMES_VERSION"
mkdir -p "$HOME/.claude"
# Run from the home folder so the skills are installed for every project.
(cd "$HOME" && hyperframes skills update)

if [ "${1:-}" = "--with-3d" ]; then
  [ -d /Applications/Blender.app ] || brew install --cask blender
  command -v uvx >/dev/null || brew install uv
  # Blender has to be opened once before it can accept an add-on.
  uvx mcp-for-blender install-addon || echo "Open Blender once, then run: uvx mcp-for-blender install-addon"
  claude mcp get blender >/dev/null 2>&1 || claude mcp add --scope user blender --env DISABLE_TELEMETRY=true -- uvx mcp-for-blender
fi

check_all
echo "Restart Claude Code so it sees the new skills."
