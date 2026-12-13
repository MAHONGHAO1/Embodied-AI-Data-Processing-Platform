"""Automated acceptance & red-team regression tests for RoboData v2.4.2 chromeless desktop app mode."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
import pytest

from robodata.cli import main as cli_main
from robodata.studio import desktop_launcher, desktop_lifecycle, desktop_window
from robodata.studio.desktop_window import (
    DesktopLifecycleController,
    cancel_active_studio_work,
    clear_desktop_instance,
    ensure_gui_stdio_streams,
    find_chromium_app_binary,
    find_running_studio_port,
    format_http_url,
    notify_desktop_launch_error,
    open_app_window,
    open_windows_folder_foreground,
    probe_existing_studio_instance,
    record_desktop_instance,
    require_loopback_desktop_control,
    run_desktop_app_server,
    spawn_detached_open_process,
    wait_and_open_window,
)
from robodata.studio.engine import get_studio_manager
from robodata.web import create_app


def test_chromium_app_window_launch_and_fast_browser_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1: Launches Edge/Chrome with `--app=<url>`, or falls back to default browser in < 2s."""
    launched_cmds: list[list[str]] = []
    fallback_urls: list[str] = []

    class DummyProc:
        pid = 4242

    monkeypatch.setattr(
        desktop_window.subprocess,
        "Popen",
        lambda cmd, **_kw: (launched_cmds.append(list(cmd)), DummyProc())[1],
    )
    monkeypatch.setattr(desktop_window.webbrowser, "open", lambda u: (fallback_urls.append(u), True)[1])

    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_bytes(b"MZ")
    monkeypatch.delenv("ROBODATA_FORCE_BROWSER_FALLBACK", raising=False)
    monkeypatch.setattr(desktop_window, "find_chromium_app_binary", lambda *_a, **_kw: ("edge", str(fake_edge)))

    res_app = open_app_window("http://127.0.0.1:8765")
    assert res_app["mode"] == "app_window"
    assert res_app["browser"] == "edge"
    assert launched_cmds == [[str(fake_edge), "--app=http://127.0.0.1:8765"]]
    assert fallback_urls == []

    # Simulate Safari-only Mac / Firefox-only Linux (no Chromium binary installed)
    monkeypatch.setattr(desktop_window, "find_chromium_app_binary", find_chromium_app_binary)
    monkeypatch.setenv("ROBODATA_FORCE_BROWSER_FALLBACK", "1")
    assert find_chromium_app_binary("darwin") is None
    assert find_chromium_app_binary("linux") is None

    t0 = time.perf_counter()
    res_fb = open_app_window("http://127.0.0.1:8765")
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0
    assert res_fb["mode"] == "browser_fallback"
    assert fallback_urls == ["http://127.0.0.1:8765"]

    # Platform candidate scanners & IPv6 URL helper
    monkeypatch.delenv("ROBODATA_FORCE_BROWSER_FALLBACK", raising=False)
    monkeypatch.setattr(desktop_window.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "chromium" else None)
    assert find_chromium_app_binary("linux") == ("chromium", "/usr/bin/chromium")
    assert format_http_url("::1", 8765) == "http://[::1]:8765"
    assert format_http_url("0.0.0.0", 8765) == "http://127.0.0.1:8765"


def test_gui_stdio_redirection_rotation_and_uvicorn_system_exit_notify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2 & Red-Team #2/#7: None stdio redirection, log rotation, and Uvicorn SystemExit(1) alert logging."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_NO_GUI_DIALOG", "1")

    log_dir = tmp_path / "home" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    big_log = log_dir / "desktop_app.log"
    big_log.write_bytes(b"x" * (2 * 1024 * 1024 + 64))

    orig_out, orig_err = sys.stdout, sys.stderr
    try:
        monkeypatch.setattr(sys, "stdout", None)
        monkeypatch.setattr(sys, "stderr", None)
        out_path = ensure_gui_stdio_streams()
        assert out_path == big_log
        assert (log_dir / "desktop_app.log.1").is_file()
        assert sys.stdout is not None and sys.stderr is not None
        print("pythonw safe output line")
        sys.stdout.flush()
    finally:
        desktop_window._close_gui_log_handle()
        monkeypatch.setattr(sys, "stdout", orig_out)
        monkeypatch.setattr(sys, "stderr", orig_err)

    assert "pythonw safe output line" in big_log.read_text(encoding="utf-8")

    err_file = notify_desktop_launch_error("模拟后台端口初始化异常")
    assert err_file.is_file()
    assert "模拟后台端口初始化异常" in err_file.read_text(encoding="utf-8")

    # Uvicorn startup bind failure raises SystemExit(1) (`BaseException`); must convert & trigger `--notify-error`!
    class FailingUvicorn:
        class Config:
            def __init__(self, *_a: Any, **_kw: Any) -> None:
                pass

        class Server:
            should_exit = False

            def __init__(self, _cfg: Any) -> None:
                pass

            def run(self) -> None:
                raise SystemExit(1)

    with pytest.raises(RuntimeError, match="异常退出"):
        run_desktop_app_server(FailingUvicorn, host="127.0.0.1", port=19876, url="http://127.0.0.1:19876", open_window=False)

    monkeypatch.setattr(
        "robodata.cli_handlers.cmd_open",
        lambda _args: (_ for _ in ()).throw(SystemExit(1)),
    )
    monkeypatch.setitem(cli_main.__globals__["COMMAND_HANDLERS"], "open", lambda _a: (_ for _ in ()).throw(SystemExit(1)))
    err_file.unlink(missing_ok=True)
    rc = cli_main(["open", "--app", "--notify-error"])
    assert rc == 1
    assert err_file.is_file()
    assert "异常退出" in err_file.read_text(encoding="utf-8")


def test_single_instance_reuse_dying_server_guard_and_dead_port_suppression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 3 & Red-Team #2/#5: Reuses healthy RoboData in < 1s, skips dying/foreign ports, and protects PID file."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    state = {"shutting_down": False, "wakeups": 0}

    class RoboHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if "wakeup=true" in self.path:
                state["wakeups"] += 1
            body = json.dumps({
                "ok": True,
                "studio": "v1",
                "version": "2.4.2",
                "shutting_down": state["shutting_down"],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    class ForeignHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"ok": True, "service": "jupyter"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    robo_srv = HTTPServer(("127.0.0.1", 0), RoboHandler)
    foreign_srv = HTTPServer(("127.0.0.1", 0), ForeignHandler)
    robo_port = robo_srv.server_address[1]
    foreign_port = foreign_srv.server_address[1]
    threading.Thread(target=robo_srv.serve_forever, daemon=True).start()
    threading.Thread(target=foreign_srv.serve_forever, daemon=True).start()

    opened_windows: list[str] = []
    monkeypatch.setattr(desktop_window, "open_app_window", lambda url: (opened_windows.append(url), {"mode": "app_window"})[1])
    monkeypatch.setattr(desktop_window, "is_loopback_host", lambda _h: True)
    monkeypatch.setattr("robodata.studio.fs.is_headless_or_ssh", lambda: False)

    try:
        assert probe_existing_studio_instance("127.0.0.1", robo_port) is True
        assert probe_existing_studio_instance("127.0.0.1", foreign_port) is False

        t0 = time.perf_counter()
        rc = cli_main(["open", "--host", "127.0.0.1", "--port", str(robo_port), "--app"])
        elapsed = time.perf_counter() - t0
        assert rc == 0
        assert elapsed < 1.0
        assert opened_windows == [f"http://127.0.0.1:{robo_port}"]
        assert state["wakeups"] >= 1

        # Dying server (`shutting_down: True`) must NOT be falsely reused
        state["shutting_down"] = True
        assert probe_existing_studio_instance("127.0.0.1", robo_port, wakeup=True) is False
        state["shutting_down"] = False

        # PID-checked clear_desktop_instance must NOT delete another live PID's record
        inst_path = tmp_path / "home" / "desktop_instance.json"
        inst_path.parent.mkdir(parents=True, exist_ok=True)
        inst_path.write_text(json.dumps({"host": "127.0.0.1", "port": robo_port, "pid": os.getpid() + 99999}), encoding="utf-8")
        clear_desktop_instance(robo_port)
        assert inst_path.is_file()
        record_desktop_instance("127.0.0.1", robo_port)
        assert find_running_studio_port("127.0.0.1", foreign_port) == robo_port
        clear_desktop_instance(robo_port)
        assert not inst_path.exists()

        # wait_and_open_window on a dead/foreign port must NOT open a dead ERR_CONNECTION_REFUSED window!
        opened_windows.clear()
        wait_and_open_window("127.0.0.1", foreign_port, f"http://127.0.0.1:{foreign_port}", app_mode=True, max_wait_s=0.25)
        time.sleep(0.35)
        assert opened_windows == []
    finally:
        robo_srv.shutdown()
        foreign_srv.shutdown()
        robo_srv.server_close()
        foreign_srv.server_close()


def test_minimized_throttle_immunity_15s_close_watchdog_and_zombie_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterion 4 & Red-Team #1/#3/#6: 60s minimized throttle stays alive, 15s close quits via watchdog, sessions cancel."""
    ctrl = DesktopLifecycleController()

    class FakeUvicornServer:
        should_exit = False

    fake_srv = FakeUvicornServer()
    ctrl.reset_for_server(fake_srv)

    # 1. Non-app mode: never auto-shuts down
    monkeypatch.delenv("ROBODATA_DESKTOP_APP", raising=False)
    ctrl.record_heartbeat("tab-1", "ping", now_mono=10.0)
    ctrl.record_heartbeat("tab-1", "closing", now_mono=12.0)
    assert ctrl.should_auto_shutdown(now_mono=500.0, grace_seconds=15.0) is False

    # 2. Minimized `--app` window throttled by Chromium to 1 ping per 60s (< 90s stale_client_seconds) -> STAYS ALIVE!
    monkeypatch.setenv("ROBODATA_DESKTOP_APP", "1")
    ctrl.reset_for_server(fake_srv)
    ctrl.record_heartbeat("min-win", "ping", now_mono=100.0)
    assert ctrl.should_auto_shutdown(now_mono=165.0, grace_seconds=15.0, stale_client_seconds=90.0) is False
    # Truly dead unclosed tab after > 90s is evicted
    assert ctrl.should_auto_shutdown(now_mono=195.0, grace_seconds=15.0, stale_client_seconds=90.0) is True

    # 3. F5 refresh reconnects within 15s -> stays alive; active export job blocks shutdown
    ctrl.reset_for_server(fake_srv)
    ctrl.record_heartbeat("win-a", "ping", now_mono=200.0)
    ctrl.record_heartbeat("win-a", "closing", now_mono=205.0)
    ctrl.record_heartbeat("win-b", "ping", now_mono=206.0)
    assert ctrl.should_auto_shutdown(now_mono=225.0, grace_seconds=15.0) is False
    ctrl.record_heartbeat("win-b", "closing", now_mono=230.0)
    with ctrl.busy_job_guard():
        assert ctrl.should_auto_shutdown(now_mono=260.0, grace_seconds=15.0) is False

    # 4. Real watchdog thread triggers clean shutdown + cancels active Studio sessions
    mgr = get_studio_manager()
    sess = mgr.open_dataset(kind="demo", start_deep_scan=False)
    assert sess._cancelled is False

    fake_srv2 = FakeUvicornServer()
    ctrl.reset_for_server(fake_srv2)
    ctrl.record_heartbeat("live-win", "ping")
    ctrl.record_heartbeat("live-win", "closing")
    ctrl.start_watchdog(grace_seconds=0.04, poll_interval=0.02)
    deadline = time.monotonic() + 1.5
    while not fake_srv2.should_exit and time.monotonic() < deadline:
        time.sleep(0.03)
    assert fake_srv2.should_exit is True
    assert sess._cancelled is True
    cancel_active_studio_work()


def test_desktop_fastapi_endpoints_csrf_guards_and_zero_console_shortcuts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2 & 5 & Red-Team #4: Required JSON body, Sec-Fetch-Site/Origin/Referer guards, and zero-console shortcuts."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("ROBODATA_DESKTOP_APP", "1")

    # Direct unit verification of require_loopback_desktop_control branches
    with pytest.raises(PermissionError):
        require_loopback_desktop_control(sec_fetch_site="cross-site")
    with pytest.raises(PermissionError):
        require_loopback_desktop_control(origin="https://evil.example.com")
    with pytest.raises(PermissionError):
        require_loopback_desktop_control(referer="https://evil.example.com/attack")
    with pytest.raises(PermissionError):
        require_loopback_desktop_control(client_host="192.168.1.55")
    require_loopback_desktop_control(origin="http://127.0.0.1:8765", sec_fetch_site="same-origin")

    stopped_calls: list[bool] = []
    monkeypatch.setattr(
        desktop_lifecycle.get_desktop_lifecycle(),
        "trigger_shutdown",
        lambda: (stopped_calls.append(True), {"ok": True, "shutting_down": True})[1],
    )

    with TestClient(create_app()) as client:
        health = client.get("/api/studio/health?wakeup=true").json()
        assert health["desktop_app"] is True
        assert health["shutting_down"] is False

        # Empty-body Simple Request CSRF must be rejected (422) because JSON body is mandatory!
        empty_post = client.post("/api/studio/desktop/shutdown")
        assert empty_post.status_code == 422
        assert stopped_calls == []

        # Sec-Fetch-Site: cross-site must be rejected with 403 even without Origin header
        sfs_csrf = client.post(
            "/api/studio/desktop/shutdown",
            json={"confirm": True},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert sfs_csrf.status_code == 403
        assert stopped_calls == []

        # Same-origin loopback Quit succeeds
        ok_quit = client.post(
            "/api/studio/desktop/shutdown",
            json={"confirm": True},
            headers={"Origin": "http://127.0.0.1:8765"},
        )
        assert ok_quit.status_code == 200
        assert ok_quit.json()["shutting_down"] is True
        assert len(stopped_calls) == 1

        # Remote bind host blocks desktop lifecycle control
        monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
        remote_hb = client.post("/api/studio/desktop/heartbeat", json={"client_id": "ui-1", "event": "ping"})
        assert remote_hb.status_code == 403

    # Verify Windows `pythonw.exe` shortcut, macOS `--detach`, Linux `Terminal=false`, and detached spawner
    fake_venv_scripts = tmp_path / "venv" / "Scripts"
    fake_venv_scripts.mkdir(parents=True)
    fake_py = fake_venv_scripts / "python.exe"
    fake_pyw = fake_venv_scripts / "pythonw.exe"
    fake_py.write_bytes(b"MZ")
    fake_pyw.write_bytes(b"MZ")

    monkeypatch.setattr(desktop_launcher.sys, "platform", "win32")
    monkeypatch.setattr(desktop_launcher.sys, "executable", str(fake_py))
    exe, args_str = desktop_launcher._resolve_robodata_command(8765)
    assert exe == str(fake_pyw)
    assert args_str == "-m robodata open --port 8765 --app --notify-error"

    mac_desk = tmp_path / "MacDesktop"
    monkeypatch.setattr(desktop_launcher.sys, "platform", "darwin")
    res_mac = desktop_launcher.create_desktop_shortcut(target_dir=mac_desk, port=8765)
    assert "--app --notify-error --detach" in Path(res_mac["shortcut_path"]).read_text(encoding="utf-8")

    linux_desk = tmp_path / "LinuxDesktop"
    monkeypatch.setattr(desktop_launcher.sys, "platform", "linux")
    res_linux = desktop_launcher.create_desktop_shortcut(target_dir=linux_desk, port=8765)
    desk_text = Path(res_linux["shortcut_path"]).read_text(encoding="utf-8")
    assert "Terminal=false" in desk_text
    assert "--app --notify-error" in desk_text

    spawned: list[list[str]] = []
    monkeypatch.setattr(desktop_window.sys, "platform", "win32")
    monkeypatch.setattr(desktop_window.sys, "executable", str(fake_py))
    monkeypatch.setattr(desktop_window.subprocess, "Popen", lambda cmd, **_kw: spawned.append(list(cmd)))
    assert spawn_detached_open_process(["open", "--port", "8765", "--app", "--detach", "--notify-error"]) == 0
    assert spawned == [[str(fake_pyw), "-m", "robodata", "open", "--port", "8765", "--app", "--notify-error"]]


def test_cross_platform_branches_dialogs_shortcuts_and_cli_detach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercises win32/darwin/linux branches of desktop_window, desktop_lifecycle, desktop_launcher, and cli_open on any CI OS."""
    orig_plat, orig_exe = sys.platform, sys.executable
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_NO_WSH_LNK", "1")
    monkeypatch.delenv("ROBODATA_FORCE_BROWSER_FALLBACK", raising=False)

    # 1. Cross-platform Chromium candidate discovery (Windows ProgramFiles & macOS ~/Applications)
    prog_files = tmp_path / "ProgFiles"
    edge_bin = prog_files / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge_bin.parent.mkdir(parents=True)
    edge_bin.write_bytes(b"MZ")
    monkeypatch.setenv("ProgramFiles", str(prog_files))
    monkeypatch.setenv("ProgramFiles(x86)", "")
    monkeypatch.setenv("LocalAppData", "")
    monkeypatch.setattr(desktop_window.shutil, "which", lambda _n: None)
    assert find_chromium_app_binary("win32") == ("edge", str(edge_bin))

    fake_home = tmp_path / "MacHome"
    mac_chrome = fake_home / "Applications" / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome"
    mac_chrome.parent.mkdir(parents=True)
    mac_chrome.write_bytes(b"MACHO")
    monkeypatch.setattr(desktop_window.Path, "home", staticmethod(lambda: fake_home))
    found_mac = find_chromium_app_binary("darwin")
    assert found_mac is not None and found_mac[0] in {"chrome", "edge", "chromium", "brave"}

    # 2. Cross-platform error alert dialogs (darwin osascript & linux zenity / notify-send)
    monkeypatch.delenv("ROBODATA_NO_GUI_DIALOG", raising=False)
    ran_dialogs: list[list[str]] = []
    monkeypatch.setattr(
        desktop_window.subprocess,
        "run",
        lambda cmd, **_kw: ran_dialogs.append([str(x) for x in cmd]),
    )
    monkeypatch.setattr(desktop_window.sys, "platform", "darwin")
    notify_desktop_launch_error('macOS "quote" alert')
    monkeypatch.setattr(desktop_window.sys, "platform", "linux")
    monkeypatch.setattr(desktop_window.shutil, "which", lambda n: "/usr/bin/zenity" if n == "zenity" else None)
    notify_desktop_launch_error("linux zenity alert")
    monkeypatch.setattr(desktop_window.shutil, "which", lambda n: "/usr/bin/notify-send" if n == "notify-send" else None)
    notify_desktop_launch_error("linux notify-send alert")
    assert len(ran_dialogs) == 3
    monkeypatch.setenv("ROBODATA_NO_GUI_DIALOG", "1")

    # 3. Windows shortcut creation (pythonw + non-pythonw fallback + WSH .lnk mock) on any OS
    win_desk = tmp_path / "WinDesk"
    win_desk.mkdir(parents=True)
    fake_scripts = tmp_path / "wvenv" / "Scripts"
    fake_scripts.mkdir(parents=True)
    fake_py = fake_scripts / "python.exe"
    fake_py.write_bytes(b"MZ")
    monkeypatch.setattr(desktop_launcher.sys, "platform", "win32")
    monkeypatch.setattr(desktop_launcher.sys, "executable", str(fake_py))
    monkeypatch.setattr(desktop_launcher.shutil, "which", lambda _n: None)
    res_no_pyw = desktop_launcher.create_desktop_shortcut(target_dir=win_desk, port=8765)
    assert "--detach" in Path(res_no_pyw["launcher_path"]).read_text(encoding="utf-8")

    fake_pyw = fake_scripts / "pythonw.exe"
    fake_pyw.write_bytes(b"MZ")
    monkeypatch.delenv("ROBODATA_NO_WSH_LNK", raising=False)

    class OkCompleted:
        returncode = 0

    def _fake_ps_lnk(_cmd: Any, **kw: Any) -> OkCompleted:
        assert kw["env"]["ROBODATA_WIN_STYLE"] == "1", "pythonw.exe .lnk must use WindowStyle=1 so Explorer children are never hidden"
        lnk = Path(kw["env"]["ROBODATA_LNK_PATH"])
        lnk.write_bytes(b"LNK")
        return OkCompleted()

    monkeypatch.setattr(desktop_launcher.subprocess, "run", _fake_ps_lnk)
    res_lnk = desktop_launcher.create_desktop_shortcut(target_dir=win_desk, port=8777)
    assert res_lnk["shortcut_path"].endswith(".lnk")

    # Regression guard: Windows folder opener must pass explicit SW_SHOWNORMAL=1 to explorer.exe (never os.startfile)
    explorer_calls: list[tuple[list[str], Any]] = []
    monkeypatch.setattr(
        desktop_window.subprocess,
        "Popen",
        lambda cmd, **kw: explorer_calls.append((list(cmd), kw.get("startupinfo"))),
    )
    if hasattr(desktop_window.subprocess, "STARTUPINFO"):
        open_windows_folder_foreground(win_desk)
        assert explorer_calls and explorer_calls[0][0] == ["explorer.exe", str(win_desk)]
        assert explorer_calls[0][1] is not None and explorer_calls[0][1].wShowWindow == 1

    # 4. POSIX & no-pythonw Windows detached spawner + CLI `--detach` + invalid flag `--notify-error`
    spawned_cmds: list[list[str]] = []
    monkeypatch.setattr(desktop_window.subprocess, "Popen", lambda cmd, **_kw: spawned_cmds.append(list(cmd)))
    monkeypatch.setattr(desktop_window.sys, "platform", "linux")
    monkeypatch.setattr(desktop_window.sys, "executable", "/usr/bin/python3")
    assert spawn_detached_open_process(["open", "--app", "--detach"]) == 0
    fake_pyw.unlink()
    monkeypatch.setattr(desktop_window.sys, "platform", "win32")
    monkeypatch.setattr(desktop_window.sys, "executable", str(fake_py))
    assert spawn_detached_open_process(["open", "--app", "--detach"]) == 0
    assert len(spawned_cmds) == 2

    # Restore host sys.platform / sys.executable before importing uvicorn inside cli_main on POSIX!
    monkeypatch.setattr(sys, "platform", orig_plat)
    monkeypatch.setattr(sys, "executable", orig_exe)
    monkeypatch.setattr("robodata.studio.fs.is_headless_or_ssh", lambda: False)
    rc_detach = cli_main(["open", "demo", "--port", "19888", "--app", "--detach", "--notify-error", "--no-browser"])
    assert rc_detach == 0
    assert any("demo" in cmd for cmd in spawned_cmds)

    with pytest.raises(SystemExit):
        cli_main(["open", "--not-a-valid-flag", "--notify-error"])
    assert (tmp_path / "home" / "logs" / "desktop_launch_error.log").is_file()

    # 5. Active export progress & boot_grace_seconds & happy-path run_desktop_app_server
    monkeypatch.setenv("ROBODATA_DESKTOP_APP", "1")
    ctrl = DesktopLifecycleController()
    ctrl.reset_for_server(None)
    base_t = time.monotonic()
    assert ctrl.touch_wakeup(now_mono=base_t + 10.0) is True
    assert ctrl.should_auto_shutdown(now_mono=base_t + 40.0, boot_grace_seconds=90.0) is False
    assert ctrl.should_auto_shutdown(now_mono=base_t + 130.0, boot_grace_seconds=90.0) is True

    mgr = get_studio_manager()
    with mgr._progress_lock:
        mgr._export_progress["cov-sess"] = {"active": True}
    try:
        assert ctrl.has_active_background_work() is True
    finally:
        with mgr._progress_lock:
            mgr._export_progress.pop("cov-sess", None)

    class OkUvicorn:
        class Config:
            def __init__(self, *_a: Any, **_kw: Any) -> None:
                pass

        class Server:
            should_exit = True

            def __init__(self, _cfg: Any) -> None:
                pass

            def run(self) -> None:
                return

    assert run_desktop_app_server(OkUvicorn, host="127.0.0.1", port=19889, url="http://127.0.0.1:19889", open_window=True) == 0


def test_cli_open_modes_and_handler_commands_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers non-app `cmd_open`, `doctor`, `status`, `gc`, `runs`, `merge` validation, and launcher guards on all OSes."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("ROBODATA_WEB_PORT", "8765")
    b_root = tmp_path / "biz"
    r_root = tmp_path / "runs"

    assert cli_main(["doctor"]) == 0
    assert cli_main(["doctor", "--quiet"]) == 0
    assert cli_main(["status", "--business-root", str(b_root), "--runs-root", str(r_root)]) == 0
    assert cli_main(["status", "--business-root", str(b_root), "--runs-root", str(r_root), "--json"]) == 0
    assert cli_main(["gc", "--business-root", str(b_root), "--runs-root", str(r_root)]) == 0
    assert cli_main(["gc", "--business-root", str(b_root), "--runs-root", str(r_root), "--apply"]) == 0
    assert cli_main(["gc", "--business-root", str(b_root), "--runs-root", str(r_root), "--json"]) == 0
    assert cli_main(["runs", "--runs-root", str(r_root)]) == 0
    assert cli_main(["desktop-shortcut", "--dir", str(tmp_path / "d1"), "--json"]) == 0
    assert cli_main(["desktop-shortcut", "--dir", str(tmp_path / "d2"), "--quiet"]) == 0

    # Non-app `cmd_open` (standard engineer CLI mode: remote warning, hf_repo/local env config, uvicorn.run)
    uv_calls: list[tuple[str, int]] = []
    monkeypatch.setattr("uvicorn.run", lambda _app, host, port, **_kw: uv_calls.append((host, port)))
    monkeypatch.setattr("robodata.studio.fs.is_headless_or_ssh", lambda: False)
    assert cli_main(["open", "demo", "--host", "0.0.0.0", "--port", "19891", "--no-browser"]) == 0
    assert cli_main(["open", "--hf-repo", "lerobot/pusht", "--port", "19892", "--no-browser", "--allow-remote-browse"]) == 0
    assert cli_main(["open", str(tmp_path), "--port", "19893", "--no-browser"]) == 0
    assert len(uv_calls) == 3

    # Headless SSH hint path in `cmd_open`
    monkeypatch.setattr("robodata.studio.fs.is_headless_or_ssh", lambda: True)
    assert cli_main(["open", "--port", "19894"]) == 0
    assert len(uv_calls) == 4

    # `cmd_merge` CLI validation error branches (caught by cli_main -> return 1)
    assert cli_main(["merge", str(tmp_path), str(tmp_path)]) == 1
    assert cli_main(["merge", str(tmp_path), str(tmp_path), "-o", str(tmp_path / "out"), "--camera-remap", "bad"]) == 1
    assert cli_main(["merge", str(tmp_path), str(tmp_path), "-o", str(tmp_path / "out"), "--task-override", "bad"]) == 1

    # Launcher remote-desktop guard & freedesktop escaping
    escaped = desktop_launcher._escape_desktop_exec_arg('/opt/app/"bin"/$HOME/`x`/%f')
    assert "%%" in escaped and '\\"' in escaped and "\\$" in escaped
    monkeypatch.delenv("ROBODATA_DESKTOP_DIR", raising=False)
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    with pytest.raises(PermissionError):
        desktop_launcher.create_desktop_shortcut(require_local_desktop=True)
