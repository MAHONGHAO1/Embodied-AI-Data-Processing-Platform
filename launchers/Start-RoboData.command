#!/usr/bin/env bash
set -e
trap 'echo ""; echo "[Error] Launch failed. Check your network on first install or send a screenshot to your team lead."; read -r -p "Press Enter to close..." _ || true' ERR

export ROBODATA_RUNNING_LAUNCHER="$(cd "$(dirname "$0")" 2>/dev/null && pwd)/$(basename "$0")"
cd "$HOME" || true
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if [ "${1:-}" != "--upgrade" ] && command -v robodata >/dev/null 2>&1; then
  robodata open --app --detach --notify-error "$@"
  exit $?
fi

echo "===================================================================="
echo "  RoboData Studio — One-Click Mac Launcher"
echo "  First run installs an isolated tool environment and Desktop icon;"
echo "  subsequent runs launch offline immediately (pass --upgrade to update)."
echo "===================================================================="

if ! command -v uv >/dev/null 2>&1; then
  echo "[1/2] Installing uv isolated package runner..."
  if command -v python3 >/dev/null 2>&1; then
    python3 -m pip install --user -q -i https://pypi.tuna.tsinghua.edu.cn/simple uv >/dev/null 2>&1 || true
    USER_BIN="$(python3 -c 'import site; print(site.USER_BASE + "/bin")' 2>/dev/null || true)"
    [ -n "$USER_BIN" ] && export PATH="$USER_BIN:$PATH"
  fi
  if ! command -v uv >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  fi
fi

echo "[2/2] Installing / updating RoboData Studio in an isolated environment..."
if ! uv tool install --python 3.12 --upgrade "robodata-workbench[all]"; then
  echo "Direct PyPI connection slow or failed; retrying via Tsinghua mirror..."
  export UV_PYTHON_INSTALL_MIRROR="https://ghfast.top/https://github.com/astral-sh/python-build-standalone/releases/download"
  uv tool install --python 3.12 --upgrade --default-index https://pypi.tuna.tsinghua.edu.cn/simple "robodata-workbench[all]"
fi

robodata desktop-shortcut --quiet >/dev/null 2>&1 || true
if [ "${1:-}" = "--upgrade" ]; then
  shift
fi
robodata open --app --detach --notify-error "$@"
