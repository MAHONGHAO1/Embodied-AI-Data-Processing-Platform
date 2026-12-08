#!/usr/bin/env bash
# Cleanly upgrade RoboData Workbench to the latest PyPI release on macOS / Linux.
# Stops running RoboData Studio processes, removes old package files, installs the
# latest wheel (bundled frontend, zero Node.js needed), and verifies version.
# User exports (exports/) and source datasets are NEVER touched.
set -euo pipefail

echo "[1/3] Stopping any running RoboData Studio processes..."
pkill -f "robodata\.web|robodata open" 2>/dev/null || true

echo "[2/3] Cleanly reinstalling latest robodata-workbench[all] from PyPI..."
PY_BIN="${PYTHON:-python3}"
"$PY_BIN" -m pip uninstall -y robodata-workbench >/dev/null 2>&1 || true
"$PY_BIN" -m pip install --upgrade --no-cache-dir "robodata-workbench[all]"

echo "[3/3] Verifying installed version (ephemeral caches auto-reset on next launch; exports/ preserved)..."
robodata --version
echo "Upgrade complete. Run 'robodata open' to start the latest RoboData Studio."
