"""Regression tests for RoboData v2.4.3 backend OS-integration & logic fixes."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import threading
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
import pytest

from robodata.cli import main as cli_main
from robodata.studio import (
    batch_queue, deep_scan, desktop_launcher, desktop_lifecycle, desktop_window,
    engine as studio_engine, engine_loaders, export_reports, fs as studio_fs,
    recipe_handoff, router_catalog_spatial, settings as studio_settings, settings_reports,
)
from robodata.studio.demo_data import ensure_studio_demo
from robodata.studio.session import StudioSession
from robodata.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_lifecycle_cancel_shard_pool_batch_and_409_shutdown_and_shortcut_csrf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 1: _POOL_LOCK shard shutdown, batch job cancel, 409 busy shutdown guard, shortcut CSRF & port."""
    for k, v in (
        ("ROBODATA_HOME", str(tmp_path / "home")), ("ROBODATA_WEB_HOST", "127.0.0.1"),
        ("ROBODATA_WEB_PORT", "8791"), ("ROBODATA_DESKTOP_DIR", str(tmp_path / "desk")), ("ROBODATA_NO_WSH_LNK", "1"),
    ):
        monkeypatch.setenv(k, v)
    shutdown_calls: list[tuple[bool, bool]] = []
    fake_pool = SimpleNamespace(shutdown=lambda *, wait=True, cancel_futures=False: shutdown_calls.append((wait, cancel_futures)))
    monkeypatch.setattr(engine_loaders, "_SHARD_PROC_POOL", fake_pool)
    bq = batch_queue.BatchQueueManager()
    ev = threading.Event()
    bq._jobs["bq_test1"] = {
        "job_id": "bq_test1", "status": "queued", "cancelled": False,
        "finished_at": None, "items": [{"status": "queued"}],
    }
    bq._cancel_events["bq_test1"] = ev
    monkeypatch.setattr(batch_queue, "get_batch_queue_manager", lambda: bq)
    desktop_lifecycle.cancel_active_studio_work()
    assert engine_loaders._SHARD_PROC_POOL is None and shutdown_calls == [(False, True)]
    assert ev.is_set() and bq.get_job("bq_test1")["status"] == "cancelled"
    assert bq.get_job("bq_test1")["items"][0]["status"] == "cancelled"

    lc = desktop_lifecycle.get_desktop_lifecycle()
    stopped: list[bool] = []
    monkeypatch.setattr(lc, "trigger_shutdown", lambda: (stopped.append(True), {"ok": True, "shutting_down": True})[1])
    monkeypatch.setattr(lc, "has_active_background_work", lambda: True)

    with TestClient(create_app()) as client:
        assert client.post("/api/studio/desktop/shutdown", json={"confirm": True}).status_code == 409
        assert stopped == []
        assert client.post("/api/studio/desktop/shutdown", json={"confirm": True, "force": True}).status_code == 200
        assert len(stopped) == 1
        assert client.post("/api/studio/desktop-shortcut", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        r_ok = client.post("/api/studio/desktop-shortcut", headers={"Origin": "http://127.0.0.1:8791"})
        assert r_ok.status_code == 200
        assert "8791" in Path(r_ok.json()["launcher_path"]).read_text(encoding="utf-8")


def test_sanitized_env_windows_explorer_comma_file_drive_and_posix_opener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 2: Credential stripping, comma/file/drive Explorer handling, missing POSIX opener -> 422, CSRF."""
    for k, v in (
        ("ROBODATA_HOME", str(tmp_path / "home")), ("ROBODATA_WEB_HOST", "127.0.0.1"),
        ("HF_TOKEN", "hf_secret_123"), ("VLM_API_KEY", "sk-secret-456"),
        ("OPENAI_API_KEY", "sk-openai-789"), ("DISPLAY", ":0"),
    ):
        monkeypatch.setenv(k, v)
    for k in ("ROBODATA_NO_OS_OPEN", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        monkeypatch.delenv(k, raising=False)

    clean_env = desktop_window._sanitized_desktop_env()
    assert not ({"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "VLM_API_KEY", "OPENAI_API_KEY"} & set(clean_env))

    popen_calls: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(desktop_window.subprocess, "Popen", lambda cmd, **kw: popen_calls.append((cmd, kw)))
    monkeypatch.setattr(desktop_window, "_try_focus_existing_explorer_window", lambda _t: False)
    monkeypatch.setattr(desktop_window, "_promote_windows_explorer_to_front", lambda _t: None)

    comma_dir = tmp_path / "pick,place"
    comma_dir.mkdir()
    desktop_window.open_windows_folder_foreground(comma_dir)
    assert popen_calls[-1][0] == f'explorer.exe "{comma_dir}"'
    assert "HF_TOKEN" not in popen_calls[-1][1]["env"]

    sample_file = comma_dir / "ep.hdf5"
    sample_file.write_bytes(b"0")
    desktop_window.open_windows_folder_foreground(sample_file)
    assert popen_calls[-1][0] == f'explorer.exe /select,"{sample_file}"'
    assert desktop_window._match_explorer_window_title("Local Disk (D:)", PureWindowsPath("D:\\")) is True
    assert desktop_window._match_explorer_window_title("pick,place - File Explorer", comma_dir) is True

    prev_cnt = len(popen_calls)
    monkeypatch.setattr(desktop_window, "_try_focus_existing_explorer_window", lambda _t: True)
    desktop_window.open_windows_folder_foreground(comma_dir)
    assert len(popen_calls) == prev_cnt

    ps_calls: list[dict[str, Any]] = []
    monkeypatch.delenv("ROBODATA_NO_WSH_LNK", raising=False)
    with monkeypatch.context() as mp_win:
        mp_win.setattr(desktop_launcher.sys, "platform", "win32")

        def _fake_ps(_cmd: Any, **kw: Any) -> Any:
            ps_calls.append(kw)
            Path(kw["env"]["ROBODATA_LNK_PATH"]).write_bytes(b"LNK")
            return SimpleNamespace(returncode=0)

        mp_win.setattr(desktop_launcher.subprocess, "run", _fake_ps)
        desktop_launcher._create_windows_shortcut(tmp_path, "C:\\py\\pythonw.exe", "-m robodata open --app")
    assert ps_calls and ps_calls[0]["timeout"] == 15 and "creationflags" in ps_calls[0]
    assert "HF_TOKEN" not in ps_calls[0]["env"] and "VLM_API_KEY" not in ps_calls[0]["env"]

    monkeypatch.setenv("ROBODATA_NO_OS_OPEN", "1")
    assert studio_settings.open_local_folder(str(sample_file))["path"] == str(comma_dir.resolve())

    monkeypatch.delenv("ROBODATA_NO_OS_OPEN", raising=False)
    monkeypatch.setattr(studio_settings.shutil, "which", lambda _n: None)
    with TestClient(create_app()) as client:
        assert client.post(
            "/api/studio/fs/open-folder", json={"path": str(comma_dir)}, headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code == 403
        with monkeypatch.context() as mp_lin:
            mp_lin.setattr(studio_settings.sys, "platform", "linux")
            r_missing_bin = client.post("/api/studio/fs/open-folder", json={"path": str(comma_dir)})
        assert r_missing_bin.status_code == 422 and "xdg-open" in r_missing_bin.json()["detail"]


def test_cli_single_instance_reuse_with_target_and_non_app_wait_opener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 3: `--app` single-instance reuse passes target/hf-repo query; non-app uses wait_and_open_window."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("ROBODATA_WEB_PORT", "8765")
    monkeypatch.delenv("ROBODATA_STUDIO_OPEN_KIND", raising=False)
    monkeypatch.delenv("ROBODATA_STUDIO_OPEN_TARGET", raising=False)

    class RoboHealth(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"ok": True, "studio": "v1", "shutting_down": False}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a: Any) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), RoboHealth)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    opened: list[str] = []
    waited: list[tuple[str, int, str, bool]] = []
    monkeypatch.setattr(desktop_window, "open_app_window", lambda u: (opened.append(u), {"mode": "app_window"})[1])
    monkeypatch.setattr(
        desktop_window, "wait_and_open_window", lambda h, p, u, *, app_mode, **_kw: waited.append((h, p, u, app_mode))
    )
    monkeypatch.setattr("robodata.studio.fs.is_headless_or_ssh", lambda: False)
    monkeypatch.setattr("uvicorn.run", lambda *_a, **_kw: None)

    try:
        assert cli_main(["open", "demo", "--port", str(port), "--app"]) == 0
        tok_demo = parse_qs(urlparse(opened[-1]).query)["open_token"][0]
        assert cli_main(["open", "--hf-repo", "lerobot/pusht", "--port", str(port), "--app"]) == 0
        tok_hf = parse_qs(urlparse(opened[-1]).query)["open_token"][0]
        ds_dir = tmp_path / "my dataset"
        ds_dir.mkdir()
        assert cli_main(["open", str(ds_dir), "--port", str(port), "--app"]) == 0
        tok_local = parse_qs(urlparse(opened[-1]).query)["open_token"][0]
        assert cli_main(["open", r"\\?\evil\share", "--port", str(port), "--app"]) != 0
        with TestClient(create_app()) as client:
            assert client.get(f"/api/studio/health?open_token={tok_demo}").json()["initial_open"] == {"kind": "demo", "target": "demo"}
            assert client.get(f"/api/studio/health?open_token={tok_demo}").json()["initial_open"] is None
            assert client.get(f"/api/studio/health?open_token={tok_hf}").json()["initial_open"] == {"kind": "hf_repo", "target": "lerobot/pusht"}
            assert client.get(f"/api/studio/health?open_token={tok_local}").json()["initial_open"] == {"kind": "local", "target": str(ds_dir.resolve())}
            assert client.get("/api/studio/health?open_token=forged_token").json()["initial_open"] is None
        assert cli_main(["open", "--port", "19877"]) == 0
        assert waited and waited[-1][3] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_ipv6_loopback_origin_and_fs_broken_symlink_drives_and_recent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 4 & 5: IPv6 [::1] TrustedHost/Origin, broken symlink sort, Win32 drive filter, recent dedupe/sort."""
    monkeypatch.setenv("ROBODATA_WEB_HOST", "::1")
    with TestClient(create_app()) as client:
        assert client.get(
            "/api/studio/health", headers={"Host": "[::1]:8765", "Origin": "http://[::1]:8765"}
        ).status_code == 200
        assert client.get("/api/studio/health", headers={"Host": "evil.example.com:8765"}).status_code == 400
        assert client.get("/api/studio/health", headers={"Host": "[::1]evil.com"}).status_code == 400
        assert client.get("/api/studio/health", headers={"Host": "[::1]:99999"}).status_code == 400

    class BrokenEntry:
        name = "broken_junction"
        path = str(tmp_path / "broken_junction")

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            del follow_symlinks
            raise OSError("broken link")

    good_dir = tmp_path / "valid_dir"
    good_dir.mkdir()
    orig_scandir = os.scandir

    class _FakeScandir:
        def __init__(self, p: Any) -> None:
            self._items = [BrokenEntry(), *list(orig_scandir(p))]
        def __enter__(self) -> list[Any]:
            return self._items
        def __exit__(self, *_a: Any) -> None:
            return None
        def __iter__(self) -> Any:
            return iter(self._items)

    monkeypatch.setattr(studio_fs.os, "scandir", _FakeScandir)
    assert any(e["name"] == "valid_dir" for e in studio_fs.browse_directory(str(tmp_path))["entries"])

    fake_k32 = SimpleNamespace(
        GetLogicalDrives=lambda: (1 << 2) | (1 << 3) | (1 << 25),
        GetDriveTypeW=lambda r: {"C:\\": 3, "D:\\": 2, "Z:\\": 4}.get(r, 1),
    )
    monkeypatch.setattr(studio_fs, "ctypes", SimpleNamespace(windll=SimpleNamespace(kernel32=fake_k32)))
    drives = studio_fs._list_windows_local_drives()
    assert [d["label"] for d in drives] == ["C:\\", "D:\\", "Z:\\ (网络盘)"]
    assert drives[2].get("network") is True

    cache = tmp_path / "recent_cache"
    studio_fs.record_recent_dataset(kind="local", target=str(tmp_path / "gone_ds"), label="gone", cache_root=cache)
    studio_fs.record_recent_dataset(kind="local", target=str(good_dir), label="good1", cache_root=cache)
    dup = str(good_dir).upper() if os.name == "nt" else str(good_dir)
    studio_fs.record_recent_dataset(kind="local", target=dup, label="good2", cache_root=cache)
    items = studio_fs.list_recent_datasets(cache)
    assert items[0]["exists"] is True and items[-1]["exists"] is False
    assert sum(1 for it in items if it["exists"]) == 1


def test_lru_eviction_cache_in_use_guard_default_export_dir_and_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 6 & 7: LRU skips active export, clear_ephemeral_caches skips in-use, settings UNC/file guard, reports & launchers."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    mgr = studio_engine.StudioManager(recipe_cache_root=tmp_path / "rec")

    def _mk_sess(sid: str, root: Path, ts: float) -> StudioSession:
        return StudioSession(
            session_id=sid, recipe_id=sid, label=sid, source_kind="local", root_path=root,
            repo_or_path=str(root), format_version="v3.0", robot="r", fps=30.0,
            cameras=[], feature_names=[], info={}, stage1_ms=1.0, created_at=ts, last_accessed_at=ts,
        )

    for i in range(4):
        s = _mk_sess(f"s{i}", tmp_path / f"d{i}", 100.0 + i)
        mgr._sessions[s.session_id] = s
    mgr._export_progress["s0"] = {"active": True}
    mgr.get_session("s1")
    mgr._register_session(_mk_sess("s4", tmp_path / "d4", 200.0))
    assert {"s0", "s1", "s4"} <= set(mgr._sessions) and "s2" not in mgr._sessions

    active_cache_dir = tmp_path / "home" / "studio_demo_v1" / "ds_open"
    active_cache_dir.mkdir(parents=True)
    idle_cache_dir = tmp_path / "home" / "hdf5_index"
    idle_cache_dir.mkdir(parents=True)
    (idle_cache_dir / "x.bin").write_bytes(b"1234")
    mgr._sessions["s_active"] = _mk_sess("s_active", active_cache_dir, 300.0)
    mgr._video_frame_cache[("s_active", 0, "cam", 0)] = b"jpg"
    router_catalog_spatial._COLORMAP_CACHE[("s_active", 0, "cam", 0, "turbo")] = b"jpg"
    monkeypatch.setattr(studio_engine, "get_studio_manager", lambda: mgr)

    cleared = settings_reports.clear_ephemeral_caches(tmp_path / "home")
    assert "studio_demo_v1" in cleared["skipped_in_use"] and active_cache_dir.is_dir()
    assert "hdf5_index" in cleared["removed"]
    assert not mgr._video_frame_cache and not router_catalog_spatial._COLORMAP_CACHE

    plain_file = tmp_path / "not_a_dir.txt"
    plain_file.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError):
        studio_settings.update_settings({"default_export_dir": r"\\?\evil\share"})
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    with pytest.raises(ValueError):
        studio_settings.update_settings({"default_export_dir": r"\\evil\share"})
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    with pytest.raises(ValueError):
        studio_settings.update_settings({"default_export_dir": str(plain_file)})
    assert studio_settings.resolve_default_export_root({"default_export_dir": str(plain_file)}).endswith("exports")

    assert studio_fs.safe_export_stem(Path("/data/_demo.hdf5")) == "demo"
    assert studio_fs.safe_export_stem(Path("___")) == "dataset"
    assert batch_queue._safe_slug("机械臂_抓取:测试", 2) == "机械臂_抓取_测试_02"

    rep_dir = tmp_path / "rep_out"
    rep_dir.mkdir()
    fake_sum = {
        "episodes_before": 4, "dropped_count": 0, "frames_before": 200, "trimmed_episodes": 0,
        "removed_frames": 0, "frame_savings_pct": 0.0, "repaired_spike_count": 0,
        "relabeled_episodes": 0, "segmented_episodes": 0, "avg_score_before": 90.0, "avg_score_after": 95.0,
    }
    ts_ok = {"ok": True, "checked_segments": 1, "max_duration_drift_s": 0.0}
    export_reports.write_export_quality_reports(
        rep_dir, effective_mode="physical", subtask_mode="split_episodes", accel_summary={"label_zh": "CPU"},
        min_frames=16, skipped_short=["ep#3(10f)"], splits={"train": "0:3"}, link_modes={"encode"},
        elapsed_ms=12.0, stats_warnings=[], ts_verify=ts_ok, summary=fake_sum, recipe={},
        exported_episodes=3, global_frame=100, tasks_count=1,
    )
    settings_reports.write_export_html_report(
        rep_dir, effective_mode="physical", accel_label="CPU", elapsed_ms=12.0,
        exported_episodes=3, global_frame=100, summary=fake_sum, ts_verify=ts_ok, skipped_short=["ep#3(10f)"],
    )
    assert "净省 `100` 帧 / `50.0%`" in (rep_dir / "QUALITY_REPORT.md").read_text(encoding="utf-8")
    html_txt = (rep_dir / "QUALITY_REPORT.html").read_text(encoding="utf-8")
    assert "50.0%" in html_txt and "跳过过短片段" in html_txt and "版本：v" in html_txt

    ds_sess = _mk_sess("ds1", tmp_path, 1.0)
    ds_sess.episodes[0] = {
        "episode_index": 0, "row_count": 50, "score": 80, "grade": "warn",
        "issues": [{"rule": "visual_blur", "severity": "warning", "message": "dense blur"}],
        "metrics": {"deep_visual_scanned": True, "visual_blur_frames": [10, 11], "visual_sharpness_median": 12.5},
    }
    deep_scan._merge_stage2_episode_result(ds_sess, 0, {
        "video_issues": [{"rule": "visual_blur", "severity": "warning", "message": "coarse"}],
        "blackout_frames": [], "freeze_runs": [], "blur_frames": [1], "exposure_frames": [],
        "occlusion_frames": [], "sharpness_median": 99.0, "min_cam_frames": 50,
    })
    assert ds_sess.episodes[0]["metrics"]["visual_blur_frames"] == [10, 11]
    assert [i["message"] for i in ds_sess.episodes[0]["issues"] if i["rule"] == "visual_blur"] == ["dense blur"]

    demo_src = tmp_path / "ds_sidecar"
    shutil.copytree(ensure_studio_demo(tmp_path / "seed"), demo_src)
    orig_ts = "2025-01-01T00:00:00+00:00"
    (demo_src / ".robodata_recipe.json").write_text(
        json.dumps({"decisions": {"0": "drop"}, "updated_at": orig_ts}), encoding="utf-8"
    )
    _, ho_auto = recipe_handoff.resolve_recipe_on_open(
        recipe_id="r1", source_root=demo_src, source_kind="local", cache_root=tmp_path / "rc1", episode_rows=None
    )
    assert ho_auto["sidecar_updated_at"] == orig_ts
    rec_ign, ho_ign = recipe_handoff.resolve_recipe_on_open(
        recipe_id="r2", source_root=demo_src, source_kind="local",
        cache_root=tmp_path / "rc2", episode_rows=None, ignore_sidecar=True,
    )
    assert ho_ign["source"] == "local" and rec_ign.get("decisions") == {}
    sc_sess = _mk_sess("sc1", demo_src, 1.0)
    sc_sess.recipe = {"session_id": "sc1", "decisions": {"0": "keep"}}
    sc_sess.recipe_handoff = {"local_updated_at": None}
    saved_sc = recipe_handoff.save_session_sidecar_for(sc_sess, cache_root=tmp_path / "rc3")
    assert saved_sc["saved"] is True and saved_sc["recipe_handoff"]["local_updated_at"] is not None

    bat_bytes = (ROOT / "launchers" / "启动RoboData工作台.bat").read_bytes()
    cmd_bytes = (ROOT / "launchers" / "Start-RoboData.command").read_bytes()
    assert b"\r\n" in bat_bytes and b"\n" not in bat_bytes.replace(b"\r\n", b"") and b"\r\n" not in cmd_bytes
    assert "python --version >nul 2>nul" in bat_bytes.decode("utf-8")
    assert "UV_PYTHON_INSTALL_MIRROR=" in cmd_bytes.decode("utf-8")
