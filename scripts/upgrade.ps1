<#
.SYNOPSIS
  Cleanly upgrade RoboData Workbench to the latest PyPI release on Windows.
  Stops any running RoboData Studio processes, uninstalls old package files,
  reinstalls the latest wheel (bundled frontend, zero Node.js needed), and verifies version.
  User exports (exports/) and source datasets are NEVER touched.
#>
$ErrorActionPreference = "Stop"

Write-Host "[1/3] Stopping any running RoboData Studio processes..." -ForegroundColor Cyan
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -match 'robodata\.web|robodata\s+open' -and $_.ProcessId -ne $PID } |
  ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch {}
  }

Write-Host "[2/3] Cleanly reinstalling latest robodata-workbench[all] from PyPI..." -ForegroundColor Cyan
$py = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "py" }
& $py -m pip uninstall -y robodata-workbench 2>$null | Out-Null
& $py -m pip install --upgrade --no-cache-dir "robodata-workbench[all]"

Write-Host "[3/3] Verifying installed version (ephemeral caches auto-reset on next launch; exports/ preserved)..." -ForegroundColor Cyan
& robodata --version
Write-Host "Upgrade complete. Run `robodata open` to start the latest RoboData Studio." -ForegroundColor Green
