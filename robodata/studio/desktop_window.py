"""Chromeless standalone desktop app-window launcher, single-instance probe, and GUI stdio setup."""

from __future__ import annotations

import atexit
import ctypes
import json
import os
from pathlib import Path, PurePath
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, TextIO
import urllib.error
import urllib.request
import webbrowser

from ..config import runtime_home
from .desktop_lifecycle import (
    DesktopLifecycleController,
    cancel_active_studio_work,
    get_desktop_lifecycle,
    is_desktop_app_mode,
    require_loopback_desktop_control,
)
from .fs import is_loopback_host
from .logging_utils import get_studio_logger

logger = get_studio_logger(__name__)

_MAX_DESKTOP_LOG_BYTES = 2 * 1024 * 1024
_GUI_LOG_HANDLE: TextIO | None = None
_DESKTOP_SECRET_ENV_KEYS = frozenset({
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
    "VLM_API_KEY",
    "OPENAI_API_KEY",
})


def _sanitized_desktop_env() -> dict[str, str]:
    """Return a copy of os.environ without sensitive HF/VLM/OpenAI tokens for child OS processes."""
    return {k: v for k, v in os.environ.items() if k not in _DESKTOP_SECRET_ENV_KEYS}

__all__ = [
    "DesktopLifecycleController",
    "cancel_active_studio_work",
    "clear_desktop_instance",
    "ensure_gui_stdio_streams",
    "find_chromium_app_binary",
    "find_running_studio_port",
    "format_http_url",
    "get_desktop_lifecycle",
    "is_desktop_app_mode",
    "notify_desktop_launch_error",
    "open_app_window",
    "open_windows_folder_foreground",
    "probe_existing_studio_instance",
    "record_desktop_instance",
    "require_loopback_desktop_control",
    "run_desktop_app_server",
    "spawn_detached_open_process",
    "wait_and_open_window",
]


def _close_gui_log_handle() -> None:
    global _GUI_LOG_HANDLE
    handle = _GUI_LOG_HANDLE
    _GUI_LOG_HANDLE = None
    if handle is not None:
        try:
            handle.flush()
            handle.close()
        except OSError:
            pass


atexit.register(_close_gui_log_handle)


def format_http_url(host: str, port: int) -> str:
    clean = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    bracketed = f"[{clean}]" if ":" in clean and not clean.startswith("[") else clean
    return f"http://{bracketed}:{int(port)}"


def ensure_gui_stdio_streams() -> Path | None:
    """Under Windows `pythonw.exe`, `sys.stdout`/`sys.stderr` are None, which crashes uvicorn formatters."""
    global _GUI_LOG_HANDLE
    if sys.stdout is not None and sys.stderr is not None:
        return None
    log_dir = runtime_home() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "desktop_app.log"
    _close_gui_log_handle()
    try:
        if log_path.is_file() and log_path.stat().st_size > _MAX_DESKTOP_LOG_BYTES:
            backup = log_dir / "desktop_app.log.1"
            log_path.replace(backup)
    except OSError:
        pass
    handle = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    _GUI_LOG_HANDLE = handle
    if sys.stdout is None:
        sys.stdout = handle
    if sys.stderr is None:
        sys.stderr = handle
    return log_path


def notify_desktop_launch_error(detail: str) -> Path:
    """Persist startup failure details and show a visible OS dialog unless suppressed in tests."""
    log_dir = runtime_home() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    err_path = log_dir / "desktop_launch_error.log"
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    err_path.write_text(f"[{stamp}] RoboData Studio 启动失败\n{detail}\n", encoding="utf-8")

    if os.getenv("ROBODATA_NO_GUI_DIALOG", "").strip() == "1":
        return err_path

    msg = f"RoboData 工作台启动遇到问题：\n\n{detail}\n\n详细日志：{err_path}"
    try:
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(0, msg, "RoboData Studio 启动提示", 0x00000010)
        elif sys.platform == "darwin":
            safe = msg.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e", f'display alert "RoboData Studio" message "{safe}" as critical'],
                timeout=10,
                check=False,
                capture_output=True,
            )
        else:
            zenity = shutil.which("zenity")
            notify = shutil.which("notify-send")
            if zenity:
                subprocess.run([zenity, "--error", "--title=RoboData Studio", f"--text={msg}"], timeout=10, check=False)
            elif notify:
                subprocess.run([notify, "RoboData Studio", msg], timeout=5, check=False)
    except (OSError, subprocess.SubprocessError, AttributeError) as exc:
        logger.debug("Desktop alert dialog skipped: %s", exc)
    return err_path


def _instance_state_file() -> Path:
    return runtime_home() / "desktop_instance.json"


def record_desktop_instance(host: str, port: int) -> None:
    try:
        path = _instance_state_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"host": host, "port": int(port), "pid": os.getpid()}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.debug("Recording desktop_instance.json skipped: %s", exc)


def clear_desktop_instance(port: int) -> None:
    path = _instance_state_file()
    try:
        if not path.is_file():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and int(data.get("port", -1)) == int(port):
            rec_pid = int(data.get("pid", -1))
            if rec_pid in (-1, os.getpid()):
                path.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("Clearing desktop_instance.json skipped: %s", exc)


def probe_existing_studio_instance(
    host: str,
    port: int,
    *,
    timeout: float = 0.75,
    wakeup: bool = False,
) -> bool:
    """Return True if `http://<host>:<port>/api/studio/health` responds as an active, non-dying RoboData Studio v1 server."""
    check_host = "127.0.0.1" if host in {"0.0.0.0", "::", "", "localhost"} else host
    qs = "?wakeup=true" if wakeup else ""
    url = f"{format_http_url(check_host, int(port))}/api/studio/health{qs}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not (isinstance(data, dict) and data.get("ok") is True and data.get("studio") == "v1"):
                return False
            return data.get("shutting_down") is not True
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False


def find_running_studio_port(host: str, preferred_port: int, *, timeout: float = 0.65) -> int | None:
    """Check `preferred_port` first, then any port recorded in `desktop_instance.json` (waking idle clock on match)."""
    if probe_existing_studio_instance(host, preferred_port, timeout=timeout, wakeup=True):
        return int(preferred_port)
    state_file = _instance_state_file()
    if state_file.is_file():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            rec_port = int(data.get("port", 0)) if isinstance(data, dict) else 0
            if 1024 <= rec_port <= 65535 and rec_port != int(preferred_port):
                if probe_existing_studio_instance(host, rec_port, timeout=timeout, wakeup=True):
                    return rec_port
        except (OSError, ValueError, TypeError):
            pass
    return None


def _windows_chromium_candidates() -> list[tuple[str, str]]:
    candidates: list[tuple[str, str]] = []
    for cmd_name, label in (("msedge", "edge"), ("chrome", "chrome")):
        found = shutil.which(cmd_name)
        if found:
            candidates.append((label, found))
    roots = [
        os.getenv("ProgramFiles(x86)", ""),
        os.getenv("ProgramFiles", ""),
        os.getenv("LocalAppData", ""),
    ]
    rel_specs = [
        ("edge", "Microsoft/Edge/Application/msedge.exe"),
        ("chrome", "Google/Chrome/Application/chrome.exe"),
        ("chromium", "Chromium/Application/chrome.exe"),
    ]
    for base in roots:
        if not base:
            continue
        for label, rel in rel_specs:
            p = Path(base) / rel
            if p.is_file():
                candidates.append((label, str(p)))
    return candidates


def _macos_chromium_candidates() -> list[tuple[str, str]]:
    bundles = [
        ("chrome", "Google Chrome.app/Contents/MacOS/Google Chrome"),
        ("edge", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ("chromium", "Chromium.app/Contents/MacOS/Chromium"),
        ("brave", "Brave Browser.app/Contents/MacOS/Brave Browser"),
    ]
    out: list[tuple[str, str]] = []
    for root in (Path("/Applications"), Path.home() / "Applications"):
        for label, rel in bundles:
            exe = root / rel
            if exe.is_file():
                out.append((label, str(exe)))
    return out


def _linux_chromium_candidates() -> list[tuple[str, str]]:
    names = [
        ("chrome", "google-chrome"),
        ("chrome", "google-chrome-stable"),
        ("edge", "microsoft-edge"),
        ("edge", "microsoft-edge-stable"),
        ("chromium", "chromium"),
        ("chromium", "chromium-browser"),
        ("brave", "brave-browser"),
    ]
    out: list[tuple[str, str]] = []
    for label, binary in names:
        found = shutil.which(binary)
        if found:
            out.append((label, found))
    return out


def find_chromium_app_binary(platform_override: str | None = None) -> tuple[str, str] | None:
    """Locate an installed Chromium-family browser capable of `--app=<url>` chromeless window mode."""
    if os.getenv("ROBODATA_FORCE_BROWSER_FALLBACK", "").strip() == "1":
        return None
    plat = platform_override or sys.platform
    if plat == "win32":
        cands = _windows_chromium_candidates()
    elif plat == "darwin":
        cands = _macos_chromium_candidates()
    else:
        cands = _linux_chromium_candidates()
    return cands[0] if cands else None


def _win32_normal_startupinfo() -> Any:
    si_cls = getattr(subprocess, "STARTUPINFO", None)
    if si_cls is None:
        return None
    si = si_cls()
    si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
    si.wShowWindow = 1  # SW_SHOWNORMAL — never inherit SW_HIDE (0) or SW_SHOWMINNOACTIVE (7)
    return si


def _focus_windows_hwnd(user32: Any, hwnd: int) -> None:
    user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 1)
    swp_flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, swp_flags)  # HWND_TOPMOST
    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, swp_flags)  # HWND_NOTOPMOST
    user32.SetForegroundWindow(hwnd)


def _match_explorer_window_title(title: str, target: PurePath, *, exact_path_only: bool = False) -> bool:
    clean_title = title.strip()
    if not clean_title:
        return False
    title_l = clean_title.lower()
    resolved_norm = os.path.normcase(os.path.normpath(str(target)))
    if os.path.normcase(os.path.normpath(clean_title)) == resolved_norm:
        return True
    if exact_path_only:
        return False
    name_l = target.name.strip().lower()
    if name_l:
        return title_l == name_l or title_l.startswith(f"{name_l} - ")
    drive_l = target.drive.strip().lower()
    if drive_l:
        return title_l in {drive_l, f"{drive_l}\\"} or f"({drive_l})" in title_l
    return False


def _find_visible_explorer_hwnd(target: Path, *, exact_path_only: bool = False) -> int | None:
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        wnd_enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        matched: list[int] = []

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not hwnd or not user32.IsWindowVisible(hwnd):
                return True
            cls_buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls_buf, 64)
            if cls_buf.value not in {"CabinetWClass", "ExploreWClass"}:
                return True
            title_buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title_buf, 512)
            if _match_explorer_window_title(title_buf.value, target, exact_path_only=exact_path_only):
                matched.append(hwnd)
            return True

        user32.EnumWindows(wnd_enum_proc(_cb), 0)
        return matched[0] if matched else None
    except (AttributeError, OSError):
        return None


def _try_focus_existing_explorer_window(target: Path) -> bool:
    hwnd = _find_visible_explorer_hwnd(target, exact_path_only=True)
    if not hwnd:
        return False
    try:
        _focus_windows_hwnd(ctypes.windll.user32, hwnd)
        return True
    except (AttributeError, OSError):
        return False


def _promote_windows_explorer_to_front(target: Path | str) -> None:
    """Ensure the newly opened Windows 11 Tabbed File Explorer window is visible and raised above `--app`."""
    if sys.platform != "win32":
        return
    target_path = Path(target)
    try:
        user32 = ctypes.windll.user32
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            hwnd = _find_visible_explorer_hwnd(target_path, exact_path_only=False)
            if hwnd:
                _focus_windows_hwnd(user32, hwnd)
                return
            time.sleep(0.15)
    except (AttributeError, OSError) as exc:
        logger.debug("Explorer foreground promotion skipped: %s", exc)


def open_windows_folder_foreground(target: Path) -> None:
    """Open `target` visibly in Windows Explorer without inheriting `os.startfile`'s hidden/minimized STARTUPINFO."""
    resolved = str(target)
    if '"' in resolved:
        raise ValueError("路径包含非法双引号字符")
    is_file = target.is_file()
    focus_target = target.parent if is_file else target
    if not is_file and _try_focus_existing_explorer_window(target):
        return
    if is_file:
        cmd: list[str] | str = f'explorer.exe /select,"{resolved}"'
    elif "," in resolved:
        cmd = f'explorer.exe "{resolved}"'
    else:
        cmd = ["explorer.exe", resolved]
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": _sanitized_desktop_env(),
    }
    si = _win32_normal_startupinfo()
    if si is not None:
        popen_kwargs["startupinfo"] = si
    try:
        subprocess.Popen(cmd, **popen_kwargs)
    except OSError:
        ctypes.windll.shell32.ShellExecuteW(None, "open", str(focus_target), None, None, 1)
    threading.Thread(
        target=_promote_windows_explorer_to_front,
        args=(focus_target,),
        name="robodata-explorer-focus",
        daemon=True,
    ).start()


def open_app_window(url: str) -> dict[str, str]:
    """Open `url` in a chromeless standalone desktop window, falling back cleanly to default browser."""
    hit = find_chromium_app_binary()
    if hit is not None:
        label, exe_path = hit
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
            "env": _sanitized_desktop_env(),
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            si = _win32_normal_startupinfo()
            if si is not None:
                popen_kwargs["startupinfo"] = si
        else:
            popen_kwargs["start_new_session"] = True
        try:
            subprocess.Popen([exe_path, f"--app={url}"], **popen_kwargs)
            return {"mode": "app_window", "browser": label, "executable": exe_path}
        except OSError:
            pass

    webbrowser.open(url)
    return {"mode": "browser_fallback", "browser": "default", "executable": ""}


def wait_and_open_window(
    host: str,
    port: int,
    url: str,
    *,
    app_mode: bool,
    server: Any = None,
    max_wait_s: float = 12.0,
) -> None:
    """Poll local health until uvicorn accepts connections; abort instead of opening a dead URL on startup failure."""

    def _runner() -> None:
        ready = False
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            if server is not None and getattr(server, "should_exit", False):
                return
            if probe_existing_studio_instance(host, port, timeout=0.25):
                ready = True
                break
            time.sleep(0.15)
        if not ready or (server is not None and getattr(server, "should_exit", False)):
            return
        if app_mode:
            open_app_window(url)
        else:
            webbrowser.open(url)

    threading.Thread(target=_runner, name="robodata-window-opener", daemon=True).start()


def spawn_detached_open_process(cli_open_args: list[str]) -> int:
    """Spawn a console-free background `robodata open` server process and return 0 immediately."""
    py_exe = Path(os.path.abspath(sys.executable))
    child_args = [a for a in cli_open_args if a != "--detach"]
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        pythonw = py_exe.parent / "pythonw.exe"
        runner = str(pythonw) if pythonw.is_file() else str(py_exe)
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if not pythonw.is_file():
            flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        popen_kwargs["creationflags"] = flags
        si = _win32_normal_startupinfo()
        if si is not None:
            popen_kwargs["startupinfo"] = si
    else:
        runner = str(py_exe)
        popen_kwargs["start_new_session"] = True

    subprocess.Popen([runner, "-m", "robodata", *child_args], **popen_kwargs)
    return 0


def run_desktop_app_server(
    uvicorn_mod: Any,
    *,
    host: str,
    port: int,
    url: str,
    open_window: bool,
) -> int:
    """Run uvicorn with 15s idle auto-shutdown, converting startup `SystemExit(1)` into catchable `RuntimeError`."""
    uv_cfg = uvicorn_mod.Config(
        "robodata.web:app",
        host=host,
        port=port,
        reload=False,
        timeout_graceful_shutdown=2,
    )
    server = uvicorn_mod.Server(uv_cfg)
    lifecycle = get_desktop_lifecycle()
    lifecycle.reset_for_server(server)
    lifecycle.start_watchdog(grace_seconds=15.0, stale_client_seconds=90.0)
    if is_loopback_host(host):
        record_desktop_instance(host, port)
    if open_window:
        browser_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
        wait_and_open_window(browser_host, port, url, app_mode=True, server=server)
    try:
        server.run()
    except SystemExit as exc:
        if exc.code not in (0, None) and not lifecycle.is_shutting_down():
            raise RuntimeError(f"本地服务进程异常退出（端口 {port}，退出码 {exc.code}）") from exc
    finally:
        clear_desktop_instance(port)
        cancel_active_studio_work()
    return 0
