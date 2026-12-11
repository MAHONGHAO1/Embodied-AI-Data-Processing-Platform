"""Cross-platform zero-CLI desktop shortcut generator for non-technical annotators."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from .fs import is_headless_or_ssh, is_loopback_host, normalize_user_path, reject_unc_path


def _resolve_desktop_dir(target_dir: str | Path | None = None) -> Path:
    if target_dir is not None and str(target_dir).strip():
        reject_unc_path(str(target_dir))
        return normalize_user_path(str(target_dir))
    env_override = os.getenv("ROBODATA_DESKTOP_DIR", "").strip()
    if env_override:
        reject_unc_path(env_override)
        return normalize_user_path(env_override)
    if sys.platform == "win32":
        user_profile = os.getenv("USERPROFILE", "")
        for rel in ("Desktop", "OneDrive\\Desktop", "OneDrive\\桌面"):
            cand = Path(user_profile) / rel if user_profile else Path.home() / rel
            if cand.is_dir():
                return cand.resolve()
    cand = Path.home() / "Desktop"
    if cand.is_dir():
        return cand.resolve()
    return Path.home().resolve()


def _resolve_robodata_command(port: int) -> tuple[str, str]:
    """Return (executable, args_string) pointing to the active RoboData installation."""
    which_bin = shutil.which("robodata")
    if which_bin:
        resolved = str(Path(which_bin).resolve())
        return resolved, f"open --port {port}"
    return str(Path(sys.executable).resolve()), f"-m robodata open --port {port}"


def _escape_desktop_exec_arg(raw: str) -> str:
    """Escape a double-quoted argument per freedesktop Desktop Entry specification."""
    out = raw.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return out.replace("%", "%%")


def create_desktop_shortcut(
    *,
    target_dir: str | Path | None = None,
    port: int = 8765,
    require_local_desktop: bool = False,
) -> dict[str, Any]:
    """Create a double-clickable desktop launcher icon/script without unsigned .exe warnings."""
    if require_local_desktop:
        host = os.getenv("ROBODATA_WEB_HOST", "127.0.0.1").strip()
        if (not is_loopback_host(host) or is_headless_or_ssh()) and not os.getenv("ROBODATA_DESKTOP_DIR"):
            raise PermissionError("远程服务器或 SSH 模式下无法在服务端生成桌面图标")

    safe_port = max(1024, min(65535, int(port or 8765)))
    desktop = _resolve_desktop_dir(target_dir)
    desktop.mkdir(parents=True, exist_ok=True)
    exe_path, args_str = _resolve_robodata_command(safe_port)

    if sys.platform == "win32":
        bat_path = desktop / "启动RoboData工作台.bat"
        safe_bat_exe = exe_path.replace("%", "%%")
        bat_content = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            "title RoboData Studio 本地数据质检工作台\r\n"
            "echo ======================================================\r\n"
            "echo   正在启动 RoboData Studio 网页工作台（请勿关闭本窗口）\r\n"
            "echo   浏览器将自动打开；用完后直接关闭本窗口即可退出。\r\n"
            "echo ======================================================\r\n"
            f"\"{safe_bat_exe}\" {args_str}\r\n"
            "if errorlevel 1 (\r\n"
            "  echo.\r\n"
            "  echo 启动遇到问题，请截图发给技术负责人。\r\n"
            "  pause\r\n"
            ")\r\n"
        )
        bat_path.write_bytes(bat_content.encode("utf-8"))

        # Pass paths via environment variables (zero PowerShell string interpolation / Unicode quote injection)
        lnk_path = desktop / "RoboData 工作台.lnk"
        created_path = bat_path
        if not os.getenv("ROBODATA_NO_WSH_LNK"):
            ps_script = (
                "$ws = New-Object -ComObject WScript.Shell; "
                "$s = $ws.CreateShortcut($env:ROBODATA_LNK_PATH); "
                "$s.TargetPath = $env:ROBODATA_BAT_PATH; "
                "$s.WorkingDirectory = $env:ROBODATA_WORK_DIR; "
                "$s.Description = 'RoboData Studio Embodied AI Data Workbench'; "
                "$s.Save()"
            )
            ps_env = {
                **os.environ,
                "ROBODATA_LNK_PATH": str(lnk_path),
                "ROBODATA_BAT_PATH": str(bat_path),
                "ROBODATA_WORK_DIR": str(desktop),
            }
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                    capture_output=True,
                    timeout=6,
                    check=False,
                    env=ps_env,
                )
                if res.returncode == 0 and lnk_path.is_file():
                    created_path = lnk_path
            except (OSError, subprocess.SubprocessError):
                pass

        return {
            "ok": True,
            "os_family": "windows",
            "shortcut_path": str(created_path),
            "launcher_path": str(bat_path),
            "desktop_dir": str(desktop),
        }

    if sys.platform == "darwin":
        cmd_path = desktop / "Start-RoboData.command"
        safe_sh_exe = exe_path.replace("'", "'\"'\"'")
        content = (
            "#!/usr/bin/env bash\n"
            "set -e\n"
            "export PATH=\"$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH\"\n"
            "echo '======================================================'\n"
            "echo '  Starting RoboData Studio Workbench...'\n"
            "echo '======================================================'\n"
            f"'{safe_sh_exe}' {args_str}\n"
        )
        cmd_path.write_bytes(content.encode("utf-8"))
        cmd_path.chmod(0o755)
        return {
            "ok": True,
            "os_family": "macos",
            "shortcut_path": str(cmd_path),
            "launcher_path": str(cmd_path),
            "desktop_dir": str(desktop),
        }

    desk_path = desktop / "RoboData-Studio.desktop"
    escaped_exe = _escape_desktop_exec_arg(exe_path)
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=RoboData Studio\n"
        "Comment=Local Embodied AI Data QC & Refinery Workbench\n"
        f"Exec=\"{escaped_exe}\" {args_str}\n"
        "Terminal=true\n"
        "Categories=Development;Science;\n"
    )
    desk_path.write_bytes(content.encode("utf-8"))
    desk_path.chmod(0o755)
    return {
        "ok": True,
        "os_family": "linux",
        "shortcut_path": str(desk_path),
        "launcher_path": str(desk_path),
        "desktop_dir": str(desktop),
    }
