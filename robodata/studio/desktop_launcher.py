"""Cross-platform zero-CLI desktop shortcut generator for non-technical annotators."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from ..config import runtime_home
from .desktop_window import _sanitized_desktop_env
from .fs import is_headless_or_ssh, is_loopback_host, normalize_user_path, reject_unc_path


def _windows_shell_desktop() -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            raw, _ = winreg.QueryValueEx(key, "Desktop")
            expanded = os.path.expandvars(str(raw)).strip()
            if expanded:
                cand = Path(expanded)
                if cand.is_dir():
                    return cand.resolve()
    except OSError:
        pass
    user_profile = os.getenv("USERPROFILE", "")
    base = Path(user_profile) if user_profile else Path.home()
    for rel in ("OneDrive/Desktop", "OneDrive/桌面", "Desktop"):
        cand = base / rel
        if cand.is_dir():
            return cand.resolve()
    return None


def _linux_xdg_desktop() -> Path | None:
    cfg = Path.home() / ".config" / "user-dirs.dirs"
    if not cfg.is_file():
        return None
    try:
        text = cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    match = re.search(r'^XDG_DESKTOP_DIR="([^"]+)"', text, re.MULTILINE)
    if not match:
        return None
    raw = match.group(1).replace("$HOME", str(Path.home()))
    cand = Path(raw).expanduser()
    return cand.resolve() if cand.is_dir() else None


def _resolve_desktop_dir(target_dir: str | Path | None = None) -> Path:
    if target_dir is not None and str(target_dir).strip():
        reject_unc_path(str(target_dir))
        return normalize_user_path(str(target_dir))
    env_override = os.getenv("ROBODATA_DESKTOP_DIR", "").strip()
    if env_override:
        reject_unc_path(env_override)
        return normalize_user_path(env_override)
    if sys.platform == "win32":
        win_desk = _windows_shell_desktop()
        if win_desk is not None:
            return win_desk
    elif sys.platform != "darwin":
        xdg_desk = _linux_xdg_desktop()
        if xdg_desk is not None:
            return xdg_desk
    cand = Path.home() / "Desktop"
    if cand.is_dir():
        return cand.resolve()
    return Path.home().resolve()


def _resolve_robodata_command(port: int) -> tuple[str, str]:
    """Return (executable, args_string) preferring zero-console `pythonw.exe` on Windows."""
    # Preserve venv symlink paths (do NOT `.resolve()`, which dereferences venv python to base CPython).
    py_exe = Path(os.path.abspath(sys.executable))
    exe_dir = py_exe.parent
    app_args = f"open --port {port} --app --notify-error"
    if sys.platform == "win32":
        pythonw = exe_dir / "pythonw.exe"
        if pythonw.is_file():
            return str(pythonw), f"-m robodata {app_args}"
    names = ("robodata.exe", "robodata.cmd", "robodata") if sys.platform == "win32" else ("robodata",)
    for name in names:
        sibling = exe_dir / name
        if sibling.is_file():
            return str(sibling), app_args
    which_bin = shutil.which("robodata")
    if which_bin:
        return os.path.abspath(which_bin), app_args
    return str(py_exe), f"-m robodata {app_args}"


def _escape_desktop_exec_arg(raw: str) -> str:
    """Escape a double-quoted argument per freedesktop Desktop Entry specification."""
    out = raw.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return out.replace("%", "%%")


def _is_running_same_script(candidate: Path) -> bool:
    running = os.getenv("ROBODATA_RUNNING_LAUNCHER", "").strip()
    if not running:
        return False
    try:
        return Path(running).resolve() == candidate.resolve()
    except OSError:
        return False


def _ensure_windows_shortcut_icon(helper_dir: Path) -> Path | None:
    ico_path = helper_dir / "robodata.ico"
    if ico_path.is_file():
        return ico_path
    try:
        from PIL import Image, ImageDraw

        size = 256
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle([(12, 12), (244, 244)], radius=56, fill=(79, 70, 229, 255))
        draw.rounded_rectangle([(20, 20), (236, 236)], radius=48, outline=(165, 180, 252, 95), width=4)
        bolt = [(146, 38), (74, 138), (124, 138), (108, 218), (184, 116), (132, 116)]
        draw.polygon(bolt, fill=(255, 255, 255, 255))
        img.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
        return ico_path
    except (ImportError, OSError):
        return None


def _create_windows_shortcut(desktop: Path, exe_path: str, args_str: str) -> dict[str, Any]:
    safe_bat_exe = exe_path.replace("%", "%%")
    is_pythonw = exe_path.lower().endswith("pythonw.exe")
    if is_pythonw:
        bat_content = (
            "@echo off\r\n"
            "setlocal EnableExtensions\r\n"
            "chcp 65001 >nul\r\n"
            f"start \"\" \"{safe_bat_exe}\" {args_str}\r\n"
            "exit /b 0\r\n"
        )
        lnk_args = args_str
        win_style = 1  # SW_SHOWNORMAL: pythonw.exe already has no console; 7 (SW_SHOWMINNOACTIVE) poisons child Explorer windows!
    else:
        bat_content = (
            "@echo off\r\n"
            "setlocal EnableExtensions\r\n"
            "chcp 65001 >nul\r\n"
            f"call \"{safe_bat_exe}\" {args_str} --detach\r\n"
            "if errorlevel 1 (\r\n"
            "  echo.\r\n"
            "  echo 启动遇到问题，请截图发给技术负责人。\r\n"
            "  pause\r\n"
            ")\r\n"
        )
        lnk_args = f"{args_str} --detach"
        win_style = 7
    # Store internal runner in runtime_home so Desktop stays clean (1 icon) and never self-overwrites!
    helper_dir = runtime_home() / "launchers"
    helper_dir.mkdir(parents=True, exist_ok=True)
    bat_path = helper_dir / "launch_robodata_studio.bat"
    bat_path.write_bytes(bat_content.encode("utf-8"))
    ico_path = _ensure_windows_shortcut_icon(helper_dir)

    lnk_path = desktop / "RoboData 工作台.lnk"
    created_path: Path | None = None
    if not os.getenv("ROBODATA_NO_WSH_LNK"):
        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$s = $ws.CreateShortcut($env:ROBODATA_LNK_PATH); "
            "$s.TargetPath = $env:ROBODATA_TARGET_EXE; "
            "$s.Arguments = $env:ROBODATA_TARGET_ARGS; "
            "$s.WorkingDirectory = $env:ROBODATA_WORK_DIR; "
            "$s.WindowStyle = [int]$env:ROBODATA_WIN_STYLE; "
            "if ($env:ROBODATA_ICO_PATH) { $s.IconLocation = $env:ROBODATA_ICO_PATH }; "
            "$s.Description = 'RoboData Studio Embodied AI Data Workbench'; "
            "$s.Save()"
        )
        ps_env = {
            **_sanitized_desktop_env(),
            "ROBODATA_LNK_PATH": str(lnk_path),
            "ROBODATA_TARGET_EXE": str(exe_path),
            "ROBODATA_TARGET_ARGS": str(lnk_args),
            "ROBODATA_WORK_DIR": str(desktop),
            "ROBODATA_WIN_STYLE": str(win_style),
            "ROBODATA_ICO_PATH": f"{ico_path},0" if ico_path is not None else "",
        }
        run_kwargs: dict[str, Any] = {
            "capture_output": True,
            "timeout": 15,
            "check": False,
            "env": ps_env,
        }
        if sys.platform == "win32":
            run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                **run_kwargs,
            )
            if res.returncode == 0 and lnk_path.is_file():
                created_path = lnk_path
        except (OSError, subprocess.SubprocessError):
            pass

    if created_path is None:
        fallback_bat = desktop / "RoboData-Studio.bat"
        if not _is_running_same_script(fallback_bat):
            fallback_bat.write_bytes(bat_content.encode("utf-8"))
        created_path = fallback_bat
        bat_path = fallback_bat

    return {
        "ok": True,
        "os_family": "windows",
        "shortcut_path": str(created_path),
        "launcher_path": str(bat_path),
        "desktop_dir": str(desktop),
    }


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
        return _create_windows_shortcut(desktop, exe_path, args_str)

    if sys.platform == "darwin":
        cmd_path = desktop / "RoboData-Studio.command"
        safe_sh_exe = exe_path.replace("'", "'\"'\"'")
        content = (
            "#!/usr/bin/env bash\n"
            "cd \"$HOME\" || true\n"
            "export PATH=\"$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH\"\n"
            f"'{safe_sh_exe}' {args_str} --detach\n"
            "rc=$?\n"
            "if [ $rc -ne 0 ]; then\n"
            "  echo ''\n"
            "  read -r -p 'Launch encountered an error. Press Enter to close...' _ || true\n"
            "fi\n"
            "exit $rc\n"
        )
        if not _is_running_same_script(cmd_path):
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
        "Terminal=false\n"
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
