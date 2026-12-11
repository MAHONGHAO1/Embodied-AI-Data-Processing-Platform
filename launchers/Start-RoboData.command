#!/usr/bin/env bash
set -e
trap 'echo ""; echo "[Error] Launch failed. Check your network on first install or send a screenshot to your team lead."; read -r -p "Press Enter to close..." _ || true' ERR

echo "===================================================================="
echo "  RoboData Studio — One-Click Mac Launcher"
echo "  First run installs an isolated tool environment and Desktop icon;"
echo "  subsequent runs launch offline immediately."
echo "===================================================================="

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if command -v robodata >/dev/null 2>&1; then
  robodata desktop-shortcut --quiet >/dev/null 2>&1 || true
  exec robodata open
fi

echo "[1/2] Installing uv isolated package runner..."
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

echo "[2/2] Installing RoboData Studio in an isolated environment..."
uv tool install --upgrade "robodata-workbench[all]"
robodata desktop-shortcut || true
exec robodata open
